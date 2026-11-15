import math

import numpy as np
import pytest
from scipy import ndimage

from plume_wind import geometry
from plume_wind.confidence import forward_backward_error, signal_mask
from plume_wind.data import augment_pair, sample_params
from plume_wind.emission import emission_rates, plume_mask
from plume_wind.flow_classic import phase_correlation, pyramid_lk, robust_sigma, warp
from plume_wind.pipeline import estimate_sequence, lk_flow_fn
from plume_wind.synth import PPM_M_TO_KG_M2, add_noise, simulate_sample, valid_mask


def textured(seed=0, size=96, sigma=2.5):
    rng = np.random.default_rng(seed)
    return ndimage.gaussian_filter(rng.standard_normal((size, size)), sigma) * 100.0


def shifted(image, u, v):
    """Content moves by (+u cols, +v rows): new(x) = old(x - d)."""
    return ndimage.shift(image, (v, u), order=3, mode="nearest")


# ---------- geometry ----------

def test_flow_velocity_roundtrip_and_axes():
    east, north = geometry.flow_to_velocity(2.0, -1.0, 25.0, 10.0)
    assert east == pytest.approx(5.0) and north == pytest.approx(2.5)  # row decreases when moving north
    u, v = geometry.velocity_to_flow(east, north, 25.0, 10.0)
    assert (u, v) == pytest.approx((2.0, -1.0))


def test_one_pixel_error_matches_documented_sensitivity():
    east, _ = geometry.flow_to_velocity(1.0, 0.0, 32.5, 30.0)
    assert east == pytest.approx(1.0833, abs=1e-3)


def test_speed_bearing_and_angle_difference():
    assert geometry.speed_bearing(1.0, 0.0) == pytest.approx((1.0, 90.0))
    assert geometry.speed_bearing(0.0, -2.0) == pytest.approx((2.0, 180.0))
    assert geometry.angle_difference_deg(350.0, 10.0) == pytest.approx(20.0)


def test_rejects_non_positive_scale():
    with pytest.raises(ValueError):
        geometry.flow_to_velocity(1.0, 1.0, 0.0, 10.0)


def test_parallax_magnitude_and_direction():
    # 500 m plume, view angle 0 -> 30 deg, track due north: 500*tan(30) = 288.7 m northward
    u, v = geometry.parallax_flow_px(500.0, 0.0, 30.0, 0.0, 32.5)
    assert u == pytest.approx(0.0, abs=1e-9)
    assert v == pytest.approx(-288.675 / 32.5, rel=1e-4)
    assert geometry.parallax_flow_px(0.0, -20.0, 20.0, 45.0, 25.0) == pytest.approx((0.0, 0.0))


# ---------- classical flow ----------

@pytest.mark.parametrize("u,v", [(0.4, -0.3), (2.5, 1.5), (-6.0, 4.0)])
def test_lk_recovers_known_translation(u, v):
    a = textured(1)
    flow, texture = pyramid_lk(a, shifted(a, u, v), noise_sigma=1.0)
    inner = (slice(20, -20), slice(20, -20))
    assert np.median(flow[0][inner]) == pytest.approx(u, abs=0.1)
    assert np.median(flow[1][inner]) == pytest.approx(v, abs=0.1)
    assert texture.shape == a.shape


def test_lk_texture_is_low_on_flat_image():
    rng = np.random.default_rng(3)
    flat = rng.standard_normal((64, 64))
    _, tex_flat = pyramid_lk(flat, rng.standard_normal((64, 64)), noise_sigma=1.0)
    a = textured(2, size=64)
    _, tex_rich = pyramid_lk(a, shifted(a, 1, 0), noise_sigma=1.0)
    assert np.median(tex_rich) > 20 * np.median(tex_flat)


def test_phase_correlation_translation():
    a = textured(4)
    u, v = phase_correlation(a, shifted(a, 3.0, -2.0))
    assert u == pytest.approx(3.0, abs=0.25) and v == pytest.approx(-2.0, abs=0.25)


def test_robust_sigma_ignores_bright_plume():
    rng = np.random.default_rng(5)
    img = rng.standard_normal((128, 128)) * 40.0
    img[40:60, 40:90] += 3000.0
    assert robust_sigma(img) == pytest.approx(40.0, rel=0.1)


def test_warp_identity():
    a = textured(6, size=32)
    z = np.zeros_like(a)
    assert np.allclose(warp(a, z, z), a)


# ---------- confidence ----------

def test_forward_backward_error_detects_inconsistency():
    f = np.zeros((2, 32, 32), dtype=np.float32)
    f[0] = 2.0
    assert forward_backward_error(f, -f).max() < 1e-6
    assert forward_backward_error(f, f).min() == pytest.approx(4.0)


def test_signal_mask_selects_plume_only():
    rng = np.random.default_rng(7)
    img = rng.standard_normal((96, 96)) * 30.0
    img[30:40, 20:70] += 400.0
    m = signal_mask(img, 3.0, 1.5)
    assert m[32:38, 25:65].all()
    assert m.sum() < 2 * 10 * 50  # smoothing widens the edge by about one kernel width


# ---------- simulator ----------

