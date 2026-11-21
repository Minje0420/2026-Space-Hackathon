"""Closed-loop MEKF study on scheduled observations (500 km design or frozen v4).

Loop per 0.1 s control step:
    truth state -> gyro / dual star tracker (sun & Earth exclusion from real
    geometry) -> MEKF -> existing src.dynamics.control() -> RK4 rigid+wheel
    truth.
The same causal loop is also run with perfect knowledge for comparison.

Truth plant is this repository's own rigid/wheel model (not Basilisk); the
reference attitude is rebuilt from the frozen v4 ephemeris and request. The
filter runs for --warmup-s seconds before each observation start while
already tracking the target line of sight, then metrics are taken only over
the exact scheduled observation interval.

Usage (from adcs/):
    python -m scripts.run_mekf_study --output outputs/mekf_study_NEW --design ../outputs/design_500km_proposal
    (omit --design to reproduce the frozen v4 650 km study)
"""
import argparse
import csv
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import (Config, control, quat_conjugate, quat_multiply,  # noqa: E402
                          quat_rotate, step)
from src.estimation import (TRACKER_TILT_DEG, tracker_pair, ARCSEC, DEG_PER_HOUR, MEKF, Gyro, SensorConfig,  # noqa: E402
                            StarTracker, attitude_error_body)
from src.geometry import Ephemeris, Reference  # noqa: E402
from src.model import acquired_state  # noqa: E402

CASE_DIR = ROOT/"validation"/"basilisk"/"cases"
EARTH_RADIUS_M = 6378137.0


def read_ephemeris(path):
    with open(path, encoding="utf-8") as f:
        return [{k: (v if k in ("satellite_id", "frame") else float(v)) for k, v in r.items()}
                for r in csv.DictReader(f)]


def load_case(design=None):
    """Frozen v4 650 km case (default) or a run_qualified_observations output folder."""
    if design is None:
        request = json.loads((CASE_DIR/"v4_650km.json").read_text(encoding="utf-8"))
        adcs = json.loads((CASE_DIR/"v4_650km"/"adcs_request.json").read_text(encoding="utf-8"))
        return request, adcs, read_ephemeris(CASE_DIR/"v4_650km"/"ephemeris.csv"), "650 km v4"
    design = Path(design)
    result = json.loads((design/"qualified_observation_result.json").read_text(encoding="utf-8"))
    adcs = json.loads((design/"requests"/"adcs.json").read_text(encoding="utf-8"))
    eph_path = Path(adcs["inputs"]["ephemeris"]["path"])
    if not eph_path.is_absolute():
        eph_path = design/"requests"/eph_path
    scenarios = [{"case_id": f"obs_{i:03d}", "satellite_id": o["satellite_id"], "facility_id": o["facility_id"],
                  "start_s": float(o["start_s"]), "end_s": float(o["end_s"])}
                 for i, o in enumerate(result["schedule"], 1)]
    if not scenarios:
        raise SystemExit("Design has no scheduled observations")
    label = f"{result['design']['altitude_km']:g} km, RAAN {'/'.join(f'{x:g}' for x in result['design']['raan_deg'])}"
    return {"scenarios": scenarios}, adcs, read_ephemeris(eph_path), label


def sun_directions(epoch_utc, t0, t1):
    from astropy.coordinates import GCRS, get_body
    from astropy.time import Time, TimeDelta
    grid = np.arange(math.floor(t0)-1, math.ceil(t1)+2, 1.0)
    times = Time(epoch_utc.replace("Z", ""), scale="utc")+TimeDelta(grid, format="sec")
    sun = get_body("sun", times).transform_to(GCRS(obstime=times)).cartesian.xyz.to_value("m").T
    sun /= np.linalg.norm(sun, axis=1)[:, None]
    return grid, sun


