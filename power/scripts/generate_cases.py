"""Rebuild self-contained physical-orbit power cases; never alter fixtures.

Run from any directory with Python 3.11+ (standard library only). Schedules are
synthetic electrical stress cases, not predictions of facility visibility.
"""
from copy import deepcopy
import csv
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import canonical_hash, contract_hash, file_hash, get_contract, load_json

OUT = ROOT / "examples" / "model_cases"
MU_M3_S2 = 3.986004418e14
EARTH_RADIUS_M = 6_378_137.0
ALTITUDE_M = 500_000.0
RADIUS_M = EARTH_RADIUS_M + ALTITUDE_M
PERIOD_S = 2 * math.pi * math.sqrt(RADIUS_M ** 3 / MU_M3_S2)
SAT = "sat-model-A"
FAC = "synthetic-electrical-target"


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def write_csv(path, artifact, rows):
    columns = get_contract()["artifacts"][artifact]["columns"]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(columns))
        writer.writeheader()
        writer.writerows(rows)


def ephemeris(duration):
    """Analytic point-mass circular solution in a GCRS-oriented inertial frame."""
    times = [float(t) for t in range(0, math.ceil(duration), 30) if t < duration]
    times.append(float(duration))
    inclination = math.radians(40.0)
    rate = math.sqrt(MU_M3_S2 / RADIUS_M ** 3)
    for time in times:
        angle = rate * time
        ca, sa = math.cos(angle), math.sin(angle)
        ci, si = math.cos(inclination), math.sin(inclination)
        yield dict(satellite_id=SAT, time_s=time, frame="GCRS",
                   x_m=RADIUS_M * ca, y_m=RADIUS_M * sa * ci, z_m=RADIUS_M * sa * si,
                   vx_m_s=-RADIUS_M * rate * sa,
                   vy_m_s=RADIUS_M * rate * ca * ci,
                   vz_m_s=RADIUS_M * rate * ca * si)


def mission(duration, suffix):
    value = deepcopy(load_json(ROOT / "examples" / "request.json")["mission"])
    value["mission_id"] = "power-two-body-" + suffix
    value["duration_s"] = duration
    value["satellites"] = [dict(satellite_id=SAT, mass_kg=50, altitude_m=ALTITUDE_M,
                                inclination_deg=40, raan_deg=0, argument_of_latitude_deg=0)]
    value["facilities"] = [dict(facility_id=FAC, name="합성 전기부하 표적 (실제 가시성 미검증)",
                               latitude_deg=36, longitude_deg=127, altitude_m=0)]
    value["assumptions"] = {
        "orbit": "Analytic 500 km circular two-body orbit, mu=3.986004418e14 m3/s2, spherical equatorial Earth radius 6378137 m; no J2, drag or orbit control.",
        "ephemeris": "Independent analytic position and velocity at 30 s spacing and an exact endpoint; covers the complete mission; no fixture extrapolation.",
        "schedules": "Synthetic electrical stress schedules only; visibility, Sun elevation, cloud, tracking feasibility and image science are not independently established.",
        "hardware": "Assumed panel, battery, efficiencies and mode loads; no selected or qualified hardware.",
    }
    return value


def parameters(duration):
    comm = []
    index = 0
    while index * PERIOD_S + 3600 < duration:
        start = index * PERIOD_S + 3600
        comm.append(dict(satellite_id=SAT, start_s=start, end_s=min(start + 600, duration)))
        index += 1
    return {
        "configuration_status": "Synthetic engineering assumptions; not verified or selected hardware",
        "panel_area_m2": 0.24, "panel_efficiency": 0.28,
        "panel_degradation_factor": 0.85, "power_conversion_efficiency": 0.92,
        "solar_constant_w_m2": 1361,
        "battery_capacity_wh": 120, "initial_soc_fraction": 0.8,
        "charge_efficiency": 0.9, "discharge_efficiency": 0.9,
        "minimum_soc_fraction": 0.3, "maximum_soc_fraction": 0.95,
        "baseline_load_w": 25,
        "imaging_incremental_w": {"inspection": 35, "quantification": 55},
        "communication_incremental_w": 20, "communication_events": comm,
        "initial_acquisition_energy_wh": 0.1, "initial_acquisition_duration_s": 15,
        "integration_step_s": 20, "eclipse_search_step_s": 10, "ephemeris_max_gap_s": 120,
        "solar_pointing_model": "ideal_sun_tracking", "attitude_power_coupling": "not_modelled",
        "maneuver_energy_basis": "incremental_bus_wh_above_baseline",
        "usable_energy_basis": "deliverable_bus_wh_above_soc_floor",
    }


