"""Version 3: emission estimators, filters, velocity variants, scoring, helper models."""
import math

import numpy as np
import pytest

from plume_wind.synth import PPM_M_TO_KG_M2
from plume_wind.v3 import (EMISSION_FILTERS, ESTIMATORS, LEVELS, THRESHOLDS, apply_filter, bin_factor, bin_frames, calibration_factor,
                           frame_emissions, sequence_emissions, subset_masks, success_record, truth_mask, velocity_variants)

ECFG = {"mask_sigma": 2.0, "mask_smooth_px": 1.5, "near_source_px": 6.0, "band_start_px": 3.0}


def uniform_plume(size=96, speed=4.0, gsd=10.0, q_kgph=600.0, length_px=60, half_width_px=4):
    """A straight plume toward +x (east) with constant line density, so the exact answer is known."""
    frame = np.zeros((size, size))
    src = (size // 2, 12)
    line_kg_per_m = q_kgph / 3600.0 / speed
    per_pixel_ppm_m = line_kg_per_m * gsd / (2 * half_width_px + 1) / (PPM_M_TO_KG_M2 * gsd * gsd)
    frame[src[0] - half_width_px:src[0] + half_width_px + 1, src[1]:src[1] + length_px] = per_pixel_ppm_m
    return frame, src, speed, gsd, q_kgph


def test_estimators_recover_known_emission():
    frame, src, speed, gsd, q = uniform_plume()
    mask = frame > 0
    out = frame_emissions(frame, mask, src, speed, 0.0, gsd, ECFG, fallback=False)
    for k in ESTIMATORS:
        assert out[k] == pytest.approx(q, rel=0.06), k


def test_estimators_scale_with_speed_and_survive_noise():
    frame, src, speed, gsd, q = uniform_plume()
    rng = np.random.default_rng(0)
    noisy = np.stack([frame + rng.normal(0, 0.05 * frame.max(), frame.shape) for _ in range(3)])
    a = sequence_emissions(noisy, None, src, speed, 0.0, gsd, ECFG, False)
    b = sequence_emissions(noisy, None, src, 2 * speed, 0.0, gsd, ECFG, False)
    for k in ESTIMATORS:
        assert b[k] == pytest.approx(2 * a[k], rel=1e-9)
        assert a[k] == pytest.approx(q, rel=0.25), k


def test_no_mask_gives_nan_unless_fallback():
    frame, src, speed, gsd, q = uniform_plume()
    empty = np.zeros(frame.shape, dtype=bool)
    assert all(math.isnan(v) for v in frame_emissions(frame, empty, src, speed, 0.0, gsd, ECFG, False).values())
    fb = frame_emissions(frame, empty, src, speed, 0.0, gsd, ECFG, True)
    assert math.isnan(fb["ime"]) and fb["band"] == pytest.approx(q, rel=0.1)
    assert all(math.isnan(v) for v in frame_emissions(frame, frame > 0, src, 0.0, 0.0, gsd, ECFG, True).values())


def test_filters_keep_shape_and_mass():
    rng = np.random.default_rng(1)
    frames = rng.normal(0, 1, (3, 40, 40)) + 5
    for name in EMISSION_FILTERS:
        out = apply_filter(name, frames)
        assert out.shape == ((1, 40, 40) if name == "tmean" else frames.shape)
        assert np.isfinite(out).all()
        assert out.mean() == pytest.approx(5.0, abs=0.2)
    assert apply_filter("gauss2", frames).std() < frames.std()


def test_binning():
    assert bin_factor("none", 2.5) == 1 and bin_factor("to10m", 2.5) == 4 and bin_factor("to10m", 5.0) == 2
    assert bin_factor("to10m", 10.0) == 1 and bin_factor("to10m", 32.5) == 1 and bin_factor("to20m", 10.0) == 2
    f = np.arange(2 * 8 * 8, dtype=float).reshape(2, 8, 8)
    assert bin_frames(f, 4).shape == (2, 2, 2) and bin_frames(f, 4).mean() == pytest.approx(f.mean())


def test_velocity_variants_constant_shift():
    rng = np.random.default_rng(2)
    base = np.zeros((64, 64))
    base[24:40, 10:50] = 100.0
    frames = np.stack([base + rng.normal(0, 1, base.shape) for _ in range(3)])

    def flow_fn(a, b):  # a flow field that says: 2 px east, 1 px south, everywhere
        f = np.zeros((2,) + a.shape, dtype=np.float32)
        f[0], f[1] = 2.0, 1.0
        return f, None

    out = velocity_variants(frames, [0.0, 10.0, 20.0], 10.0, flow_fn)
    assert set(out) == {f"{a}|{l}" for a in ("median", "wmedian") for l in LEVELS}
    # forward and "backward" agree in sign here, so the consistency check rejects everything
    assert out["median|strict"] is None and out["median|relaxed"] is None
    for key in ("median|signal", "wmedian|signal", "median|always"):
        east, north = out[key]
        assert east == pytest.approx(2.0) and north == pytest.approx(-1.0)  # 2 px * 10 m / 10 s; rows grow southward


def test_success_record_counts_missing_as_failure():
    truth = np.full(10, 100.0)
    est = np.array([100, 105, 115, 125, 135, 149, 151, np.nan, np.nan, 100.0])
    meta = [{"gsd_m": 10.0 if i < 5 else 2.5, "snr": 10.0} for i in range(10)]
    rec = success_record(est, truth, subset_masks(meta))
    a = rec["all"]
    assert a["n"] == 10 and a["reported"] == 8 and a["wrong_over_50pct"] == 1
    assert a["success"] == {"10": 3, "15": 4, "20": 4, "25": 5, "30": 5, "40": 6, "50": 7}
    assert rec["gsd_ge10"]["n"] == 5 and rec["gsd_ge10"]["success"]["10"] == 2
    assert [int(round(t * 100)) for t in THRESHOLDS] == [10, 15, 20, 25, 30, 40, 50]


def test_calibration_factor():
    truth = np.full(50, 200.0)
    assert calibration_factor(truth * 0.8, truth) == pytest.approx(1.25)
    assert calibration_factor(np.full(5, 1.0), np.full(5, 2.0)) == 1.0  # too few samples: no correction


def test_truth_mask():
    f = np.zeros((20, 20))
    f[5:10, 5:10] = 100.0
    assert truth_mask(f).sum() == 25


def test_helper_models_shapes_and_roundtrip(tmp_path):
    torch = pytest.importorskip("torch")
    from plume_wind.nets import (apply_denoise, apply_regress, apply_seg, build, frame_scale, load_aux, regress_inputs, regress_target,
                                 save_checkpoint)
    rng = np.random.default_rng(3)
    noisy = rng.normal(0, 1, (3, 50, 46)).astype(np.float32)
    for task, arch in (("seg", "unet"), ("seg", "aspp"), ("denoise", "unet"), ("regress", "unet")):
        model = build(task, arch, 16)
        path = tmp_path / f"{task}_{arch}.pt"
        with pytest.raises(ValueError):
            save_checkpoint(path, model, task, arch, 16, 0, 0.0)
            load_aux(path)
        save_checkpoint(path, model, task, arch, 16, 5, 0.5)
        model2, ck = load_aux(path, require_complete=False)  # artificial serialization fixture, never a production model
        assert ck["task"] == task
        if task == "seg":
            assert apply_seg(model2, noisy).shape == noisy.shape and apply_seg(model2, noisy[:2]).shape == (2, 50, 46)
        elif task == "denoise":
            assert apply_denoise(model2, noisy).shape == noisy.shape
        else:
            q1 = apply_regress(model2, noisy, (20, 20), 3.0, 0.0, 10.0)
            q2 = apply_regress(model2, noisy, (20, 20), 6.0, 0.0, 10.0)
            assert q2 == pytest.approx(2 * q1, rel=1e-5)  # speed is multiplied outside the network
            assert math.isnan(apply_regress(model2, noisy, (20, 20), 0.0, 0.0, 10.0))
    s = frame_scale(noisy)
    assert regress_inputs(noisy, (20, 20), 3.0, 4.0).shape == (6, 50, 46)
    t = regress_target(500.0, 5.0, 10.0, s)
    assert 5.0 * 3600 * PPM_M_TO_KG_M2 * 10.0 * s * math.exp(t) == pytest.approx(500.0)