def run_one(config, sensors, reference, eph, scenario, mode, seed, warmup_s, sun, forced_outage=None,
            record=False, rate_filter_tau=0.0):
    """mode: 'mekf' or 'perfect'. Returns metrics (and trace if record).

    rate_filter_tau > 0: the controller's rate error (gyro - bias - reference
    rate) is first-order low-pass filtered; the reference rate itself is used
    unfiltered, so the feedforward path is not delayed.
    """
    rng = np.random.default_rng(seed)
    start, end = float(scenario["start_s"]), float(scenario["end_s"])
    dt = sensors.gyro_dt_s
    t0 = start-warmup_s
    n = int(round((end-t0)/dt))
    truth = acquired_state(config, reference, t0)
    gyro = Gyro(sensors, rng)
    trackers = [StarTracker(sensors, i, rng) for i in range(len(sensors.tracker_boresights_body))]
    # First fix: one tracker quaternion, bias unknown (0).
    q_init = trackers[0].measure(truth.q)
    f = MEKF(q_init, np.zeros(3), sensors)
    f.w = truth.w+gyro.bias  # first gyro reading before any filtering (bias uncorrected)
    every = int(round(sensors.tracker_period_s/dt))
    el = None
    alpha = 1.0 if rate_filter_tau <= 0 else dt/(rate_filter_tau+dt)
    bore = config.boresight
    sun_t, sun_v = sun
    keys = ("t", "know_total", "know_cross", "pointing", "ground_m", "sigma_cross",
            "bias_err", "avail0", "avail1", "q_true", "q_ref", "h", "u", "sat")
    tr = {k: [] for k in keys}
    for k in range(n):
        t = t0+k*dt
        ref = reference(t)
        if mode == "perfect":
            est = truth
        else:
            w_used = f.w.copy()
            if rate_filter_tau > 0:
                wrb = quat_rotate(quat_multiply(quat_conjugate(f.q), ref[0]), ref[1])
                el = (f.w-wrb) if el is None else el+alpha*((f.w-wrb)-el)
                w_used = wrb+el
            est = type(truth)(f.q.copy(), w_used, truth.h.copy())  # wheel tachometers assumed exact
        u, sat_now = control(config, est, ref, dt)[:2]
        nxt = step(config, truth, u, dt)
        if mode == "mekf":
            f.propagate(gyro.measure(truth.q, nxt.q, dt), dt)
        truth = nxt
        tn = t+dt
        avail = [False]*len(trackers)
        if mode == "mekf" and (k+1) % every == 0:
            r = eph.position(tn)
            sun_vec = sun_v[int(np.clip(round(tn-sun_t[0]), 0, len(sun_t)-1))]
            nadir = -r/np.linalg.norm(r); half = math.asin(EARTH_RADIUS_M/np.linalg.norm(r))
            blocked = forced_outage is not None and forced_outage[0] <= tn-start < forced_outage[1]
            for i, st in enumerate(trackers):
                avail[i] = (not blocked) and st.available(truth.q, sun_vec, nadir, half)
                if avail[i]:
                    f.update_quaternion(st.measure(truth.q), st.cov)
        if tn < start-1e-9 or tn > end+1e-9:
            continue
        e = attitude_error_body(truth.q, f.q) if mode == "mekf" else np.zeros(3)
        cross = math.hypot(*(e-bore*(e@bore)))  # error component tilting the +Z boresight
        refq = reference(tn)[0]
        b_true = quat_rotate(truth.q, bore); b_ref = quat_rotate(refq, bore)
        pointing = math.atan2(np.linalg.norm(np.cross(b_true, b_ref)), b_true@b_ref)
        ground = reference.ground_at(np.array([tn]))[0]
        slant = np.linalg.norm(ground-eph.position(tn))
        tr["t"].append(tn-start); tr["know_total"].append(np.linalg.norm(e))
        tr["know_cross"].append(cross); tr["pointing"].append(pointing)
        tr["ground_m"].append(cross*slant)
        P = f.P[:3, :3]
        tr["sigma_cross"].append(math.sqrt(max(np.trace(P)-bore@P@bore, 0)))
        tr["bias_err"].append(np.linalg.norm(f.b-gyro.bias) if mode == "mekf" else 0.)
        tr["avail0"].append(avail[0]); tr["avail1"].append(avail[1] if len(avail) > 1 else False)
        tr["q_true"].append(truth.q.copy()); tr["q_ref"].append(np.asarray(refq, dtype=float).copy())
        tr["h"].append(truth.h.copy()); tr["u"].append(np.asarray(u, dtype=float).copy()); tr["sat"].append(bool(sat_now))
    a = {k: np.asarray(v) for k, v in tr.items()}
    tracker_epochs = a["t"][np.isclose((a["t"]/sensors.tracker_period_s) % 1, 0, atol=1e-6) |
                            np.isclose((a["t"]/sensors.tracker_period_s) % 1, 1, atol=1e-6)]
    metrics = {
        "knowledge_total_rms_arcsec": float(np.sqrt(np.mean(a["know_total"]**2))/ARCSEC),
        "knowledge_total_max_arcsec": float(np.max(a["know_total"])/ARCSEC),
        "knowledge_cross_rms_arcsec": float(np.sqrt(np.mean(a["know_cross"]**2))/ARCSEC),
        "knowledge_cross_max_arcsec": float(np.max(a["know_cross"])/ARCSEC),
        "ground_error_max_m": float(np.max(a["ground_m"])),
        "ground_error_rms_m": float(np.sqrt(np.mean(a["ground_m"]**2))),
        "pointing_max_arcsec": float(np.max(a["pointing"])/ARCSEC),
        "pointing_rms_arcsec": float(np.sqrt(np.mean(a["pointing"]**2))/ARCSEC),
        "bias_error_at_start_deg_h": float(a["bias_err"][0]/DEG_PER_HOUR),
        "initial_bias_deg_h": float(np.linalg.norm(gyro.bias)/DEG_PER_HOUR),
        "tracker0_available_fraction": None, "tracker1_available_fraction": None,
        "slant_range_km_min_max": None,
        "wheel_momentum_max_nms": float(np.max(np.abs(a["h"]))),
        "wheel_torque_cmd_max_nm": float(np.max(np.abs(a["u"]))),
        "wheel_saturated_fraction": float(np.mean(a["sat"])),
    }
    if mode == "mekf":
        mask = np.isin(np.round(a["t"], 6), np.round(tracker_epochs, 6))
        if np.any(mask):
            metrics["tracker0_available_fraction"] = float(np.mean(a["avail0"][mask]))
            metrics["tracker1_available_fraction"] = float(np.mean(a["avail1"][mask]))
            metrics["no_tracker_available_fraction"] = float(np.mean(~a["avail0"][mask] & ~a["avail1"][mask]))
    return (metrics, a) if record else (metrics, None)


