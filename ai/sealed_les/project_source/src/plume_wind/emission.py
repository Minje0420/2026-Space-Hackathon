"""Emission rate from a column enhancement map and a measured plume velocity.

Mass balance for a steadily fed plume moving at speed U: the mass found between two downwind
distances a and b is Q * (b - a) / U, so Q = U * mass / (b - a).

- ime:   mass inside the detected plume mask, length = downwind extent of the mask (IME form,
         Varon et al. 2018, with the measured plume speed in place of a model wind as in
         Eastwood et al. 2025).
- band:  mass of every pixel (not only detected ones) in a downwind band limited sideways by the
         mask width. Noise is zero-mean, so the faint wings the mask misses are still counted.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage

from .confidence import signal_mask
from .synth import PPM_M_TO_KG_M2


def plume_mask(frame: np.ndarray, source_rc, cfg: dict) -> np.ndarray:
    """Connected above-threshold region that touches the neighbourhood of the known source."""
    above = signal_mask(frame, cfg["mask_sigma"], cfg["mask_smooth_px"])
    labels, count = ndimage.label(above, structure=np.ones((3, 3), dtype=bool))
    if count == 0:
        return np.zeros_like(above)
    rows, cols = np.indices(frame.shape)
    near = np.hypot(rows - source_rc[0], cols - source_rc[1]) <= cfg["near_source_px"]
    keep = np.unique(labels[near & above])
    keep = keep[keep > 0]
    return np.isin(labels, keep)


def _along_cross(shape, source_rc, east_mps, north_mps):
    speed = math.hypot(east_mps, north_mps)
    ux, vy = east_mps / speed, -north_mps / speed  # unit vector in (col, row) px axes
    rows, cols = np.indices(shape)
    dc = cols - source_rc[1]
    dr = rows - source_rc[0]
    return dc * ux + dr * vy, -dc * vy + dr * ux


def emission_rates(frame, source_rc, east_mps, north_mps, gsd_m, cfg: dict) -> dict:
    """Return emission estimates in kg/h, or status 'no_plume' when nothing is attached to the source."""
    speed = math.hypot(east_mps, north_mps)
    if not np.isfinite(speed) or speed <= 0:
        return {"status": "no_velocity"}
    frame = np.asarray(frame, dtype=np.float64)
    mask = plume_mask(frame, source_rc, cfg)
    if mask.sum() < 4:
        return {"status": "no_plume", "mask_pixels": int(mask.sum())}
    along, cross = _along_cross(frame.shape, source_rc, east_mps, north_mps)
    pixel_kg = PPM_M_TO_KG_M2 * gsd_m * gsd_m
    extent_px = float(along[mask].max() + 0.5)
    if extent_px <= cfg["band_start_px"] + 2:
        return {"status": "plume_not_downwind", "mask_pixels": int(mask.sum())}
    ime_kg = float(frame[mask].sum() * pixel_kg)
    q_ime = speed * ime_kg / (extent_px * gsd_m) * 3600.0

    start, stop = float(cfg["band_start_px"]), 0.8 * extent_px
    half_width = float(np.abs(cross[mask]).max() + 2.0)
    band = (along >= start) & (along < stop) & (np.abs(cross) <= half_width)
    band_kg = float(frame[band].sum() * pixel_kg)
    q_band = speed * band_kg / ((stop - start) * gsd_m) * 3600.0
    return {
        "status": "ok", "mask_pixels": int(mask.sum()), "ime_kg": ime_kg,
        "plume_length_m": extent_px * gsd_m, "emission_ime_kgph": float(q_ime),
        "emission_band_kgph": float(q_band),
    }
