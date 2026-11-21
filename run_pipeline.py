"""Execute the six interface steps across five independently runnable modules."""

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from interface_sdk.errors import InterfaceError
from interface_sdk.runtime import write_json
from interface_sdk.semantics import validate_relations
from interface_sdk.validation import (canonical_hash, contract_hash, file_hash, get_contract,
                                     load_json, read_artifact, require, validate_json)
from tools.sync_interfaces import synchronize

ROOT = Path(__file__).resolve().parent
STEPS = [
    ("orbit", "orbit", "analyze"),
    ("adcs", "adcs", "analyze"),
    ("power_budget", "power", "budget"),
    ("scheduling", "scheduling", "plan"),
    ("power_verify", "power", "verify"),
    ("methane", "methane", "detect"),
]


def verify_result(result_path, run_id, mission, mode, module_id, operation):
    result_path = Path(result_path).resolve()
    result = load_json(result_path)
    validate_json(result, "result.schema.json")
    require(result["run_id"] == run_id, "Producer returned another run", "RUN_MISMATCH")
    require(result["mission_sha256"] == canonical_hash(mission), "Producer used another mission", "MISSION_MISMATCH")
    require(result["contract_sha256"] == contract_hash(), "Producer used another contract", "CONTRACT_MISMATCH")
    require(result["mode"] == mode, "Producer changed execution mode", "MODE_MISMATCH")
    require(result["parameters_sha256"] == canonical_hash(result["parameters"]),
            "Producer parameter snapshot hash mismatch", "PARAMETERS_MISMATCH")
    require(result["module"] == module_id and result["operation"] == operation, "Producer identity mismatch")
    required = get_contract()["modules"][module_id]["operations"][operation]["outputs"]
    require(set(result["artifacts"]) == set(required), "Producer output list differs from contract")
    for name, reference in result["artifacts"].items():
        require(reference["artifact_type"] == name, "Producer artifact type mismatch")
        require(reference["source_kind"] == ("fixture" if mode == "fixture" else "derived"),
                "Producer evidence kind differs from execution mode")
        path = (result_path.parent / reference["path"]).resolve()
        require(path.is_relative_to(result_path.parent), "Producer artifact path leaves its result directory")
        require(file_hash(path) == reference["sha256"], "Producer artifact hash mismatch", "INPUT_HASH_MISMATCH")
        read_artifact(path, name)
    return result


def artifact_reference(path, name, source_kind, run_id, mission):
    return {"path": str(Path(path).resolve()), "artifact_type": name, "sha256": file_hash(path),
            "source_kind": source_kind, "source_run_id": run_id,
            "mission_sha256": canonical_hash(mission), "contract_sha256": contract_hash()}


def check_power_parameters(budget, verify):
    require(canonical_hash(budget) == canonical_hash(verify),
            "power budget and verify must use identical hardware, loads and assumptions",
            "POWER_CONFIGURATION_MISMATCH")


def load_power_parameters(mode, power_parameters_path=None):
    """Keep fixtures intact; model operations share one explicit configuration."""
    if mode == "fixture":
        require(power_parameters_path is None, "--power-parameters applies to model mode only")
        parameters = load_json(ROOT / "power/examples/request.json")["parameters"]
        check_power_parameters(parameters, load_json(ROOT / "power/examples/request_verify.json")["parameters"])
        return parameters
    return load_json(power_parameters_path or ROOT / "power/config/model_parameters.json")


def load_scheduling_parameters(mode, scheduling_parameters_path=None):
    """Model mode uses the proposal scheduling settings; fixtures keep their example."""
    if mode == "fixture":
        require(scheduling_parameters_path is None, "--scheduling-parameters applies to model mode only")
        return load_json(ROOT / "scheduling/examples/request.json")["parameters"]
    if scheduling_parameters_path is not None:
        return load_json(scheduling_parameters_path)
    default = ROOT / "scheduling/config/model_parameters.json"
    # A stripped-down checkout without the config keeps the example parameters.
    return load_json(default) if default.exists() else None


