"""Align explicit EMIT V002 numeric COGs to a frozen 1.1.0 detector request.

PLM is a selected, reviewed enhancement product with a boundary buffer. Its
absence is unknown, and its extent is not independent binary ground truth.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import importlib.util
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from _interface.runtime import write_json
from _interface.errors import InterfaceError
from _interface.validation import file_hash, load_json
from scripts.preprocess_emit import _source_window_for_target, reproject_scene, write_case
from .acquire import TIFF_SIGNATURES, discover, safe_url

PRODUCTS = {
    "enhancement": {"EMITL2BCH4ENH", "EMIT_L2B_CH4ENH", "CH4ENH"},
    "uncertainty": {"EMITL2BCH4ENH", "EMIT_L2B_CH4UNCERT", "CH4UNCERT"},
    "sensitivity": {"EMITL2BCH4ENH", "EMIT_L2B_CH4SENS", "CH4SENS"},
    "plume": {"EMITL2BCH4PLM", "EMIT_L2B_CH4PLM", "CH4PLM"},
}
REQUIRED = ("enhancement", "uncertainty", "sensitivity")
_VARIABLES = {"enhancement": "CH4ENH", "uncertainty": "CH4UNCERT", "sensitivity": "CH4SENS", "plume": "CH4PLM"}
_PRODUCT_NAME = re.compile(r"EMIT_L2B_(CH4ENH|CH4UNCERT|CH4SENS|CH4PLM)_(\d{3})_(\d{8}T\d{6})(?:_([^\s.]+))?", re.I)


def _utc(value):
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("acquired_utc must be an explicit source UTC timestamp ending Z")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset().total_seconds() != 0:
        raise ValueError("acquired_utc must be UTC")
    return value


def _key(value):
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _scene(value):
    match = _PRODUCT_NAME.fullmatch(str(value).removesuffix(".tif"))
    return match.group(3) + ("_" + match.group(4) if match.group(4) else "") if match else str(value)


def _source_time(value):
    value = str(value)
    if re.fullmatch(r"\d{8}T\d{6}", value):
        value = datetime.strptime(value, "%Y%m%dT%H%M%S").isoformat() + "Z"
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError("Supplier acquisition time is not explicitly UTC")
    return parsed.isoformat()


def _facts(mapping, location, *, granule=False):
    """Recognize identity/physical fields only, never arbitrary mock attributes."""
    if not isinstance(mapping, dict):
        return []
    aliases = {
        "product": {"product", "productid", "productname", "productshortname", "shortname", "collection", "collectionshortname"},
        "version": {"productversion", "collectionversion", "dataproductversion", "versionid"},
        "scene_id": {"sceneid", "granuleid", "producergranuleid", "granuleur"},
        "acquired_utc": {"acquiredutc", "acquisitiontime", "acquisitiondatetime", "timestart", "starttime", "datetime", "beginningdatetime"},
        "units": {"units", "unit", "unittype"},
        "scale": {"scale", "scalefactor"}, "offset": {"offset", "addoffset"},
        "variable": {"variable", "variablename", "bandname"},
    }
    result = []
    for name, value in mapping.items():
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            continue
        normalized = _key(name)
        field = next((field for field, names in aliases.items() if normalized in names), None)
        if granule and normalized in {"version", "id"}:
            field = "version" if normalized == "version" else "scene_id"
        if field is None:
            continue
        result.append({"field": field, "value": value, "location": location + "." + str(name)})
        match = _PRODUCT_NAME.fullmatch(str(value).removesuffix(".tif")) if field in {"product", "scene_id"} else None
        if match:
            variable, version, time, _ = match.groups()
            # Provider GranuleUR/STAC IDs describe a three-asset ENH granule;
            # a native file's product name describes that specific physical band.
            product = "EMITL2BCH4ENH" if granule and variable.upper() != "CH4PLM" else variable.upper()
            if granule and field == "product":
                result[-1]["value"] = product
            result.extend({"field": field_, "value": value_, "location": location + "." + str(name)}
                          for field_, value_ in (("product", product), ("version", version),
                                                ("scene_id", _scene(str(value).removesuffix(".tif"))), ("acquired_utc", time)))
    return result


def _check_facts(role, descriptor, facts):
    """Reject every exposed contradiction; unsupported scaling is never applied."""
    confirmed = set()
    for fact in facts:
        field, value, location = fact["field"], fact["value"], fact["location"]
        valid = True
        if field == "product":
            match = _PRODUCT_NAME.fullmatch(str(value).removesuffix(".tif"))
            product = match.group(1).upper() if match else str(value).upper()
            product = {"EMIT-CH4PLUME-V2": "EMITL2BCH4PLM", "EMIT-CH4ENH-V2": "EMITL2BCH4ENH"}.get(product, product)
            # Granule product aliases identify a collection containing all three
            # ENH/UNCERT/SENS assets; physical role metadata is checked separately.
            valid = product in PRODUCTS[role]
        elif field == "version":
            valid = str(value).lower().removeprefix("v").zfill(3) == descriptor["version"]
        elif field == "scene_id":
            valid = _scene(value) == _scene(descriptor["scene_id"])
        elif field == "acquired_utc":
            valid = _source_time(value) == _source_time(descriptor["acquired_utc"])
        elif field == "units":
            normalized = re.sub(r"[\s*·.\-]", "", str(value).lower())
            valid = normalized in ({"1", "unitless", "dimensionless", "n/a", "na"} if role == "sensitivity" else {"ppmm", "ppmmeter", "ppmmeters"})
        elif field in {"scale", "offset"}:
            try:
                number = float(value)
                valid = math.isfinite(number) and number == (1 if field == "scale" else 0)
            except (TypeError, ValueError):
                valid = False
        elif field == "variable":
            valid = str(value).upper() in {_VARIABLES[role], "EMIT_L2B_" + _VARIABLES[role]}
        if not valid:
            raise ValueError(f"{role}: supplier/native {field} contradicts supported declaration at {location}: {value!r}")
        confirmed.add(field)
    return confirmed


def _provider_checks(role, descriptor, request_dir):
    """Read one provider STAC/CMR/normalized metadata JSON and fingerprint it."""
    if not descriptor.get("provider_metadata_path"):
        return {"facts": [], "confirmed": [], "reference": None}
    path = (Path(request_dir) / descriptor["provider_metadata_path"]).resolve()
    digest = file_hash(path)
    if descriptor.get("provider_metadata_sha256") and descriptor["provider_metadata_sha256"] != digest:
        raise ValueError(role + ": provider metadata SHA256 mismatch")
    payload = load_json(path)
    if not isinstance(payload, dict):
        raise ValueError("Provider metadata must be a single JSON object")
    for container in (payload.get("features"), payload.get("feed", {}).get("entry") if isinstance(payload.get("feed"), dict) else None):
        if container is not None:
            if not isinstance(container, list) or len(container) != 1 or not isinstance(container[0], dict):
                raise ValueError("Provider metadata must select exactly one granule/item")
            payload = container[0]
    facts = _facts(payload, "provider", granule=True)
    for name in ("properties", "CollectionReference"):
        if isinstance(payload.get(name), dict):
            facts.extend(_facts(payload[name], "provider." + name, granule=True))
    temporal = payload.get("TemporalExtent", {})
    if isinstance(temporal, dict):
        facts.extend(_facts(temporal.get("RangeDateTime"), "provider.TemporalExtent.RangeDateTime", granule=True))
    assets = payload.get("assets", {})
    if isinstance(assets, dict):
        for asset_name, asset in assets.items():
            if not isinstance(asset, dict) or not isinstance(asset.get("href"), str):
                continue
            if safe_url(asset["href"]) != descriptor["source_url"]:
                continue
            facts.extend(_facts(asset, "provider.assets." + asset_name))
            for index, band in enumerate(asset.get("raster:bands", [])):
                facts.extend(_facts(band, f"provider.assets.{asset_name}.raster:bands[{index}]"))
    confirmed = _check_facts(role, descriptor, facts)
    return {"facts": facts, "confirmed": sorted(confirmed),
            "reference": {"path": str(path), "sha256": digest,
                          "source": descriptor.get("provider_metadata_source", "Supplier metadata associated with " + descriptor["source_url"])}}


def _native_checks(role, descriptor, source):
    facts = []
    tags = getattr(source, "tags", None)
    if callable(tags):
        facts.extend(_facts(tags(), "raster.dataset_tags"))
        facts.extend(_facts(tags(1), "raster.band_1_tags"))
    for attr, field in (("units", "units"), ("scales", "scale"), ("offsets", "offset")):
        values = getattr(source, attr, None)
        if isinstance(values, (list, tuple)) and len(values) == 1 and values[0] is not None:
            if isinstance(values[0], (str, int, float)) and not isinstance(values[0], bool):
                facts.append({"field": field, "value": values[0], "location": "raster." + attr + "[0]"})
    descriptions = getattr(source, "descriptions", None)
    if isinstance(descriptions, (list, tuple)) and len(descriptions) == 1 and isinstance(descriptions[0], str):
        description = descriptions[0]
        if description in {v for values in PRODUCTS.values() for v in values}:
            facts.append({"field": "product", "value": description, "location": "raster.descriptions[0]"})
    return {"facts": facts, "confirmed": sorted(_check_facts(role, descriptor, facts))}


def validate_descriptors(case, request_dir):
    """Check manifest identity and existing TIFF bytes independently of Rasterio."""
    artifacts = case.get("artifacts", {})
    if not isinstance(artifacts, dict):
        raise ValueError("artifacts must be an object keyed by source role")
    result = {}
    for role, source in artifacts.items():
        if not isinstance(source, dict):
            raise ValueError("Each artifact descriptor must be an object")
        descriptor = deepcopy(source)
        if not descriptor.get("path"):
            raise ValueError(role + ": local numeric COG path required; use acquire.py for downloads")
        path = (Path(request_dir) / descriptor["path"]).resolve()
        if not path.is_file():
            raise FileNotFoundError(role + ": source file unavailable: " + str(path))
        with path.open("rb") as stream:
            if stream.read(4) not in TIFF_SIGNATURES:
                raise ValueError(role + ": source is not TIFF (PNG/login/CSV rejected)")
        digest = file_hash(path)
        if descriptor.get("sha256") and descriptor["sha256"] != digest:
            raise ValueError(role + ": source SHA256 mismatch")
        if role in PRODUCTS:
            if descriptor.get("product") not in PRODUCTS[role] or descriptor.get("version") != "002":
                raise ValueError(role + ": expected explicit matching EMIT V002 product")
            expected_variable = {"enhancement": "CH4ENH", "uncertainty": "CH4UNCERT",
                                 "sensitivity": "CH4SENS", "plume": "CH4PLM"}[role]
            if "variable" in descriptor and descriptor["variable"] not in (expected_variable, "EMIT_L2B_" + expected_variable):
                raise ValueError(role + ": supplied variable contradicts the artifact role")
            if "source_role" in descriptor and descriptor["source_role"] != role:
                raise ValueError(role + ": supplied source_role contradicts the artifact role")
            if role in ("uncertainty", "sensitivity") and descriptor["product"] == "EMITL2BCH4ENH":
                if "variable" not in descriptor and "source_role" not in descriptor:
                    raise ValueError(role + ": collection product alias requires explicit variable or source_role identity")
            # Declared physical metadata must itself be supported, but declaration
            # fields never count as independent supplier/native confirmation.
            _check_facts(role, descriptor, _facts(descriptor, "descriptor"))
        for field in ("scene_id", "source_url", "timestamp_source"):
            if not descriptor.get(field):
                raise ValueError(role + ": missing explicit source " + field)
        _utc(descriptor.get("acquired_utc"))
        if "mtime" in descriptor["timestamp_source"].lower() or "filesystem" in descriptor["timestamp_source"].lower():
            raise ValueError("Filesystem timestamps cannot establish observation acquisition")
        descriptor.update(path=str(path), sha256=digest, source_url=safe_url(descriptor["source_url"]))
        result[role] = descriptor
    if not all(role in result for role in REQUIRED):
        raise FileNotFoundError("Need the paired CH4ENH, CH4UNCERT and CH4SENS numeric COGs")
    for index, role in enumerate(REQUIRED):
        for other_role in REQUIRED[index + 1:]:
            # samefile also rejects hardlink aliases; identical bytes in distinct
            # source files are not sufficient to prove accidental role reuse.
            if Path(result[role]["path"]).samefile(result[other_role]["path"]):
                raise ValueError(role + "/" + other_role + ": paired products require distinct physical source files")
    enhancement = result["enhancement"]
    for role in ("uncertainty", "sensitivity"):
        if any(result[role][key] != enhancement[key] for key in ("scene_id", "acquired_utc", "version")):
            raise ValueError(role + ": scene/acquisition/version mismatch with enhancement")
    for role in ("review_labels", "review_coverage"):
        if role in result and any(result[role][key] != enhancement[key] for key in ("scene_id", "acquired_utc")):
            raise ValueError(role + ": reviewed labels must name the same acquired enhancement scene")
    if "plume" in result:
        descriptor = result["plume"]
        if enhancement["scene_id"] not in descriptor.get("associated_enhancement_scene_ids", []):
            raise ValueError("PLM requires an explicit metadata-supported association to the enhancement scene")
        if not descriptor.get("association_source"):
            raise ValueError("PLM association_source evidence required; timestamp alone cannot associate scenes")
    return result


def quality_valid(uncertainty, sensitivity, policy):
    """Quality support only; sensitivity correction is deliberately not applied."""
    if not isinstance(policy, dict):
        raise ValueError("quality policy must be an object")
    upper = policy.get("max_uncertainty_ppm_m")
    lower = policy.get("min_sensitivity")
    if upper is not None and (not math.isfinite(upper) or upper <= 0):
        raise ValueError("max_uncertainty_ppm_m must be a finite positive number")
    if lower is not None and (not math.isfinite(lower) or lower <= 0):
        raise ValueError("min_sensitivity must be a finite positive number")
    if uncertainty is None or sensitivity is None:
        return False
    if not math.isfinite(uncertainty) or not math.isfinite(sensitivity) or uncertainty < 0 or sensitivity <= 0:
        return False
    return (upper is None or uncertainty <= upper) and (lower is None or sensitivity >= lower)


def _aligned(path, metadata, *, binary=False):
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.warp import Resampling, reproject
    target_transform = from_origin(metadata["origin_x_m"], metadata["origin_y_m"], metadata["pixel_size_m"], metadata["pixel_size_m"])
    target_bounds = (metadata["origin_x_m"], metadata["origin_y_m"] - metadata["rows"] * metadata["pixel_size_m"],
                     metadata["origin_x_m"] + metadata["columns"] * metadata["pixel_size_m"], metadata["origin_y_m"])
    with rasterio.open(path) as source:
        allowed_dtypes = ("float32", "float64", "uint8", "int16", "uint16", "int32") if binary else ("float32", "float64")
        if source.count != 1 or source.crs is None or source.crs.to_epsg() != 4326 or source.dtypes[0] not in allowed_dtypes:
            raise ValueError("Expected a single-band numeric EPSG:4326 source COG")
        window = _source_window_for_target(source, metadata["crs"], target_bounds)
        data = source.read(1, window=window, masked=True).astype("float64").filled(np.nan)
        # Product fill -9999 is excluded even when a supplier omitted nodata tags.
        data[(data == -9999) | ~np.isfinite(data)] = np.nan
        if binary and not np.isin(data[np.isfinite(data)], [0, 1]).all():
            raise ValueError("Reviewed labels and coverage must contain only 0/1/NoData")
        destination = np.full((metadata["rows"], metadata["columns"]), np.nan)
        reproject(data, destination, src_transform=source.window_transform(window), src_crs=source.crs,
                  dst_transform=target_transform, dst_crs=metadata["crs"], src_nodata=np.nan,
                  dst_nodata=np.nan, resampling=Resampling.nearest)
        return destination, {"source_crs": source.crs.to_string(), "source_shape": [source.height, source.width],
                            "target_shape": list(destination.shape), "resampling": "nearest",
                            "target_transform": list(target_transform)[:6], "target_crs": metadata["crs"],
                            "source_read_window": [window.col_off, window.row_off, window.width, window.height]}


def prepare_case(case, request_dir, output_dir):
    """Return JSON-compatible ready/blocked/failed preparation evidence.

    Required artifact descriptors are enhancement/uncertainty/sensitivity. PLM
    adds positive product support only. Complete reviewed 0/1 labels and their
    reviewed coverage are needed before an official reference_mask is attached.
    """
    output = Path(output_dir).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Prepared case outputs must remain inside methane")
    if output.exists():
        raise FileExistsError("Choose a new preparation output directory")
    output.mkdir(parents=True)
    result = {"status": "blocked", "metadata": None, "enhancement": None, "reference_mask": None,
              "evaluation_mask": None, "positive_reference_mask": None, "provenance": {}, "limitations": []}
    try:
        if not case.get("artifacts"):
            if case.get("acquire", True):
                acquisition = discover(output / "acquisition", timeout=case.get("timeout_s", 8))
                result["provenance"]["acquisition"] = acquisition
            result["limitations"].append("No paired numeric ENH/UNCERT/SENS COGs: discovery/access must precede observation validation")
            return _finish(output, result)
        descriptors = validate_descriptors(case, request_dir)
        result["provenance"]["source_artifacts"] = descriptors
        result["evidence_references"] = [{"path": d["path"], "sha256": d["sha256"], "source_url": d["source_url"],
                                            "product": d.get("product"), "version": d.get("version"), "role": role}
                                           for role, d in descriptors.items()]
        result["evidence_refs"] = [{"path": d["path"], "sha256": d["sha256"],
                                    "source": role + ": " + d.get("product", "review label") + " " + d["source_url"]}
                                   for role, d in descriptors.items()]
        metadata_checks = {}
        for role, descriptor in descriptors.items():
            if role in PRODUCTS:
                provider = _provider_checks(role, descriptor, request_dir)
                metadata_checks[role] = {"provider": provider, "native": {"facts": [], "confirmed": []}}
                if provider["reference"] is not None:
                    result["evidence_refs"].append(provider["reference"])
        result["provenance"]["metadata_checks"] = metadata_checks
        source_manifest = output / "source_manifest.json"
        write_json(source_manifest, {"artifacts": descriptors,
            "timestamp_policy": "Explicit source provenance; acquired UTC is never filesystem mtime",
            "source_kind": case.get("source_kind", "observed")})
        result["evidence_refs"].append({"path": str(source_manifest), "sha256": file_hash(source_manifest),
                                        "source": "Explicit source product/scene/acquisition provenance manifest"})
        enhancement = descriptors["enhancement"]
        result["case_meta"] = {"scene_id": enhancement["scene_id"], "observed_at_utc": None,
                               "timestamp_source": "unknown", "timestamp_evidence_ref": None,
                               "timestamp_source_detail": enhancement["timestamp_source"], "product_version": "002",
                               "observation_link": "source acquisition time available; scheduled observation association remains unverified"}
        _confirmed_acquisition(result, enhancement, metadata_checks["enhancement"])
        if importlib.util.find_spec("rasterio") is None:
            result["limitations"].append("Rasterio unavailable: numeric raster CRS/quality alignment and actual UTM reprojection not executed")
            return _finish(output, result)
        source_kind = case.get("source_kind", "observed")
        if source_kind not in ("observed", "synthetic"):
            raise ValueError("source_kind must be observed or explicitly synthetic for adapter tests")
        import rasterio
        missing_proof = []
        for role, descriptor in descriptors.items():
            if role not in PRODUCTS:
                continue
            with rasterio.open(descriptor["path"]) as source:
                if source.count != 1 or source.dtypes[0] not in ("float32", "float64"):
                    raise ValueError(role + ": must be a single floating-point numeric band; display rasters are not concentration data")
                if role == "enhancement" and (source.nodata is None or not math.isfinite(source.nodata) or source.nodata != -9999):
                    raise ValueError("CH4ENH requires the official finite -9999 NoData tag before interpolation; wrong fill tags can contaminate valid neighbours")
                native = _native_checks(role, descriptor, source)
            metadata_checks[role]["native"] = native
            confirmed = set(native["confirmed"]) | set(metadata_checks[role]["provider"]["confirmed"])
            missing = {"product", "version", "scene_id", "acquired_utc", "units", "scale", "offset"} - confirmed
            if missing:
                missing_proof.append({"role": role, "missing_fields": sorted(missing)})
        _confirmed_acquisition(result, enhancement, metadata_checks["enhancement"])
        if source_kind == "observed" and missing_proof:
            result["provenance"]["unconfirmed_source_metadata"] = missing_proof
            result["limitations"].append("Observed source identity/physical metadata not independently confirmed; declarations alone cannot make a ready case")
            return _finish(output, result)
        artifacts, preprocessing = reproject_scene(enhancement["path"], roi=case["roi"],
            pixel_size_m=case.get("pixel_size_m", 60), scene_id=enhancement["scene_id"],
            facility_id=case["facility_id"], observation_id=case["observation_id"], source_kind=source_kind,
            product="EMITL2BCH4ENH", product_version="002", native_resolution_m=60,
            resampling_method=case.get("resampling_method", "bilinear"))
        metadata, grid = artifacts["grid_metadata"], artifacts["enhancement_grid"]
        uncertainty, unc_prov = _aligned(descriptors["uncertainty"]["path"], metadata)
        sensitivity, sens_prov = _aligned(descriptors["sensitivity"]["path"], metadata)
        policy = deepcopy(case.get("quality", {}))
        quality_rows, rejected = [], 0
        for pixel in grid:
            r, c = pixel["row"], pixel["column"]
            u, s = float(uncertainty[r, c]), float(sensitivity[r, c])
            accepted = quality_valid(u, s, policy)
            if not accepted and pixel["enhancement_ppm_m"] is not None:
                rejected += 1
                pixel["enhancement_ppm_m"] = None
            quality_rows.append({"row": r, "column": c, "uncertainty_ppm_m": u if math.isfinite(u) else None,
                                 "sensitivity": s if math.isfinite(s) else None, "quality_valid": accepted})
        # Finite source fill handling is checked explicitly; silent -9999 is invalid.
        for pixel in grid:
            if pixel["enhancement_ppm_m"] == -9999:
                pixel["enhancement_ppm_m"] = None
        result["provenance"].update(preprocessing=preprocessing,
            quality={"policy": policy, "uncertainty": unc_prov, "sensitivity": sens_prov,
                     "quality_rejected_enhancement_cells": rejected,
                     "interpretation": "Finite nonnegative uncertainty and positive sensitivity required; explicit optional cutoffs only; no sensitivity bias correction"})
        labels = coverage = None
        if "review_labels" in descriptors or "review_coverage" in descriptors:
            if not all(role in descriptors for role in ("review_labels", "review_coverage")):
                raise ValueError("Reviewed labels require their explicit reviewed coverage mask")
            if not case.get("review_protocol"):
                raise ValueError("review_protocol evidence required for reviewed 0/1 labels")
            labels, _ = _aligned(descriptors["review_labels"]["path"], metadata, binary=True)
            coverage, _ = _aligned(descriptors["review_coverage"]["path"], metadata, binary=True)
        support = None
        if "plume" in descriptors:
            plume_values, plume_provenance = _aligned(descriptors["plume"]["path"], metadata)
            support = plume_values > 0
            result["provenance"]["plume"] = {"alignment": plume_provenance, "support_rule": "finite CH4PLM enhancement > 0",
                "interpretation": "Partial selected product support including possible delineation buffer; not exact binary truth or independent field validation"}
        reference_rows, evaluation_rows, all_known = [], [], True
        for pixel in grid:
            r, c = pixel["row"], pixel["column"]
            valid = pixel["enhancement_ppm_m"] is not None
            known = bool(valid and labels is not None and coverage[r, c] == 1 and math.isfinite(float(labels[r, c])))
            positive = bool(labels[r, c] == 1) if known else bool(valid and support is not None and support[r, c])
            if valid and not known:
                all_known = False
            reference_rows.append({"row": r, "column": c, "is_plume": positive})
            evaluation_rows.append({"row": r, "column": c, "is_evaluable": known if labels is not None else positive})
        if labels is not None and all_known:
            artifacts["reference_mask"] = reference_rows
            result.update(reference_mask=reference_rows, reference_kind="complete_reviewed_reference")
        elif support is not None or labels is not None:
            result.update(positive_reference_mask=reference_rows, reference_kind="partial_positive_reference",
                          evaluation_mask=evaluation_rows)
            result["limitations"].append("Partial product/review support: no official reference mask; unsupported precision/recall/F1/IoU remain null")
        else:
            result["reference_kind"] = "no_reference"
        template_path = Path(case.get("template_path", ROOT / "examples/request.json"))
        if not template_path.is_absolute():
            template_path = Path(request_dir) / template_path
        request_path = write_case(output / "model_case", load_json(template_path), artifacts, preprocessing,
                                  parameters=deepcopy(case.get("parameters", {})))
        result.update(status="ready", request_path=str(request_path), metadata=metadata, enhancement=grid,
                      coordinate_registration={"status": "passed", "evidence_ref": str(output / "model_case/preprocessing.json"),
                                               "detail": "Actual GDAL reprojection to one north-up UTM transform and shape",
                                               "quality_grid_transform_checked": True})
        write_json(output / "quality_grid.json", quality_rows)
        result["provenance"]["quality_grid_path"] = str(output / "quality_grid.json")
        for path, source in [(output / "quality_grid.json", "Aligned UNCERT/SENS values, quality validity and explicit cutoff policy"),
                             (output / "model_case/preprocessing.json", "Actual enhancement EPSG:4326-to-UTM preprocessing provenance")]:
            result["evidence_refs"].append({"path": str(path), "sha256": file_hash(path), "source": source})
        result["quality"] = {"coordinate_registration": result["coordinate_registration"],
            "source_scope": "external_observed_EMIT" if source_kind == "observed" else "synthetic_adapter_test",
            "cloud_or_quality": {"status": "unknown", "detail": "UNCERT/SENS support is screened; full cloud/quality validation requires additional reviewed evidence"},
            "noise_background": {"status": "unknown", "detail": "No validated scene-specific noise/background adequacy assessment supplied"}}
        result["limitations"].extend(["EMIT PLM agreement is not independent field truth", "No flux or own-sensor performance is inferred",
                                       "Acquisition metadata does not automatically establish a scheduled observation link"])
    except FileNotFoundError as exc:
        result["limitations"].append(str(exc))
    except (ValueError, KeyError, TypeError, OSError, InterfaceError) as exc:
        result["status"] = "failed"
        result["limitations"].append(type(exc).__name__ + ": " + str(exc))
    return _finish(output, result)


def _finish(output, result):
    write_json(output / "preparation.json", result)
    return result


def _confirmed_acquisition(result, descriptor, checks):
    """Acquisition evidence comes from supplier/native bytes, never declarations."""
    provider, native = checks["provider"], checks["native"]
    confirmed = set(provider["confirmed"]) | set(native["confirmed"])
    if {"scene_id", "acquired_utc"} <= confirmed:
        provider_reference = provider["reference"]
        reference = (provider_reference["path"] if provider_reference is not None and "acquired_utc" in provider["confirmed"]
                     else descriptor["path"])
        result["case_meta"].update(observed_at_utc=descriptor["acquired_utc"], timestamp_source="product_metadata", timestamp_evidence_ref=reference)
        result["observed_at_utc"] = descriptor["acquired_utc"]
