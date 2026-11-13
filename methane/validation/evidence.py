"""Conservative, separately versioned observation evidence for scheduling handoff.

This module never changes detector outputs or a scheduling state. A negative
assessment means no retained candidate under the documented valid-data and
quality conditions. It cannot establish absence of emissions, repair, onset,
recurrence, or continuous emissions between acquisitions. Filesystem timestamps
are never used as observation times.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re


SCHEMA_VERSION = "1.0"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_UTM = re.compile(r"^EPSG:(326|327)(0[1-9]|[1-5][0-9]|60)$")
_STATUSES = {"passed", "failed", "unknown"}
_ASSESSMENTS = {"positive", "negative", "unknown"}
_TIMESTAMP_SOURCES = {"product_metadata", "explicit"}
ELIGIBLE_SOURCE_SCOPES = frozenset({
    "observed", "observed_product", "external_observed_EMIT", "external_simulation",
    "synthetic_pipeline_demo", "synthetic_adapter_test",
})
_CONVENTIONS = {
    "grid_layout": "north_up_square", "origin_reference": "upper_left_pixel_outer_corner",
    "row_direction": "south", "column_direction": "east",
}


class EvidenceValidationError(ValueError):
    """Malformed evidence or an audit reference that does not match its file."""


def _require(condition, message):
    if not condition:
        raise EvidenceValidationError(message)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _integer(value, minimum=0):
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def _utc(value):
    if not isinstance(value, str) or "T" not in value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset().total_seconds() != 0:
        return None
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _references(refs):
    _require(isinstance(refs, list), "evidence_refs must be a list")
    result = []
    seen = set()
    for ref in refs:
        _require(isinstance(ref, dict), "Each evidence reference must be an object")
        _require(set(ref) == {"path", "sha256", "source"},
                 "Evidence references require exactly path, sha256 and source")
        _require(isinstance(ref["path"], str) and ref["path"].strip()
                 and "://" not in ref["path"], "Evidence path must identify a local file")
        _require(isinstance(ref["sha256"], str) and _SHA256.fullmatch(ref["sha256"]),
                 "Evidence SHA256 must be 64 lowercase hexadecimal characters")
        _require(isinstance(ref["source"], str) and ref["source"].strip(),
                 "Evidence source must be explicit")
        _require(ref["path"] not in seen, "Duplicate evidence reference path")
        seen.add(ref["path"])
        result.append(dict(ref))
    return result


def _check_files(refs, base_dir):
    base_dir = Path(base_dir) if base_dir is not None else Path.cwd()
    for ref in refs:
        path = Path(ref["path"])
        if not path.is_absolute():
            path = base_dir / path
        try:
            digest_builder = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest_builder.update(chunk)
            digest = digest_builder.hexdigest()
        except OSError as error:
            raise EvidenceValidationError(f"Unreadable evidence reference {ref['path']}: {error}") from error
        _require(digest == ref["sha256"], f"Evidence hash mismatch: {ref['path']}")


def _gate(value, paths):
    value = value if isinstance(value, dict) else {}
    status = value.get("status", "unknown")
    status = status if isinstance(status, str) and status in _STATUSES else "unknown"
    evidence_ref = value.get("evidence_ref")
    supported = isinstance(evidence_ref, str) and evidence_ref in paths
    if status == "passed" and not supported:
        status = "unknown"
    return {"status": status, "evidence_ref": evidence_ref if supported else None,
            "detail": value.get("detail", "") if isinstance(value.get("detail", ""), str) else ""}


def _grid_geometry(metadata):
    if not isinstance(metadata, dict):
        return None
    if not (isinstance(metadata.get("crs"), str) and _UTM.fullmatch(metadata["crs"])
            and all(metadata.get(k) == v for k, v in _CONVENTIONS.items())
            and _integer(metadata.get("rows"), 1) and _integer(metadata.get("columns"), 1)
            and all(_number(metadata.get(k)) for k in ("origin_x_m", "origin_y_m", "pixel_size_m"))
            and metadata["pixel_size_m"] > 0):
        return None
    left, top, size = metadata["origin_x_m"], metadata["origin_y_m"], metadata["pixel_size_m"]
    try:
        bounds = [left, top - metadata["rows"] * size, left + metadata["columns"] * size, top]
    except OverflowError:
        return None
    return {"crs": metadata["crs"], "bounds": bounds} if all(_number(v) for v in bounds) else None


def _pixel_evidence(inputs, quality):
    metadata = inputs.get("grid_metadata", {})
    rows = metadata.get("rows") if isinstance(metadata, dict) else None
    cols = metadata.get("columns") if isinstance(metadata, dict) else None
    total = rows * cols if _integer(rows, 1) and _integer(cols, 1) else 0
    values = inputs.get("enhancement_grid")
    supplied = quality.get("valid_pixels", {})
    supplied = supplied if isinstance(supplied, dict) else {}
    threshold = supplied.get("minimum_fraction")
    threshold = threshold if _number(threshold) and 0 < threshold <= 1 else None
    indexed = {}
    complete = isinstance(values, list) and total > 0 and len(values) == total
    if complete:
        for cell in values:
            if not (isinstance(cell, dict) and _integer(cell.get("row")) and _integer(cell.get("column"))
                    and cell["row"] < rows and cell["column"] < cols
                    and "enhancement_ppm_m" in cell):
                complete = False
                break
            key = (cell["row"], cell["column"])
            value = cell["enhancement_ppm_m"]
            if key in indexed or (value is not None and not _number(value)):
                complete = False
                break
            indexed[key] = value
    complete = complete and len(indexed) == total
    valid = sum(value is not None for value in indexed.values()) if complete else 0
    fraction = valid / total if total else None
    status = supplied.get("status", "unknown")
    status = status if isinstance(status, str) and status in _STATUSES else "unknown"
    if not complete:
        status = "unknown"
    elif valid == 0 or (threshold is not None and fraction < threshold):
        status = "failed"
    elif threshold is None:
        status = "unknown"
    coverage_sha256 = None
    if complete and _grid_geometry(metadata) is not None:
        # Include physical grid geometry as well as cell indices: matching index
        # masks on different resolutions/origins do not prove common coverage.
        header = {key: metadata[key] for key in ("crs", "rows", "columns", *_CONVENTIONS)}
        header.update({key: float(metadata[key]) for key in ("origin_x_m", "origin_y_m", "pixel_size_m")})
        coverage = hashlib.sha256(json.dumps(header, sort_keys=True, separators=(",", ":"),
                                            allow_nan=False).encode("utf-8") + b"\n")
        for row, col in sorted(indexed):
            if indexed[(row, col)] is not None:
                coverage.update(f"{row},{col}\n".encode("ascii"))
        coverage_sha256 = coverage.hexdigest()
    return {"status": status, "valid_pixel_count": valid, "total_pixel_count": total,
            "valid_fraction": fraction, "minimum_fraction": threshold,
            "complete_indexed_grid": bool(complete), "coverage_sha256": coverage_sha256}, indexed if complete else None


def _detection(outputs, indexed):
    candidates, mask = outputs.get("plume_candidates"), outputs.get("plume_mask")
    count = len(candidates) if isinstance(candidates, list) else None
    selected = None
    consistent = False
    if count is not None and isinstance(mask, list) and indexed is not None and len(mask) == len(indexed):
        seen = set()
        selected = 0
        consistent = True
        for cell in mask:
            if not (isinstance(cell, dict) and _integer(cell.get("row")) and _integer(cell.get("column"))
                    and isinstance(cell.get("is_plume"), bool)):
                consistent = False
                break
            key = (cell["row"], cell["column"])
            if key not in indexed or key in seen or (cell["is_plume"] and indexed[key] is None):
                consistent = False
                break
            selected += cell["is_plume"]
            seen.add(key)
        consistent = consistent and seen == set(indexed)
        counts = [candidate.get("pixel_count") if isinstance(candidate, dict) else None
                  for candidate in candidates]
        consistent = consistent and all(_integer(value, 1) for value in counts)
        consistent = consistent and sum(counts) == selected
        summary = outputs.get("detection_summary")
        if summary is not None:
            consistent = consistent and isinstance(summary, dict) and summary.get("candidate_count") == count
    return {"candidate_count": count, "selected_pixel_count": selected,
            "outputs_consistent": bool(consistent)}


def _shared_geometry(value, paths):
    if not isinstance(value, dict):
        return None
    registration_id, crs, bounds, ref = (value.get(key) for key in
                                        ("registration_id", "crs", "bounds", "evidence_ref"))
    if not (isinstance(registration_id, str) and registration_id.strip()
            and isinstance(crs, str) and crs.strip() and isinstance(bounds, list) and len(bounds) == 4
            and all(_number(x) for x in bounds) and bounds[0] < bounds[2] and bounds[1] < bounds[3]
            and isinstance(ref, str) and ref in paths):
        return None
    return {"registration_id": registration_id, "crs": crs, "bounds": list(bounds), "evidence_ref": ref}


def build_evidence(case_meta, inputs, outputs, quality, evidence_refs):
    """Build one observation assessment, without writing files or altering inputs.

    Precondition: these same-scene inputs/outputs came from the trusted unchanged
    detector CLI and passed its contract checks, or the caller independently
    verified equivalent component-mask, centroid, area and statistic consistency.
    validate_external.py reruns the trusted model to check candidate/mask identity.
    The local outputs_consistent flag checks mask/count bookkeeping only; it is
    not a standalone geometric or scientific validator for arbitrary outputs.

    IDs are explicit in case_meta or the supplied grid_metadata; never generated.
    case_meta observation time needs timestamp_source=product_metadata|explicit
    and timestamp_evidence_ref pointing to a hashed file. evidence_base_dir
    resolves relative references; omission resolves against the current directory.
    All passed quality claims need a matching reference. Their source_scope is
    preserved, including synthetic_pipeline_demo (never field-measured quality).
    """
    _require(all(isinstance(item, dict) for item in (case_meta, inputs, outputs, quality)),
             "case_meta, inputs, outputs and quality must be objects")
    refs = _references(evidence_refs)
    paths = {ref["path"] for ref in refs}
    metadata = inputs.get("grid_metadata", {})
    metadata = metadata if isinstance(metadata, dict) else {}
    ids = {}
    identity_consistent = True
    for key in ("facility_id", "observation_id", "scene_id"):
        value = case_meta.get(key, metadata.get(key))
        _require(isinstance(value, str) and value.strip(), f"Explicit {key} is required")
        ids[key] = value
        if key in metadata and value != metadata[key]:
            identity_consistent = False
    reasons = []
    raw_time = case_meta.get("observed_at_utc")
    observed_at = _utc(raw_time)
    timestamp_source = case_meta.get("timestamp_source", "unknown")
    timestamp_ref = case_meta.get("timestamp_evidence_ref")
    if raw_time is None:
        reasons.append("timestamp_missing")
    elif observed_at is None:
        reasons.append("timestamp_invalid_or_not_utc")
    if not isinstance(timestamp_source, str) or timestamp_source not in _TIMESTAMP_SOURCES:
        timestamp_source = "unknown"
        observed_at = None
        reasons.append("timestamp_source_unverified")
    if not isinstance(timestamp_ref, str) or timestamp_ref not in paths:
        timestamp_ref = None
        reasons.append("timestamp_evidence_missing")
    timestamp_ok = observed_at is not None and timestamp_source in _TIMESTAMP_SOURCES and timestamp_ref is not None
    timestamp = {"status": "passed" if timestamp_ok else "unknown", "source": timestamp_source,
                 "evidence_ref": timestamp_ref,
                 "raw_value": raw_time if isinstance(raw_time, str) else None}
    integrity = {"status": "unknown", "detail": "No evidence references supplied"}
    if refs:
        try:
            _check_files(refs, case_meta.get("evidence_base_dir"))
        except EvidenceValidationError as error:
            integrity = {"status": "failed", "detail": str(error)}
            reasons.append("evidence_integrity_failed")
        else:
            integrity = {"status": "passed", "detail": "Every referenced file matches its SHA256"}
    else:
        reasons.append("evidence_references_missing")
    registration = _gate(quality.get("coordinate_registration"), paths)
    geometry = _grid_geometry(metadata)
    if not geometry or not identity_consistent:
        registration["status"] = "failed" if metadata else "unknown"
        reasons.append("coordinate_grid_invalid_or_missing" if not geometry else "scene_identifier_mismatch")
    pixels, indexed = _pixel_evidence(inputs, quality)
    cloud = _gate(quality.get("cloud_or_quality"), paths)
    noise = _gate(quality.get("noise_background"), paths)
    detection = _detection(outputs, indexed)
    source_scope = quality.get("source_scope", "unverified")
    if not isinstance(source_scope, str) or not source_scope.strip():
        source_scope = "unverified"
    if source_scope not in ELIGIBLE_SOURCE_SCOPES:
        reasons.append("source_scope_unverified_or_unsupported")
    processing_status = quality.get("processing_status", "completed")
    if not isinstance(processing_status, str) or not processing_status.strip():
        processing_status = "unknown"
    if processing_status != "completed":
        reasons.append("processing_not_completed")
    for name, gate in (("coordinate_registration", registration), ("valid_pixels", pixels),
                       ("cloud_or_quality", cloud), ("noise_background", noise)):
        if gate["status"] != "passed":
            reasons.append(name + "_" + gate["status"])
    if pixels["valid_pixel_count"] == 0:
        reasons.append("no_valid_observed_pixels")
    elif pixels["valid_pixel_count"] < pixels["total_pixel_count"]:
        reasons.append("partial_nodata_excluded")
    if not detection["outputs_consistent"]:
        reasons.append("detection_outputs_missing_or_inconsistent")
    eligible = (timestamp_ok and integrity["status"] == "passed" and identity_consistent
                and source_scope in ELIGIBLE_SOURCE_SCOPES and processing_status == "completed" and detection["outputs_consistent"]
                and all(gate["status"] == "passed" for gate in (registration, pixels, cloud, noise)))
    assessment = "unknown"
    if eligible:
        if detection["candidate_count"] >= 1 and detection["selected_pixel_count"] > 0:
            assessment = "positive"
            reasons.append("candidate_detected_under_supported_quality")
        elif detection["candidate_count"] == 0 and detection["selected_pixel_count"] == 0:
            assessment = "negative"
            reasons.append("no_candidate_in_valid_observed_pixels")
    if assessment == "positive":
        interpretation = ("At least one retained plume candidate under the supplied quality and sensitivity conditions; "
                          "this is detection evidence, not an independently confirmed emission source.")
    elif assessment == "negative":
        interpretation = ("No retained plume candidate in the valid observed portion under these quality and sensitivity "
                          "conditions; emissions below sensitivity or in NoData areas remain possible. "
                          "This does not establish leak absence, repair, or cessation.")
    else:
        interpretation = ("Evidence is insufficient for a positive or conditional negative observation assessment. "
                          "False mask cells, missing data, or unavailable quality evidence are not evidence of absence.")
    if source_scope == "synthetic_pipeline_demo":
        interpretation += " Synthetic pipeline demonstration only; quality assertions are not field measurements."
    extras = case_meta.get("reason_codes", [])
    _require(isinstance(extras, list) and all(isinstance(value, str) and value for value in extras),
             "case_meta.reason_codes must be a list of nonempty strings")
    evidence = {
        "schema_version": SCHEMA_VERSION, **ids, "observed_at_utc": observed_at,
        "assessment": assessment, "reason_codes": list(dict.fromkeys(reasons + extras)),
        "quality": {"source_scope": source_scope, "processing_status": processing_status, "timestamp": timestamp,
                    "coordinate_registration": registration, "valid_pixels": pixels,
                    "cloud_or_quality": cloud, "noise_background": noise,
                    "evidence_integrity": integrity, "all_gates_passed": bool(eligible),
                    "comparison_geometry": {"grid_footprint": geometry,
                        "shared_geometry": _shared_geometry(quality.get("comparison_geometry"), paths)}},
        "detection": detection, "evidence_refs": refs, "interpretation": interpretation,
    }
    validate_evidence(evidence)
    return evidence


def validate_evidence(evidence, base_dir=None, verify_files=False):
    """Validate observation structure, quality consistency and optionally SHA256 files.

    Pure stdlib validation is intentionally independent of the interface SDK.
    JSON Schema is supplied separately for independent Draft 2020-12 consumers.
    """
    _require(isinstance(evidence, dict), "Observation evidence must be an object")
    expected = {"schema_version", "facility_id", "observation_id", "scene_id", "observed_at_utc",
                "assessment", "reason_codes", "quality", "detection", "evidence_refs", "interpretation"}
    _require(set(evidence) == expected, "Observation evidence fields differ from schema 1.0")
    _require(evidence["schema_version"] == SCHEMA_VERSION, "Unsupported observation evidence schema")
    for name in ("facility_id", "observation_id", "scene_id", "interpretation"):
        _require(isinstance(evidence[name], str) and evidence[name].strip(), f"{name} is required")
    timestamp = evidence["observed_at_utc"]
    _require(timestamp is None or _utc(timestamp) == timestamp, "observed_at_utc must be canonical UTC or null")
    _require(evidence["assessment"] in _ASSESSMENTS, "Unknown observation assessment")
    _require(isinstance(evidence["reason_codes"], list) and evidence["reason_codes"]
             and all(isinstance(code, str) and code for code in evidence["reason_codes"])
             and len(set(evidence["reason_codes"])) == len(evidence["reason_codes"]),
             "reason_codes must contain unique nonempty strings")
    refs = _references(evidence["evidence_refs"])
    paths = {ref["path"] for ref in refs}
    quality = evidence["quality"]
    _require(isinstance(quality, dict) and set(quality) == {
        "source_scope", "processing_status", "timestamp", "coordinate_registration", "valid_pixels", "cloud_or_quality",
        "noise_background", "evidence_integrity", "all_gates_passed", "comparison_geometry"}, "Malformed quality object")
    _require(isinstance(quality["source_scope"], str) and quality["source_scope"], "source_scope is required")
    _require(isinstance(quality["processing_status"], str) and quality["processing_status"], "processing_status is required")
    for name in ("coordinate_registration", "cloud_or_quality", "noise_background"):
        gate = quality[name]
        _require(isinstance(gate, dict) and set(gate) == {"status", "evidence_ref", "detail"}
                 and gate["status"] in _STATUSES and isinstance(gate["detail"], str), f"Malformed quality gate {name}")
        _require(gate["evidence_ref"] is None or gate["evidence_ref"] in paths, f"Unresolved evidence reference in {name}")
        _require(gate["status"] != "passed" or gate["evidence_ref"] in paths,
                 f"Passed quality gate {name} needs a hashed evidence reference")
    time_gate = quality["timestamp"]
    _require(isinstance(time_gate, dict) and set(time_gate) == {"status", "source", "evidence_ref", "raw_value"}
             and time_gate["status"] in _STATUSES and time_gate["source"] in _TIMESTAMP_SOURCES | {"unknown"}
             and (time_gate["raw_value"] is None or isinstance(time_gate["raw_value"], str)), "Malformed timestamp quality")
    _require(time_gate["evidence_ref"] is None or time_gate["evidence_ref"] in paths, "Unknown timestamp evidence reference")
    if time_gate["status"] == "passed":
        _require(timestamp is not None and time_gate["source"] in _TIMESTAMP_SOURCES
                 and time_gate["evidence_ref"] in paths and _utc(time_gate["raw_value"]) == timestamp,
                 "Passed timestamp quality lacks product/explicit UTC evidence")
    pixels = quality["valid_pixels"]
    pixel_fields = {"status", "valid_pixel_count", "total_pixel_count", "valid_fraction", "minimum_fraction", "complete_indexed_grid"}
    _require(isinstance(pixels, dict) and pixel_fields <= set(pixels) <= pixel_fields | {"coverage_sha256"}
             and pixels["status"] in _STATUSES
             and _integer(pixels["valid_pixel_count"]) and _integer(pixels["total_pixel_count"])
             and pixels["valid_pixel_count"] <= pixels["total_pixel_count"]
             and isinstance(pixels["complete_indexed_grid"], bool), "Malformed valid-pixel evidence")
    fingerprint = pixels.get("coverage_sha256")
    _require(fingerprint is None or (isinstance(fingerprint, str) and _SHA256.fullmatch(fingerprint)),
             "Invalid valid-pixel coverage fingerprint")
    expected_fraction = pixels["valid_pixel_count"] / pixels["total_pixel_count"] if pixels["total_pixel_count"] else None
    _require(pixels["valid_fraction"] == expected_fraction, "Valid-pixel fraction differs from counts")
    _require(pixels["minimum_fraction"] is None or (_number(pixels["minimum_fraction"])
             and 0 < pixels["minimum_fraction"] <= 1), "Invalid minimum valid fraction")
    if pixels["status"] == "passed":
        _require(pixels["complete_indexed_grid"] and pixels["valid_pixel_count"] > 0
                 and pixels["minimum_fraction"] is not None
                 and expected_fraction >= pixels["minimum_fraction"], "Passed pixel gate lacks valid coverage")
    integrity = quality["evidence_integrity"]
    _require(isinstance(integrity, dict) and set(integrity) == {"status", "detail"}
             and integrity["status"] in _STATUSES and isinstance(integrity["detail"], str), "Malformed integrity evidence")
    _require(integrity["status"] != "passed" or bool(refs), "Passed integrity requires evidence references")
    geometry = quality["comparison_geometry"]
    _require(isinstance(geometry, dict) and set(geometry) == {"grid_footprint", "shared_geometry"}, "Malformed comparison geometry")
    footprint = geometry["grid_footprint"]
    if footprint is not None:
        _require(isinstance(footprint, dict) and set(footprint) == {"crs", "bounds"}
                 and isinstance(footprint["crs"], str) and _UTM.fullmatch(footprint["crs"])
                 and isinstance(footprint["bounds"], list) and len(footprint["bounds"]) == 4
                 and all(_number(x) for x in footprint["bounds"])
                 and footprint["bounds"][0] < footprint["bounds"][2]
                 and footprint["bounds"][1] < footprint["bounds"][3], "Invalid registered grid footprint")
    shared = geometry["shared_geometry"]
    _require(shared is None or _shared_geometry(shared, paths) == shared, "Invalid shared comparison geometry")
    detection = evidence["detection"]
    _require(isinstance(detection, dict) and set(detection) == {"candidate_count", "selected_pixel_count", "outputs_consistent"}
             and isinstance(detection["outputs_consistent"], bool), "Malformed detection evidence")
    for key in ("candidate_count", "selected_pixel_count"):
        _require(detection[key] is None or _integer(detection[key]), f"Invalid detection {key}")
    eligible = (time_gate["status"] == "passed" and integrity["status"] == "passed"
                and quality["source_scope"] in ELIGIBLE_SOURCE_SCOPES and quality["processing_status"] == "completed"
                and detection["outputs_consistent"]
                and footprint is not None
                and all(quality[name]["status"] == "passed" for name in
                        ("coordinate_registration", "valid_pixels", "cloud_or_quality", "noise_background")))
    _require(isinstance(quality["all_gates_passed"], bool) and quality["all_gates_passed"] == eligible,
             "all_gates_passed differs from quality evidence")
    if evidence["assessment"] != "unknown":
        _require(eligible, "Positive/negative assessment requires every evidence gate")
        if evidence["assessment"] == "positive":
            _require(_integer(detection["candidate_count"], 1) and _integer(detection["selected_pixel_count"], 1),
                     "Positive evidence requires a retained candidate and valid selected pixels")
        else:
            _require(detection["candidate_count"] == 0 and detection["selected_pixel_count"] == 0,
                     "Negative evidence requires zero retained candidates and selected pixels")
    if verify_files:
        _check_files(refs, base_dir)


def _same_bounds(first, second):
    return (first["crs"] == second["crs"]
            and all(math.isclose(a, b, rel_tol=0, abs_tol=1e-6) for a, b in zip(first["bounds"], second["bounds"])))


def compare_observations(evidences):
    """Sort one facility's observations and compare only registered eligible pairs.

    Mixed facilities are deliberately unknown: group them before calling this
    helper. Unknown times sort last. Duplicate observation IDs or UTC timestamps
    make affected pairs unknown. No interpolation or scheduling state is inferred.
    """
    _require(isinstance(evidences, list), "evidences must be a list")
    for evidence in evidences:
        validate_evidence(evidence)
    facilities = {item["facility_id"] for item in evidences}
    observations = [item["observation_id"] for item in evidences]
    scenes = [item["scene_id"] for item in evidences]
    times = [item["observed_at_utc"] for item in evidences if item["observed_at_utc"] is not None]
    duplicate_ids = {value for value in observations if observations.count(value) > 1}
    duplicate_scenes = {value for value in scenes if scenes.count(value) > 1}
    duplicate_times = {value for value in times if times.count(value) > 1}
    ordered = sorted(evidences, key=lambda item: (item["observed_at_utc"] is None,
        datetime.fromisoformat(item["observed_at_utc"].replace("Z", "+00:00"))
        if item["observed_at_utc"] is not None else datetime.max.replace(tzinfo=timezone.utc),
        item["observation_id"], item["scene_id"]))
    comparisons = []
    for before, after in zip(ordered, ordered[1:]):
        reasons = []
        if len(facilities) != 1:
            reasons.append("mixed_facilities")
        if before["observation_id"] in duplicate_ids or after["observation_id"] in duplicate_ids:
            reasons.append("duplicate_observation_id")
        if before["scene_id"] in duplicate_scenes or after["scene_id"] in duplicate_scenes:
            reasons.append("duplicate_scene_id")
        if before["observed_at_utc"] is None or after["observed_at_utc"] is None:
            reasons.append("observation_time_unknown")
        elif before["observed_at_utc"] in duplicate_times or after["observed_at_utc"] in duplicate_times:
            reasons.append("duplicate_observation_timestamp")
        if before["assessment"] == "unknown" or after["assessment"] == "unknown":
            reasons.append("observation_assessment_unknown")
        if before["quality"]["source_scope"] != after["quality"]["source_scope"]:
            reasons.append("incomparable_source_scopes")
        registered = all(item["quality"]["coordinate_registration"]["status"] == "passed" for item in (before, after))
        first, second = [item["quality"]["comparison_geometry"] for item in (before, after)]
        direct = (first["grid_footprint"] is not None and second["grid_footprint"] is not None
                  and _same_bounds(first["grid_footprint"], second["grid_footprint"]))
        shared1, shared2 = first["shared_geometry"], second["shared_geometry"]
        shared = (shared1 is not None and shared2 is not None
                  and shared1["registration_id"] == shared2["registration_id"] and _same_bounds(shared1, shared2))
        if not registered:
            reasons.append("coordinate_registration_not_supported")
        elif not (direct or shared):
            reasons.append("incomparable_spatial_footprints")
        pixel_quality = [item["quality"]["valid_pixels"] for item in (before, after)]
        both_full = all(item["total_pixel_count"] > 0 and item["valid_pixel_count"] == item["total_pixel_count"]
                        for item in pixel_quality)
        if not both_full:
            fingerprints = [item.get("coverage_sha256") for item in pixel_quality]
            if not direct or not all(fingerprints) or fingerprints[0] != fingerprints[1]:
                reasons.append("valid_pixel_coverage_mismatch_or_unknown")
        status = "comparable" if not reasons else "unknown"
        pair = before["assessment"] + "_to_" + after["assessment"]
        interpretation = "Comparison unavailable because temporal, spatial, or quality evidence is incomplete."
        if status == "comparable":
            interpretations = {
                "positive_to_positive": "Candidates occur in both eligible observations; emissions between acquisitions are unobserved.",
                "positive_to_negative": "Earlier candidates were followed by no retained candidate under later eligible conditions; cessation or repair is not established.",
                "negative_to_positive": "A later eligible observation contains candidates; onset or recurrence is not established.",
                "negative_to_negative": "Neither eligible valid-data portion contains retained candidates; below-sensitivity emissions remain possible.",
            }
            interpretation = interpretations[pair]
            reasons = ["registered_footprint_match" if direct else "explicit_shared_comparison_geometry"]
        comparisons.append({"from_observation_id": before["observation_id"], "to_observation_id": after["observation_id"],
                            "status": status, "assessment_pair": pair, "reason_codes": reasons,
                            "interpretation": interpretation})
    reason_codes = []
    if not evidences:
        reason_codes.append("no_observations")
    elif len(evidences) < 2:
        reason_codes.append("insufficient_repeated_observations")
    if len(facilities) > 1:
        reason_codes.append("mixed_facilities")
    if duplicate_ids:
        reason_codes.append("duplicate_observation_id")
    if duplicate_scenes:
        reason_codes.append("duplicate_scene_id")
    if duplicate_times:
        reason_codes.append("duplicate_observation_timestamp")
    comparable = bool(comparisons) and all(item["status"] == "comparable" for item in comparisons)
    if not comparable and not reason_codes:
        reason_codes.append("one_or_more_comparisons_unknown")
    if comparable:
        reason_codes.append("eligible_registered_observations")
    return {"schema_version": SCHEMA_VERSION, "facility_id": next(iter(facilities)) if len(facilities) == 1 else None,
            "status": "comparable" if comparable else "unknown", "reason_codes": reason_codes,
            "ordered_observations": [{**{key: item[key] for key in
                ("facility_id", "observation_id", "scene_id", "observed_at_utc", "assessment")},
                "source_scope": item["quality"]["source_scope"]}
                for item in ordered], "comparisons": comparisons,
            "note": "Observation-level evidence only; no scheduling state, repair decision, emission rate, or sensor performance claim."}
