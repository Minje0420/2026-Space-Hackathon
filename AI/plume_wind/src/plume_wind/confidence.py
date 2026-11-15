"""Which motion vectors may be reported."""
from __future__ import annotations

import numpy as np
from scipy import ndimage

from .flow_classic import warp


def signal_mask(frame: np.ndarray, k_sigma: float, smooth_px: float) -> np.ndarray:
    """Pixels whose smoothed enhancement stands k robust sigmas above the scene background."""
    s = ndimage.gaussian_filter(np.asarray(frame, dtype=np.float64), smooth_px, mode="nearest")
    med = np.median(s)
    mad = 1.4826 * np.median(np.abs(s - med))
    return s > med + k_sigma * max(mad, 1e-12)


def forward_backward_error(flow_ab: np.ndarray, flow_ba: np.ndarray) -> np.ndarray:
    """|f_ab(x) + f_ba(x + f_ab(x))| in px. Small where the two directions agree."""
    u, v = flow_ab[0].astype(np.float64), flow_ab[1].astype(np.float64)
    bu = warp(flow_ba[0].astype(np.float64), u, v)
    bv = warp(flow_ba[1].astype(np.float64), u, v)
    return np.hypot(u + bu, v + bv)


def confidence_mask(frame_a, flow_ab, flow_ba, texture, cfg: dict) -> np.ndarray:
    """Signal present, forward/backward consistent, and (when available) enough texture."""
    mask = signal_mask(frame_a, cfg["signal_sigma"], cfg["signal_smooth_px"])
    fb = forward_backward_error(flow_ab, flow_ba)
    mag = np.hypot(flow_ab[0], flow_ab[1])
    mask &= fb < cfg["fb_abs_px"] + cfg["fb_rel"] * mag
    if texture is not None:
        mask &= texture > cfg["texture_min"]
    return mask
