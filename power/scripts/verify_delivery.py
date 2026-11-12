"""Read-only verification of preserved sources, requests and runner artifacts."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import (canonical_hash, contract_hash, file_hash, get_contract,
                                   load_json, read_artifact, validate_json)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, default=ROOT / "docs/cli_runs.json")
    args = parser.parse_args()
    protected = load_json(ROOT / "docs/protected_files_before.json")
    for row in protected:
        assert file_hash(ROOT / row["path"]).lower() == row["sha256"].lower(), row["path"]
    requests = [*sorted((ROOT / "examples/model_cases").glob("request_*.json")),
                *sorted((ROOT / "examples/proposal_cases").glob("request_*.json"))]
    for path in requests:
        load_inputs(load_json(path), path)
    try:
        from jsonschema import Draft202012Validator
    except ImportError:
        Draft202012Validator = None
    groups, artifacts, manifests = {}, 0, 0
    for path in load_json(args.runs):
        manifest_path = ROOT / path
        result = load_json(manifest_path)
        validate_json(result, "result.schema.json")
        assert result["contract_sha256"] == contract_hash()
        assert result["parameters_sha256"] == canonical_hash(result["parameters"])
        assert result["validation"] == dict(interface="passed", science="not_assessed")
        if Draft202012Validator:
            Draft202012Validator(load_json(ROOT / "_interface/schemas/result.schema.json")).validate(result)
        for descriptor in result["artifacts"].values():
            target = manifest_path.parent / descriptor["path"]
            assert file_hash(target) == descriptor["sha256"]
            data = read_artifact(target, descriptor["artifact_type"])
            if Draft202012Validator:
                schema_name = get_contract()["artifacts"][descriptor["artifact_type"]]["schema_file"]
                Draft202012Validator(load_json(ROOT / "_interface/schemas" / schema_name)).validate(data)
            artifacts += 1
        if result["mode"] == "model":
            group = groups.setdefault(result["run_id"], set())
            group.add((result["mission_sha256"], result["parameters_sha256"]))
        manifests += 1
    assert all(len(values) == 1 for values in groups.values()), "Budget/verify configuration mismatch"
    print(json.dumps(dict(protected_files=len(protected), requests=len(requests),
        manifests=manifests, artifacts=artifacts, parameter_pairs=len(groups),
        independent_jsonschema=Draft202012Validator is not None, status="passed"), indent=2))


if __name__ == "__main__":
    main()
