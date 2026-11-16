"""B-dot detumbling Monte Carlo on a design run's orbit (default: 500 km sat-A).

Usage (from adcs/):
    python -m scripts.run_bdot_study --design ../outputs/design_500km_proposal --output outputs/bdot_NEW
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

from src.detumble import DetumbleConfig, OrbitField, simulate_detumble, time_below  # noqa: E402
from src.dynamics import Config  # noqa: E402
from src.frames import FrameContext  # noqa: E402
from src.geometry import Ephemeris  # noqa: E402
from scripts.run_mekf_study import read_ephemeris  # noqa: E402

DEG = math.pi/180


def random_unit(rng):
    v = rng.normal(size=3); return v/np.linalg.norm(v)


def random_quat(rng):
    q = rng.normal(size=4); return q/np.linalg.norm(q)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--design", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--satellite", default="sat-A")
    ap.add_argument("--orbits", type=float, default=3.0)
    ap.add_argument("--runs-5deg", type=int, default=30)
    ap.add_argument("--runs-10deg", type=int, default=20)
    ap.add_argument("--dipole-limit", type=float, default=2.0)
    ap.add_argument("--mag-filter-tau", type=float, default=2.0,
                    help="magnetometer low-pass time constant [s]; 2 s cut post-detumble dipole RMS ~70%% with little delay")
    args = ap.parse_args(argv)
    out = Path(args.output)
    if out.exists() and any(out.iterdir()):
        raise SystemExit("Output directory must be new or empty")
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    design = Path(args.design)
    adcs = json.loads((design/"requests"/"adcs.json").read_text(encoding="utf-8"))
    mission, params = adcs["mission"], adcs["parameters"]
    sat = next(s for s in mission["satellites"] if s["satellite_id"] == args.satellite)
    rows = read_ephemeris(adcs["inputs"]["ephemeris"]["path"])
    eph = Ephemeris(rows, args.satellite, 5.)
    a = 6378137.0+float(sat["altitude_m"])
    n = math.sqrt(3.986004418e14/a**3); period = 2*math.pi/n
    incl = math.radians(float(sat["inclination_deg"]))
    duration = args.orbits*period
    J = Config.from_parameters(params).J
    cfg = DetumbleConfig(J=J, dipole_limit_am2=args.dipole_limit, integration_step_s=1.0, control_period_s=1.0,
                         magnetometer_filter_tau_s=args.mag_filter_tau)
    frames = FrameContext(mission["epoch_utc"])
    latest_start = float(eph.t[-1])-duration-10
    field = OrbitField(eph, frames, 0.0, min(latest_start, period)+duration+5, 1.0)
    cases = [("5deg_s", 5*DEG, args.runs_5deg, 0), ("10deg_s", 10*DEG, args.runs_10deg, 1000)]
    results = {"description": "B-dot detumbling Monte Carlo",
               "orbit": {"design": str(design), "satellite": args.satellite, "altitude_km": a/1000-6378.137,
                         "inclination_deg": math.degrees(incl), "period_s": period},
               "model": {"field": "IGRF-14 2025.0 dipole terms (g10,g11,h11), ITRS via IAU2006/2000A",
                         "plant": "rigid body, wheels idle, RK4 1 s, gravity gradient on",
                         "inertia_kg_m2": np.diag(J).tolist(),
                         "magnetorquer_limit_am2_per_axis": args.dipole_limit,
                         "magnetometer_noise_nT": cfg.magnetometer_noise_t*1e9, "control_rate_hz": 1/cfg.control_period_s,
                         "magnetometer_filter_tau_s": cfg.magnetometer_filter_tau_s,
                         "gain": "Avanzini & Giulietti 2012: k = 2 n (1 + sin xi_m) J_min, xi_m = inclination + dipole tilt",
                         "gain_nms": cfg.gain(n, incl)},
               "thresholds_deg_s": {"handover": 0.5, "fine": 0.2, "two_orbit_rate": 2*math.degrees(n)},
               "limitations": ["dipole field only; higher IGRF harmonics, aerodynamic and solar torques omitted",
                               "magnetometer sampled while torquers act (no duty cycling); no magnetometer bias",
                               "illustrative inertia and torquer size; initial tip-off rates assumed"],
               "cases": {}}
    keep = {}
    for name, rate, runs, seed0 in cases:
        stats = []
        for s in range(runs):
            rng = np.random.default_rng(seed0+s)
            start = float(rng.uniform(0, min(latest_start, period)))
            tr = simulate_detumble(cfg, field, random_quat(rng), rate*random_unit(rng), start, duration, rng, n, incl)
            t05 = time_below(tr, .5*DEG); t02 = time_below(tr, .2*DEG)
            stats.append({"seed": seed0+s, "start_s": start, "t_below_0p5_s": t05, "t_below_0p2_s": t02,
                          "final_rate_deg_s": float(math.degrees(tr["rate"][-1])),
                          "saturated_fraction": float(np.mean(np.any(np.abs(tr["m"]) >= args.dipole_limit-1e-9, axis=1))),
                          "post_detumble_dipole_rms_am2": float(np.sqrt(np.mean(np.sum(tr["m"][tr["t"] > (t05 or 0)+600]**2, axis=1))))
                          if t05 is not None and np.any(tr["t"] > t05+600) else None})
            if s < 12:
                keep.setdefault(name, []).append(tr)
        ok05 = [x["t_below_0p5_s"] for x in stats if x["t_below_0p5_s"] is not None]
        ok02 = [x["t_below_0p2_s"] for x in stats if x["t_below_0p2_s"] is not None]
        results["cases"][name] = {
            "initial_rate_deg_s": math.degrees(rate), "runs": runs,
            "reached_0p5_deg_s": f"{len(ok05)}/{runs}", "reached_0p2_deg_s": f"{len(ok02)}/{runs}",
            "t_0p5_orbits": {"median": float(np.median(ok05)/period) if ok05 else None,
                             "max": float(np.max(ok05)/period) if ok05 else None},
            "t_0p2_orbits": {"median": float(np.median(ok02)/period) if ok02 else None,
                             "max": float(np.max(ok02)/period) if ok02 else None},
            "post_detumble_dipole_rms_am2_median": float(np.median([x["post_detumble_dipole_rms_am2"] for x in stats
                                                                     if x["post_detumble_dipole_rms_am2"] is not None])),
            "final_rate_deg_s": {"median": float(np.median([x["final_rate_deg_s"] for x in stats])),
                                 "max": float(np.max([x["final_rate_deg_s"] for x in stats]))},
            "runs_detail": stats}
        print(name, json.dumps({k: v for k, v in results["cases"][name].items() if k != "runs_detail"}), flush=True)
    plot(out, keep, results, period, n)
    results["elapsed_s"] = round(time.time()-started, 1)
    (out/"summary.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print("wrote", out)


def plot(out, keep, results, period, n):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ink, ink2, surf = "#0b0b0b", "#52514e", "#fcfcfb"
    colors = {"5deg_s": "#2a78d6", "10deg_s": "#eb6834"}
    fig, ax = plt.subplots(3, 1, figsize=(10, 10.5), facecolor=surf,
                           gridspec_kw={"height_ratios": [1.5, 1, 1]})
    for a in ax:
        a.set_facecolor(surf); a.spines[["top", "right"]].set_visible(False); a.grid(alpha=.25)
    for name, trs in keep.items():
        for j, tr in enumerate(trs):
            ax[0].semilogy(tr["t"]/period, np.degrees(tr["rate"]), color=colors[name], lw=.8, alpha=.55,
                           label=f"start {results['cases'][name]['initial_rate_deg_s']:.0f}°/s" if j == 0 else None)
    ax[0].axhline(.5, color=ink, ls=":", lw=1.2, label="hand-over to Sun pointing: 0.5°/s")
    ax[0].axhline(2*math.degrees(n), color=ink2, ls="--", lw=1, label=f"B-dot floor ≈ 2 × orbital rate ({2*math.degrees(n):.2f}°/s)")
    ax[0].set_ylabel("Body rate |ω| [°/s]", color=ink2); ax[0].legend(frameon=False, fontsize=9, loc="upper right")
    ax[0].set_title("1) Detumbling from separation tip-off (12 runs shown per case)", loc="left", fontsize=11, color=ink)
    tr = keep["10deg_s"][0]
    for i, (lab, col) in enumerate(zip("xyz", ["#2a78d6", "#eb6834", "#1baf7a"])):
        ax[1].plot(tr["t"]/period, np.degrees(tr["w"][:, i]), color=col, lw=.9, label=f"ω{lab}")
    ax[1].set_ylabel("Body rate [°/s]", color=ink2); ax[1].legend(frameon=False, fontsize=9, ncol=3, loc="upper right")
    ax[1].set_title("2) One 10°/s run: body rate components", loc="left", fontsize=11, color=ink)
    lim = results["model"]["magnetorquer_limit_am2_per_axis"]
    for i, (lab, col) in enumerate(zip("xyz", ["#2a78d6", "#eb6834", "#1baf7a"])):
        ax[2].plot(tr["t"]/period, tr["m"][:, i], color=col, lw=.5, alpha=.85, label=f"m{lab}")
    ax[2].axhline(lim, color=ink, ls=":", lw=1); ax[2].axhline(-lim, color=ink, ls=":", lw=1, label=f"torquer limit ±{lim:g} A·m²")
    ax[2].set_ylabel("Dipole command [A·m²]", color=ink2); ax[2].set_xlabel("Time since separation [orbits]", color=ink2)
    ax[2].set_ylim(-lim*1.15, lim*1.6)
    ax[2].legend(frameon=False, fontsize=9, ncol=4, loc="upper right")
    ax[2].set_title(f"3) Same run: magnetorquer commands (magnetometer low-pass {results['model']['magnetometer_filter_tau_s']:g} s)", loc="left", fontsize=11, color=ink)
    alt = results["orbit"]["altitude_km"]
    fig.suptitle(f"B-dot detumbling, {alt:.0f} km / {results['orbit']['inclination_deg']:.0f}° orbit, IGRF-14 dipole, 50 kg-class illustrative inertia",
                 fontsize=11, color=ink)
    fig.tight_layout(); fig.savefig(out/"bdot_detumble.png", dpi=150); plt.close(fig)


if __name__ == "__main__":
    main()
