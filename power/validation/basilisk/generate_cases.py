"""Create portable, separate inputs for the native Basilisk validation suite.

No original model/request/fixture is changed. The comparison cases explicitly
use unit charge/discharge efficiencies; the native-efficiency and below-reserve
cases keep their unsupported policies and must be reported not_run externally.
The independent attitude trace is an experiment, not ADCS output or validation.
"""
from copy import deepcopy
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
CRITERIA_SHA256 = "dcc8e81f91cea58c7c13eb65f5263273dace6c7bc0c6e15e642765cebd2ba3fe"
TEMPLATE = ROOT / "examples/model_cases/request_one_orbit_verify_sufficient.json"


def relative(path, base):
    return os.path.relpath(Path(path).resolve(), Path(base).resolve()).replace("\\", "/")


def write_new(path, data):
    """Idempotent generation: never replace differing existing evidence."""
    if isinstance(data, str):
        raw = data.encode("utf-8")
    else:
        raw = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if path.exists():
        if path.read_bytes() != raw:
            raise FileExistsError(f"Refusing to change existing validation input: {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


def model_pair(template, scenario):
    """Create a matched 1.1.0 budget/verify pair without copied fixture outputs."""
    source = deepcopy(template)
    source["run_id"] = f"power-basilisk-{scenario}-v1"
    source["mission"]["mission_id"] = f"power-basilisk-{scenario}-v1"
    source["mission"]["assumptions"]["external_validation"] = (
        "Separate native Basilisk comparison input. Original hardware, orbit and load assumptions remain synthetic. "
        "Common comparisons explicitly set both battery efficiencies to one. Basilisk finite-Sun eclipse and "
        "the unchanged project point-Sun eclipse have a declared physical difference; neither is flight certification."
    )
    p = source["parameters"]
    p["charge_efficiency"] = p["discharge_efficiency"] = 1.0
    p["configuration_status"] = "External common-policy comparison; assumed hardware, unit battery efficiencies, no flight qualification"
    if scenario == "eclipse_load":
        p["communication_incremental_w"] = 80.0
        p["communication_events"] = [dict(satellite_id="sat-model-A", start_s=100, end_s=400)]
        source["mission"]["assumptions"]["extra_load"] = (
            "Synthetic additional 80 W bus load over [100,400) s in the initial eclipse. "
            "It uses the existing communication-event mechanism; no real radio specification is implied."
        )
    if scenario == "capacity_shortage":
        p["battery_capacity_wh"] = 20.0
    if scenario == "initial_low_soc":
        p["initial_soc_fraction"] = 0.31
    if scenario == "initial_below_floor":
        p["initial_soc_fraction"] = 0.2
        source["mission"]["assumptions"]["unsupported_external_mapping"] = (
            "Initial SOC 0.2 is below floor 0.3. Preserve the project result; native reserve-window comparison "
            "must report not_run instead of raising initial energy to the reserve."
        )
    if scenario == "native_efficiency":
        p["charge_efficiency"] = p["discharge_efficiency"] = 0.9
        p["configuration_status"] = "Native project eta=0.9 retained for loss diagnostics; unsupported by unmodified native SimpleBattery equivalence; assumed hardware only"
        source["mission"]["assumptions"]["unsupported_external_policy"] = (
            "Preserve native project eta=0.9 losses as diagnostics. Unmodified Basilisk SimpleBattery has no "
            "matching charge/discharge efficiency and must not be labelled equivalent; external comparison not_run."
        )
    files = {}
    for operation in ("budget", "verify"):
        request = deepcopy(source)
        request["operation"] = operation
        request["inputs"] = {}
        target = CASES / "models" / f"{scenario}_{operation}.json"
        artifact_names = ("ephemeris",) if operation == "budget" else tuple(template["inputs"])
        for name in artifact_names:
            original = template["inputs"][name]
            artifact = (TEMPLATE.parent / original["path"]).resolve()
            if scenario == "imaging_maneuver_concentrated" and name == "observation_schedule":
                artifact = ROOT / "examples/model_cases/one_orbit/schedule_shortage.csv"
            request["inputs"][name] = dict(path=relative(artifact, target.parent),
                artifact_type=name, source_kind="synthetic", sha256=file_hash(artifact),
                mission_sha256=canonical_hash(request["mission"]), contract_sha256=contract_hash(),
                source_run_id=request["run_id"])
        write_new(target, request)
        load_inputs(request, target)
        files[operation] = target
    assert load_json(files["budget"])["parameters"] == load_json(files["verify"])["parameters"]
    return files


def wrapper(case_id, model_path, step_s=2, **extra):
    request = load_json(model_path)
    value = dict(validation_schema_version="1.0", module="power", run_id=request["run_id"],
        case_id=case_id, model_request_path=relative(model_path, CASES),
        criteria_path="../criteria.json", criteria_sha256=CRITERIA_SHA256,
        satellite_id="sat-model-A", step_s=step_s, battery_mapping="reserve_window",
        attitude_mode="ideal", eclipse_model="finite_sun")
    value.update(extra)
    target = CASES / f"{case_id}.json"
    write_new(target, value)
    return target.name


def attitude_trace(model_path):
    """Independent body-z rotation from 0 to 45 degrees over the full orbit."""
    request = load_json(model_path)
    duration = request["mission"]["duration_s"]
    rate = math.radians(45) / duration
    times = [float(t) for t in range(0, math.ceil(duration), 30) if t < duration] + [duration]
    buffer = io.StringIO(newline="")
    fields = ("time_s", "q_w", "q_x", "q_y", "q_z", "omega_x_rad_s", "omega_y_rad_s", "omega_z_rad_s")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for t in times:
        half = rate*t/2
        writer.writerow(dict(time_s=t, q_w=math.cos(half), q_x=0, q_y=0, q_z=math.sin(half),
                             omega_x_rad_s=0, omega_y_rad_s=0, omega_z_rad_s=rate))
    trace_path = CASES / "attitude_independent.csv"
    write_new(trace_path, buffer.getvalue())
    metadata_path = CASES / "attitude_independent.metadata.json"
    metadata = dict(schema_version="1.0", epoch_utc=request["mission"]["epoch_utc"],
        satellite_id="sat-model-A", quaternion_convention="Hamilton_wxyz_body_to_GCRS",
        time_unit="s", angular_rate_unit="rad/s", attitude_trace_sha256=file_hash(trace_path),
        input_hashes=dict(model_request_sha256=file_hash(model_path)),
        source_kind="independent_synthetic_not_ADCS",
        description="Analytic constant body-z rate from identity to 45 degrees over one orbit; not an ADCS solver output, not a pointing-performance verification.",
        reference_axes="Right handed; active body-to-GCRS quaternion; omega is body components in rad/s; body/inertial z coincide for this experiment.",
        coverage_start_s=0, coverage_end_s=duration, sampling_interval_s=30, samples=len(times))
    write_new(metadata_path, metadata)
    return dict(attitude_mode="trace", panel_normal_body=[1.0, 0.0, 0.0],
        attitude_trace_path=relative(trace_path, CASES), attitude_metadata_path=relative(metadata_path, CASES),
        attitude_trace_sha256=file_hash(trace_path), attitude_metadata_sha256=file_hash(metadata_path))


def main():
    actual_criteria = file_hash(HERE / "criteria.json")
    if actual_criteria != CRITERIA_SHA256:
        raise ValueError("Predeclared criteria hash changed; do not generate against altered criteria")
    template = load_json(TEMPLATE)
    scenarios = ("normal", "eclipse_load", "imaging_maneuver_concentrated", "capacity_shortage",
                 "initial_low_soc", "initial_below_floor", "native_efficiency")
    pairs = {name: model_pair(template, name) for name in scenarios}
    names = [wrapper("normal_budget", pairs["normal"]["budget"]),
             wrapper("normal_verify", pairs["normal"]["verify"])]
    for name in scenarios[1:]:
        extra = {}
        if name == "initial_below_floor":
            extra.update(expected_status="not_run", expected_reason="Initial energy below SOC floor cannot be represented by reserve_window; never fabricate reserve energy.")
        if name == "native_efficiency":
            extra.update(expected_status="not_run", expected_reason="Unmodified native SimpleBattery supports eta=1 common policy, not the project's eta=0.9 efficiency losses.")
        names.append(wrapper(name, pairs[name]["verify"], **extra))
    names.append(wrapper("attitude_independent", pairs["normal"]["verify"], **attitude_trace(pairs["normal"]["verify"])))
    for prefix, scenario in (("normal", "normal"), ("shortage", "capacity_shortage")):
        for step in (4, 1):
            names.append(wrapper(f"{prefix}_step{step}", pairs[scenario]["verify"], step_s=step))
    suite = dict(validation_schema_version="1.0", module="power", run_id="power-basilisk-suite-v1",
                 case_id="suite", cases=names, criteria_path="../criteria.json", criteria_sha256=CRITERIA_SHA256)
    write_new(CASES / "suite.json", suite)
    metadata = dict(validation_schema_version="1.0", generator="validation/basilisk/generate_cases.py",
        criteria_sha256=CRITERIA_SHA256, original_template_sha256=file_hash(TEMPLATE),
        suite="suite.json", wrapper_cases=len(names), model_request_pairs=len(pairs),
        pairs={name: dict(paths={op:relative(path, CASES) for op,path in files.items()},
                          parameters_sha256=canonical_hash(load_json(files["verify"])["parameters"]))
               for name,files in pairs.items()},
        wrapper_sha256={name:file_hash(CASES/name) for name in names},
        expected_not_run_cases=["initial_below_floor", "native_efficiency"],
        status="Inputs generated and contract-checked only; not evidence that an external runtime ran or passed.")
    write_new(CASES / "case_metadata.json", metadata)
    print(json.dumps(metadata, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
