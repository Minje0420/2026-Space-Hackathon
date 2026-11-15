"""Version 3: the target is the emission rate, scored as "within +-X % of the truth".

Stages, each with several interchangeable choices:
  flow input filter -> motion (RAFT / LK, optionally on area-averaged frames) -> one plume velocity
  (aggregation rule x abstention level) -> emission input filter -> plume mask -> emission estimator.

Only numpy/scipy here. Learned parts live in nets.py and are passed in as arrays or callables.
A sample that produces no number counts as a failure at every tolerance.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage, signal

from .confidence import forward_backward_error
from .geometry import flow_to_velocity
from .synth import PPM_M_TO_KG_M2

THRESHOLDS = (0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50)
SUBSETS = ("all", "gsd_ge10", "snr_ge4", "gsd_ge10_snr_ge4")
AGGREGATORS = ("median", "wmedian")
LEVELS = {
    # signal_sigma, use forward/backward check, fb_abs_px, fb_rel, min_pixels
    "strict": (3.0, True, 0.5, 0.1, 12),
    "relaxed": (3.0, True, 1.0, 0.2, 6),
    "signal": (3.0, False, 0.0, 0.0, 6),
    "always": (2.0, False, 0.0, 0.0, 1),
}
ESTIMATORS = ("ime", "ime_p95", "band", "csf_median", "csf_trim", "blend", "blend3")


# ---------------------------------------------------------------- frames

def bin_factor(rule: str, gsd_m: float) -> int:
    """Area-average factor. 'to10m' / 'to20m' bring finer scenes to about that sampling; coarser scenes are untouched."""
    if rule == "none":
        return 1
    target = {"to10m": 10.0, "to20m": 20.0}[rule]
    return max(1, int(round(target / gsd_m))) if gsd_m < target else 1


def bin_frames(frames: np.ndarray, k: int) -> np.ndarray:
    if k == 1:
        return frames
    t, h, w = frames.shape
    h2, w2 = h // k * k, w // k * k
    return frames[:, :h2, :w2].reshape(t, h2 // k, k, w2 // k, k).mean(axis=(2, 4))


def robust_sigma(frame: np.ndarray) -> float:
    med = np.median(frame)
    return float(1.4826 * np.median(np.abs(frame - med)))


def _bilateral(frame: np.ndarray, radius: int = 3, sigma_s: float = 1.5) -> np.ndarray:
    f = np.asarray(frame, dtype=np.float64)
    sigma_r = max(2.0 * robust_sigma(f), 1e-9)
    pad = np.pad(f, radius, mode="reflect")
    num = np.zeros_like(f)
    den = np.zeros_like(f)
    h, w = f.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            g = pad[radius + dy:radius + dy + h, radius + dx:radius + dx + w]
            wgt = math.exp(-(dx * dx + dy * dy) / (2 * sigma_s * sigma_s)) * np.exp(-((g - f) ** 2) / (2 * sigma_r * sigma_r))
            num += wgt * g
            den += wgt
    return num / den


def apply_filter(name: str, frames: np.ndarray) -> np.ndarray:
    """Classical noise filters. 'tmean' returns ONE frame, the plain time average (for emission only):
    for a steadily fed plume the average of the frames has the same expected mass, with less noise."""
    f = np.asarray(frames, dtype=np.float64)
    if name == "none":
        return f
    if name == "gauss1":
        return np.stack([ndimage.gaussian_filter(x, 1.0, mode="nearest") for x in f])
    if name == "gauss2":
        return np.stack([ndimage.gaussian_filter(x, 2.0, mode="nearest") for x in f])
    if name == "median3":
        return np.stack([ndimage.median_filter(x, 3, mode="nearest") for x in f])
    if name == "wiener5":
        return np.stack([signal.wiener(x, 5) for x in f])
    if name == "bilateral":
        return np.stack([_bilateral(x) for x in f])
    if name == "tmean":
        return f.mean(axis=0, keepdims=True)
    raise ValueError(f"unknown filter {name}")


FILTERS = ("none", "gauss1", "gauss2", "median3", "wiener5", "bilateral")
EMISSION_FILTERS = FILTERS + ("tmean",)


# ---------------------------------------------------------------- one velocity from a flow field

def _smoothed_signal(frame, smooth_px=1.5):
    s = ndimage.gaussian_filter(np.asarray(frame, dtype=np.float64), smooth_px, mode="nearest")
    med = np.median(s)
    mad = max(1.4826 * np.median(np.abs(s - med)), 1e-12)
    return (s - med) / mad


def _weighted_median(values, weights):
    order = np.argsort(values)
    c = np.cumsum(weights[order])
    return float(values[order][np.searchsorted(c, 0.5 * c[-1])])


def pair_flow_vector(frame_a, fw, bw, texture, level: str, agg: str):
    """(u, v, n_pixels) in px for one pair, or None when the level's rule leaves too few pixels."""
    k_sigma, use_fb, fb_abs, fb_rel, min_px = LEVELS[level]
    z = _smoothed_signal(frame_a)
    mask = z > k_sigma
    if use_fb:
        mask &= forward_backward_error(fw, bw) < fb_abs + fb_rel * np.hypot(fw[0], fw[1])
        if texture is not None:
            mask &= texture > 0.05
    if level == "always" and mask.sum() < min_px:
        mask = z >= np.quantile(z, 0.98)
    n = int(mask.sum())
    if n < min_px:
        return None
    u, v = fw[0][mask].astype(np.float64), fw[1][mask].astype(np.float64)
    if agg == "median":
        return float(np.median(u)), float(np.median(v)), n
    w = np.clip(z[mask], 1e-6, None)
    return _weighted_median(u, w), _weighted_median(v, w), n


