"""Pixel/metric conversions.

Image convention used everywhere in this package
- arrays are indexed [row, column]; the grid is north-up, so row grows south and column grows east
- a flow field has shape [2, H, W]; flow[0] = u = column displacement (px, +east),
  flow[1] = v = row displacement (px, +south). This is the (x, y) order RAFT uses.
- bearings are "toward" directions in degrees clockwise from north.
"""
from __future__ import annotations

import math

import numpy as np


def flow_to_velocity(u_px, v_px, gsd_m: float, dt_s: float):
    """Return (east m/s, north m/s) for a pixel displacement over dt_s."""
    if gsd_m <= 0 or dt_s <= 0:
        raise ValueError("gsd_m and dt_s must be positive")
    east = np.asarray(u_px, dtype=np.float64) * gsd_m / dt_s
    north = -np.asarray(v_px, dtype=np.float64) * gsd_m / dt_s
    return east, north


def velocity_to_flow(east_mps: float, north_mps: float, gsd_m: float, dt_s: float):
    return east_mps * dt_s / gsd_m, -north_mps * dt_s / gsd_m


def speed_bearing(east_mps: float, north_mps: float):
    speed = float(math.hypot(east_mps, north_mps))
    bearing = float(math.degrees(math.atan2(east_mps, north_mps)) % 360.0)
    return speed, bearing


def bearing_unit(bearing_deg: float) -> np.ndarray:
    """Unit vector (east, north) for a bearing."""
    t = math.radians(bearing_deg)
    return np.array([math.sin(t), math.cos(t)])


def angle_difference_deg(a_deg: float, b_deg: float) -> float:
    return float(abs((a_deg - b_deg + 180.0) % 360.0 - 180.0))


def parallax_offset_px(height_m: float, view_angle_deg: float, track_bearing_deg: float, gsd_m: float):
    """Apparent ground offset (u, v) in px of a point at height_m above the ground.

    view_angle_deg is the signed along-track view angle of one frame. The elevated point is
    drawn on the ground at  true position + height * tan(angle) * track unit vector.
    Only differences between frames matter for motion tracking.
    """
    shift_m = height_m * math.tan(math.radians(view_angle_deg))
    e, n = bearing_unit(track_bearing_deg) * shift_m
    return float(e / gsd_m), float(-n / gsd_m)


def parallax_flow_px(height_m, angle_a_deg, angle_b_deg, track_bearing_deg, gsd_m):
    """Apparent displacement between two frames caused only by the view-angle change."""
    ua, va = parallax_offset_px(height_m, angle_a_deg, track_bearing_deg, gsd_m)
    ub, vb = parallax_offset_px(height_m, angle_b_deg, track_bearing_deg, gsd_m)
    return ub - ua, vb - va
