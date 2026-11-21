"""Frames -> motion vectors -> plume velocity -> emission rate. Shared by every flow method."""
from __future__ import annotations

from typing import Callable

import numpy as np

from .confidence import confidence_mask
from .emission import emission_rates
from .flow_classic import phase_correlation, pyramid_lk
from .geometry import flow_to_velocity, parallax_flow_px, speed_bearing

FlowFn = Callable[[np.ndarray, np.ndarray], tuple]


def lk_flow_fn(cfg: dict) -> FlowFn:
    lk = cfg["lk"]

    def fn(i1, i2):
        return pyramid_lk(i1, i2, levels=lk["levels"], window_sigma=lk["window_sigma"], iterations=lk["iterations"],
                          presmooth_sigma=lk["presmooth_sigma"], reg_scale=lk["reg_scale"], median_size=lk["median_size"])
    return fn


def phase_flow_fn(cfg: dict) -> FlowFn:
    """One global shift for the whole scene, returned as a constant field (no texture map)."""
    def fn(i1, i2):
        u, v = phase_correlation(i1, i2, max_shift=int(cfg["train"]["max_flow_px"]))
        flow = np.empty((2,) + i1.shape, dtype=np.float32)
        flow[0], flow[1] = u, v
        return flow, None
    return fn


def estimate_sequence(frames, times_s, gsd_m, cfg, flow_fn: FlowFn, source_rc=None, parallax=None) -> dict:
    """Estimate plume velocity (and emission when the source pixel is given) from 2 or 3 frames.

    parallax: None, or {"height_m", "view_angles_deg", "track_bearing_deg"} describing the assumed
    plume height and the per-frame along-track view angle. The apparent shift it implies is removed.
    Returns per-pair fields so callers can score or draw them.
    """
    frames = np.asarray(frames)
    if frames.ndim != 3 or frames.shape[0] < 2 or len(times_s) != frames.shape[0]:
        raise ValueError("frames must be [T>=2, H, W] with one time per frame")
    pairs = []
    for a in range(frames.shape[0] - 1):
        b = a + 1
        dt = float(times_s[b] - times_s[a])
        if dt <= 0:
            raise ValueError("frame times must increase")
        flow_ab, texture = flow_fn(frames[a], frames[b])
        flow_ba, _ = flow_fn(frames[b], frames[a])
        conf = confidence_mask(frames[a], flow_ab, flow_ba, texture, cfg["confidence"])
        shift = (0.0, 0.0)
        if parallax is not None:
            ang = parallax["view_angles_deg"]
            shift = parallax_flow_px(parallax["height_m"], ang[a], ang[b], parallax["track_bearing_deg"], gsd_m)
        physical = flow_ab.astype(np.float32).copy()
        physical[0] -= shift[0]
        physical[1] -= shift[1]
        n = int(conf.sum())
        entry = {"pair": [a, b], "dt_s": dt, "confident_pixels": n, "parallax_removed_px": [float(shift[0]), float(shift[1])],
                 "flow_apparent": flow_ab, "flow": physical, "confidence": conf}
        if n >= cfg["confidence"]["min_pixels"]:
            u = physical[0][conf].astype(np.float64)
            v = physical[1][conf].astype(np.float64)
            u_med, v_med = float(np.median(u)), float(np.median(v))
            east, north = flow_to_velocity(u_med, v_med, gsd_m, dt)
            spread_px = float(1.4826 * np.median(np.hypot(u - u_med, v - v_med)))
            entry.update({"status": "ok", "median_flow_px": [u_med, v_med], "east_mps": float(east), "north_mps": float(north),
                          "pixel_spread_mps": spread_px * gsd_m / dt})
        else:
            entry["status"] = "no_valid_motion"
        pairs.append(entry)

    ok = [p for p in pairs if p["status"] == "ok"]
    result = {"pairs": pairs, "gsd_m": float(gsd_m)}
    if not ok:
        result["status"] = "no_valid_motion"
        return result
    w = np.array([p["confident_pixels"] for p in ok], dtype=np.float64)
    east = float(np.sum(w * [p["east_mps"] for p in ok]) / w.sum())
    north = float(np.sum(w * [p["north_mps"] for p in ok]) / w.sum())
    speed, bearing = speed_bearing(east, north)
    result.update({"status": "ok", "east_mps": east, "north_mps": north, "speed_mps": speed, "toward_bearing_deg": bearing,
                   "pixel_spread_mps": float(np.sum(w * [p["pixel_spread_mps"] for p in ok]) / w.sum())})
    if source_rc is not None and speed > 0:
        result["emission"] = summarize_emission(frames, source_rc, east, north, gsd_m, cfg)
    return result


def summarize_emission(frames, source_rc, east, north, gsd_m, cfg) -> dict:
    """Median over frames of the per-frame emission estimates."""
    per_frame = [emission_rates(f, source_rc, east, north, gsd_m, cfg["emission"]) for f in frames]
    good = [e for e in per_frame if e["status"] == "ok"]
    out = {"per_frame": per_frame, "status": "ok" if good else "no_plume"}
    if good:
        out["emission_ime_kgph"] = float(np.median([e["emission_ime_kgph"] for e in good]))
        out["emission_band_kgph"] = float(np.median([e["emission_band_kgph"] for e in good]))
    return out
