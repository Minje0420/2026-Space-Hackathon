"""Artificial CPU fixtures only; these are not accepted LES or performance data."""
import copy

import numpy as np
import pytest

from plume_wind import gated_confidence as gc


def fixture_arrays(seed=0):
    rng = np.random.default_rng(seed)
    raw = rng.normal(20, 3, (3, 48, 48)).astype(np.float32)
    gate = np.zeros((48, 48), np.float32)
    gate[16:32, 16:32] = 1
    clean = np.zeros_like(raw)
    clean[:, 20:28, 20:28] = 30
    return raw, gate, clean


def evidence():
    return {"model": {"sha256": "1" * 64}, "gate": {"sha256": "2" * 64},
            "calibration_inputs": {"artificial_cal.npz": {"sha256": "3" * 64}}}


def cases(scale=1.):
    raw, gate, clean = fixture_arrays()
    # Clearly artificial residual, no physical solver or actual model involved.
    residual = np.random.default_rng(92).normal(0, 1, clean.shape) * gate
    for index in range(300):
        yield {"index": index, "raw": raw, "gate": gate, "clean": clean,
               "denoised": clean * gate + residual * scale}


@pytest.fixture(scope="module")
def fitted():
    return gc.fit_denoised_alpha(cases(), calibration_fingerprint="a" * 64, evidence=evidence(), gate_enabled=True)


def test_background_uses_observed_pre_gate_and_ignores_zero_padding():
    raw, gate, _ = fixture_arrays()
    bg = gc.background_statistics(raw[0], gate)
    assert bg["method"] == "raw_outside_G_dilated6"
    assert bg["candidate_background_pixels"] >= 128
    assert bg["sigma"] > 0
    assert 18 < bg["median"] < 22
    assert np.median(np.abs((raw * gate)[0])) == 0


def test_insufficient_background_records_whole_raw_fallback():
    raw, gate, _ = fixture_arrays()
    gate[:] = 1
    bg = gc.background_statistics(raw[0], gate)
    assert bg["fallback"] and bg["method"] == "raw_whole_frame_fallback"
    assert bg["candidate_background_pixels"] == 0
    assert bg["used_pixels"] == 48 ** 2 and bg["sigma"] > 0


def test_zero_noise_is_explicit_unavailable_even_always():
    raw, gate, _ = fixture_arrays()
    raw[:] = 0
    ctx = gc.signal_context(raw, raw, gate, mode="rawG")
    assert all(x["sigma"] is None for x in ctx["backgrounds"])
    fields = np.zeros((2, 48, 48), np.float32)
    assert not gc.reliable_mask(ctx, 0, fields, fields, None, "strict").any()
    assert gc.pair_flow_vector(ctx, 0, fields, fields, None, "always") is None


def test_no_signal_or_halo_outside_valid_gate():
    raw, gate, _ = fixture_arrays()
    frames = np.full(raw.shape, 1e6, dtype=np.float32)
    ctx = gc.signal_context(raw, frames, gate, mode="rawG")
    fields = np.zeros((2, 48, 48), np.float32)
    selected = gc.reliable_mask(ctx, 0, fields, fields, None)
    assert selected.any() and not selected[gate < .5].any()
    assert np.array_equal(raw, fixture_arrays()[0])


def test_shared_fb_texture_and_original_aggregators():
    raw, gate, _ = fixture_arrays()
    ctx = gc.signal_context(raw, np.full_like(raw, 1000), gate, mode="rawG")
    fw = np.zeros((2, 48, 48), np.float32)
    bw = fw.copy()
    fw[0] = 1
    bw[0] = -1
    tex = np.ones((48, 48), np.float32)
    for agg in ("median", "wmedian"):
        result = gc.pair_flow_vector(ctx, 0, fw, bw, tex, "strict", agg)
        assert result[:2] == (1., 0.) and result[2] == 256
    assert gc.pair_flow_vector(ctx, 0, fw, -bw, tex, "strict") is None
    assert gc.pair_flow_vector(ctx, 0, fw, bw, tex * 0, "strict") is None


def test_minimum_pixels_unchanged_and_always_domain_limited():
    raw, gate, _ = fixture_arrays()
    gate[:] = 0
    gate[20:22, 20:22] = 1
    ctx = gc.signal_context(raw, np.full_like(raw, 1000), gate, mode="rawG")
    fields = np.zeros((2, 48, 48), np.float32)
    assert gc.pair_flow_vector(ctx, 0, fields, fields, None, "strict") is None
    assert gc.pair_flow_vector(ctx, 0, fields, fields, None, "always")[2] == 4


def test_fit_accounts_full_calibration_and_source_model_gate(fitted):
    assert fitted["samples"] == 300 and fitted["frames_total"] == 900
    assert fitted["ratios_used"] == 900 and fitted["ratios_unavailable"] == 0
    assert len(fitted["frame_records"]) == 900
    assert fitted["source_sha256"] == gc.source_sha()
    assert fitted["evidence"] == evidence()
    assert gc.validate_alpha(fitted, "a" * 64, gate_enabled=True) > 0


