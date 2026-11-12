"""Reproduce standalone physical ADCS inputs; never overwrite protocol fixtures.

The orbit is an exact Kepler circular solution, evaluated every 0.5 s in GCRS.
Ground coordinates use WGS84 and offline ERFA IAU2006/2000A Earth orientation.
This is a controlled dynamics benchmark, not measured satellite hardware.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import csv
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.validation import canonical_hash, contract_hash, file_hash
from src.geometry import ground_position

MU = 3.986004418e14
EARTH_A = 6378137.0
EPOCH = "2025-06-21T00:00:00Z"


def initial_phase():
    radius = EARTH_A + 700000.0
    motion = math.sqrt(MU / radius**3)
    # Closest GCRS-equatorial passage near t=180s. Earth's equator of date
    # is slightly tilted relative to GCRS; no false exact overhead claim.
    ground=ground_position(dict(latitude_deg=0,longitude_deg=0,altitude_m=0),EPOCH,180.)
    return math.atan2(ground[1],ground[0])-motion*180.


def orbit_rows(step_s=0.5, duration_s=360.0):
    radius=EARTH_A+700000.0
    motion=math.sqrt(MU/radius**3)
    phase=initial_phase()
    rows = []
    for index in range(round(duration_s / step_s) + 1):
        t = index * step_s
        angle = phase + motion * t
        c, s = math.cos(angle), math.sin(angle)
        rows.append(dict(satellite_id="sat-validation", time_s=t, frame="GCRS",
                         x_m=radius*c, y_m=radius*s, z_m=0.0,
                         vx_m_s=-radius*motion*s, vy_m_s=radius*motion*c, vz_m_s=0.0))
    return rows


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def mission(off_nadir=30):
    return dict(
        mission_id="adcs-physical-circular-700km-v3", epoch_utc=EPOCH,
        duration_s=360, position_frame="GCRS", ground_frame="ITRS",
        quaternion_convention="Hamilton wxyz active body-to-GCRS right-handed",
        satellites=[dict(satellite_id="sat-validation", mass_kg=50,
                         altitude_m=700000, inclination_deg=0, raan_deg=0,
                         argument_of_latitude_deg=math.degrees(initial_phase())%360.)],
        facilities=[dict(facility_id="target-A", name="Synthetic equatorial target A",
                         latitude_deg=0, longitude_deg=0, altitude_m=0),
                    dict(facility_id="target-B", name="Synthetic equatorial target B",
                         latitude_deg=0, longitude_deg=0.75, altitude_m=0)],
        constraints=dict(off_nadir_max_deg=off_nadir, min_sun_elevation_deg=0,
                         stare_duration_target_s=80, stare_peak_rate_target_deg_s=0.8,
                         transition_time_target_s=[15, 20], pixel_size_target_m=25),
        assumptions=dict(
            orbit="Synthetic exact two-body equatorial circular orbit; mu=3.986004418e14 m3/s2; ephemeris spacing 0.5s.",
            earth_orientation="Offline IAU2006/2000A c2t06a; TT precession/nutation, UT1 Earth rotation, bundled IERS-A xp/yp; no observed dX/dY.",
            hardware="50kg is a mission label; all inertia and wheel data are illustrative, not qualified 50kg hardware.",
            windows="Overlapping 80s windows test independent target tracking and directed costs; two complete observations are not jointly schedulable in this pass.",
            attitude="Perfect state information, rigid body, pre-acquired exact reference attitude/rate at each tracking window; no sensor or jitter validation.",
            atmosphere="No atmosphere; cloud_fraction=0 is a synthetic input. Sun metadata is conservative diagnostic input, not environmental validation."))


def window_rows(intervals, off_nadir=30):
    return [dict(window_id=f"window-{label}", satellite_id="sat-validation",
                 facility_id=f"target-{label}", start_s=start, end_s=end,
                 off_nadir_max_deg=off_nadir, sun_elevation_min_deg=0,
                 cloud_fraction=0) for label, start, end in intervals]


def parameters():
    return dict(
        configuration_status="illustrative assumptions only; no verified 50kg hardware",
        earth_rotation_model="iau2006_2000a", frame_interpolation_step_s=60.,
        inertia_diagonal_kg_m2=[2.0, 2.5, 3.0],
        wheel_axes_body=[[1/math.sqrt(3), 1/math.sqrt(3), 1/math.sqrt(3)],
                         [1/math.sqrt(3), -1/math.sqrt(3), -1/math.sqrt(3)],
                         [-1/math.sqrt(3), 1/math.sqrt(3), -1/math.sqrt(3)],
                         [-1/math.sqrt(3), -1/math.sqrt(3), 1/math.sqrt(3)]],
        wheel_inertia_kg_m2=1e-4, wheel_torque_limit_nm=0.05,
        wheel_momentum_limit_nms=0.4, wheel_speed_limit_rad_s=6000,
        initial_quaternion_wxyz=[1, 0, 0, 0], initial_body_rate_rad_s=[0, 0, 0],
        initial_wheel_momentum_nms=[0, 0, 0, 0],
        kp_nm_rad=[0.5, 0.625, 0.75], kd_nms_rad=[2.0, 2.5, 3.0], controller_mode="full_ff",
        integration_step_s=0.1, motor_efficiency=0.8,
        torque_loss_w_per_nm2=50.0, speed_loss_w_per_rad_s2=1e-7,
        pointing_tolerance_rad=0.001, rate_tolerance_rad_s=0.0005,
        settling_hold_s=2.0, transition_max_s=60.0,
        transition_sample_step_s=20.0, cost_safety_factor=1.15,
        acquisition_assumption="tracking initialized exactly on reference; acquisition from initial state is analyzed locally only")


def generate(destination: Path):
    destination = destination.resolve()
    if not destination.is_relative_to(ROOT.resolve()):
        raise ValueError("Generated cases must remain inside adcs")
    destination.mkdir(parents=True, exist_ok=True)
    write_csv(destination / "ephemeris_physical.csv", orbit_rows())
    configurations = {}
    configurations["nominal"] = (mission(), parameters(), [("A", 130, 210), ("B", 150, 230)])
    p = parameters()
    p.update(kp_nm_rad=0.6, kd_nms_rad=2.8)
    configurations["slow_gains"] = (mission(), p, [("A", 130, 210), ("B", 150, 230)])
    p = parameters()
    p.update(inertia_diagonal_kg_m2=[8, 10, 12], wheel_torque_limit_nm=0.01,
             wheel_momentum_limit_nms=0.08)
    configurations["high_inertia_weak_wheels"] = (mission(), p, [("A", 130, 210), ("B", 150, 230)])
    p = parameters()
    p.update(wheel_momentum_limit_nms=0.00002, wheel_speed_limit_rad_s=0.2)
    configurations["saturated"] = (mission(), p, [("A", 130, 210), ("B", 150, 230)])
    configurations["short_windows"] = (mission(), parameters(), [("A", 175, 177), ("B", 175, 177)])
    m = mission(60)
    m["mission_id"] = "adcs-physical-sequential-700km-v3"
    m["assumptions"]["windows"] = "Sequential diagnostic windows [100,180] and [200,280]; 60deg field-of-regard; not a baseline 30deg mission result."
    configurations["sequential"] = (m, parameters(), [("A", 100, 180), ("B", 200, 280)])
    paths = []
    for name, (m, p, intervals) in configurations.items():
        windows_path = destination / f"windows_{name}.csv"
        write_csv(windows_path, window_rows(intervals, m["constraints"]["off_nadir_max_deg"]))
        run_id = f"adcs-physical-{name}-v3"
        request = dict(schema_version="1.1.0", run_id=run_id, module="adcs",
                       operation="analyze", mission=m, parameters=p, inputs={})
        for artifact, path in (("ephemeris", destination/"ephemeris_physical.csv"),
                               ("observation_windows", windows_path)):
            request["inputs"][artifact] = dict(path=path.name, artifact_type=artifact,
                source_kind="synthetic", sha256=file_hash(path), mission_sha256=canonical_hash(m),
                contract_sha256=contract_hash(), source_run_id=run_id)
        request_path = destination / f"request_{name}.json"
        request_path.write_text(json.dumps(request, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")
        paths.append(request_path)
    manifest = dict(generator="scripts/generate_cases.py", orbit_step_s=0.5,
                    orbit_radius_m=EARTH_A+700000, mu_m3_s2=MU, epoch_utc=EPOCH,
                    source="synthetic analytic two-body solution; no downloaded data",
                    requests={path.name: file_hash(path) for path in paths})
    (destination/"generation_manifest.json").write_text(json.dumps(manifest, indent=2)+"\n", encoding="utf-8")
    return paths


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, default=ROOT/"examples/model_cases")
    args = parser.parse_args()
    for path in generate(args.destination):
        print(path.relative_to(ROOT))