def test_simulation_is_deterministic(base_params, sample):
    again = simulate_sample(base_params, 123)
    assert np.array_equal(again["clean"], sample["clean"]) and np.array_equal(again["flow"], sample["flow"])
    other = simulate_sample(base_params, 124)
    assert not np.array_equal(other["clean"], sample["clean"])


def test_mean_emission_and_velocity_truth(base_params, sample):
    meta = sample["meta"]
    assert meta["emission_mean_kgph"] == pytest.approx(base_params["emission_kgph"], rel=0.1)
    east = base_params["wind_speed_mps"] * math.sin(math.radians(60.0))
    north = base_params["wind_speed_mps"] * math.cos(math.radians(60.0))
    for v in meta["plume_velocity_east_north_mps"]:
        assert v[0] == pytest.approx(east, abs=0.4) and v[1] == pytest.approx(north, abs=0.4)


def test_truth_flow_matches_wind_displacement(base_params, sample):
    valid = valid_mask(sample["clean"][0], 0.0, 30.0)
    u_expected, v_expected = geometry.velocity_to_flow(4.0 * math.sin(math.radians(60)), 4.0 * math.cos(math.radians(60)), 30.0, 15.0)
    assert np.median(sample["flow"][0, 0][valid]) == pytest.approx(u_expected, abs=0.25)
    assert np.median(sample["flow"][0, 1][valid]) == pytest.approx(v_expected, abs=0.25)


def test_frame_mass_is_consistent_with_steady_mass_balance(base_params, sample):
    # mass inside the scene cannot exceed what was emitted during the simulated history
    mass = float(sample["clean"][0].sum()) * PPM_M_TO_KG_M2 * 30.0 ** 2
    emitted = sample["meta"]["emission_mean_kgph"] / 3600.0 * sample["meta"]["history_s"]
    assert 0.2 * emitted < mass <= 1.05 * emitted


def test_source_is_upwind_of_plume(sample):
    rows, cols = np.nonzero(sample["clean"][0] > 0.2 * sample["clean"][0].max())
    # wind toward 60 deg (north-east): plume lies east and north (smaller row) of the source
    assert cols.mean() > sample["meta"]["source_col"] and rows.mean() < sample["meta"]["source_row"]


def test_parallax_adds_exact_uniform_shift(base_params):
    p = dict(base_params, plume_height_m=400.0, view_angles_deg=[-20.0, 0.0, 20.0], track_bearing_deg=90.0)
    flat = simulate_sample(base_params, 9)
    par = simulate_sample(p, 9)
    expected = geometry.parallax_flow_px(400.0, -20.0, 0.0, 90.0, 30.0)
    valid = (par["flow"][0, 0] != 0) & (flat["flow"][0, 0] != 0)
    # same particles; only the set that falls inside the scene changes slightly with the shift
    m_par, m_flat = par["meta"]["plume_velocity_east_north_mps"], flat["meta"]["plume_velocity_east_north_mps"]
    assert m_par[0] == pytest.approx(m_flat[0], abs=0.05)
    assert valid.sum() > 100
    assert par["meta"]["parallax_px"][1][0] - par["meta"]["parallax_px"][0][0] == pytest.approx(expected[0])


def test_noise_is_reproducible_and_scaled(sample):
    a = add_noise(sample["clean"], 60.0, 30.0, 11)
    b = add_noise(sample["clean"], 60.0, 30.0, 11)
    assert np.array_equal(a, b) and a.dtype == np.float32
    white = add_noise(np.zeros_like(sample["clean"]), 60.0, 0.0, 12)
    assert white.std() == pytest.approx(60.0, rel=0.03)
    clutter = add_noise(np.zeros_like(sample["clean"]), 0.0, 30.0, 13)
    assert np.array_equal(clutter[0], clutter[1])  # ground clutter is identical in every frame
    assert 5.0 < clutter[0].std() < 30.0


# ---------- emission ----------

def test_emission_from_clean_frame_with_true_velocity(cfg, sample):
    meta = sample["meta"]
    east, north = np.mean(np.array(meta["plume_velocity_east_north_mps"]), axis=0)
    out = emission_rates(sample["clean"][1], (meta["source_row"], meta["source_col"]), east, north, meta["gsd_m"], cfg["emission"])
    assert out["status"] == "ok"
    assert out["emission_band_kgph"] == pytest.approx(meta["emission_mean_kgph"], rel=0.25)
    assert out["emission_ime_kgph"] == pytest.approx(meta["emission_mean_kgph"], rel=0.35)


def test_emission_scales_linearly_with_speed(cfg, sample):
    meta = sample["meta"]
    src = (meta["source_row"], meta["source_col"])
    a = emission_rates(sample["clean"][1], src, 2.0, 1.0, meta["gsd_m"], cfg["emission"])
    b = emission_rates(sample["clean"][1], src, 4.0, 2.0, meta["gsd_m"], cfg["emission"])
    assert b["emission_ime_kgph"] == pytest.approx(2 * a["emission_ime_kgph"], rel=1e-9)


