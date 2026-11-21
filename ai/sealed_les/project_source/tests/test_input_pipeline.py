"""CPU artificial physics/data-flow fixtures, never model performance results."""
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from plume_wind import input_pipeline as pipeline


def inputs():
    frames = np.stack([np.full((32, 32), x, dtype=np.float32) for x in (1, 2, 3)])
    probabilities = np.zeros_like(frames)
    probabilities[0, 12:19, 10:15] = .9
    probabilities[1, 12:19, 12:17] = .9
    probabilities[2, 12:19, 14:19] = .9
    source = (15., 10.)
    params = {'threshold': .3, 'source_radius_px': 3., 'min_source_connected_pixels': 4,
              'widen_px': 2, 'feather_sigma_px': 1.}
    return frames, probabilities, source, params


def test_one_common_gate_never_introduces_frame_dependent_edges():
    frames, probabilities, source, params = inputs()
    value = pipeline.transform_probabilities(frames, source, probabilities, mode='gated', gate_parameters=params)
    assert value['detected'] and not value['later_models_must_skip']
    assert value['gate'].shape == (32, 32)
    assert np.array_equal(value['frames'][0] * 2, value['frames'][1])
    assert np.array_equal(value['frames'][0] * 3, value['frames'][2])
    assert np.array_equal(value['area'][0], value['area'][2])
    assert np.all(value['frames'][:, value['gate'] == 0] == 0)


def test_ungated_ablation_retains_same_detection_and_area_but_raw_observations():
    frames, probabilities, source, params = inputs()
    gated = pipeline.transform_probabilities(frames, source, probabilities, mode='gated', gate_parameters=params)
    ungated = pipeline.transform_probabilities(frames, source, probabilities, mode='ungated', gate_parameters=params)
    assert ungated['detected'] == gated['detected']
    assert np.array_equal(ungated['area'], gated['area'])
    assert np.array_equal(ungated['frames'], frames)
    assert not np.array_equal(gated['frames'], frames)


def test_no_plume_stops_before_any_denoiser_call(monkeypatch):
    frames, probabilities, source, params = inputs()
    probabilities.fill(0)
    value = pipeline.transform_probabilities(frames, source, probabilities, mode='gated', gate_parameters=params)
    def forbidden(*args):
        raise AssertionError('A later model was called after no-plume rejection')
    monkeypatch.setattr(pipeline.nets, 'apply_denoise', forbidden)
    assert value['later_models_must_skip']
    assert pipeline.denoise_after_detection(object(), value) is None


def test_denoiser_cannot_recreate_background_outside_gate_or_square_its_feather(monkeypatch):
    frames, probabilities, source, params = inputs()
    value = pipeline.transform_probabilities(frames, source, probabilities, mode='gated', gate_parameters=params)
    monkeypatch.setattr(pipeline.nets, 'apply_denoise', lambda *args: np.ones_like(frames))
    output = pipeline.denoise_after_detection(object(), value)
    assert np.all(output[:, value['gate'] == 0] == 0)
    feather = (value['gate'] > 0) & (value['gate'] < .5)
    assert feather.any() and np.all(output[:, feather] == 1.)


def test_imperfect_training_gates_are_deterministic_and_include_all_requested_failure_types():
    frames, probabilities, source, params = inputs()
    value = pipeline.transform_probabilities(frames, source, probabilities, mode='gated', gate_parameters=params)
    kinds = set()
    changed = 0
    for seed in range(30):
        first, evidence = pipeline.imperfect_training_gate(value['gate'], source, seed)
        second, _ = pipeline.imperfect_training_gate(value['gate'], source, seed)
        assert np.array_equal(first, second) and first.shape == (32, 32)
        assert np.isfinite(first).all() and (first >= 0).all() and (first <= 1).all()
        kinds.update(row['operation'] for row in evidence['operations'])
        changed += not np.array_equal(first, value['gate'])
    assert kinds == {'shift', 'erosion', 'missing_tail', 'extra_false_blob'}
    assert changed > 20


def test_oracle_is_explicitly_diagnostic_and_cannot_be_used_on_final_roles():
    frames, _, source, _ = inputs()
    clean = np.zeros_like(frames)
    clean[:, 12:19, 10:19] = 100
    model = pipeline.PlumeInputPipeline(mode='oracle', project=ROOT)
    observed = model.observe(frames, source, clean=clean, role='cal')
    assert observed['diagnostic_only'] and model.profile['diagnostic_only']
    for role in ('test', 'external', None):
        with pytest.raises(ValueError, match='diagnostic'):
            model.observe(frames, source, clean=clean, role=role)


def test_unmodified_baseline_has_no_detector_and_never_consumes_truth():
    frames, _, source, _ = inputs()
    model = pipeline.PlumeInputPipeline(mode='bypass', project=ROOT)
    value = model.observe(frames, source, role='val')
    assert not value['detection_enabled'] and not value['gate_enabled']
    assert np.array_equal(value['frames'], frames)
    with pytest.raises(ValueError, match='clean truth'):
        model.observe(frames, source, clean=frames, role='val')


def test_downstream_training_cannot_start_without_actual_frozen_detector():
    with pytest.raises((FileNotFoundError, ValueError)):
        pipeline.PlumeInputPipeline(mode='gated', project=ROOT)


def test_ungated_mass_still_uses_the_same_detected_area_at_the_final_step():
    frames, probabilities, source, params = inputs()
    value = pipeline.transform_probabilities(frames, source, probabilities, mode='ungated', gate_parameters=params)
    # No early gate: tracking/denoising still receive every observed pixel.
    assert np.array_equal(value['frames'], frames)
    mass = pipeline.emission_frames(frames, value)
    assert np.all(mass[~value['area']] == 0)
    assert np.array_equal(mass[value['area']], frames[value['area']])
    # The final area restriction must not multiply the feather a second time.
    gated = pipeline.transform_probabilities(frames, source, probabilities, mode='gated', gate_parameters=params)
    assert np.array_equal(pipeline.emission_frames(gated['frames'], gated), gated['frames'])