def schedules(duration):
    enough, shortage, windows = [], [], []
    index = 0
    while index * PERIOD_S + 180 < duration:
        orbit_start = index * PERIOD_S
        definitions = [("sufficient", "inspection", orbit_start + 100, orbit_start + 180)]
        for part, offset in enumerate((100, 1650)):
            start = orbit_start + offset
            if start + 1500 <= duration:
                definitions.append((f"shortage-{part}", "quantification", start, start + 1500))
        for kind, mode, start, end in definitions:
            ident = f"physical-{index:02d}-{kind}"
            row = dict(observation_id="obs-" + ident, satellite_id=SAT, facility_id=FAC,
                       window_id="win-" + ident, start_s=start, end_s=end, mode=mode, priority_score=1)
            (enough if kind == "sufficient" else shortage).append(row)
            windows.append(dict(window_id=row["window_id"], satellite_id=SAT, facility_id=FAC,
                                start_s=start, end_s=end, off_nadir_max_deg=30,
                                sun_elevation_min_deg=30, cloud_fraction=0))
        index += 1
    return enough, shortage, windows


def transitions(*schedules):
    values = []
    for schedule in schedules:
        for first, second in zip(schedule, schedule[1:]):
            values.append(dict(transition_id=f"tr-{first['window_id']}-to-{second['window_id']}",
                               satellite_id=SAT, from_window_id=first["window_id"],
                               to_window_id=second["window_id"], reference_time_s=second["start_s"] - 10,
                               duration_s=20, energy_wh=0.3,
                               peak_torque_nm=0.01, peak_momentum_nms=0.03))
    return values


def generate(duration, suffix, run_id, include_shortage=True):
    sub = OUT / suffix
    sub.mkdir(parents=True, exist_ok=True)
    enough, shortage, windows = schedules(duration)
    artifacts = {
        "ephemeris": list(ephemeris(duration)),
        "observation_windows": windows,
        "maneuver_estimates": transitions(enough, shortage),
    }
    for artifact, rows in artifacts.items():
        write_csv(sub / (artifact + ".csv"), artifact, rows)
    write_csv(sub / "schedule_sufficient.csv", "observation_schedule", enough)
    write_csv(sub / "schedule_shortage.csv", "observation_schedule", shortage)
    base = dict(schema_version="1.1.0", run_id=run_id, module="power",
                mission=mission(duration, suffix), parameters=parameters(duration))
    mission_digest = canonical_hash(base["mission"])
    contract_digest = contract_hash()
    filenames = []
    for operation, scenario in [("budget", "baseline"), ("verify", "sufficient"),
                                *([("verify", "shortage")] if include_shortage else [])]:
        request = deepcopy(base)
        request["operation"] = operation
        request["inputs"] = {}
        names = ["ephemeris"] if operation == "budget" else ["ephemeris", "observation_windows", "maneuver_estimates", "observation_schedule"]
        for artifact in names:
            filename = "schedule_" + scenario + ".csv" if artifact == "observation_schedule" else artifact + ".csv"
            path = sub / filename
            request["inputs"][artifact] = dict(path=path.relative_to(OUT).as_posix(),
                                                artifact_type=artifact, source_kind="synthetic",
                                                sha256=file_hash(path), mission_sha256=mission_digest,
                                                contract_sha256=contract_digest, source_run_id=run_id)
        target = OUT / f"request_{suffix}_{operation}_{scenario}.json"
        write_json(target, request)
        load_inputs(request, target)
        filenames.append(target.name)
    return dict(duration_s=duration, ephemeris_rows=len(artifacts["ephemeris"]),
                sufficient_observations=len(enough), shortage_observations=len(shortage), requests=filenames,
                mission_sha256=mission_digest, parameters_sha256=canonical_hash(base["parameters"]))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    metadata = {
        "generator": "scripts/generate_cases.py", "earth_radius_m": EARTH_RADIUS_M,
        "mu_m3_s2": MU_M3_S2, "radius_m": RADIUS_M, "orbital_period_s": PERIOD_S,
        "sampling_interval_s": 30,
        "day": generate(86400, "24h", "power-physical-v1"),
        "orbit": generate(PERIOD_S, "one_orbit", "power-physical-one-orbit-v1", include_shortage=False),
    }
    write_json(OUT / "case_metadata.json", metadata)
    print(json.dumps(metadata, indent=2))


if __name__ == "__main__":
    main()
