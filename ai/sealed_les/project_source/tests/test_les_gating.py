"""Artificial probability/geometry examples; no model or real-event tuning."""
import numpy as np
import pytest
from plume_wind import gating


def test_source_connected_union_is_shared_and_discards_remote_blob():
    p = np.zeros((3, 32, 32), np.float32)
    p[0, 15:17, 3:5] = .9
    p[1, 16, 5:9] = .9
    p[2, 2:5, 27:30] = .99
    result = gating.build_gate(p, (16., 4.), {'source_radius_px': 1, 'widen_px': 0, 'feather_sigma_px': 0})
    assert result['detected'] and result['source_connected_pixels'] == 8
    assert result['source_connected_mask'].dtype == np.bool_
    assert result['gate'][16, 8] == 1 and result['gate'][3, 28] == 0
    frames = np.stack([np.full((32, 32), v, np.float32) for v in (1, 2, 3)])
    actual = gating.apply_gate(frames, result['gate'])
    assert np.array_equal(actual[1], 2 * actual[0]) and np.array_equal(actual[2], 3 * actual[0])
    assert np.all(frames[0] == 1)


def test_tiny_source_artifact_and_threshold_equality_are_not_detections():
    p = np.zeros((3, 16, 16), np.float32)
    p[:, 8, 8] = .9
    p[:, 8, 9] = .3
    r = gating.build_gate(p, (8., 8.))
    assert not r['detected'] and r['source_connected_pixels'] == 1
    assert r['source_connected_mask'].sum() == 1 and not r['gate'].any()


def test_feather_soft_mass_loss_counts_triplets_and_complete_misses():
    clean = np.ones((2, 3, 8, 8), np.float32)
    gates = np.stack([np.full((8, 8), .75, np.float32), np.zeros((8, 8), np.float32)])
    summary = gating.mass_loss_summary(clean, gates)
    assert summary['n'] == 2 and summary['fractions'] == [.25, 1.0]
    assert summary['median_fraction'] == .625 and summary['p95_fraction'] == pytest.approx(.9625)
    with pytest.raises(ValueError, match='zero-mass'):
        gating.plume_mass_loss(np.zeros((3, 8, 8)), gates[0])


def test_feather_is_bounded_and_dilation_widens_core():
    p = np.zeros((3, 32, 32), np.float32); p[0, 15:17, 15:17] = 1
    r = gating.build_gate(p, (16., 16.))
    assert r['widened_pixels'] > r['source_connected_pixels']
    assert 0 < r['gate'][16, 16] <= 1 and np.all((r['gate'] >= 0) & (r['gate'] <= 1))
    assert np.any((r['gate'] > 0) & (r['gate'] < 1))


@pytest.mark.parametrize('bad', [np.ones((3, 8, 8), bool), np.zeros((1, 8, 8), np.float32),
                                np.full((3, 8, 8), np.nan), np.full((3, 8, 8), 1.01)])
def test_probabilities_are_not_boolean_masks_or_invalid_logits(bad):
    with pytest.raises(ValueError): gating.build_gate(bad, (4., 4.))


def test_parameter_fingerprint_is_explicit_and_invalid_params_rejected():
    assert gating.parameter_sha256() == gating.parameter_sha256(dict(gating.DEFAULTS))
    assert gating.parameter_sha256({'threshold': .4}) != gating.parameter_sha256()
    for bad in ({'threshold': 0}, {'widen_px': -1}, {'min_source_connected_pixels': 0}, {'unknown': 1}):
        with pytest.raises(ValueError): gating.parameters(bad)
    with pytest.raises(ValueError): gating.build_gate(np.zeros((3, 8, 8), np.float32), (8., 4.))

