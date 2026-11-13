"""File fingerprints and contract request helpers for external adapters."""
from copy import deepcopy
import importlib.metadata
import os
from pathlib import Path
import platform

from _interface.runtime import load_inputs, write_artifact, write_json
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json

ROOT = Path(__file__).resolve().parents[1]


def versions():
    result = {"python": platform.python_version(), "platform": platform.platform()}
    for name in ("numpy", "rasterio", "xarray", "scipy", "h5netcdf", "jsonschema"):
        try:
            result[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            result[name] = None
    return result


def inside_output(path):
    path = Path(path).resolve()
    if not path.is_relative_to(ROOT) or path == ROOT:
        raise ValueError("External-validation writes must stay inside methane")
    return path


def reference(path, base, source, role="artifact"):
    path, base = Path(path).resolve(), Path(base).resolve()
    return {"path": Path(os.path.relpath(path, base)).as_posix(), "sha256": file_hash(path),
            "source": str(source)+"; role="+role}


def clone_request(source, destination, parameters, run_id):
    """Retain mission/IDs, freeze parameters, and refresh every provenance field."""
    source, destination = Path(source).resolve(), inside_output(destination)
    original = load_json(source)
    load_inputs(original, source)
    request = deepcopy(original)
    request["parameters"] = deepcopy(parameters)
    request["run_id"] = run_id
    for item in request["inputs"].values():
        path = (source.parent/item["path"]).resolve()
        item.update(path=Path(os.path.relpath(path, destination.parent)).as_posix(),
                    sha256=file_hash(path), mission_sha256=canonical_hash(request["mission"]),
                    contract_sha256=contract_hash(), source_run_id=run_id)
    write_json(destination, request)
    load_inputs(request, destination)
    return destination


def write_case(folder, template, artifacts, parameters, run_id):
    """Build a standalone contract case without changing the detector interface."""
    folder = inside_output(folder)
    folder.mkdir(parents=True, exist_ok=False)
    request = {key: deepcopy(template[key]) for key in ("schema_version", "module", "operation", "mission")}
    request.update(run_id=run_id, parameters=deepcopy(parameters), inputs={})
    for kind, data in artifacts.items():
        path = folder/(kind+(".json" if isinstance(data, dict) else ".csv"))
        write_artifact(path, kind, data)
        request["inputs"][kind] = dict(path=path.name, artifact_type=kind,
            source_kind=artifacts["grid_metadata"]["source_kind"], sha256=file_hash(path),
            mission_sha256=canonical_hash(request["mission"]), contract_sha256=contract_hash(), source_run_id=run_id)
    path = folder/"request.json"
    write_json(path, request)
    load_inputs(request, path)
    return path
