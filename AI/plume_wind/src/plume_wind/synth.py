"""Synthetic plume sequences with known motion and known emission rate.

A Lagrangian particle model: a point source releases mass continuously; particles move with a
uniform mean wind, a divergence-free frozen turbulence field carried by the mean wind, and a
random walk. Three frames of column enhancement are rendered from the same particle set, so the
true displacement of the mass in every pixel is known exactly. Nothing here is an observation.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from .geometry import bearing_unit, parallax_offset_px

# kg of CH4 per m2 for 1 ppm*m: ideal gas at 101325 Pa and 288.15 K (42.29 mol/m3 * 16.04 g/mol * 1e-6)
PPM_M_TO_KG_M2 = 6.784e-7


def splat(rows, cols, weights, shape):
    """Bilinear accumulation of point weights on a pixel-centre grid."""
    h, w = shape
    r0 = np.floor(rows).astype(np.int64)
    c0 = np.floor(cols).astype(np.int64)
    fr = rows - r0
    fc = cols - c0
    out = np.zeros(h * w, dtype=np.float64)
    for dr, dc, wt in ((0, 0, (1 - fr) * (1 - fc)), (0, 1, (1 - fr) * fc), (1, 0, fr * (1 - fc)), (1, 1, fr * fc)):
        r = r0 + dr
        c = c0 + dc
        ok = (r >= 0) & (r < h) & (c >= 0) & (c < w)
        out += np.bincount(r[ok] * w + c[ok], weights=(weights * wt)[ok], minlength=h * w)
    return out.reshape(h, w)


def simulate_sample(p: dict, seed) -> dict:
    """Simulate one three-frame sequence. p holds the physical parameters of one sample."""
    rng = np.random.default_rng(seed)
    size = int(p["size"])
    gsd = float(p["gsd_m"])
    speed = float(p["wind_speed_mps"])
    toward = float(p["wind_toward_deg"])
    wind = speed * bearing_unit(toward)  # east, north
    frame_times = [0.0, float(p["dt1_s"]), float(p["dt1_s"]) + float(p["dt2_s"])]
    history = min(float(p["max_history_s"]), 1.3 * size * gsd / speed)
    t_start, t_end = -history, frame_times[-1]
    total = t_end - t_start
    n = int(p["n_particles"])

    t_rel = np.sort(rng.uniform(t_start, t_end, n))
    modulation = np.ones(n)
    puff_modes = int(p["puff_modes"])
    for _ in range(puff_modes):
        period = rng.uniform(*p["puff_period_s"])
        modulation += float(p["puff_amplitude"]) / puff_modes * np.sin(
            2 * math.pi * t_rel / period + rng.uniform(0, 2 * math.pi))
    modulation = np.clip(modulation, 0.1, None)
    q0_kgps = float(p["emission_kgph"]) / 3600.0
    mass = q0_kgps * total / n * modulation  # kg per particle

    modes = int(p["turbulence_modes"])
    lo, hi = p["turbulence_wavelength_m"]
    wavelength = np.exp(rng.uniform(np.log(lo), np.log(hi), modes))
    k_dir = rng.uniform(0, 2 * math.pi, modes)
    k_vec = (2 * math.pi / wavelength)[:, None] * np.stack([np.cos(k_dir), np.sin(k_dir)], axis=1)
    sigma_turb = float(p["turbulence_intensity"]) * speed
    amp = sigma_turb * math.sqrt(2.0 / modes) * np.stack([-np.sin(k_dir), np.cos(k_dir)], axis=1)
    phi = rng.uniform(0, 2 * math.pi, modes)
    diffusivity = float(p["diffusivity_m2ps"])

    pos = rng.normal(0.0, float(p["source_sigma_m"]), (n, 2))
    step = float(p["step_s"])
    t = t_start
    snapshots = []
    for target in frame_times:
        while t < target - 1e-9:
            t_next = min(t + step, target)
            n_act = int(np.searchsorted(t_rel, t_next, side="left"))
            if n_act:
                x = pos[:n_act]
                h = t_next - np.maximum(t_rel[:n_act], t)
                phase = (x - wind * t) @ k_vec.T + phi
                vel = wind + np.cos(phase) @ amp
                pos[:n_act] = x + vel * h[:, None] + np.sqrt(2 * diffusivity * h)[:, None] * rng.standard_normal((n_act, 2))
            t = t_next
        n_alive = int(np.searchsorted(t_rel, target, side="left"))
        snapshots.append((pos[:n_alive].copy(), n_alive))

    # source pixel: upwind of the centre so the plume stays inside the scene
    e_hat, n_hat = bearing_unit(toward)
    offset = float(p["source_offset_fraction"]) * size
    src_col = size / 2 - offset * e_hat
    src_row = size / 2 + offset * n_hat

    height = float(p.get("plume_height_m", 0.0))
    angles = list(p.get("view_angles_deg", [0.0, 0.0, 0.0]))
    track = float(p.get("track_bearing_deg", 0.0))
    par = [parallax_offset_px(height, a, track, gsd) for a in angles]

    psf = float(p["psf_sigma_px"])
    pix = []
    clean = np.zeros((3, size, size), dtype=np.float32)
    for k, (xy, n_alive) in enumerate(snapshots):
        cols = src_col + xy[:, 0] / gsd + par[k][0]
        rows = src_row - xy[:, 1] / gsd + par[k][1]
        pix.append((rows, cols))
        column = splat(rows, cols, mass[:n_alive], (size, size)) / (gsd * gsd)  # kg/m2
        clean[k] = ndimage.gaussian_filter(column / PPM_M_TO_KG_M2, psf, mode="constant")

    flow = np.zeros((2, 2, size, size), dtype=np.float32)
    flow_bw = np.full((2, 2, size, size), np.nan, dtype=np.float32)
    mean_velocity = []
    for pair, (a, b) in enumerate(((0, 1), (1, 2))):
        n_a = snapshots[a][1]
        rows_a, cols_a = pix[a]
        du = pix[b][1][:n_a] - cols_a
        dv = pix[b][0][:n_a] - rows_a
        m = mass[:n_a]
        den = ndimage.gaussian_filter(splat(rows_a, cols_a, m, (size, size)), psf, mode="constant")
        ok = den > den.max() * 1e-6
        for ch, d in enumerate((du, dv)):
            num = ndimage.gaussian_filter(splat(rows_a, cols_a, m * d, (size, size)), psf, mode="constant")
            flow[pair, ch][ok] = (num[ok] / den[ok]).astype(np.float32)
        # backward truth (frame b -> frame a), defined only where the mass at b already existed at a.
        # Mass released between the two frames has no earlier position; pixels it dominates are NaN.
        rows_b, cols_b = pix[b][0][:n_a], pix[b][1][:n_a]
        den_old = ndimage.gaussian_filter(splat(rows_b, cols_b, m, (size, size)), psf, mode="constant")
        den_all = ndimage.gaussian_filter(splat(pix[b][0], pix[b][1], mass[:snapshots[b][1]], (size, size)), psf, mode="constant")
        ok_b = (den_all > den_all.max() * 1e-6) & (den_old > 0.8 * den_all)
        for ch, d in enumerate((-du, -dv)):
            num = ndimage.gaussian_filter(splat(rows_b, cols_b, m * d, (size, size)), psf, mode="constant")
            flow_bw[pair, ch][ok_b] = (num[ok_b] / den_old[ok_b]).astype(np.float32)
        dt = frame_times[b] - frame_times[a]
        inside =(rows_a >= 0) & (rows_a < size) & (cols_a >= 0) & (cols_a < size)
        wsum = m[inside].sum()
        # physical (parallax removed) mass-weighted mean displacement of the mass inside the scene
        mu = float((m[inside] * du[inside]).sum() / wsum) - (par[b][0] - par[a][0])
        mv = float((m[inside] * dv[inside]).sum() / wsum) - (par[b][1] - par[a][1])
        mean_velocity.append([mu * gsd / dt, -mv * gsd / dt])

    meta = dict(p)
    meta.update({
        "frame_times_s": frame_times,
        "source_row": float(src_row),
        "source_col": float(src_col),
        "history_s": float(history),
        "emission_mean_kgph": float(mass.sum() / total * 3600.0),
        "parallax_px": [[float(a), float(b)] for a, b in par],
        "plume_velocity_east_north_mps": mean_velocity,
        "source_kind": "synthetic",
    })
    return {"clean": clean, "flow": flow, "flow_bw": flow_bw, "meta": meta}


def add_noise(clean: np.ndarray, sigma: float, clutter_sigma: float, seed) -> np.ndarray:
    """Per-frame white noise plus ground-fixed clutter shared by all frames.

    Only generator draws, multiplications and additions are used, so the result is reproducible
    from the seed. The manifest stores a hash of every fixed evaluation sample to detect drift.
    """
    rng = np.random.default_rng(seed)
    _, h, w = clean.shape
    out = clean.astype(np.float32) + rng.standard_normal(clean.shape, dtype=np.float32) * np.float32(sigma)
    cell = 8
    coarse = rng.standard_normal((h // cell + 2, w // cell + 2), dtype=np.float32)
    rr = np.arange(h, dtype=np.float32) / cell
    cc = np.arange(w, dtype=np.float32) / cell
    r0 = rr.astype(np.int64)
    c0 = cc.astype(np.int64)
    fr = (rr - r0)[:, None]
    fc = (cc - c0)[None, :]
    clutter = (coarse[r0][:, c0] * (1 - fr) * (1 - fc) + coarse[r0][:, c0 + 1] * (1 - fr) * fc
               + coarse[r0 + 1][:, c0] * fr * (1 - fc) + coarse[r0 + 1][:, c0 + 1] * fr * fc)
    return (out + (clutter * np.float32(clutter_sigma))[None]).astype(np.float32)


def valid_mask(clean_frame: np.ndarray, noise_sigma: float, floor_ppm_m: float) -> np.ndarray:
    """Pixels where the true signal is large enough for a motion truth to be meaningful."""
    return clean_frame >= max(float(floor_ppm_m), float(noise_sigma))