def percentile_table(runs, key):
    v = np.array([r[key] for r in runs])
    return {"mean": float(np.mean(v)), "p95": float(np.percentile(v, 95)), "max": float(np.max(v))}


def plot_main(out, perfect, nominal, stress, scenario, slant_km, label="650 km v4", pixel_m=32.5, altitude_km=650):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(4, 1, figsize=(10, 12), sharex=True)
    t = nominal["t"]
    ax[0].plot(t, nominal["know_total"]/ARCSEC, lw=.8, label="MEKF knowledge error, total")
    ax[0].plot(t, nominal["know_cross"]/ARCSEC, lw=.8, label="MEKF knowledge error, payload +Z tilt")
    ax[0].plot(t, 3*nominal["sigma_cross"]/ARCSEC, "k--", lw=.8, label="filter 3-sigma (+Z tilt)")
    ax[0].axhline(10, color="r", ls=":", label="proposal target 10 arcsec")
    a0 = np.mean(nominal["avail0"][nominal["avail0"] | nominal["avail1"]]) if np.any(nominal["avail0"] | nominal["avail1"]) else 0
    ax[0].set_ylabel("arcsec")
    ax[0].set_title(f"1) Attitude knowledge, real sun/Earth exclusion (tracker 1 usable {100*a0:.0f}% of fixes, tracker 2 carries the rest)")
    ax[0].legend(fontsize=8, loc="upper right")
    ax[1].plot(stress["t"], stress["know_cross"]/ARCSEC, lw=.8, color="C3", label="+Z tilt error")
    ax[1].plot(stress["t"], 3*stress["sigma_cross"]/ARCSEC, "k--", lw=.8, label="filter 3-sigma")
    ax[1].axvspan(40, 60, color="0.85", label="both trackers forced off (gyro only)")
    ax[1].axhline(10, color="r", ls=":")
    ax[1].set_ylabel("arcsec"); ax[1].set_title("2) Stress: 20 s total star tracker outage")
    ax[1].legend(fontsize=8, loc="upper right")
    ax[2].plot(t, nominal["ground_m"], lw=.8, label="MEKF knowledge -> ground offset")
    ax[2].axhline(pixel_m, color="r", ls=":", label=f"1 pixel ({pixel_m:g} m at {altitude_km:g} km nadir)")
    ax[2].set_ylabel("m"); ax[2].set_title(f"3) Ground location error (slant range {slant_km[0]:.0f}-{slant_km[1]:.0f} km)")
    ax[2].legend(fontsize=8, loc="upper right")
    ax[3].semilogy(perfect["t"], np.maximum(perfect["pointing"], 1e-12)/ARCSEC, lw=.8, label="perfect knowledge")
    ax[3].semilogy(t, np.maximum(nominal["pointing"], 1e-12)/ARCSEC, lw=.8, label="MEKF in the loop")
    ax[3].set_ylabel("arcsec"); ax[3].set_xlabel("time since observation start [s]")
    ax[3].axhline(206.3, color="r", ls=":", label="pointing tolerance 0.001 rad (206 arcsec)")
    ax[3].set_title("4) Actual +Z pointing error vs reference (controller uses MEKF attitude + gyro rate)")
    ax[3].legend(fontsize=8, loc="upper right")
    for a in ax:
        a.grid(alpha=.3)
    duration = float(scenario["end_s"])-float(scenario["start_s"])
    fig.suptitle(f"MEKF closed loop, {scenario['case_id']} ({label}, {scenario['satellite_id']}, {duration:.0f} s stare)")
    fig.tight_layout()
    fig.savefig(out/"mekf_closed_loop.png", dpi=150); plt.close(fig)