def velocity_variants(frames, times_s, gsd_m, flow_fn, bin_rule: str = "none", flow_filter=None) -> dict:
    """Every aggregation x abstention variant from ONE set of flow fields.
    Returns {"<agg>|<level>": [east_mps, north_mps] or None}. flow_filter: callable frames -> frames."""
    k = bin_factor(bin_rule, gsd_m)
    f = bin_frames(np.asarray(frames, dtype=np.float32), k)
    if flow_filter is not None:
        f = np.asarray(flow_filter(f), dtype=np.float32)
    gsd = gsd_m * k
    pairs = []
    for a in range(f.shape[0] - 1):
        fw, tex = flow_fn(f[a], f[a + 1])
        bw, _ = flow_fn(f[a + 1], f[a])
        pairs.append((f[a], fw, bw, tex, float(times_s[a + 1] - times_s[a])))
    out = {}
    for agg in AGGREGATORS:
        for level in LEVELS:
            en, wts = [], []
            for frame_a, fw, bw, tex, dt in pairs:
                r = pair_flow_vector(frame_a, fw, bw, tex, level, agg)
                if r is not None:
                    en.append(flow_to_velocity(r[0], r[1], gsd, dt))
                    wts.append(r[2])
            if en:
                w = np.asarray(wts, dtype=np.float64)
                e = float(np.sum(w * [x[0] for x in en]) / w.sum())
                n = float(np.sum(w * [x[1] for x in en]) / w.sum())
                out[f"{agg}|{level}"] = [e, n] if math.hypot(e, n) > 0 else None
            else:
                out[f"{agg}|{level}"] = None
    return out


# ---------------------------------------------------------------- masks

def attach_to_source(above: np.ndarray, source_rc, near_px: float) -> np.ndarray:
    labels, count = ndimage.label(above, structure=np.ones((3, 3), dtype=bool))
    if count == 0:
        return np.zeros_like(above)
    rows, cols = np.indices(above.shape)
    near = np.hypot(rows - source_rc[0], cols - source_rc[1]) <= near_px
    keep = np.unique(labels[near & above])
    keep = keep[keep > 0]
    return np.isin(labels, keep)


def threshold_mask(frame, source_rc, ecfg: dict) -> np.ndarray:
    return attach_to_source(_smoothed_signal(frame, ecfg["mask_smooth_px"]) > ecfg["mask_sigma"], source_rc, ecfg["near_source_px"])


