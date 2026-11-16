"""Frame-to-frame line-of-sight registration and exposure smear for 3-frame staring.

Uses the MEKF closed loop of scripts.run_mekf_study (gyro + 2 star trackers ->
MEKF -> existing controller -> rigid body + 4 wheels) on a design run, and
reports, in detector pixels (angular IFOV = pixel / altitude, 25 m / 500 km):

* LOS shift between two frames separated by dt: |e(t+dt) - e(t)|, where e is
  the boresight tilt of the true attitude in the reference (target) frame.
* Image rotation error about the boresight between frames, as displacement at
  the frame edge (half-width = half FOV / pixel).
* Planned image rotation of the free-roll reference relative to ground north
  (deterministic, known from the attitude history, correctable in processing).
* Exposure smear rate (LOS drift + roll drift at frame edge), and the exposure
  time that keeps smear below the proposal's 0.2 pixel.

Sources modelled: gyro ARW/bias, star tracker noise and sun outages, control
loop.  NOT modelled: reaction wheel micro-vibration, structural modes,
cryocooler or other on-board disturbances - these usually dominate
sub-second jitter, so the smear numbers are a lower bound.
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import Config, quat_conjugate, quat_log, quat_multiply, quat_rotate  # noqa: E402
from src.estimation import SensorConfig  # noqa: E402
from src.geometry import Ephemeris, Reference  # noqa: E402
from scripts.run_mekf_study import load_case, run_one, sun_directions  # noqa: E402

ARCSEC = math.pi/180/3600


def tilt_and_roll(q_true, q_ref):
    """Small error of true attitude in reference body axes: (x, y) tilt and z roll [rad]."""
    v = np.array([quat_log(quat_multiply(quat_conjugate(r), t)) for t, r in zip(q_true, q_ref)])
    return v[:, :2], v[:, 2]


def north_angle(reference, facility_itrs_north, times):
    rot = reference.frames.rotation(times)                       # GCRS -> ITRS
    north_gcrs = np.einsum('nji,j->ni', rot, facility_itrs_north)
    ang = []
    for t, n in zip(times, north_gcrs):
        q = reference(float(t))[0]
        nb = quat_rotate(quat_conjugate(q), n)
        ang.append(math.atan2(nb[1], nb[0]))
    return np.unwrap(np.array(ang))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--design", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--runs", type=int, default=20)
    ap.add_argument("--warmup-s", type=float, default=300.0)
    ap.add_argument("--arw", type=float, default=0.005, help="gyro ARW [deg/sqrt(h)]; 0.15 STIM300-class, 0.005 Astrix NS-class")
    ap.add_argument("--st-hz", type=float, default=2.0, help="star tracker update rate [Hz]")
    ap.add_argument("--pixel-m", type=float, default=25.0)
    ap.add_argument("--fov-km", type=float, default=11.0, help="proposal: 10-12 km")
    ap.add_argument("--separations", type=float, nargs="+", default=[5, 10, 20, 30, 40, 60])
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    started = time.time()
    request, adcs, rows, label = load_case(args.design)
    mission, params = adcs["mission"], adcs["parameters"]
    altitude = float(mission["satellites"][0]["altitude_m"])
    ifov = args.pixel_m/altitude                         # rad per pixel at nadir
    half_px = args.fov_km*1000/2/args.pixel_m
    config = Config.from_parameters(params); sensors = SensorConfig.from_parameters({"gyro_arw_rad_sqrt_s": args.arw*math.pi/180/60,
                                             "tracker_period_s": 1/args.st_hz})
    facilities = {f["facility_id"]: f for f in mission["facilities"]}
    res = {"description": "3-frame staring: LOS registration and exposure smear (MEKF closed loop)",
           "design": args.design, "label": label, "ifov_arcsec": ifov/ARCSEC, "pixel_m": args.pixel_m,
           "frame_half_width_px": half_px, "gyro_arw_deg_sqrt_h": args.arw, "star_tracker_hz": args.st_hz,
           "controller_gains": {"kp_nm_rad": config.kp.tolist(), "kd_nms_rad": config.kd.tolist()}, "smear_requirement_px": 0.2,
           "smear_requirement_arcsec": 0.2*ifov/ARCSEC,
           "not_modelled": ["reaction wheel micro-vibration", "structural modes", "other on-board disturbances",
                            "payload-to-star-tracker misalignment and thermal drift"],
           "observations": {}}
    for sc in request["scenarios"]:
        eph = Ephemeris(rows, sc["satellite_id"], 5.)
        start, end = float(sc["start_s"]), float(sc["end_s"])
        ref = Reference(eph, facilities[sc["facility_id"]], mission, params,
                        time_range=(start-args.warmup_s-1, end+1))
        sun = sun_directions(mission["epoch_utc"], start-args.warmup_s-2, end+2)
        shifts = {d: [] for d in args.separations}; rolls = {d: [] for d in args.separations}
        smear_los = []; smear_edge = []
        for s in range(args.runs):
            _, tr = run_one(config, sensors, ref, eph, sc, "mekf", 5000+s, args.warmup_s, sun, record=True)
            t = tr["t"]; tilt, roll = tilt_and_roll(tr["q_true"], tr["q_ref"])
            dt = float(np.median(np.diff(t)))
            for d in args.separations:
                k = int(round(d/dt))
                if k >= len(t):
                    continue
                shifts[d].append(np.linalg.norm(tilt[k:]-tilt[:-k], axis=1))
                rolls[d].append(np.abs(roll[k:]-roll[:-k]))
            smear_los.append(np.linalg.norm(np.diff(tilt, axis=0), axis=1)/dt)
            smear_edge.append(np.abs(np.diff(roll))/dt*half_px*ifov)
        lat, lon = map(math.radians, (facilities[sc["facility_id"]]["latitude_deg"], facilities[sc["facility_id"]]["longitude_deg"]))
        north_itrs = np.array([-math.sin(lat)*math.cos(lon), -math.sin(lat)*math.sin(lon), math.cos(lat)])
        times = np.linspace(start, end, 201)
        ang = north_angle(ref, north_itrs, times)
        rot = {}
        for d in args.separations:
            k = int(round(d/(times[1]-times[0])))
            if k < len(times):
                r = np.abs(ang[k:]-ang[:-k])
                rot[str(d)] = {"max_deg": float(np.degrees(r.max())),
                               "edge_px_max": float(r.max()*half_px)}
        sl = np.concatenate(smear_los); se = np.concatenate(smear_edge); tot = sl+se
        o = {"duration_s": end-start, "runs": args.runs,
             "los_shift_between_frames_px": {str(d): {"rms": float(np.sqrt(np.mean(np.concatenate(v)**2))/ifov),
                                                      "p99": float(np.percentile(np.concatenate(v), 99)/ifov),
                                                      "max": float(np.max(np.concatenate(v))/ifov)}
                                             for d, v in shifts.items() if v},
             "roll_error_between_frames_edge_px": {str(d): {"p99": float(np.percentile(np.concatenate(v), 99)*half_px),
                                                            "max": float(np.max(np.concatenate(v))*half_px)}
                                                   for d, v in rolls.items() if v},
             "planned_free_roll_image_rotation": {"total_over_stare_deg": float(np.degrees(abs(ang[-1]-ang[0]))),
                                                  "by_separation": rot},
             "smear_rate_arcsec_per_s": {"los_rms": float(np.sqrt(np.mean(sl**2))/ARCSEC),
                                         "los_p99": float(np.percentile(sl, 99)/ARCSEC),
                                         "edge_roll_p99": float(np.percentile(se, 99)/ARCSEC),
                                         "total_p99": float(np.percentile(tot, 99)/ARCSEC)},
             "max_exposure_for_0p2px_s": {"rms_basis": float(0.2*ifov/np.sqrt(np.mean(tot**2))),
                                          "p99_basis": float(0.2*ifov/np.percentile(tot, 99))}}
        res["observations"][sc["case_id"]] = o
        print(sc["case_id"], json.dumps({"los_px": o["los_shift_between_frames_px"], "smear": o["smear_rate_arcsec_per_s"],
                                         "exp": o["max_exposure_for_0p2px_s"],
                                         "rot": o["planned_free_roll_image_rotation"]["total_over_stare_deg"]}), flush=True)
    res["elapsed_s"] = round(time.time()-started, 1)
    (out/"summary.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