def plot_bias(out, warm):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(2, 1, figsize=(10, 6), sharex=True)
    ax[0].semilogy(warm["t"], warm["bias_err"]/DEG_PER_HOUR, lw=.8)
    ax[0].set_ylabel("|bias error| [deg/h]"); ax[0].set_title("Gyro bias estimation from first star fix")
    ax[1].semilogy(warm["t"], np.maximum(warm["know_total"], 1e-9)/ARCSEC, lw=.6)
    ax[1].set_ylabel("knowledge error [arcsec]"); ax[1].set_xlabel("time [s] (0 = observation start)")
    for a in ax:
        a.grid(alpha=.3); a.axvline(0, color="k", ls=":")
    fig.tight_layout(); fig.savefig(out/"mekf_bias_convergence.png", dpi=150); plt.close(fig)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--warmup-s", type=float, default=300.0)
    ap.add_argument("--arw", type=float, default=0.005, help="gyro ARW [deg/sqrt(h)]; 0.15 STIM300-class, 0.005 Astrix NS-class")
    ap.add_argument("--st-hz", type=float, default=2.0, help="star tracker update rate [Hz]")
    ap.add_argument("--tracker-tilt-deg", type=float, default=None, help="tilt of the two -Z trackers toward +-Y (default: src.estimation)")
    ap.add_argument("--design", help="run_qualified_observations output folder (default: frozen v4 650 km case)")
    args = ap.parse_args(argv)
    out = Path(args.output)
    if out.exists() and any(out.iterdir()):
        raise SystemExit("Output directory must be new or empty")
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    request, adcs, rows, label = load_case(args.design)
    params = adcs["parameters"]; mission = adcs["mission"]
    config = Config.from_parameters(params)
    results_gains = {"kp_nm_rad": config.kp.tolist(), "kd_nms_rad": config.kd.tolist()}
    tilt = TRACKER_TILT_DEG if args.tracker_tilt_deg is None else args.tracker_tilt_deg
    extra = {"tracker_boresights_body": tracker_pair(tilt).tolist()}
    sensors = SensorConfig.from_parameters({"gyro_arw_rad_sqrt_s": args.arw*math.pi/180/60,
                                             "tracker_period_s": 1/args.st_hz, **extra})
    facilities = {f["facility_id"]: f for f in mission["facilities"]}
    altitude_km = float(mission["satellites"][0]["altitude_m"])/1000
    pixel_m = 25*altitude_km/500
    results = {"description": f"MEKF closed-loop study ({label})", "design": args.design or "frozen v4 650 km",
               "truth_plant": "repository rigid body + 4 reaction wheel model (src.dynamics), not Basilisk",
               "sensors": {"gyro": f"ARW {args.arw:g} deg/sqrt(h) (0.15 = STIM300-class, 0.005 = Astrix NS-class), bias 5-10 deg/h initial, RRW 5e-8 rad/s^1.5 (assumed)",
                           "star_tracker_rate_hz": args.st_hz,
                           "star_tracker": "2x ST-16RT2-class: 5 arcsec cross / 55 arcsec boresight RMS, 2 Hz, sun exclusion 34 deg, Earth limb +20 deg",
                           "tracker_mounting": f"body -Z tilted +-{tilt:g} deg toward +-Y (about X)",
                           "wheel_speed": "tachometer assumed exact"},
               "warmup_s": args.warmup_s, "runs_per_case": args.runs, "controller_gains": results_gains,
               "limitations": ["synthetic targets and one day of v4 geometry",
                               "no scale factor, misalignment, latency, thermal or rate-dependent tracker error",
                               "no external disturbance torques, flexible modes or wheel jitter",
                               "knowledge error is not image geolocation accuracy; payload alignment not modelled"],
               "cases": {}}
    traces = {}
    for scenario in request["scenarios"]:
        eph = Ephemeris(rows, scenario["satellite_id"], float(params.get("max_ephemeris_step_s", 5.)))
        start, end = float(scenario["start_s"]), float(scenario["end_s"])
        reference = Reference(eph, facilities[scenario["facility_id"]], mission, params,
                              time_range=(start-args.warmup_s-1, end+1))
        sun = sun_directions(mission["epoch_utc"], start-args.warmup_s-2, end+2)
        ts = np.linspace(start, end, 50)
        slant = np.linalg.norm(reference.ground_at(ts)-eph.position(ts), axis=1)/1000
        perfect, ptr = run_one(config, sensors, reference, eph, scenario, "perfect", 0, args.warmup_s, sun, record=True)
        nominal = [run_one(config, sensors, reference, eph, scenario, "mekf", s, args.warmup_s, sun,
                           record=(s == 0)) for s in range(args.runs)]
        stress = [run_one(config, sensors, reference, eph, scenario, "mekf", 1000+s, args.warmup_s, sun,
                          forced_outage=(40, 60), record=(s == 0)) for s in range(args.runs)]
        nm = [m for m, _ in nominal]; sm = [m for m, _ in stress]
        case = {"start_s": start, "end_s": end, "slant_range_km": [float(slant.min()), float(slant.max())],
                "perfect_knowledge": perfect,
                "nominal": {k: percentile_table(nm, k) for k in nm[0] if isinstance(nm[0][k], float)},
                "stress_20s_outage": {k: percentile_table(sm, k) for k in sm[0] if isinstance(sm[0][k], float)}}
        results["cases"][scenario["case_id"]] = case
        traces[scenario["case_id"]] = (ptr, nominal[0][1], stress[0][1], scenario, case["slant_range_km"])
        print(scenario["case_id"], json.dumps({"cross_rms": case["nominal"]["knowledge_cross_rms_arcsec"],
                                               "ground_max": case["nominal"]["ground_error_max_m"],
                                               "trk0": case["nominal"]["tracker0_available_fraction"],
                                               "trk1": case["nominal"]["tracker1_available_fraction"]}), flush=True)
    # Sensitivity: tracker at 5 Hz (ST-16RT2 datasheet maximum), first observation only.
    sc0 = request["scenarios"][0]
    fast = SensorConfig.from_parameters({"gyro_arw_rad_sqrt_s": args.arw*math.pi/180/60, "tracker_period_s": 0.2, **extra})
    eph = Ephemeris(rows, sc0["satellite_id"], 5.)
    ref0 = Reference(eph, facilities[sc0["facility_id"]], mission, params,
                     time_range=(sc0["start_s"]-args.warmup_s-1, sc0["end_s"]+1))
    sun0 = sun_directions(mission["epoch_utc"], sc0["start_s"]-args.warmup_s-2, sc0["end_s"]+2)
    fm = [run_one(config, fast, ref0, eph, sc0, "mekf", s, args.warmup_s, sun0)[0] for s in range(args.runs)]
    results["sensitivity_tracker_5hz"] = {"case_id": sc0["case_id"],
        "nominal": {k: percentile_table(fm, k) for k in fm[0] if isinstance(fm[0][k], float)}}
    print("5Hz", json.dumps(results["sensitivity_tracker_5hz"]["nominal"]["knowledge_cross_rms_arcsec"]), flush=True)
    results["finding_gyro_noise_in_control_band"] = (
        "With the existing (Basilisk-validated) gains, natural frequency 0.5 rad/s, damping 1, "
        "gyro angle-random-walk inside the control bandwidth drives most of the actual pointing error; "
        "low-pass filtering the rate error did not reduce it in a diagnostic run. Gain retuning is follow-up work.")
    first = request["scenarios"][0]["case_id"]
    ptr, ntr, str_, scenario, slant_km = traces[first]
    plot_main(out, ptr, ntr, str_, scenario, slant_km, label, pixel_m, altitude_km)
    # Bias convergence over the warm-up: rerun seed 0 recording from filter start.
    eph = Ephemeris(rows, scenario["satellite_id"], 5.)
    start, end = float(scenario["start_s"]), float(scenario["end_s"])
    reference = Reference(eph, facilities[scenario["facility_id"]], mission, params,
                          time_range=(start-args.warmup_s-1, end+1))
    sun = sun_directions(mission["epoch_utc"], start-args.warmup_s-2, end+2)
    warm_scenario = dict(scenario, start_s=start-args.warmup_s+0.1)
    _, warm = run_one(config, sensors, reference, eph, warm_scenario, "mekf", 0, 0.1, sun, record=True)
    warm["t"] = warm["t"]-args.warmup_s
    plot_bias(out, warm)
    results["elapsed_s"] = round(time.time()-started, 1)
    (out/"summary.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