def truth_mask(clean_frame, fraction: float = 0.03) -> np.ndarray:
    """Where the noise-free plume is. Used as the training target of the mask model and as an upper bound."""
    peak = float(np.percentile(clean_frame, 99.9))
    return np.asarray(clean_frame) >= max(fraction * peak, 1e-9)


# ---------------------------------------------------------------- emission estimators

def _along_cross(shape, source_rc, east_mps, north_mps):
    speed = math.hypot(east_mps, north_mps)
    ux, vy = east_mps / speed, -north_mps / speed
    rows, cols = np.indices(shape)
    dc, dr = cols - source_rc[1], rows - source_rc[0]
    return dc * ux + dr * vy, -dc * vy + dr * ux


def frame_emissions(frame, mask, source_rc, east_mps, north_mps, gsd_m, ecfg: dict, fallback: bool) -> dict:
    """All estimators for one frame, kg/h. Missing values are NaN.

    ime        mass in mask / farthest downwind mask pixel
    ime_p95    same mass, length from the 95 % point of the mass along the wind (one far noise pixel cannot stretch it)
    band       mean line density in a downwind band (every pixel counted, noise averages out)
    csf_median median over 1 px transects of the mass crossing each transect
    csf_trim   20 % trimmed mean of the same transects
    blend      mean of ime and band (their biases have opposite signs)
    blend3     median of ime_p95, band, csf_median
    fallback: when no mask is attached to the source, use a fixed-width band toward the image edge instead of giving up.
    """
    out = {k: math.nan for k in ESTIMATORS}
    speed = math.hypot(east_mps, north_mps)
    if not np.isfinite(speed) or speed <= 0:
        return out
    frame = np.asarray(frame, dtype=np.float64)
    along, cross = _along_cross(frame.shape, source_rc, east_mps, north_mps)
    pixel_kg = PPM_M_TO_KG_M2 * gsd_m * gsd_m
    start = float(ecfg["band_start_px"])
    have_mask = mask is not None and mask.sum() >= 4 and float(along[mask].max() + 0.5) > start + 2
    if have_mask:
        extent = float(along[mask].max() + 0.5)
        half_width = float(np.abs(cross[mask]).max() + 2.0)
        mass = float(frame[mask].sum() * pixel_kg)
        out["ime"] = speed * mass / (extent * gsd_m) * 3600.0
        w = np.clip(frame[mask], 0, None)
        if w.sum() > 0:
            order = np.argsort(along[mask])
            c = np.cumsum(w[order])
            p95 = float(along[mask][order][np.searchsorted(c, 0.95 * c[-1])]) + 0.5
            if p95 > 1:
                out["ime_p95"] = speed * mass / (p95 / 0.95 * gsd_m) * 3600.0
    elif fallback:
        centre = np.abs(cross) <= 1.0
        reach = float(along[centre].max()) if centre.any() else 0.0
        extent, half_width = 0.6 * reach / 0.8, float(ecfg.get("fallback_half_width_px", 8.0))
        if extent <= start + 2:
            return out
    else:
        return out
    stop = 0.8 * extent
    band = (along >= start) & (along < stop) & (np.abs(cross) <= half_width)
    if stop - start >= 1 and band.any():
        out["band"] = speed * float(frame[band].sum() * pixel_kg) / ((stop - start) * gsd_m) * 3600.0
        slab = np.floor(along[band] - start).astype(int)
        n_slab = int(math.floor(stop - start))
        if n_slab >= 3:
            ok = slab < n_slab
            line = np.bincount(slab[ok], weights=frame[band][ok], minlength=n_slab) * pixel_kg / gsd_m
            out["csf_median"] = speed * float(np.median(line)) * 3600.0
            srt = np.sort(line)
            cut = int(0.2 * n_slab)
            out["csf_trim"] = speed * float(srt[cut:n_slab - cut].mean()) * 3600.0
    if np.isfinite(out["ime"]) and np.isfinite(out["band"]):
        out["blend"] = 0.5 * (out["ime"] + out["band"])
    trio = [out[k] for k in ("ime_p95", "band", "csf_median") if np.isfinite(out[k])]
    if len(trio) >= 2:
        out["blend3"] = float(np.median(trio))
    return out