def test_scale_fit_tracks_only_residual_scale_not_q_or_wind(fitted):
    doubled = gc.fit_denoised_alpha(cases(2), calibration_fingerprint="a" * 64, evidence=evidence(), gate_enabled=True)
    assert doubled["alpha"] == pytest.approx(2 * fitted["alpha"], abs=1e-14)


@pytest.mark.parametrize("count", [299, 301])
def test_partial_or_extra_calibration_rejected(count):
    items = list(cases())
    if count == 301:
        items.append({**items[-1], "index": 300})
    else:
        items = items[:count]
    with pytest.raises(ValueError, match="CAL|calibration"):
        gc.fit_denoised_alpha(items, calibration_fingerprint="a" * 64, evidence=evidence(), gate_enabled=True)


def test_reordered_calibration_rejected():
    items = list(cases())
    items[0], items[1] = items[1], items[0]
    with pytest.raises(ValueError, match="ordered"):
        gc.fit_denoised_alpha(items, calibration_fingerprint="a" * 64, evidence=evidence(), gate_enabled=True)


def test_all_unavailable_scale_cannot_be_invented():
    items = list(cases())
    for item in items:
        item["raw"] = item["raw"] * 0
    with pytest.raises(ValueError, match="No positive"):
        gc.fit_denoised_alpha(items, calibration_fingerprint="a" * 64, evidence=evidence(), gate_enabled=True)


def test_denoised_inference_uses_frozen_alpha_and_no_clean(fitted):
    raw, gate, clean = fixture_arrays()
    ctx = gc.signal_context(raw, clean, gate, mode="denoised", alpha_receipt=fitted,
                            calibration_fingerprint="a" * 64, gate_enabled=True)
    assert ctx["alpha"] == fitted["alpha"]
    assert ctx["alpha_receipt_sha256"] == fitted["receipt_sha256"]
    assert np.isfinite(ctx["z"]).all()
    with pytest.raises(TypeError):
        gc.signal_context(raw, clean, gate, mode="denoised", clean=clean)


@pytest.mark.parametrize("changed", ["source", "cal", "alpha", "model"])
def test_changed_frozen_receipt_rejected(fitted, changed):
    value = copy.deepcopy(fitted)
    if changed == "source":
        value["source_sha256"] = "b" * 64
    elif changed == "cal":
        value["calibration_fingerprint"] = "b" * 64
    elif changed == "alpha":
        value["alpha"] *= 2
    else:
        value["evidence"]["model"]["sha256"] = "b" * 64
    # For model tampering, the archived receipt fingerprint is deliberately kept.
    if changed != "model":
        value["receipt_sha256"] = gc.canonical_sha({k: v for k, v in value.items() if k != "receipt_sha256"})
    with pytest.raises(ValueError):
        gc.validate_alpha(value, "a" * 64, gate_enabled=True)


def test_bad_input_shape_and_explicit_mode_required():
    raw, gate, _ = fixture_arrays()
    with pytest.raises(ValueError):
        gc.signal_context(raw[:2], raw[:2], gate, mode="rawG")
    with pytest.raises(ValueError):
        gc.signal_context(raw, raw, gate, mode="legacy")
    with pytest.raises(ValueError):
        gc.signal_context(raw, raw, gate + 2, mode="rawG")


def test_ungated_raw_centre_differs_from_once_gated_centre():
    raw, gate, _ = fixture_arrays()
    rawctx = gc.signal_context(raw, raw, gate, mode="raw")
    gatectx = gc.signal_context(raw, raw * gate, gate, mode="rawG")
    assert rawctx["gate_enabled"] is False and gatectx["gate_enabled"] is True
    assert not np.array_equal(rawctx["z"], gatectx["z"])
    with pytest.raises(ValueError, match="branch"):
        gc.signal_context(raw, raw, gate, mode="raw", gate_enabled=True)


def test_fitted_gate_branch_is_mandatory_and_cannot_cross_to_matched_ungated(fitted):
    with pytest.raises(ValueError, match="binding"):
        gc.validate_alpha(fitted, "a" * 64, gate_enabled=False)
    with pytest.raises(ValueError):
        raw, gate, clean = fixture_arrays()
        gc.signal_context(raw, clean, gate, mode="denoised", alpha_receipt=fitted,
                          calibration_fingerprint="a" * 64)
    # Different target C versus C*G is exercised with an actual feather ramp.
    items = list(cases())
    for item in items:
        item["gate"] = item["gate"] * .75
        item["clean"] = np.full_like(item["clean"], 30)
    gated = gc.fit_denoised_alpha(items, calibration_fingerprint="a" * 64,
                                 evidence=evidence(), gate_enabled=True)
    ungated = gc.fit_denoised_alpha(items, calibration_fingerprint="a" * 64,
                                   evidence=evidence(), gate_enabled=False)
    assert gated["alpha"] != ungated["alpha"]
    assert ungated["gate_enabled"] is False
