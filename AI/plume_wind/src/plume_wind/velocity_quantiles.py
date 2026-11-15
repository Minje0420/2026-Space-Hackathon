"""Project upper-flow-tail aggregation hypothesis, not a paper reproduction.

Direction reuses the existing componentwise median/wmedian flow vector.
Magnitude is an unweighted q75/q90 of observed pixel flow projected onto that
estimated direction. All masks/abstention rules remain the pinned v3 rules.
There is no truth, plume source, wind or emission-rate input and no performance
promise. One forward/backward inference per adjacent pair serves all variants.
"""
from __future__ import annotations

import math

import numpy as np

from . import v3 as physics
from .geometry import flow_to_velocity

QUANTILES = (("q75", 0.75), ("q90", 0.90))


def selection_mask(frame_a, fw, bw, texture, level):
    """The exact observed-signal/FB/texture/fallback mask of v3.pair_flow_vector."""
    k_sigma, use_fb, fb_abs, fb_rel, min_px = physics.LEVELS[level]
    z = physics._smoothed_signal(frame_a)
    mask = z > k_sigma
    if use_fb:
        mask &= physics.forward_backward_error(fw, bw) < fb_abs + fb_rel * np.hypot(fw[0], fw[1])
        if texture is not None:
            mask &= texture > 0.05
    if level == "always" and mask.sum() < min_px:
        mask = z >= np.quantile(z, 0.98)
    return mask


def quantile_pair_vector(frame_a, fw, bw, texture, level, base_agg, quantile):
    """Return native (u,v,n) using the pinned direction and projected magnitude."""
    if base_agg not in physics.AGGREGATORS or quantile not in (0.75, 0.90):
        raise ValueError("use median/wmedian direction and q75/q90 magnitude")
    base = physics.pair_flow_vector(frame_a, fw, bw, texture, level, base_agg)
    if base is None:
        return None
    norm = math.hypot(base[0], base[1])
    if not math.isfinite(norm) or norm <= 0:
        return None
    mask = selection_mask(frame_a, fw, bw, texture, level)
    if int(mask.sum()) != base[2]:
        raise RuntimeError("quantile observed mask differs from the pinned direction mask")
    unit = np.asarray(base[:2], dtype=np.float64) / norm
    projected = fw[0][mask].astype(np.float64) * unit[0] + fw[1][mask].astype(np.float64) * unit[1]
    magnitude = float(np.quantile(projected, quantile, method="linear"))
    if not math.isfinite(magnitude) or magnitude <= 0:
        return None
    return float(magnitude * unit[0]), float(magnitude * unit[1]), base[2]


def quantile_variant_rules():
    return {f"{base}_{name}|{level}": {
                "aggregation": f"{base}_{name}", "base_aggregation": base, "magnitude_quantile": quantile,
                "direction": "pinned componentwise median/wmedian unit vector",
                "magnitude": "unweighted linear quantile of selected pixel-flow projection onto estimated direction",
                "level": level, "rule": list(rule), "pair_combination": "valid-pixel-count weighted east/north mean",
            }
            for base in physics.AGGREGATORS for name, quantile in QUANTILES for level, rule in physics.LEVELS.items()}


def velocity_quantile_variants(frames, times_s, gsd_m, flow_fn, bin_rule="none", flow_filter=None):
    """All16 hypotheses from one set of forward/backward flow fields."""
    k = physics.bin_factor(bin_rule, gsd_m)
    f = physics.bin_frames(np.asarray(frames, dtype=np.float32), k)
    if flow_filter is not None:
        f = np.asarray(flow_filter(f), dtype=np.float32)
    gsd = gsd_m * k
    pairs = []
    for index in range(f.shape[0] - 1):
        fw, texture = flow_fn(f[index], f[index + 1])
        bw, _ = flow_fn(f[index + 1], f[index])
        pairs.append((f[index], fw, bw, texture, float(times_s[index + 1] - times_s[index])))
    out = {}
    for base in physics.AGGREGATORS:
        for name, quantile in QUANTILES:
            for level in physics.LEVELS:
                east_north, weights = [], []
                for frame_a, fw, bw, texture, dt in pairs:
                    vector = quantile_pair_vector(frame_a, fw, bw, texture, level, base, quantile)
                    if vector is not None:
                        east_north.append(flow_to_velocity(vector[0], vector[1], gsd, dt))
                        weights.append(vector[2])
                result = None
                if east_north:
                    weight = np.asarray(weights, dtype=np.float64)
                    east = float(np.sum(weight * [value[0] for value in east_north]) / weight.sum())
                    north = float(np.sum(weight * [value[1] for value in east_north]) / weight.sum())
                    if math.isfinite(east) and math.isfinite(north) and math.hypot(east, north) > 0:
                        result = [east, north]
                out[f"{base}_{name}|{level}"] = result
    return out
