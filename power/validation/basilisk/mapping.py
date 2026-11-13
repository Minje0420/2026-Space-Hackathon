"""Validate external-case inputs without changing the 1.1.0 request/model."""
import csv
import math
import re
from pathlib import Path

from _interface.runtime import load_inputs
from _interface.validation import canonical_hash, file_hash, load_json
from src import model

TRACE_COLUMNS = ["time_s", "q_w", "q_x", "q_y", "q_z", "omega_x_rad_s", "omega_y_rad_s", "omega_z_rad_s"]


def read_attitude(spec, input_path, request, satellite_id):
    base = Path(input_path).resolve().parent
    path = (base / spec["attitude_trace_path"]).resolve()
    metadata_path = (base / spec["attitude_metadata_path"]).resolve()
    if file_hash(path) != spec.get("attitude_trace_sha256") or file_hash(metadata_path) != spec.get("attitude_metadata_sha256"):
        raise ValueError("Attitude file or metadata hash mismatch")
    metadata = load_json(metadata_path)
    expected = dict(schema_version="1.0", epoch_utc=request["mission"]["epoch_utc"], satellite_id=satellite_id,
                    quaternion_convention="Hamilton_wxyz_body_to_GCRS", time_unit="s", angular_rate_unit="rad/s")
    if any(metadata.get(k) != value for k, value in expected.items()):
        raise ValueError("Attitude metadata convention/epoch/satellite/units mismatch")
    if metadata.get("attitude_trace_sha256") != file_hash(path):
        raise ValueError("Attitude metadata must identify the trace hash")
    hashes = metadata.get("input_hashes", {})
    model_request_path = (base / spec["model_request_path"]).resolve()
    if not isinstance(hashes, dict) or not hashes or not all(isinstance(v, str) and re.fullmatch(r"[0-9a-fA-F]{64}", v) for v in hashes.values()):
        raise ValueError("Attitude metadata needs valid source input SHA256 values")
    # An ADCS producer need not know the later power-request JSON. It can bind
    # its trace to the common ephemeris or mission instead. Check every supplied
    # recognized binding and require at least one; retain other source hashes.
    ephemeris_digest = file_hash(model_request_path.parent / request["inputs"]["ephemeris"]["path"])
    bindings = dict(model_request_sha256=file_hash(model_request_path),
                    ephemeris_sha256=ephemeris_digest, ephemeris=ephemeris_digest,
                    mission_sha256=canonical_hash(request["mission"]), mission=canonical_hash(request["mission"]))
    matched = [key for key in bindings if key in hashes]
    if not matched or any(hashes[key].lower() != bindings[key].lower() for key in matched):
        raise ValueError("Attitude source model_request/ephemeris/mission hash binding mismatch")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != TRACE_COLUMNS:
            raise ValueError("Attitude CSV columns/order differ from the declared external trace")
        samples = [{k: float(row[k]) for k in TRACE_COLUMNS} for row in reader]
    times = [r["time_s"] for r in samples]
    duration = request["mission"]["duration_s"]
    if len(samples) < 2 or times[0] != 0 or times[-1] != duration or any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("Attitude must strictly increase and cover exactly the mission interval")
    for row in samples:
        if not all(math.isfinite(v) for v in row.values()):
            raise ValueError("Nonfinite attitude sample")
        norm = math.sqrt(sum(row[k]**2 for k in ("q_w", "q_x", "q_y", "q_z")))
        if abs(norm-1) > 1e-6:
            raise ValueError("Attitude quaternion norm is invalid")
    return samples, dict(attitude_trace=file_hash(path), attitude_metadata=file_hash(metadata_path)), metadata


def prepare_context(spec, input_path):
    if spec.get("validation_schema_version") != "1.0" or spec.get("module") != "power":
        raise ValueError("External validation requires schema 1.0 and module power")
    if not all(isinstance(spec.get(k), str) and spec[k] for k in ("run_id", "case_id", "model_request_path", "satellite_id")):
        raise ValueError("External validation needs run_id, case_id, model_request_path and satellite_id")
    base = Path(input_path).resolve().parent
    request_path = (base / spec["model_request_path"]).resolve()
    request = load_json(request_path)
    _, inputs, provenance = load_inputs(request, request_path)
    if request["module"] != "power" or request["run_id"] != spec["run_id"]:
        raise ValueError("External case and model request run/module identifiers mismatch")
    sat = spec["satellite_id"]
    if sat not in {s["satellite_id"] for s in request["mission"]["satellites"]}:
        raise ValueError("Unknown external validation satellite_id")
    step = spec.get("step_s", 2)
    if isinstance(step, bool) or not isinstance(step, (int, float)) or not math.isfinite(step) or step <= 0:
        raise ValueError("External step_s must be finite and positive")
    criteria_path = (base / spec["criteria_path"]).resolve()
    criteria_digest = file_hash(criteria_path)
    if criteria_digest != spec.get("criteria_sha256"):
        raise ValueError("Predeclared criteria SHA256 mismatch")
    criteria = load_json(criteria_path)
    if criteria.get("criteria_schema_version") != "1.0" or not criteria.get("frozen_before_main_runs"):
        raise ValueError("Criteria must be explicitly fixed before the main tests")
    p = model._config(request["parameters"])
    ephemeris = model.Ephemeris([r for r in inputs["ephemeris"] if r["satellite_id"] == sat],
                               request["mission"]["duration_s"], p["ephemeris_max_gap_s"])
    events = model._events(request, inputs, p, sat)
    mesh_config = dict(p, integration_step_s=float(step), eclipse_search_step_s=float(step))
    # Shared event times and input geometry are valid controlled forcing. No
    # reference generation/SOC is sent to the external modules.
    mesh = model._mesh(ephemeris, request["mission"]["epoch_utc"], request["mission"]["duration_s"], events, mesh_config)
    context = dict(request=request, inputs=inputs, satellite_id=sat, step_s=float(step), criteria=criteria,
                   events=events, mesh=mesh, battery_mapping=spec.get("battery_mapping", "reserve_window"),
                   eclipse_model=spec.get("eclipse_model", "finite_sun"), attitude_mode=spec.get("attitude_mode", "ideal"))
    hashes = dict(validation_request=file_hash(input_path), model_request=file_hash(request_path), criteria=criteria_digest,
                  parameters=canonical_hash(request["parameters"]), mission=canonical_hash(request["mission"]))
    hashes.update({"input_"+r["name"]: r["sha256"] for r in provenance})
    if context["attitude_mode"] == "trace":
        samples, trace_hashes, metadata = read_attitude(spec, input_path, request, sat)
        context["attitude_samples"] = samples
        context["panel_normal_body"] = spec.get("panel_normal_body", [1, 0, 0])
        normal = context["panel_normal_body"]
        if len(normal) != 3 or not all(isinstance(v, (int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in normal) or abs(sum(v*v for v in normal)-1) > 1e-6:
            raise ValueError("Panel body normal must be a finite unit vector")
        hashes.update(trace_hashes)
        context["attitude_source"] = metadata.get("source_kind", "explicit_file_not_certified_ADCS")
    elif context["attitude_mode"] != "ideal":
        raise ValueError("Unknown attitude_mode")
    return context, hashes