def run_pipeline(output, mode, mission_path=None, python_map=None, run_id=None, scene_dir=None,
                 power_parameters_path=None, scheduling_parameters_path=None, *, extra_python_map_keys=()):
    require(not synchronize(check=True), "Bundled interfaces drifted. Run tools/sync_interfaces.py.", "BUNDLE_DRIFT")
    mission = load_json(mission_path or ROOT / "config" / "mission.json")
    validate_json(mission, "mission.schema.json")
    power_parameters = load_power_parameters(mode, power_parameters_path)
    scheduling_parameters = load_scheduling_parameters(mode, scheduling_parameters_path)
    run_id = run_id or datetime.now(timezone.utc).strftime("run-%Y%m%dT%H%M%S%fZ")
    output = Path(output).resolve()
    require(not output.exists() or (output.is_dir() and not any(output.iterdir())),
            f"Choose a new or empty output directory: {output}", "OUTPUT_EXISTS")
    interpreters = load_json(python_map) if python_map else {}
    python_map_keys = set(get_contract()["modules"]).union(extra_python_map_keys)
    require(isinstance(interpreters, dict) and set(interpreters) <= python_map_keys,
            "Python map must contain known module names")
    require(all(v is None or isinstance(v, str) and v for v in interpreters.values()), "Invalid Python executable")
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "mission_snapshot.json", mission)
    write_json(output / "run_context.json", {"run_id": run_id, "mode": mode,
                                            "schema_version": get_contract()["schema_version"]})
    available = {}
    results = []
    step_id = "external_scene_input"
    try:
        scene = Path(scene_dir).resolve() if scene_dir else ROOT / "examples" / "scene"
        scene_metadata = read_artifact(scene / "grid_metadata.json", "grid_metadata")
        for name in ("enhancement_grid", "grid_metadata", "reference_mask"):
            path = scene / get_contract()["artifacts"][name]["filename"]
            if name == "reference_mask" and not path.exists():
                continue
            available[name] = artifact_reference(path, name, scene_metadata["source_kind"], run_id, mission)
        for step_id, module_id, operation in STEPS:
            step = get_contract()["modules"][module_id]["operations"][operation]
            wanted = {**step["inputs"], **step.get("optional_inputs", {})}
            references = {alias: available[name] for alias, name in wanted.items() if name in available}
            example_name = "request_verify.json" if operation == "verify" else "request.json"
            example = load_json(ROOT / module_id / "examples" / example_name)
            request = {"schema_version": get_contract()["schema_version"], "run_id": run_id,
                       "module": module_id, "operation": operation, "mission": mission,
                       "parameters": (power_parameters if module_id == "power" else
                                      scheduling_parameters if module_id == "scheduling" and scheduling_parameters is not None
                                      else example["parameters"]),
                       "inputs": references}
            request_path = output / "requests" / f"{step_id}.json"
            write_json(request_path, request)
            result_dir = output / "steps" / step_id
            executable = interpreters.get(module_id) or sys.executable
            command = [executable, "-X", "utf8", str(ROOT / module_id / "run.py"),
                       "--mode", mode, "--input", str(request_path), "--output", str(result_dir)]
            try:
                process = subprocess.run(command, cwd=ROOT / module_id, capture_output=True,
                                         text=True, encoding="utf-8", timeout=120, shell=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise InterfaceError("MODULE_EXECUTION_FAILED", f"{step_id}: {exc}") from exc
            write_json(output / "logs" / f"{step_id}.json", {"returncode": process.returncode,
                       "stdout": process.stdout, "stderr": process.stderr})
            require(process.returncode == 0, f"{step_id} failed: {process.stderr.strip()}", "MODULE_EXECUTION_FAILED")
            result = verify_result(result_dir / "result.json", run_id, mission, mode, module_id, operation)
            require(result["parameters_sha256"] == canonical_hash(request["parameters"]),
                    "Module changed the requested parameter configuration", "PARAMETERS_MISMATCH")
            results.append({"step": step_id, "module": module_id, "operation": operation,
                            "result": (result_dir / "result.json").relative_to(output).as_posix()})
            for name, reference in result["artifacts"].items():
                available[name] = artifact_reference(result_dir / reference["path"], name,
                                                      reference["source_kind"], run_id, mission)
        combined = {name: read_artifact(reference["path"], name) for name, reference in available.items()}
        validate_relations(request, combined)
        assessment = combined["power_assessment"]
        requires_replan = assessment["requires_replan"] or assessment["feasible"] is False
        integration = {"schema_version": get_contract()["schema_version"], "run_id": run_id,
                       "mode": mode, "integration_status": "passed", "scientific_status": "not_assessed",
                       "schedule_status": "needs_replan" if requires_replan else
                                          "not_assessed" if assessment["feasible"] is None else "power_check_passed",
                       "mission_sha256": canonical_hash(mission), "contract_sha256": contract_hash(),
                       "power_parameters_sha256": canonical_hash(power_parameters),
                       "power_generation_assumption": power_parameters["solar_pointing_model"],
                       "attitude_power_coupling": power_parameters["attitude_power_coupling"],
                       "steps": results,
                       "note": "Interface wiring passed. Fixture values are not simulation or sensor performance results."
                               if mode == "fixture" else "Interface passed; domain scientific validation remains separate."}
        write_json(output / "integration_result.json", integration)
        return integration
    except InterfaceError as exc:
        write_json(output / "integration_failure.json", {"run_id": run_id, "mode": mode,
                   "failed_step": step_id, "code": exc.code, "message": str(exc), "completed_steps": results})
        raise


def main(argv=None, force_mode=None, *, extra_python_map_keys=()):
    parser = argparse.ArgumentParser(description=__doc__)
    if force_mode is None:
        parser.add_argument("--mode", choices=("fixture", "model"), required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mission", type=Path)
    parser.add_argument("--python-map", type=Path)
    parser.add_argument("--run-id")
    parser.add_argument("--scene-dir", type=Path, help="Prepared CSV/JSON scene; defaults to synthetic examples")
    parser.add_argument("--power-parameters", type=Path, help="Model-only power parameter JSON; defaults to power/config/model_parameters.json")
    parser.add_argument("--scheduling-parameters", type=Path,
                        help="Model-only scheduling parameter JSON; defaults to scheduling/config/model_parameters.json")
    args = parser.parse_args(argv)
    mode = force_mode or args.mode
    run_id = args.run_id or datetime.now(timezone.utc).strftime("run-%Y%m%dT%H%M%S%fZ")
    output = args.output or ROOT / "outputs" / run_id
    try:
        result = run_pipeline(output, mode, args.mission, args.python_map, run_id, args.scene_dir,
                              args.power_parameters, args.scheduling_parameters,
                              extra_python_map_keys=extra_python_map_keys)
    except InterfaceError as exc:
        print(json.dumps({"status": "error", "code": exc.code, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps({"output": str(output.resolve()), "integration_status": result["integration_status"],
                      "scientific_status": result["scientific_status"], "mode": result["mode"],
                      "steps": len(result["steps"])}, ensure_ascii=False))
    return 1 if result["schedule_status"] == "needs_replan" else 0


if __name__ == "__main__":
    sys.exit(main())
