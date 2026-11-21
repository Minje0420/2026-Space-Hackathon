"""Figures. matplotlib is optional for the numeric path."""
from __future__ import annotations

import numpy as np


def plot_estimate(frames, flows, confidences, est: dict, path, truth_flow=None, title=None):
    """Frames with confident motion vectors drawn on the first frame of each pair."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    n_pairs = len(flows)
    fig, axes = plt.subplots(1, n_pairs, figsize=(6.2 * n_pairs, 6), squeeze=False)
    vmax = float(np.percentile(frames, 99.7))
    step = max(frames.shape[-1] // 28, 1)
    for k in range(n_pairs):
        ax = axes[0, k]
        im = ax.imshow(frames[k], cmap="magma", vmin=0, vmax=vmax)
        rows, cols = np.mgrid[step // 2:frames.shape[1]:step, step // 2:frames.shape[2]:step]
        conf = confidences[k][rows, cols].astype(bool)
        if truth_flow is not None:
            ax.quiver(cols[conf], rows[conf], truth_flow[k][0][rows, cols][conf], truth_flow[k][1][rows, cols][conf],
                      color="white", angles="xy", scale_units="xy", scale=0.5, width=0.004, label="truth")
        ax.quiver(cols[conf], rows[conf], flows[k][0][rows, cols][conf], flows[k][1][rows, cols][conf],
                  color="cyan", angles="xy", scale_units="xy", scale=0.5, width=0.004, label="estimate")
        pair = est["pairs"][k]
        label = f"pair {pair['pair']}  dt={pair['dt_s']:.0f}s  confident px={pair['confident_pixels']}"
        ax.set_title(label, fontsize=10)
        ax.set_xlabel("column (east ->)")
        ax.set_ylabel("row (south ->)")
        ax.legend(loc="lower right", fontsize=8)
        fig.colorbar(im, ax=ax, fraction=0.046, label="enhancement (ppm*m)")
    head = title or ""
    if est.get("status") == "ok":
        head += f"  plume speed {est['speed_mps']:.2f} m/s toward {est['toward_bearing_deg']:.0f} deg"
        em = est.get("emission", {})
        if em.get("status") == "ok":
            head += f"  |  Q(band) {em['emission_band_kgph']:.0f} kg/h, Q(IME) {em['emission_ime_kgph']:.0f} kg/h"
    else:
        head += "  no valid motion (abstained)"
    fig.suptitle(head.strip(), fontsize=11)
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)
