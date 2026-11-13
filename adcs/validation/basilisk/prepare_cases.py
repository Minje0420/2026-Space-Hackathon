"""Prepare independent external-validation inputs without changing production.

The default v4 source is the immutable 718-file execution snapshot. Its complete
ephemeris and four parent windows are copied byte-for-byte: parallel-transport
roll depends on the reference horizon, so cropping to scheduled intervals would
quietly change the requested guidance. Runtime cases have only local paths.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import csv
import json
import math
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf8")


def copy_request(source, destination):
    """Only remap file locations; preserve mission, parameters, run and bytes."""
    source = source.resolve()
    original = load_json(source)
    load_inputs(original, source)
    request = deepcopy(original)
    destination.mkdir(parents=True, exist_ok=True)
    manifest = {"source_request_path": str(source), "source_request_sha256": file_hash(source),
                "mission_sha256": canonical_hash(original["mission"]),
                "parameters_sha256": canonical_hash(original["parameters"]),
                "source_run_id": original["run_id"], "input_files": {}}
    for name, reference in original["inputs"].items():
        actual = (source.parent/reference["path"]).resolve()
        filename = name+actual.suffix.lower()
        local = destination/filename
        shutil.copyfile(actual, local)
        if file_hash(local) != file_hash(actual):
            raise AssertionError("Copy changed input bytes")
        request["inputs"][name]["path"] = filename
        manifest["input_files"][name] = {"source_path": str(actual), "source_sha256": file_hash(actual),
                                         "local_path": filename, "local_sha256": file_hash(local)}
    target = destination/"adcs_request.json"
    save(target, request)
    load_inputs(request, target)
    assert request["mission"] == original["mission"]
    assert request["parameters"] == original["parameters"]
    assert request["run_id"] == original["run_id"]
    manifest.update(local_request_sha256=file_hash(target),
        only_request_change="inputs.*.path remapped to local files; no scientific/identity settings changed")
    save(destination/"provenance.json", manifest)
    return request, manifest


def external_request(case_id, adcs_path, scenarios):
    return {"validation_schema_version": "1.0", "module": "adcs",
            "run_id": "external-basilisk-"+case_id+"-v1", "case_id": case_id,
            "adcs_request": adcs_path, "criteria": "../criteria.json",
            "settings": {"plant_step_s": .01, "control_step_s": .1},
            "scenarios": scenarios}


def prepare(v4_project, destination):
    destination = destination.resolve()
    if not destination.is_relative_to(ROOT):
        raise ValueError("External cases must remain inside adcs")
    destination.mkdir(parents=True, exist_ok=True)
    v4_project = v4_project.resolve()
    design = v4_project/"outputs/design_650km"
    replay_dir = v4_project/"outputs/exact_selected_replay"
    v4_request, manifest = copy_request(design/"requests/adcs.json", destination/"v4_650km")
    completed = load_json(design/"qualified_observation_result.json")
    replay = load_json(replay_dir/"selected_observation_validation.json")
    if completed["status"] != "passed" or replay["status"] != "passed":
        raise ValueError("Frozen v4 source did not pass its original replay")
    if completed["mission"] != v4_request["mission"] or completed["run_id"] != v4_request["run_id"]:
        raise ValueError("Frozen result/request mission or run differs")
    if replay["input_result_sha256"] != file_hash(design/"qualified_observation_result.json"):
        raise ValueError("Frozen replay points at another design result")
    if replay["request_sha256"] != file_hash(design/"requests/adcs.json"):
        raise ValueError("Frozen replay request hash mismatch")
    observations = replay["observations"]
    if len(observations) != 4 or any(item["duration_s"] != 105.0 for item in observations):
        raise ValueError("Expected exact frozen four 105-second observations")
    local_v4 = destination/"v4_650km"
    evidence_files = [(design/"requests/adcs.json", "frozen_adcs_request.json"),
                      (v4_project.parents[1]/"execution_manifest.json", "frozen_execution_manifest.json"),
                      (design/"qualified_observation_result.json", "frozen_design_result.json"),
                      (replay_dir/"selected_observation_validation.json", "frozen_selected_replay.json"),
                      (design/"steps/scheduling/observation_schedule.csv", "frozen_observation_schedule.csv"),
                      (design/"steps/adcs/tracking_capability.csv", "frozen_tracking_capability.csv"),
                      (design/"steps/adcs/maneuver_estimates.csv", "frozen_maneuver_estimates.csv")]
    for item in observations:
        source = replay_dir/item["trace_path"]
        if file_hash(source) != item["trace_sha256"]:
            raise ValueError("Frozen observation trace hash mismatch")
        evidence_files.append((source, "frozen_"+source.name))
    manifest["frozen_evidence_files"] = {}
    for source, filename in evidence_files:
        shutil.copyfile(source, local_v4/filename)
        manifest["frozen_evidence_files"][filename] = {"source_path": str(source), "sha256": file_hash(source)}
    manifest["frozen_source_manifest_sha256"] = file_hash(v4_project.parents[1]/"execution_manifest.json")
    manifest["reference_scope"] = (
        "Use all original parent windows and the full original ephemeris to construct _reference_map; "
        "then evaluate the exact scheduled start/end. No reference horizon, roll origin, inertia, gain, "
        "constraint, safety factor or pre-acquired/reset-wheel assumption changed.")
    save(local_v4/"provenance.json", manifest)
    scenarios = [dict(type="tracking", case_id="v4_observation_%03d"%(i+1),
        observation_id=item["observation_id"], window_id=item["window_id"],
        satellite_id=item["satellite_id"], facility_id=item["facility_id"],
        start_s=item["start_s"], end_s=item["end_s"],
        initial_state="acquired_reference_with_configured_wheel_state",
        expected_mission_qualified=True,
        frozen_reference_trace="v4_650km/frozen_"+item["trace_path"])
        for i,item in enumerate(observations)]
    save(destination/"v4_650km.json", external_request("frozen_v4_650km", "v4_650km/adcs_request.json", scenarios))

    old_request, _ = copy_request(ROOT/"examples/feedback_cases/request_rate_exceeded.json",
                                  destination/"original_500km")
    with (destination/"original_500km/observation_windows.csv").open(encoding="utf8", newline="") as f:
        windows = list(csv.DictReader(f))
    old_scenarios = [dict(type="tracking", case_id="original_500km_rejected",
        window_id=w["window_id"], satellite_id=w["satellite_id"], facility_id=w["facility_id"],
        start_s=float(w["start_s"]), end_s=float(w["end_s"]),
        initial_state="acquired_reference_with_configured_wheel_state", expected_mission_qualified=False)
        for w in windows]
    save(destination/"original_500km.json", external_request("original_500km", "original_500km/adcs_request.json", old_scenarios))

    nominal, _ = copy_request(ROOT/"examples/model_cases/request_nominal.json", destination/"nominal_700km")
    with (destination/"nominal_700km/observation_windows.csv").open(encoding="utf8", newline="") as f:
        windows = list(csv.DictReader(f))
    first = windows[0]
    basics = [
        {"type": "coast", "case_id": "torque_free_conservation", "start_s": 0., "end_s": 30.,
         "initial_quaternion_wxyz": [1., 0., 0., 0.], "initial_body_rate_rad_s": [.04, .02, -.03],
         "initial_wheel_momentum_nms": [.02, -.01, .03, -.015]},
        {"type": "constant_torque", "case_id": "prescribed_wheel_torque", "start_s": 0., "end_s": 10.,
         "wheel_torque_nm": [.003, -.002, .001, -.001],
         "initial_quaternion_wxyz": [1., 0., 0., 0.], "initial_body_rate_rad_s": [0., 0., 0.],
         "initial_wheel_momentum_nms": [0., 0., 0., 0.]},
        {"type": "static", "case_id": "static_8deg_slew", "start_s": 0., "end_s": 30.,
         "reference_quaternion_wxyz": [math.cos(math.radians(4)), 0., math.sin(math.radians(4)), 0.],
         "initial_quaternion_wxyz": [1., 0., 0., 0.], "initial_body_rate_rad_s": [0., 0., 0.],
         "initial_wheel_momentum_nms": [0., 0., 0., 0.]},
        {"type": "tracking", "case_id": "nominal_700km_tracking", "window_id": first["window_id"],
         "satellite_id": first["satellite_id"], "facility_id": first["facility_id"],
         "start_s": float(first["start_s"]), "end_s": float(first["end_s"]),
         "initial_state": "acquired_reference_with_configured_wheel_state", "expected_mission_qualified": True}]
    save(destination/"basic_suite.json", external_request("basic_suite", "nominal_700km/adcs_request.json", basics))
    return [destination/name for name in ("basic_suite.json", "original_500km.json", "v4_650km.json")]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v4-project", type=Path, default=ROOT.parent/"outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project")
    parser.add_argument("--output", type=Path, default=Path(__file__).parent/"cases")
    args = parser.parse_args()
    for path in prepare(args.v4_project, args.output):
        print(path)
