"""Artificial CPU fixtures for one network/real probabilities, not LES results."""
import json
from pathlib import Path
import sys

import numpy as np
import pytest
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from plume_wind.detector import (probability_maps, gate_metrics, selected_history, load_detector, true_area)


class Capture(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.inputs = []

    def forward(self, value):
        self.inputs.append(value.detach().cpu().clone())
        return value + torch.tensor([-2., 0., 2.], device=value.device)[None, :, None, None]


def test_three_frame_detector_returns_actual_probabilities_in_one_network_call():
    model = Capture()
    frames = np.stack([np.full((16, 16), v, dtype=np.float32) for v in (1, 2, 3)])
    result = probability_maps(model, frames, context='three')
    assert len(model.inputs) == 1 and result.shape == frames.shape
    assert result.dtype == np.float32 and np.all((result > 0) & (result < 1))
    assert not np.array_equal(model.inputs[0][:, 0], model.inputs[0][:, 2])


def test_one_frame_ablation_has_no_other_frame_or_scale_information():
    frames = np.stack([np.full((16, 16), v, dtype=np.float32) for v in (1, 2, 3)])
    model = Capture()
    first = probability_maps(model, frames, context='single')
    assert len(model.inputs) == 3
    assert all(torch.equal(x[:, 0], x[:, 1]) and torch.equal(x[:, 1], x[:, 2]) for x in model.inputs)
    changed = frames.copy()
    changed[1:] *= 10000
    second = probability_maps(Capture(), changed, context='single')
    assert np.array_equal(first[0], second[0])


@pytest.mark.parametrize('bad', [np.zeros((2, 16, 16)), np.full((3, 16, 16), np.nan)])
def test_invalid_observed_triplets_fail_before_a_network_call(bad):
    model = Capture()
    with pytest.raises(ValueError):
        probability_maps(model, bad)
    assert not model.inputs


def small_data():
    clean = np.zeros((2, 3, 16, 16), dtype=np.float32)
    clean[:, :, 3:6, 3:6] = 100
    probabilities = np.full_like(clean, .01)
    probabilities[0, :, 3:6, 3:6] = .9
    # Disconnected false area must affect raw overlap but never relocate the
    # source-connected upwind diagnostic.
    probabilities[0, :, 0, 0] = .9
    empty = np.full_like(clean, .01)
    meta = [{'source_row': 4., 'source_col': 4., 'emission_mean_kgph': q, 'snr': snr,
             'noise_sigma_ppm_m': sigma, 'plume_velocity_east_north_mps': [[1., 0.], [1., 0.]]}
            for q, snr, sigma in ((150., 5., 25.), (300., 3., 50.))]
    empty_meta = [{'source_row': 4., 'source_col': 4., 'emission_mean_kgph': 0.} for _ in range(2)]
    params = {'threshold': .3, 'source_radius_px': 1., 'min_source_connected_pixels': 4,
              'widen_px': 0, 'feather_sigma_px': 0.}
    return probabilities, clean, meta, empty, empty_meta, params


def test_missed_positive_stays_in_the_mass_loss_denominator_and_upwind_is_connected():
    p, c, meta, empty, empty_meta, params = small_data()
    result = gate_metrics(p, c, meta, empty, empty_meta, params)
    assert result['n_positive'] == 2 and result['found'] == 1 and result['missed'] == 1
    assert result['mass_loss_fractions'] == [0., 1.]
    assert result['mass_loss_median'] == .5
    assert result['snr_ge4']['recall'] == 1.
    assert result['upwind_source_error_median_px_detected_only'] == 1.
    assert result['criteria_met'] is False
    assert sum(x['n'] for x in result['snr_groups'].values()) == 2
    assert sum(x['n'] for x in result['noise_sigma_ppm_m_groups'].values()) == 2


def test_empty_false_alarm_uses_all_empty_sequences_and_no_positive_q_metric():
    p, c, meta, empty, empty_meta, params = small_data()
    empty[1, :, 3:6, 3:6] = .9
    result = gate_metrics(p, c, meta, empty, empty_meta, params)
    assert result['n_empty'] == 2 and result['false_alarms'] == 1
    assert result['false_alarms_per100'] == 50.


def test_first_tied_calibration_optimum_is_stable_and_partial_history_is_rejected():
    history = [{'optimizer_steps': 1, 'selection_key': [1., 1., -.5, .2]},
               {'optimizer_steps': 2, 'selection_key': [0., 0., -.8, .3]},
               {'optimizer_steps': 3, 'selection_key': [0., 0., -.8, .3]}]
    assert selected_history(history)['optimizer_steps'] == 2
    with pytest.raises(ValueError):
        selected_history([history[1], history[1]])


def test_toy_detector_completion_cannot_enter_production_loader(tmp_path):
    folder = tmp_path / 'outputs/les/detectors/artificial'
    folder.mkdir(parents=True)
    (folder / 'best.pt').write_bytes(b'not a trained model')
    (folder / 'completion.json').write_text(json.dumps({'schema': 'artificial_fixture', 'test_only': True}))
    with pytest.raises(ValueError, match='Artificial, partial'):
        load_detector(folder / 'best.pt', project=tmp_path)


def test_true_area_keeps_original_project_label_semantics():
    clean = np.zeros((3, 16, 16), dtype=np.float32)
    clean[:, 4, 4] = 100
    clean[:, 4, 5] = 2
    labels = true_area(clean, .03)
    assert labels[:, 4, 4].all() and not labels[:, 4, 5].any()
