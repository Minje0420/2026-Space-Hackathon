"""Standalone PALM/EMIT validation wrapper; the contract 1.1.0 CLI is unchanged."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs, write_json
from _interface.validation import canonical_hash, file_hash, load_json, read_artifact
from scripts.analyze_scene import analyze
from scripts.validate_generalization import fixed_threshold
from scripts.validate_synthetic import assess
from src.model import run_model
from validation.common import clone_request, inside_output, reference, versions
from validation.evidence import build_evidence, compare_observations, validate_evidence
from validation.plotting import panels


def validate_request(request):
    if request.get("validation_schema_version") != "1.0":
        raise ValueError("validation_schema_version must equal 1.0")
    if not isinstance(request.get("run_id"), str) or not request["run_id"]:
        raise ValueError("Explicit run_id required")
    if not isinstance(request.get("cases"), list) or not request["cases"]:
        raise ValueError("At least one explicitly declared case is required")
    names = set()
    for case in request["cases"]:
        name = case.get("case_id", "")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name):
            raise ValueError("case_id must be a safe unique folder identifier")
        if name in names or case.get("kind") not in ("palm", "emit", "contract_grid"):
            raise ValueError("Duplicate case_id or unsupported case kind")
        names.add(name)
        if case.get("kind") == "contract_grid" and case.get("scope") != "synthetic_pipeline_demo":
            raise ValueError("contract_grid is only a labelled synthetic pipeline demonstration")
        if case.get("kind") == "contract_grid" and case.get("quality", {}).get("source_scope", "synthetic_pipeline_demo") != "synthetic_pipeline_demo":
            raise ValueError("Synthetic pipeline demonstrations cannot claim observed/external source scope")
        if case.get("split", "evaluation") not in ("tuning", "evaluation", "diagnostic"):
            raise ValueError("Invalid split")
    # No tuning is performed. If tuning cases are supplied, prevent known source,
    # wind-direction or scene reuse with evaluation before any detection runs.
    audit = {"new_tuning": False, "violations": []}
    tuning = [c for c in request["cases"] if c.get("split") == "tuning"]
    evaluation = [c for c in request["cases"] if c.get("split", "evaluation") == "evaluation"]
    for a in tuning:
        for b in evaluation:
            for key in ("emission_source_id", "wind_direction_deg", "scene_group"):
                av, bv = a.get("split_group", {}).get(key), b.get("split_group", {}).get(key)
                if key == "wind_direction_deg" and av is not None and bv is not None:
                    if not isinstance(av, (float, int)) or isinstance(av, bool) or not isinstance(bv, (float, int)) or isinstance(bv, bool):
                        av = bv = None
                    else:
                        av, bv = av % 360, bv % 360
                if av is None or bv is None or av == bv:
                    audit["violations"].append({"tuning": a["case_id"], "evaluation": b["case_id"], "key": key})
    if audit["violations"]:
        raise ValueError("Tuning/evaluation source, wind and scene groups are missing or overlap")
    return audit


def _prepare(case, request_dir, folder):
    if case["kind"] == "palm":
        from validation.palm.adapter import prepare_case
        return prepare_case(case, request_dir, folder)
    if case["kind"] == "emit":
        from validation.emit.adapter import prepare_case
        return prepare_case(case, request_dir, folder)
    path = (request_dir/case["request_path"]).resolve()
    req = load_json(path)
    _, inputs, _ = load_inputs(req, path)
    if inputs["grid_metadata"]["source_kind"] != "synthetic":
        raise ValueError("Synthetic demo cannot relabel an observed grid")
    return dict(status="ready", request_path=str(path), metadata=inputs["grid_metadata"],
                enhancement=inputs["enhancement_grid"], reference_mask=inputs.get("reference_mask"),
                reference_kind="complete_synthetic_truth" if "reference_mask" in inputs else "none",
                provenance={"source_scope": "synthetic_pipeline_demo", "source_request": str(path)},
                limitations=["Pipeline demonstration only; neither PALM output nor an EMIT observation."])


def assert_source_identity(case, prepared):
    """Do not silently replace a declared scene/time with a different source."""
    actual = prepared.get("case_meta", {})
    for key in ("facility_id", "observation_id", "scene_id", "observed_at_utc"):
        declared, observed = case.get(key), actual.get(key)
        if declared is None or observed is None:
            continue
        if key == "observed_at_utc":
            from datetime import datetime
            try:
                same = datetime.fromisoformat(declared.replace("Z", "+00:00")) == datetime.fromisoformat(observed.replace("Z", "+00:00"))
            except (AttributeError, ValueError):
                same = False
        else:
            same = declared == observed
        if not same:
            raise ValueError("Declared "+key+" differs from external source metadata")


def evaluate(inputs, outputs, prepared, parameters, raw_threshold):
    reference_rows = inputs.get("reference_mask")
    reference_kind = prepared.get("reference_kind", "complete_reference" if reference_rows else "none")
    if reference_rows is not None:
        metrics = assess(inputs, outputs["plume_mask"])
        metrics["baseline"] = assess(inputs, fixed_threshold(inputs, raw_threshold, parameters))
        metrics["reference_kind"] = reference_kind
        return metrics
    nulls = dict.fromkeys(("precision", "recall", "f1", "iou"))
    metrics = dict(metrics=nulls, baseline={"metrics": deepcopy(nulls)}, reference_kind=reference_kind,
                   tp=None, fp=None, fn=None, tn=None, component_matches=[],
                   limitation="Complete reviewed truth absent: accuracy/object/area errors are unassessed.")
    support = prepared.get("positive_reference_mask")
    if support:
        valid = {(r["row"], r["column"]) for r in inputs["enhancement_grid"] if r["enhancement_ppm_m"] is not None}
        positive = {(r["row"], r["column"]) for r in support if r["is_plume"]} & valid
        if prepared.get("evaluation_mask") is not None:
            evaluable = {(r["row"], r["column"]) for r in prepared["evaluation_mask"] if r["is_evaluable"]}
            positive &= evaluable
        prediction = {(r["row"], r["column"]) for r in outputs["plume_mask"] if r["is_plume"]} & valid
        metrics["product_support_coverage"] = len(positive & prediction)/len(positive) if positive else None
        metrics["product_positive_support_pixels"] = len(positive)
        metrics["limitation"] += " PLM support coverage is proxy agreement, not recall or field truth."
    return metrics


def _criteria(metrics, criteria, prepared):
    allowed = {"scope", "require_complete_reference", "require_direct_execution",
               "minimum_precision", "minimum_recall", "minimum_f1", "minimum_iou"}
    if not isinstance(criteria, dict) or set(criteria) - allowed:
        raise ValueError("Unsupported external-validation criterion")
    for key in ("require_complete_reference", "require_direct_execution"):
        if key in criteria and not isinstance(criteria[key], bool):
            raise ValueError(key+" must be a boolean")
    decisions = {"cli_and_interface": True, "reference_independence": True}
    missing = False
    for key in ("precision", "recall", "f1", "iou"):
        limit = criteria.get("minimum_"+key)
        if limit is not None:
            if not isinstance(limit, (int, float)) or isinstance(limit, bool) or not 0 <= limit <= 1:
                raise ValueError("Performance criteria must be fixed fractions in [0,1]")
            actual = metrics["metrics"][key]
            decisions["minimum_"+key] = actual >= limit if actual is not None else None
            missing |= actual is None
    if criteria.get("require_complete_reference") and metrics.get("tp") is None:
        missing = True
        decisions["complete_reference"] = None
    if criteria.get("require_direct_execution"):
        origin = prepared.get("provenance", {}).get("execution_origin", {})
        completed = origin.get("effective_mode") == "direct_execution" and origin.get("actual_run_completed") is True
        decisions["direct_execution_completed"] = True if completed else None
        missing |= not completed
    status = "failed" if any(v is False for v in decisions.values()) else "blocked" if missing else "passed"
    return status, {"declared": criteria, "checks": decisions,
                    "interpretation": "passed means only the listed checks; never automatic scientific or sensor certification"}


def execute(input_path, output):
    input_path, output = Path(input_path).resolve(), inside_output(output)
    request = load_json(input_path)
    split_audit = validate_request(request)
    if output.exists() and any(output.iterdir()):
        raise ValueError("Choose a new or empty external-validation output folder")
    output.mkdir(parents=True, exist_ok=True)
    profile_path = (input_path.parent/request["parameters_path"]).resolve() if "parameters_path" in request else ROOT/"config/detection_physical_area.json"
    parameters = load_json(profile_path)
    raw_threshold = request.get("baseline_threshold_ppm_m", 100.0)
    if not isinstance(raw_threshold, (float, int)) or isinstance(raw_threshold, bool):
        raise ValueError("Explicit finite raw threshold required")
    import math
    if not math.isfinite(raw_threshold):
        raise ValueError("Raw threshold must be finite")
    write_json(output/"validation_lock.json", dict(validation_schema_version="1.0", run_id=request["run_id"],
        parameters=parameters, parameters_sha256=canonical_hash(parameters),
        input_request=reference(input_path, output, "explicit validation request"),
        parameter_source=reference(profile_path, output, "frozen detector profile"),
        raw_threshold_ppm_m=raw_threshold, criteria=request.get("criteria", {}), split_audit=split_audit,
        no_new_parameter_selection=True))
    write_json(output/"request_snapshot.json", request)
    reports, evidences, index = [], [], []
    for original in request["cases"]:
        case = deepcopy(original)
        folder = output/case["case_id"]
        folder.mkdir()
        case["parameters"] = deepcopy(parameters)
        if "background_regions" in case:
            case["parameters"]["background_regions"] = case["background_regions"]
        case.setdefault("template_path", str(ROOT/"examples/request.json"))
        refs = [reference(input_path, folder, "explicit validation request and declared quality", "request")]
        report = dict(validation_schema_version="1.0", module="methane", run_id=request["run_id"],
            case_id=case["case_id"], status="not_run", tool_versions=versions(), input_hashes={"validation_request": file_hash(input_path)},
            criteria=case.get("criteria", request.get("criteria", {})), metrics=None, artifacts={}, limitations=[],
            scope=case.get("scope", "external_validation"), external_kind=case["kind"], split=case.get("split", "evaluation"))
        inputs, outputs, prepared = {}, {}, {}
        case_meta = {key: case.get(key) for key in ("facility_id", "observation_id", "scene_id", "observed_at_utc", "timestamp_source")}
        quality = deepcopy(case.get("quality", {}))
        try:
            prepared = _prepare(case, input_path.parent, folder/"prepared")
            write_json(folder/"preparation.json", prepared)
            refs.append(reference(folder/"preparation.json", folder, "external adapter preparation/provenance", "preparation"))
            report["artifacts"]["preparation"] = reference(folder/"preparation.json", folder, "adapter provenance and acquisition log locations")
            report["limitations"].extend(prepared.get("limitations", []))
            if prepared.get("reason"):
                report["limitations"].append(str(prepared["reason"]))
            assert_source_identity(case, prepared)
            case_meta.update(prepared.get("case_meta", {}))
            for key, value in prepared.get("quality", {}).items():
                if key in ("coordinate_registration", "source_scope") or key not in quality:
                    quality[key] = value
            # Original data/config fingerprints remain explicit evidence, rather
            # than being hidden only inside an adapter's provenance JSON.
            for item in prepared.get("evidence_refs", []):
                source_path = Path(item["path"])
                if not source_path.is_absolute():
                    source_path = (folder/"prepared"/source_path).resolve()
                if item.get("sha256") is not None and file_hash(source_path) != item["sha256"]:
                    raise ValueError("External source evidence hash mismatch")
                normalized = reference(source_path, folder, item.get("source", item.get("source_url", "external original")), item.get("role", "external_original"))
                refs.append(normalized)
                aliases = {item["path"], str(source_path)}
                if case_meta.get("timestamp_evidence_ref") in aliases:
                    case_meta["timestamp_evidence_ref"] = normalized["path"]
                for gate in ("coordinate_registration", "cloud_or_quality", "noise_background"):
                    if quality.get(gate, {}).get("evidence_ref") in aliases:
                        quality[gate]["evidence_ref"] = normalized["path"]
            if prepared.get("status") != "ready":
                report["status"] = prepared.get("status", "blocked")
                if report["status"] not in ("blocked", "failed", "not_run"):
                    report["status"] = "failed"
                report["limitations"].append("No detector result: external source/runtime was not prepared.")
            else:
                path = clone_request(prepared["request_path"], folder/"model_request.json",
                                     case["parameters"], request["run_id"]+":"+case["case_id"])
                req = load_json(path)
                _, inputs, _ = load_inputs(req, path)
                metadata = inputs["grid_metadata"]
                expected_source_kind = "observed" if case["kind"] == "emit" else "synthetic"
                if metadata["source_kind"] != expected_source_kind:
                    raise ValueError("Prepared source kind cannot stand in for the declared external validation: "
                                     +case["kind"]+" requires "+expected_source_kind)
                if case["kind"] == "palm" and quality.get("source_scope") not in (None, "unverified", "unverified_external", "external_simulation"):
                    raise ValueError("PALM simulated transport cannot claim observed-product evidence scope")
                for key in ("facility_id", "observation_id", "scene_id"):
                    if case.get(key) not in (None, metadata[key]) or case_meta.get(key) not in (None, metadata[key]):
                        raise ValueError("Explicit observation/scene/facility identity differs from grid input")
                    case_meta[key] = metadata[key]
                cmd = [sys.executable, "-X", "utf8", str(ROOT/"run.py"), "--mode", "model",
                       "--input", str(path), "--output", str(folder/"model")]
                process = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=120)
                write_json(folder/"execution_log.json", {"command": cmd, "returncode": process.returncode,
                                                         "stdout": process.stdout, "stderr": process.stderr})
                if process.returncode:
                    raise RuntimeError("Existing detector CLI failed; see execution_log.json")
                outputs = {kind: read_artifact(folder/"model"/(kind+(".json" if kind == "detection_summary" else ".csv")), kind)
                    for kind in ("plume_candidates", "plume_mask", "detection_summary")}
                # Check both truth removal and inversion without tuning or changing geometry.
                blind_inputs = {k: v for k, v in inputs.items() if k != "reference_mask"}
                blind = run_model(req, blind_inputs)
                alternatives = [blind]
                if "reference_mask" in inputs:
                    flipped = deepcopy(inputs)
                    for row in flipped["reference_mask"]:
                        row["is_plume"] = not row["is_plume"]
                    alternatives.append(run_model(req, flipped))
                for alternate in alternatives:
                    if any(alternate[key] != outputs[key] for key in ("plume_candidates", "plume_mask")):
                        raise AssertionError("Reference labels influenced detection")
                if any(v is not None for v in blind["detection_summary"]["metrics"].values()):
                    raise AssertionError("Unreferenced performance metrics were invented")
                metrics = evaluate(inputs, outputs, prepared, case["parameters"], raw_threshold)
                report["metrics"] = metrics
                report["status"], report["criteria"] = _criteria(metrics, report["criteria"], prepared)
                analyze(path, folder/"model", folder/"analysis")
                baseline = fixed_threshold(inputs, raw_threshold, case["parameters"])
                from _interface.runtime import write_artifact
                write_artifact(folder/"baseline_plume_mask.csv", "plume_mask", baseline)
                panels(inputs, outputs, baseline, prepared, folder/"external_comparison.svg")
                refs += [reference(path, folder, "contract 1.1.0 request", "model_request")]
                for kind, ref in req["inputs"].items():
                    artifact = (path.parent/ref["path"]).resolve()
                    refs.append(reference(artifact, folder, ref["source_kind"], kind))
                    report["input_hashes"][kind] = file_hash(artifact)
                for artifact in (folder/"model").iterdir():
                    if artifact.is_file():
                        refs.append(reference(artifact, folder, "existing detector CLI", artifact.stem))
                report["artifacts"]["model_result"] = reference(folder/"model/result.json", folder, "unchanged runner manifest")
                report["artifacts"]["panels"] = reference(folder/"analysis/panels.svg", folder, "separate SVG diagnostic")
                report["artifacts"]["external_comparison"] = reference(folder/"external_comparison.svg", folder, "reference-aware baseline comparison")
        except Exception as exc:
            report["status"] = "failed"
            report["limitations"].append(type(exc).__name__+": "+str(exc))
            write_json(folder/"failure.json", {"error_type": type(exc).__name__, "message": str(exc)})
        # Every attempted observation has evidence, including blocked/missing data.
        # Missing identity is a malformed request; do not synthesize schedule IDs.
        if any(not isinstance(case_meta.get(key), str) or not case_meta[key] for key in ("facility_id", "observation_id", "scene_id")):
            raise ValueError("Explicit facility_id/observation_id/scene_id are required even for an unlinked request")
        case_meta["evidence_base_dir"] = str(folder)
        case_meta["timestamp_evidence_ref"] = case.get("timestamp_evidence_ref", case_meta.get("timestamp_evidence_ref", refs[0]["path"]))
        for gate in ("coordinate_registration", "cloud_or_quality", "noise_background"):
            if quality.get(gate, {}).get("evidence_ref") == "validation_request":
                quality[gate]["evidence_ref"] = refs[0]["path"]
        quality.setdefault("source_scope", "synthetic_pipeline_demo" if case["kind"] == "contract_grid" else "unverified_external")
        if report["status"] in ("failed", "blocked", "not_run"):
            quality["processing_status"] = report["status"]
        unique_refs = {}
        for item in refs:
            if item["path"] in unique_refs and unique_refs[item["path"]]["sha256"] != item["sha256"]:
                raise ValueError("Evidence changed while constructing observation record")
            unique_refs.setdefault(item["path"], item)
        evidence = build_evidence(case_meta, inputs, outputs, quality, list(unique_refs.values()))
        validate_evidence(evidence, base_dir=folder, verify_files=True)
        write_json(folder/"methane_observation_evidence.json", evidence)
        evidences.append(evidence)
        report["artifacts"]["observation_evidence"] = reference(folder/"methane_observation_evidence.json", folder, "observation assessment with quality gate")
        write_json(folder/"validation_summary.json", report)
        reports.append(report)
        index.append({"case_id": case["case_id"], "facility_id": evidence["facility_id"],
                      **reference(folder/"methane_observation_evidence.json", output, "per-observation evidence v1.0")})
    comparisons = []
    for facility in sorted({e["facility_id"] for e in evidences}):
        comparisons.append({"facility_id": facility, **compare_observations([e for e in evidences if e["facility_id"] == facility])})
    write_json(output/"observation_evidence_index.json", {"schema_version": "1.0", "observations": index})
    write_json(output/"repeated_observation_comparison.json", {"schema_version": "1.0", "facilities": comparisons,
        "scope": "Observation evidence only; no repair, reobservation request or recurrence state machine"})
    statuses = [r["status"] for r in reports]
    status = "failed" if "failed" in statuses else "blocked" if "blocked" in statuses else "not_run" if "not_run" in statuses else "passed"
    from scripts.validate_synthetic import pixel_metrics
    evaluated = [r for r in reports if r["external_kind"] in ("palm", "emit") and r["split"] == "evaluation"
                 and r["metrics"] is not None and r["metrics"].get("tp") is not None]
    counts = {key: sum(r["metrics"][key] for r in evaluated) for key in ("tp", "fp", "fn", "tn")}
    external_metrics = pixel_metrics(counts["tp"], counts["fp"], counts["fn"]) if evaluated else dict.fromkeys(("precision", "recall", "f1", "iou"))
    summary = dict(validation_schema_version="1.0", module="methane", run_id=request["run_id"], case_id="all_cases",
        status=status, tool_versions=versions(), input_hashes={"validation_request": file_hash(input_path), "parameters": file_hash(profile_path)},
        criteria=request.get("criteria", {}), metrics={"case_statuses": {r["case_id"]: r["status"] for r in reports},
            "complete_external_evaluation_cases": len(evaluated), "external_pixel_counts": counts if evaluated else None,
            "external_micro_metrics": external_metrics},
        artifacts={name: reference(output/name, output, "wrapper output") for name in
            ("validation_lock.json", "observation_evidence_index.json", "repeated_observation_comparison.json")},
        limitations=["Synthetic demonstrations cannot replace PALM execution or EMIT acquisition.",
                     "No field, sensor-resolution, emission-rate, repair-success or recurrence certification."], cases=reports)
    write_json(output/"validation_summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        summary = execute(args.input, args.output)
    except Exception as exc:
        print(json.dumps({"status": "failed", "error": type(exc).__name__, "message": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps({"status": summary["status"], "summary": str(args.output/"validation_summary.json")}))
    return {"passed": 0, "failed": 1, "blocked": 2, "not_run": 2}[summary["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