def sequence_emissions(frames, masks, source_rc, east_mps, north_mps, gsd_m, ecfg: dict, fallback: bool) -> dict:
    """Median over frames of each estimator. masks: None (threshold mask per frame) or bool [T,H,W]."""
    per = []
    for t in range(len(frames)):
        m = threshold_mask(frames[t], source_rc, ecfg) if masks is None else attach_to_source(masks[min(t, len(masks) - 1)], source_rc, ecfg["near_source_px"])
        per.append(frame_emissions(frames[t], m, source_rc, east_mps, north_mps, gsd_m, ecfg, fallback))
    out = {}
    for k in ESTIMATORS:
        v = [p[k] for p in per if np.isfinite(p[k])]
        out[k] = float(np.median(v)) if v else math.nan
    return out


def sequence_emissions_both(frames, attached_masks, source_rc, east_mps, north_mps, gsd_m, ecfg: dict):
    """Fast path for the grid: masks are already attached to the source. Returns (without fallback, with fallback);
    the fallback is only computed for frames where the mask gave nothing."""
    per0, per1 = [], []
    for t in range(len(frames)):
        e0 = frame_emissions(frames[t], attached_masks[t], source_rc, east_mps, north_mps, gsd_m, ecfg, False)
        per0.append(e0)
        per1.append(e0 if np.isfinite(e0["band"]) or np.isfinite(e0["ime"]) else
                    frame_emissions(frames[t], attached_masks[t], source_rc, east_mps, north_mps, gsd_m, ecfg, True))
    outs = []
    for per in (per0, per1):
        out = {}
        for k in ESTIMATORS:
            v = [p[k] for p in per if np.isfinite(p[k])]
            out[k] = float(np.median(v)) if v else math.nan
        outs.append(out)
    return outs[0], outs[1]


# ---------------------------------------------------------------- scoring

def subset_masks(meta: list) -> dict:
    gsd = np.array([m["gsd_m"] for m in meta])
    snr = np.array([m["snr"] for m in meta])
    return {"all": np.ones(len(meta), dtype=bool), "gsd_ge10": gsd >= 10, "snr_ge4": snr >= 4, "gsd_ge10_snr_ge4": (gsd >= 10) & (snr >= 4)}


def success_record(estimates, truth, subsets: dict) -> dict:
    """Success = |estimate - truth| / truth <= tolerance. No estimate = failure. Counts, not rates, so
    nothing is hidden: n is always the full subset size."""
    est = np.asarray(estimates, dtype=np.float64)
    truth = np.asarray(truth, dtype=np.float64)
    rel = np.abs(est - truth) / truth
    rec = {}
    for name, m in subsets.items():
        r = rel[m]
        got = np.isfinite(r)
        rec[name] = {
            "n": int(m.sum()), "reported": int(got.sum()),
            "success": {f"{int(round(t * 100))}": int((r[got] <= t).sum()) for t in THRESHOLDS},
            "median_abs_rel_error_reported": float(np.median(r[got])) if got.any() else None,
            "p90_abs_rel_error_reported": float(np.percentile(r[got], 90)) if got.any() else None,
            "median_signed_rel_error_reported": float(np.median(((est - truth) / truth)[m][got])) if got.any() else None,
            "wrong_over_50pct": int((r[got] > 0.5).sum()),
        }
    return rec


def calibration_factor(estimates, truth) -> float:
    """One multiplicative correction: exp(median(log(truth / estimate))) over samples with a positive estimate."""
    est = np.asarray(estimates, dtype=np.float64)
    truth = np.asarray(truth, dtype=np.float64)
    ok = np.isfinite(est) & (est > 0)
    return float(np.exp(np.median(np.log(truth[ok] / est[ok])))) if ok.sum() >= 20 else 1.0
