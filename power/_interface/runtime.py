"""Run a domain adapter with validated inputs and a reproducible manifest."""

import csv
import json
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from .validation import (canonical_hash, contract_hash, file_hash, get_contract,
                         load_json, read_artifact, require, validate_artifact, validate_json)
from .semantics import validate_relations
from .power_policy import validate_power_parameters


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def write_artifact(path, artifact_type, data):
    validate_artifact(data, artifact_type)
    path = Path(path)
    descriptor = get_contract()["artifacts"][artifact_type]
    if descriptor["format"] == "json":
        write_json(path, data)
    else:
        with path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(descriptor["columns"]))
            writer.writeheader()
            for row in data:
                writer.writerow({k: str(v).lower() if isinstance(v, bool) else v for k, v in row.items()})


def load_inputs(request, input_path):
    contract = get_contract()
    require(isinstance(request, dict), "Request must be an object")
    require(request.get("schema_version") == contract["schema_version"], "Unsupported interface version", "VERSION_MISMATCH")
    validate_json(request, "request.schema.json")
    if request["module"] == "power":
        validate_power_parameters(request["parameters"])
        validate_json(request["parameters"], "power_parameters.schema.json")
    operations = contract["modules"][request["module"]]["operations"]
    require(request["operation"] in operations, "Unsupported module operation")
    specification = operations[request["operation"]]
    declared = {**specification["inputs"], **specification.get("optional_inputs", {})}
    require(set(specification["inputs"]) <= set(request["inputs"]) <= set(declared),
            f"Required inputs: {list(specification['inputs'])}; allowed: {list(declared)}")
    validate_relations(request, {})
    mission_hash = canonical_hash(request["mission"])
    datasets, provenance = {}, []
    for name in request["inputs"]:
        artifact_type = declared[name]
        reference = request["inputs"][name]
        require(reference["artifact_type"] == artifact_type, f"Incorrect artifact type for {name}")
        path = (Path(input_path).resolve().parent / reference["path"]).resolve()
        digest = file_hash(path)
        if "sha256" in reference:
            require(digest == reference["sha256"], f"Input hash mismatch for {name}", "INPUT_HASH_MISMATCH")
        if "mission_sha256" in reference:
            require(reference["mission_sha256"] == mission_hash, f"Mission mismatch for {name}", "MISSION_MISMATCH")
        if "source_run_id" in reference:
            require(reference["source_run_id"] == request["run_id"], f"Run mismatch for {name}", "RUN_MISMATCH")
        if "contract_sha256" in reference:
            require(reference["contract_sha256"] == contract_hash(), f"Contract mismatch for {name}", "CONTRACT_MISMATCH")
        datasets[artifact_type] = read_artifact(path, artifact_type)
        provenance.append({"name": name, "artifact_type": artifact_type, "path": str(path),
                           "sha256": digest, "source_kind": reference["source_kind"]})
    validate_relations(request, datasets)
    return specification, datasets, provenance


def run_module(module_id, module_root, input_path, output_path, mode, model):
    module_root, input_path, output_path = map(lambda p: Path(p).resolve(), (module_root, input_path, output_path))
    request = load_json(input_path)
    require(isinstance(request, dict), "Request must be an object")
    require(request.get("module") == module_id, "Request was sent to the wrong module", "MODULE_MISMATCH")
    specification, inputs, provenance = load_inputs(request, input_path)
    parameters_snapshot = deepcopy(request["parameters"])
    parameters_digest = canonical_hash(parameters_snapshot)
    require(not output_path.exists() or (output_path.is_dir() and not any(output_path.iterdir())),
            f"Choose a new or empty output directory: {output_path}", "OUTPUT_EXISTS")
    if mode == "fixture":
        outputs = {name: read_artifact(module_root / "examples" / "fixtures" / request["operation"] /
                                       get_contract()["artifacts"][name]["filename"], name)
                   for name in specification["outputs"]}
    else:
        outputs = model(request, inputs)
    require(isinstance(outputs, dict) and set(outputs) == set(specification["outputs"]),
            "Model outputs differ from the declared contract")
    for artifact_type, data in outputs.items():
        validate_artifact(data, artifact_type)
    combined = {**inputs, **outputs}
    validate_relations(request, combined)
    # A fixture never makes a physical feasibility decision, even if a fixture file was edited.
    if mode == "fixture" and "power_assessment" in outputs:
        require(outputs["power_assessment"]["feasible"] is None,
                "A fixture must not claim power feasibility")
    if mode == "fixture" and "detection_summary" in outputs:
        require(all(value is None for value in outputs["detection_summary"]["metrics"].values()),
                "A fixture must not claim scientific detection metrics")
    output_path.mkdir(parents=True, exist_ok=True)
    artifacts = {}
    for name, data in outputs.items():
        descriptor = get_contract()["artifacts"][name]
        target = output_path / descriptor["filename"]
        write_artifact(target, name, data)
        artifacts[name] = {"path": target.name, "artifact_type": name, "sha256": file_hash(target),
                           "source_kind": "fixture" if mode == "fixture" else "derived"}
    manifest = {
        "schema_version": request["schema_version"], "run_id": request["run_id"],
        "module": module_id, "operation": request["operation"], "mode": mode,
        "status": "completed", "implementation_status": "scaffold" if mode == "fixture" else "implemented",
        "validation": {"interface": "passed", "science": "not_assessed"},
        "created_at_utc": utc_now(), "mission_sha256": canonical_hash(request["mission"]),
        "contract_sha256": contract_hash(), "inputs": provenance, "artifacts": artifacts,
        "parameters": parameters_snapshot, "parameters_sha256": parameters_digest,
        "summary": "Static interface example; not a simulation result." if mode == "fixture"
                   else "Model executed; scientific validity requires separate evidence.",
    }
    validate_json(manifest, "result.schema.json")
    write_json(output_path / "result.json", manifest)
    return manifest