def test_emission_abstains_without_plume_or_velocity(cfg):
    rng = np.random.default_rng(1)
    noise = rng.standard_normal((64, 64)) * 30.0
    assert emission_rates(noise, (32, 32), 0.0, 0.0, 30.0, cfg["emission"])["status"] == "no_velocity"
    blank = np.zeros((64, 64))
    assert emission_rates(blank, (32, 32), 3.0, 0.0, 30.0, cfg["emission"])["status"] == "no_plume"


def test_plume_mask_requires_source_attachment(cfg):
    img = np.zeros((64, 64))
    img[10:16, 40:60] = 500.0  # bright blob far from the source
    assert plume_mask(img, (50, 10), cfg["emission"]).sum() == 0
    assert plume_mask(img, (12, 42), cfg["emission"]).sum() > 0


# ---------- pipeline ----------

def test_pipeline_recovers_velocity_and_emission(cfg, sample):
    meta = sample["meta"]
    frames = add_noise(sample["clean"], 30.0, 0.0, 21)
    est = estimate_sequence(frames, meta["frame_times_s"], meta["gsd_m"], cfg, lk_flow_fn(cfg),
                            source_rc=(meta["source_row"], meta["source_col"]))
    assert est["status"] == "ok"
    assert est["speed_mps"] == pytest.approx(4.0, abs=0.6)
    assert geometry.angle_difference_deg(est["toward_bearing_deg"], 60.0) < 12.0
    assert est["emission"]["emission_band_kgph"] == pytest.approx(meta["emission_mean_kgph"], rel=0.4)


def test_pipeline_abstains_on_pure_noise(cfg):
    rng = np.random.default_rng(31)
    frames = rng.standard_normal((3, 128, 128)).astype(np.float32) * 60.0
    est = estimate_sequence(frames, [0.0, 15.0, 30.0], 30.0, cfg, lk_flow_fn(cfg))
    assert est["status"] == "no_valid_motion"
    assert "speed_mps" not in est


def test_pipeline_removes_parallax_with_true_height(cfg, base_params):
    p = dict(base_params, plume_height_m=500.0, view_angles_deg=[-20.0, 0.0, 20.0], track_bearing_deg=150.0)
    s = simulate_sample(p, 41)
    frames = add_noise(s["clean"], 30.0, 0.0, 42)
    fn = lk_flow_fn(cfg)
    raw = estimate_sequence(frames, s["meta"]["frame_times_s"], 30.0, cfg, fn)
    fixed = estimate_sequence(frames, s["meta"]["frame_times_s"], 30.0, cfg, fn,
                              parallax={"height_m": 500.0, "view_angles_deg": p["view_angles_deg"], "track_bearing_deg": 150.0})
    true_e, true_n = np.mean(np.array(s["meta"]["plume_velocity_east_north_mps"]), axis=0)
    err_raw = math.hypot(raw["east_mps"] - true_e, raw["north_mps"] - true_n)
    err_fixed = math.hypot(fixed["east_mps"] - true_e, fixed["north_mps"] - true_n)
    assert err_raw > 5.0  # 500 m * tan(20 deg) = 182 m apparent shift per pair dominates the real motion
    assert err_fixed < 1.0


def test_pipeline_validates_inputs(cfg):
    with pytest.raises(ValueError):
        estimate_sequence(np.zeros((1, 32, 32)), [0.0], 30.0, cfg, lk_flow_fn(cfg))
    with pytest.raises(ValueError):
        estimate_sequence(np.zeros((2, 32, 32)), [10.0, 10.0], 30.0, cfg, lk_flow_fn(cfg))


# ---------- data helpers ----------

@pytest.mark.parametrize("code", range(8))
def test_augmentation_keeps_flow_consistent(code):
    a = textured(8, size=64)
    u, v = 2.0, -1.0
    b = shifted(a, u, v)
    flow = np.stack([np.full_like(a, u), np.full_like(a, v)])
    a2, b2, f2, valid2 = augment_pair(a, b, flow, np.ones(a.shape, dtype=bool), code)
    # after augmentation, shifting the first image by the augmented flow must still give the second
    predicted = shifted(a2, float(f2[0, 0, 0]), float(f2[1, 0, 0]))
    inner = (slice(8, -8), slice(8, -8))
    assert np.abs(predicted[inner] - b2[inner]).max() < 0.05 * np.abs(a).max()
    assert valid2.all()


def test_sample_params_respect_split_ranges(cfg):
    rng = np.random.default_rng(0)
    for _ in range(50):
        main = sample_params(cfg, "test", rng)
        assert 1.0 <= main["wind_speed_mps"] <= 8.0 and main["plume_height_m"] == 0.0
        fast = sample_params(cfg, "stress_fast_flow", rng)
        assert 8.0 <= fast["wind_speed_mps"] <= 12.0 and 25.0 <= fast["dt1_s"] <= 40.0
        weak = sample_params(cfg, "stress_weak_signal", rng)
        assert weak["emission_kgph"] <= 150.0 and weak["noise_sigma_ppm_m"] >= 120.0
        par = sample_params(cfg, "stress_parallax", rng)
        assert 100.0 <= par["plume_height_m"] <= 800.0 and par["view_angles_deg"] == [-20.0, 0.0, 20.0]
