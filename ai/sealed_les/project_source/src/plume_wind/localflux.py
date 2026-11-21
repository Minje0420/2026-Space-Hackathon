"""Emission rate from SECTIONAL velocities instead of one plume-wide velocity.

The emission rate is the mass crossing a line across the plume per second: (mass per metre along the plume at
that line) x (speed at that line). Version 3 multiplies every line by one plume-wide speed. Here each transect
(a 1-pixel-wide line across the plume) gets its own speed. No additional learned model is involved.

How the speed of a transect is measured
  slab     signal-weighted median of the trusted per-pixel flow vectors in the transects around it
  smooth   per-pixel flow smoothed over trusted pixels (signal-weighted), then averaged over the transect
  stripe   no optical flow: the mass-per-metre profile along the plume is compared between the two frames, and
           the shift of its bumps and gaps around the transect gives the speed. Summing across the plume
           removes most of the noise before anything is tracked.

How the transects are combined into one emission rate
  (plain)  median over all transects; transects without a measured speed take an interpolated one
  _cons    mass conservation: the flux must be the same through every transect, so only transects with a
           measured speed vote, weighted by how well they were measured (weighted median)
           The weight is the quality of the speed measurement only (trusted pixels, or match quality), never the
           amount of gas: weighting by gas would favour dense puffs and bias the result upward.

Estimator names: sec_slab, sec_slab_cons, sec_smooth, sec_smooth_cons, stripe, stripe_cons. All in kg/h, NaN = no estimate.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from .confidence import forward_backward_error
from .synth import PPM_M_TO_KG_M2
from .v3 import LEVELS, _smoothed_signal, _weighted_median

MODES = ("sec_slab", "sec_smooth", "stripe")
LOCAL_ESTIMATORS = tuple(n for m in MODES for n in (m, m + "_cons"))


def reliable_mask(frame_a, fw, bw, texture, level: str = "strict"):
    """Pixels whose motion is trusted under an abstention level of v3 (same rule as v3.pair_flow_vector)."""
    k_sigma, use_fb, fb_abs, fb_rel, _ = LEVELS[level]
    mask = _smoothed_signal(frame_a) > k_sigma
    if use_fb:
        mask &= forward_backward_error(fw, bw) < fb_abs + fb_rel * np.hypot(fw[0], fw[1])
        if texture is not None:
            mask &= texture > 0.05
    return mask


def plume_axis(frame, mask, source_rc):
    """Unit vector (east, north) from the source to the signal-weighted centre of the plume area, or None."""
    if mask is None or mask.sum() < 4:
        return None
    w = np.clip(np.asarray(frame, dtype=np.float64), 0, None) * mask
    if w.sum() <= 0:
        return None
    rows, cols = np.indices(w.shape)
    de = float((w * (cols - source_rc[1])).sum() / w.sum())
    dn = -float((w * (rows - source_rc[0])).sum() / w.sum())
    norm = math.hypot(de, dn)
    return (de / norm, dn / norm) if norm > 1.0 else None


class Transects:
    """1-pixel transects across the plume, numbered downwind from the source."""

    def __init__(self, shape, mask, source_rc, axis_en, ecfg: dict):
        e_hat, n_hat = axis_en
        rows, cols = np.indices(shape)
        dc, dr = cols - source_rc[1], rows - source_rc[0]
        self.along = dc * e_hat - dr * n_hat
        self.cross = dc * n_hat + dr * e_hat
        self.axis = (e_hat, n_hat)
        self.start = float(ecfg["band_start_px"])
        self.valid = bool(mask is not None and mask.sum() >= 4 and float(self.along[mask].max() + 0.5) > self.start + 2)
        if not self.valid:
            return
        extent = float(self.along[mask].max() + 0.5)
        self.half_width = float(np.abs(self.cross[mask]).max() + 2.0)
        self.n = int(math.floor(0.8 * extent - self.start))
        self.valid = self.n >= 3
        self.slab = np.floor(self.along - self.start).astype(int)
        self.inside = np.abs(self.cross) <= self.half_width

    def profile(self, frame, n=None):
        """Sum of the frame across the plume for transects 0..n-1 (ppm*m * px)."""
        n = self.n if n is None else n
        ok = self.inside & (self.slab >= 0) & (self.slab < n)
        return np.bincount(self.slab[ok], weights=np.asarray(frame, dtype=np.float64)[ok], minlength=n)

    def reach(self):
        """Number of transects that still lie inside the image along the plume axis."""
        centre = (np.abs(self.cross) <= 1.0) & (self.slab >= 0)
        return int(self.slab[centre].max()) + 1 if centre.any() else self.n


def speeds_from_flow(tr: Transects, frame, flow_px, reliable, gsd_m, dt_s, mode: str, window: int = 3, min_px: int = 6, smooth_px: float = 3.0):
    """Per-transect speed along the plume (m/s; NaN where not measured) and a weight, from a per-pixel flow field."""
    e_hat, n_hat = tr.axis
    v_along = (flow_px[0] * e_hat - flow_px[1] * n_hat) * gsd_m / dt_s
    rel = np.asarray(reliable, dtype=bool) & np.isfinite(v_along) & tr.inside & (tr.slab >= 0) & (tr.slab < tr.n)
    sig = np.clip(np.asarray(frame, dtype=np.float64), 0, None)
    v, w = np.full(tr.n, np.nan), np.zeros(tr.n)
    if mode == "sec_slab":
        rs, rv, rw = tr.slab[rel], v_along[rel], np.clip(sig[rel], 1e-12, None)
        for k in range(tr.n):
            near = np.abs(rs - k) <= window
            if near.sum() >= min_px:
                v[k], w[k] = _weighted_median(rv[near], rw[near]), float(near.sum())
        return v, w
    weight = sig * rel
    den = ndimage.gaussian_filter(weight, smooth_px, mode="constant")
    num = ndimage.gaussian_filter(weight * np.where(rel, v_along, 0.0), smooth_px, mode="constant")
    known = den > 1e-3 * max(float(den.max()), 1e-30)
    field = np.where(known, num / np.maximum(den, 1e-30), 0.0)
    ok = known & tr.inside & (tr.slab >= 0) & (tr.slab < tr.n)
    wsum = np.bincount(tr.slab[ok], weights=(sig * den)[ok], minlength=tr.n)
    vsum = np.bincount(tr.slab[ok], weights=(sig * den * field)[ok], minlength=tr.n)
    count = np.bincount(tr.slab[rel], minlength=tr.n)[:tr.n]
    got = wsum > 0
    v[got], w[got] = vsum[got] / wsum[got], np.maximum(count[got], 0.5)
    return v, w


def speeds_from_stripes(tr: Transects, frame_a, frame_b, gsd_m, dt_s, half_window: int = 10, max_shift_px: int = 60, min_corr: float = 0.6):
    """Per-transect speed from the shift of the mass-per-metre profile between two frames (no optical flow)."""
    v, w = np.full(tr.n, np.nan), np.zeros(tr.n)
    n_b = min(tr.reach(), tr.n + max_shift_px + half_window)
    pa, pb = tr.profile(frame_a), tr.profile(frame_b, n_b)
    L = half_window
    for c in range(L, tr.n - L):
        a = pa[c - L:c + L + 1]
        a = a - a.mean()
        na = math.sqrt(float((a * a).sum()))
        if na <= 0:
            continue
        lo, hi = -min(3, c - L), min(max_shift_px, n_b - (c + L + 1))
        if hi - lo < 2:
            continue
        corr = np.full(hi - lo + 1, -1.0)
        for j, s in enumerate(range(lo, hi + 1)):
            b = pb[c - L + s:c + L + 1 + s]
            b = b - b.mean()
            nb = math.sqrt(float((b * b).sum()))
            if nb > 0:
                corr[j] = float((a * b).sum()) / (na * nb)
        j = int(np.argmax(corr))
        if corr[j] < min_corr or j == 0 or j == len(corr) - 1:
            continue  # weak match, or the best match sits on the edge of the search range
        y0, y1, y2 = corr[j - 1], corr[j], corr[j + 1]
        d = y0 - 2 * y1 + y2
        shift = lo + j + (0.5 * (y0 - y2) / d if d < 0 else 0.0)
        v[c], w[c] = shift * gsd_m / dt_s, corr[j]
    return v, w


def combine(line_kg_per_m, v, w, fallback_speed=None, min_measured: int = 3):
    """(plain, cons) emission rates in kg/h from per-transect mass per metre and speeds."""
    line = np.asarray(line_kg_per_m, dtype=np.float64)
    got = np.isfinite(v) & (w > 0)
    plain = cons = math.nan
    if got.sum() >= 1:
        idx = np.arange(len(v))
        filled = np.interp(idx, idx[got], v[got])
        plain = float(np.median(line * filled)) * 3600.0
    elif fallback_speed is not None and np.isfinite(fallback_speed) and fallback_speed > 0:
        plain = float(np.median(line)) * fallback_speed * 3600.0
    if got.sum() >= min_measured:
        cons = _weighted_median(line[got] * v[got], np.clip(w[got], 1e-12, None)) * 3600.0
    return plain, cons


def pair_emissions(frame_a, frame_b, mask, source_rc, axis_en, gsd_m, dt_s, ecfg: dict, flow_px=None, reliable=None, fallback_speed=None) -> dict:
    """All sectional estimators for one frame pair. frame_a / frame_b: enhancement (ppm*m), ideally noise-reduced.
    axis_en: unit vector (east, north) of the plume direction. flow_px / reliable may be None (stripe only)."""
    out = {k: math.nan for k in LOCAL_ESTIMATORS}
    if axis_en is None:
        return out
    tr = Transects(np.shape(frame_a), mask, source_rc, axis_en, ecfg)
    if not tr.valid:
        return out
    line = tr.profile(frame_a) * PPM_M_TO_KG_M2 * gsd_m  # kg per metre along the plume
    for mode in MODES:
        if mode == "stripe":
            v, w = speeds_from_stripes(tr, frame_a, frame_b, gsd_m, dt_s)
        elif flow_px is None:
            continue
        else:
            v, w = speeds_from_flow(tr, frame_a, flow_px, reliable, gsd_m, dt_s, mode)
        out[mode], out[mode + "_cons"] = combine(line, v, w, fallback_speed)
    return out
