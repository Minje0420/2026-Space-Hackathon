"""Sectional-velocity emission estimators: exact cases with a known answer."""
import math

import numpy as np
import pytest

from plume_wind.localflux import LOCAL_ESTIMATORS, Transects, combine, pair_emissions, plume_axis, speeds_from_stripes
from plume_wind.synth import PPM_M_TO_KG_M2

ECFG = {"mask_sigma": 2.0, "mask_smooth_px": 1.5, "near_source_px": 6.0, "band_start_px": 3.0}
GSD, DT = 10.0, 20.0


def puffy_plume(shift_px, size=128, half_width=4, length=100, q_kgph=600.0, speed=None):
    """A straight plume toward +x whose mass per metre has bumps; the bumps are displaced by shift_px.
    With constant speed the mean mass per metre is q / speed."""
    speed = shift_px * GSD / DT if speed is None else speed
    src = (size // 2, 10)
    x = np.arange(size) - src[1]
    line = q_kgph / 3600.0 / speed * (1 + 0.5 * np.sin(2 * math.pi * (x - shift_px) / 23.0) + 0.3 * np.sin(2 * math.pi * (x - shift_px) / 9.0))
    line[(x < 0) | (x >= length)] = 0.0
    frame = np.zeros((size, size))
    frame[src[0] - half_width:src[0] + half_width + 1, :] = line[None, :] * GSD / (2 * half_width + 1) / (PPM_M_TO_KG_M2 * GSD * GSD)
    return frame, src, speed


def test_axis_from_shape():
    frame, src, _ = puffy_plume(0.0, speed=4.0)
    e, n = plume_axis(frame, frame > 0, src)
    assert e == pytest.approx(1.0, abs=1e-6) and n == pytest.approx(0.0, abs=1e-6)


def test_stripe_tracking_recovers_speed_without_optical_flow():
    a, src, speed = puffy_plume(0.0, speed=3.0)
    b, _, _ = puffy_plume(6.0, speed=3.0)  # bumps moved 6 px in 20 s at 10 m per px = 3 m/s
    tr = Transects(a.shape, a > 0, src, (1.0, 0.0), ECFG)
    v, w = speeds_from_stripes(tr, a, b, GSD, DT)
    got = np.isfinite(v)
    assert got.sum() >= 20
    assert np.median(v[got]) == pytest.approx(3.0, abs=0.05)


def test_all_estimators_give_the_emission_rate():
    q = 600.0
    a, src, speed = puffy_plume(0.0, q_kgph=q, speed=3.0)
    b, _, _ = puffy_plume(6.0, q_kgph=q, speed=3.0)
    flow = np.zeros((2,) + a.shape)
    flow[0] = 6.0
    out = pair_emissions(a, b, a > 0, src, (1.0, 0.0), GSD, DT, ECFG, flow_px=flow, reliable=a > 0, fallback_speed=3.0)
    # the profile has bumps, so a single transect is not q; the median over transects is close to it
    for k in LOCAL_ESTIMATORS:
        assert out[k] == pytest.approx(q, rel=0.2), k


def test_noise_is_tolerated_by_stripe_tracking():
    rng = np.random.default_rng(1)
    a, src, _ = puffy_plume(0.0, speed=3.0)
    b, _, _ = puffy_plume(6.0, speed=3.0)
    sigma = a.max() / 3.0  # per-pixel signal-to-noise ratio of 3 at the peak
    an, bn = a + rng.normal(0, sigma, a.shape), b + rng.normal(0, sigma, b.shape)
    tr = Transects(a.shape, a > 0, src, (1.0, 0.0), ECFG)
    v, w = speeds_from_stripes(tr, an, bn, GSD, DT)
    got = np.isfinite(v)
    assert got.sum() >= 10 and np.median(v[got]) == pytest.approx(3.0, abs=0.3)


def test_conservation_ignores_unmeasured_transects_and_outliers():
    line = np.full(40, 0.05)                       # kg per metre
    v = np.full(40, np.nan); w = np.zeros(40)
    v[5:25], w[5:25] = 4.0, 1.0                    # measured: flux 0.2 kg/s = 720 kg/h
    v[30], w[30] = 40.0, 0.01                      # one wild, poorly measured transect
    plain, cons = combine(line, v, w, fallback_speed=1.0)
    assert cons == pytest.approx(720.0, rel=1e-6)
    assert plain == pytest.approx(720.0, rel=0.05)
    assert math.isnan(combine(line, np.full(40, np.nan), w * 0, None)[0])
    assert combine(line, np.full(40, np.nan), w * 0, 2.0)[0] == pytest.approx(360.0)


def test_no_estimate_without_direction_or_mask():
    a, src, _ = puffy_plume(0.0, speed=3.0)
    assert all(math.isnan(x) for x in pair_emissions(a, a, a > 0, src, None, GSD, DT, ECFG).values())
    assert all(math.isnan(x) for x in pair_emissions(a, a, np.zeros_like(a, bool), src, (1.0, 0.0), GSD, DT, ECFG).values())
