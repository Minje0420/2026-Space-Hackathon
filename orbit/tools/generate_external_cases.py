"""Generate standalone GMAT validation cases without changing frozen evidence.

The two source requests are byte-preserved local copies of the v4 execution
snapshot. Regeneration needs only this orbit folder. Existing targets are never
overwritten without --force, and all model requests use the unchanged SDK.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json

DIRECTORY = ROOT / "examples" / "external_validation"
SOURCE_URL = "https://software.nasa.gov/software/GSC-19640-1"


def build_model_cases():
    sources = {
        altitude: load_json(DIRECTORY / "sources" / f"frozen_{altitude}km_v4_orbit_request.json")
        for altitude in (500, 650)
    }
    definitions = [
        ("01_two_body", 500, "two_body", 1),
        ("02_j2_probe", 500, "j2", 1),
        ("03_original_500km", 500, "j2", 3),
        ("04_changed_650km_v4", 650, "j2", 3),
    ]
    cases = {}
    for name, altitude, force, count in definitions:
        request = deepcopy(sources[altitude])
        request["run_id"] = f"gmat-{name}-model-v1"
        mission = request["mission"]
        mission["mission_id"] = f"gmat-external-{name}-v1"
        mission["satellites"] = mission["satellites"][:count]
        nodes = [sat["raan_deg"] for sat in mission["satellites"]]
        mission["assumptions"]["orbit"] = (
            f"{count} circular osculating GCRS states at {altitude} km, inclination40deg, "
            f"RAAN degrees {nodes}, u0; force_model={force}. "
            + ("J2geo about frozen epoch CIP." if force == "j2" else "Central Earth gravity only.")
        )
        mission["assumptions"]["scope"] = (
            "Standalone external orbit propagation and geometric parent-window comparison. "
            "No ADCS, exposure, payload or methane-detection qualification is asserted. "
            "Facilities are synthetic points and cloud_fraction=0 assumes clear sky."
        )
        mission["assumptions"]["external_validation_source"] = (
            f"Initial satellite/facility/constraint values copied from the frozen qualified "
            f"design v4 {altitude}km request. This new case has its own run_id, mission_id "
            "and hashes. The 650km snapshot's older assumptions.orbit prose was corrected "
            "to match its actual satellite array; the frozen original is preserved locally."
        )
        request["parameters"]["force_model"] = force
        request["parameters"]["ephemeris_step_s"] = 5.0
        request["inputs"] = {}
        cases[name] = request
    return cases


def generate(force=False, models_only=False):
    cases = build_model_cases()
    criteria_path = ROOT / "validation" / "gmat" / "criteria.json"
    if not models_only and not criteria_path.is_file():
        raise FileNotFoundError("Freeze validation/gmat/criteria.json before generating external requests")
    targets = [DIRECTORY / f"{name}_model.json" for name in cases]
    if not models_only:
        targets += [DIRECTORY / f"{name}.json" for name in cases]
        targets.append(DIRECTORY / "02_j2_frozen_cip.json")
    targets += [DIRECTORY / "provenance.json"]
    if not force and any(path.exists() for path in targets):
        raise FileExistsError("Generated cases exist; use --force explicitly to regenerate")
    for name, request in cases.items():
        load_inputs(request, DIRECTORY / f"{name}_model.json")
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    manifest = {
        "validation_schema_version": "1.0",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "schema_version": "1.1.0",
        "contract_sha256": contract_hash(),
        "generator": "tools/generate_external_cases.py",
        "generator_sha256": file_hash(__file__),
        "source_scope": "Byte-preserved requests copied from qualified_design_isolated_v4 execution_snapshot_1; no frozen outputs are relabeled or used as new propagation results.",
        "source_requests": {},
        "input_artifacts_note": "orbit.analyze has no file inputs. Model mission/parameters are inline; external CLI references are relative to their request JSON.",
        "changes": [
            "New run_id and mission_id distinguish actual new runs from preserved source evidence.",
            "650km assumptions.orbit prose corrected from stale 500km/RAAN120 text to the actual 650km/RAAN0,1,2 satellite array.",
            "Two-body and J2 probe cases retain only sat-A to isolate the force model before full constellation comparisons.",
            "The two synthetic facilities and all geometric constraints are shared by 500km and 650km comparisons.",
            "All cases use a 5-second ephemeris output interval. No qualified child observation windows are generated by this validator.",
            "The 500/650km comparisons explicitly select frozen_cip to match the unchanged local epoch-CIP force axis; native Earth J2 is retained as a separate model-difference diagnostic.",
        ],
        "final_suite": ["01_two_body", "02_j2_frozen_cip", "03_original_500km", "04_changed_650km_v4"],
        "diagnostic_cases": ["02_j2_probe"],
        "cases": {},
    }
    externals = {}
    for altitude in (500, 650):
        path = DIRECTORY / "sources" / f"frozen_{altitude}km_v4_orbit_request.json"
        original = load_json(path)
        manifest["source_requests"][str(altitude)] = {
            "path": path.relative_to(DIRECTORY).as_posix(),
            "sha256": file_hash(path),
            "original_run_id": original["run_id"],
            "original_mission_sha256": canonical_hash(original["mission"]),
            "original_parameters_sha256": canonical_hash(original["parameters"]),
        }
    for name, request in cases.items():
        model_path = DIRECTORY / f"{name}_model.json"
        model_path.write_text(json.dumps(request, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        item = {
            "model_request": model_path.name,
            "model_request_sha256": file_hash(model_path),
            "mission_sha256": canonical_hash(request["mission"]),
            "parameters_sha256": canonical_hash(request["parameters"]),
            "contract_sha256": contract_hash(),
            "force_model": request["parameters"]["force_model"],
            "satellite_count": len(request["mission"]["satellites"]),
        }
        if not models_only:
            external = {
                "validation_schema_version": "1.0", "run_id": f"gmat-{name}-v1", "case_id": name,
                "request": {"path": model_path.name, "sha256": file_hash(model_path)},
                "expected": {"schema_version": request["schema_version"],
                             "mission_sha256": canonical_hash(request["mission"]),
                             "parameters_sha256": canonical_hash(request["parameters"]),
                             "contract_sha256": contract_hash(),
                             "model_run_id": request["run_id"]},
                "criteria": {"path": "../../validation/gmat/criteria.json", "sha256": file_hash(criteria_path)},
                "gmat": {"executable": None, "source_url": SOURCE_URL, "timeout_s": 300},
                "comparison": {"sample_step_s": 5.0, "external_max_step_s": 5.0,
                               "refined_max_step_s": 2.5, "compare_windows": True,
                               "interpolation_step_s": 1.0},
            }
            if name in {"03_original_500km", "04_changed_650km_v4"}:
                external["run_id"] = f"gmat-{name}-v2"
                external["gmat"]["axis_policy"] = "frozen_cip"
            externals[name] = external
            external_path = DIRECTORY / f"{name}.json"
            external_path.write_text(json.dumps(external, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            item["external_request"] = external_path.name
            item["external_request_sha256"] = file_hash(external_path)
            item["criteria_sha256"] = file_hash(criteria_path)
            item["axis_policy"] = external["gmat"].get("axis_policy", "native_earth")
        manifest["cases"][name] = item
    if not models_only:
        # Preserve the already-executed native-Earth probe byte-for-byte and add
        # a distinct request for the matched frozen-axis experiment. Its model
        # request and all mission/contract hashes remain the original J2 probe.
        frozen = deepcopy(externals["02_j2_probe"])
        frozen["run_id"] = "gmat-02-j2-frozen-cip-v1"
        frozen["case_id"] = "02_j2_frozen_cip"
        frozen["gmat"]["axis_policy"] = "frozen_cip"
        frozen_path = DIRECTORY / "02_j2_frozen_cip.json"
        frozen_path.write_text(json.dumps(frozen, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        item = deepcopy(manifest["cases"]["02_j2_probe"])
        item.update(external_request=frozen_path.name,
                    external_request_sha256=file_hash(frozen_path), axis_policy="frozen_cip")
        manifest["cases"]["02_j2_frozen_cip"] = item
    (DIRECTORY / "provenance.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--models-only", action="store_true", help="Prepare model requests while criteria are being frozen")
    args = parser.parse_args()
    print(json.dumps(generate(args.force, args.models_only), indent=2))


if __name__ == "__main__":
    main()
