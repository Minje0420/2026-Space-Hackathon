"""Data-readiness and baseline figures (PNG + PDF) from files that already exist.

figures/data_readiness/  : what the prepared synthetic data looks like and how it is distributed
figures/baseline/        : classical baseline results, only for evaluations that were actually run
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.data import Split, load_config  # noqa: E402
from plume_wind.pipeline import estimate_sequence, lk_flow_fn  # noqa: E402
from plume_wind.plotting import plot_estimate  # noqa: E402


def save(fig, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(path.with_suffix(".png"), dpi=200)
    fig.savefig(path.with_suffix(".pdf"))
    plt.close(fig)
    print("wrote", path.with_suffix(".png"))


def read_rows(path: Path):
    with open(path, newline="", encoding="utf-8") as fh:
        return [{k: (float(v) if k != "status" else v) for k, v in r.items()} for r in csv.DictReader(fh)]


def main():
    cfg = load_config(ROOT / "configs" / "default.json")
    data = ROOT / "data" / "synthetic"
    test = Split(data, "test")
    (ROOT / "figures" / "baseline").mkdir(parents=True, exist_ok=True)

    # 1. example sequences: clean vs noisy
    picks = sorted(range(len(test)), key=lambda i: test.meta[i]["emission_kgph"] / test.meta[i]["noise_sigma_ppm_m"])
    picks = [picks[len(picks) // 8], picks[len(picks) // 2], picks[-len(picks) // 8]]
    fig, axes = plt.subplots(len(picks), 4, figsize=(15, 3.9 * len(picks)))
    for r, i in enumerate(picks):
        m, noisy = test.meta[i], test.noisy_frames(i)
        vmax = max(float(np.percentile(noisy, 99.7)), 1.0)
        panels = [("clean frame 0 (truth)", test.clean_frames(i)[0])] + [(f"noisy frame {k} (t={m['frame_times_s'][k]:.0f}s)", noisy[k]) for k in range(3)]
        for c, (name, img) in enumerate(panels):
            im = axes[r, c].imshow(img, cmap="magma", vmin=-0.2 * vmax, vmax=vmax)
            axes[r, c].plot(m["source_col"], m["source_row"], "c+", ms=10)
            axes[r, c].set_title(name, fontsize=9)
            axes[r, c].set_xticks([]); axes[r, c].set_yticks([])
        axes[r, 0].set_ylabel(f"Q={m['emission_kgph']:.0f} kg/h\nU={m['wind_speed_mps']:.1f} m/s, GSD={m['gsd_m']} m\nnoise={m['noise_sigma_ppm_m']:.0f} ppm*m", fontsize=9)
        fig.colorbar(im, ax=axes[r, 3], fraction=0.046, label="ppm*m")
    fig.suptitle("SYNTHETIC test sequences (particle simulation, not observations). Cyan + = source", fontsize=11)
    save(fig, ROOT / "figures" / "data_readiness" / "01_example_sequences")

    # 2. parameter coverage per split
    fig, axes = plt.subplots(1, 4, figsize=(17, 3.8))
    for name in ("train", "val", "test"):
        meta = Split(data, name).meta
        disp = [m["wind_speed_mps"] * 0.5 * (m["dt1_s"] + m["dt2_s"]) / m["gsd_m"] for m in meta]
        axes[0].hist([m["wind_speed_mps"] for m in meta], bins=14, histtype="step", density=True, label=f"{name} (n={len(meta)})")
        axes[1].hist(np.log10([m["emission_kgph"] for m in meta]), bins=14, histtype="step", density=True)
        axes[2].hist(disp, bins=14, histtype="step", density=True)
        axes[3].hist([m["noise_sigma_ppm_m"] for m in meta], bins=[15, 45, 90, 150], histtype="step", density=True)
    for ax, lab in zip(axes, ["wind speed (m/s)", "log10 emission (kg/h)", "true displacement per pair (px)", "noise sigma (ppm*m)"]):
        ax.set_xlabel(lab); ax.set_ylabel("density")
    axes[0].legend(fontsize=8)
    fig.suptitle("Parameter coverage of the fixed splits (synthetic)", fontsize=11)
    save(fig, ROOT / "figures" / "data_readiness" / "02_parameter_coverage")

    # 3. baseline example with truth vectors
    i = picks[1]
    m = test.meta[i]
    frames = test.noisy_frames(i)
    est = estimate_sequence(frames, m["frame_times_s"], m["gsd_m"], cfg, lk_flow_fn(cfg), source_rc=(m["source_row"], m["source_col"]))
    plot_estimate(frames, [p["flow"] for p in est["pairs"]], [p["confidence"] for p in est["pairs"]], est,
                  ROOT / "figures" / "baseline" / "01_lk_example_test.png",
                  truth_flow=[test.physical_truth_flow(i, 0), test.physical_truth_flow(i, 1)],
                  title=f"SYNTHETIC test[{i}] LK baseline. truth Q {m['emission_mean_kgph']:.0f} kg/h, U {m['wind_speed_mps']:.2f} m/s |")
    print("wrote", ROOT / "figures" / "baseline" / "01_lk_example_test.png")

    # 4. baseline scatter on TEST (only if evaluated)
    rows_path = ROOT / "outputs" / "evaluation" / "lk" / "test" / "per_sample.csv"
    if rows_path.exists():
        rows = read_rows(rows_path)
        ok = [r for r in rows if r["status"] == "ok"]
        fig, axes = plt.subplots(1, 3, figsize=(16, 4.8))
        sc = axes[0].scatter([r["true_speed_mps"] for r in ok], [r["speed_mps"] for r in ok], c=[r["noise_sigma_ppm_m"] for r in ok], cmap="viridis", s=14)
        axes[0].plot([0, 9], [0, 9], "k--", lw=0.8)
        axes[0].set_xlabel("true plume speed (m/s)"); axes[0].set_ylabel("LK estimate (m/s)")
        axes[0].set_title(f"speed: reported {len(ok)}/{len(rows)} (rest abstained)", fontsize=10)
        fig.colorbar(sc, ax=axes[0], label="noise sigma (ppm*m)")
        em = [r for r in ok if np.isfinite(r["emission_band_kgph"])]
        axes[1].loglog([r["emission_true_kgph"] for r in em], [r["emission_band_kgph"] for r in em], ".", ms=5)
        axes[1].loglog([80, 4000], [80, 4000], "k--", lw=0.8)
        axes[1].set_xlabel("true emission (kg/h)"); axes[1].set_ylabel("estimate, band method (kg/h)")
        axes[1].set_title(f"emission from measured plume speed: {len(em)}/{len(rows)}", fontsize=10)
        bins = [(0, 1), (1, 2), (2, 4), (4, 7), (7, 20)]
        rep = [np.mean([r["status"] == "ok" for r in rows if a <= r["true_displacement_px"] < b] or [np.nan]) for a, b in bins]
        err = [np.median([abs(r["speed_error_mps"]) for r in ok if a <= r["true_displacement_px"] < b] or [np.nan]) for a, b in bins]
        x = np.arange(len(bins))
        axes[2].bar(x - 0.2, rep, 0.4, label="reported fraction")
        ax2 = axes[2].twinx()
        ax2.bar(x + 0.2, err, 0.4, color="C1", label="median |speed error| (m/s)")
        axes[2].set_xticks(x); axes[2].set_xticklabels([f"{a}-{b}" for a, b in bins])
        axes[2].set_xlabel("true displacement per pair (px)"); axes[2].set_ylabel("reported fraction"); ax2.set_ylabel("m/s")
        axes[2].legend(loc="upper left", fontsize=8); ax2.legend(loc="upper right", fontsize=8)
        fig.suptitle("Classical LK baseline on the fixed SYNTHETIC TEST split (no learned model yet)", fontsize=11)
        save(fig, ROOT / "figures" / "baseline" / "02_lk_test_summary")

    # 5. parallax stress (only if evaluated)
    mpath = ROOT / "outputs" / "evaluation" / "lk" / "stress_parallax" / "metrics.json"
    if mpath.exists():
        met = json.loads(mpath.read_text(encoding="utf-8"))
        modes = ["none", "nominal_height", "true_height"]
        vals = [met[f"parallax_correction_{k}"]["vector_error_mps"] for k in modes]
        fig, ax = plt.subplots(figsize=(6.5, 4.2))
        ax.bar(range(3), [v["median"] if v else np.nan for v in vals], yerr=None)
        ax.set_xticks(range(3)); ax.set_xticklabels(["no correction", f"assumed {cfg['emission']['nominal_plume_height_m']:.0f} m", "true height\n(not available in flight)"])
        ax.set_ylabel("median velocity vector error (m/s)")
        ax.set_title("Parallax stress: plume 100-800 m high, view angle -20/0/+20 deg (SYNTHETIC)", fontsize=9)
        save(fig, ROOT / "figures" / "baseline" / "03_parallax_stress")


if __name__ == "__main__":
    main()
