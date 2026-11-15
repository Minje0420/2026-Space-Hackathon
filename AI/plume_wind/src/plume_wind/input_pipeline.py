"""Detection then one common soft gate, before all downstream learned models.

The original model architectures and physical estimators are unchanged. Oracle
mode is an explicitly ineligible diagnostic. Ordinary inference never consumes
clean images, truth masks, true wind or emission labels.
"""
from __future__ import annotations
import datetime
import math
from pathlib import Path

import numpy as np
from scipy import ndimage

from . import nets
from .detector import (ADDENDUM_SHA, canonical_sha, inside, load_detector, probability_maps,
                       read_json, record, true_area)
from .gating import apply_gate, build_gate, parameter_sha256, parameters

PROJECT = Path(__file__).resolve().parents[2]
MODES = ('gated', 'ungated', 'bypass', 'oracle')


def transform_probabilities(frames, source_rc, probabilities, *, mode, gate_parameters=None):
    """Numerical common-gate transformation; provenance belongs to its producer."""
    if mode not in ('gated', 'ungated', 'oracle'):
        raise ValueError('Probability transformation needs an explicit detector/oracle branch')
    frames = np.asarray(frames, dtype=np.float32)
    value = build_gate(probabilities, source_rc, gate_parameters)
    if frames.shape != np.asarray(probabilities).shape or not np.isfinite(frames).all():
        raise ValueError('Every observed triplet needs its three probability maps')
    gate = value['gate']
    detected = value['detected']
    if not detected:
        transformed = np.zeros_like(frames)
    elif mode in ('gated', 'oracle'):
        transformed = apply_gate(frames, gate)
    else:
        transformed = frames.copy()
    # The conservative expanded detector area includes the feather support;
    # using only the raw probability core here would discard additional gas
    # after the explicitly measured gate mass-loss diagnostic.
    area = np.repeat((gate > 0)[None], 3, axis=0)
    return {**value, 'frames': transformed, 'area': area,
        'probabilities': np.asarray(probabilities, dtype=np.float32), 'mode': mode,
        'gate_enabled': mode in ('gated', 'oracle'), 'detection_enabled': mode != 'oracle',
        'diagnostic_only': mode == 'oracle', 'later_models_must_skip': not detected,
        'emission_area_definition': 'source-connected union expanded and feathered; positive gate support shared by all frames'}


def clean_training_target(clean, transformed):
    """Training supervision only; excluded from ordinary observation processing."""
    clean = np.asarray(clean, dtype=np.float32)
    if clean.shape != transformed['frames'].shape or not np.isfinite(clean).all():
        raise ValueError('Clean supervision must match the exact observed training triplet')
    if transformed['gate_enabled']:
        return apply_gate(clean, transformed['gate'])
    return clean.copy()


def denoise_after_detection(model, transformed, *, device='cpu'):
    """No downstream call after rejection; keep exactly zero outside G support.

    Reapplying only the support avoids multiplying the feather twice and losing
    additional gas that was absent from the original gate-loss measurement.
    """
    if transformed['later_models_must_skip']:
        return None
    output = np.asarray(nets.apply_denoise(model, transformed['frames'], device), dtype=np.float32)
    if output.shape != transformed['frames'].shape or not np.isfinite(output).all():
        raise ValueError('Denoiser returned an incomplete/nonfinite observed triplet')
    if transformed['gate_enabled']:
        output = np.where(transformed['gate'][None] > 0, output, 0.).astype(np.float32)
    return output


def emission_frames(frames, transformed):
    """Final mass/learned-Q area in both branches, after velocity preparation.

    The ungated ablation retains raw frames for denoising and tracking. Both
    branches then restrict mass integration to the same detected area. This
    also prevents the unchanged band/CSF estimator's rectangular support from
    counting unrelated background outside the detected area.
    """
    if transformed['later_models_must_skip']:
        return None
    value = np.asarray(frames, dtype=np.float32)
    if value.shape != transformed['frames'].shape or not np.isfinite(value).all():
        raise ValueError('Emission observations must match the complete processed triplet')
    area = transformed['area']
    if area is None:
        return value.copy()
    area = np.asarray(area, dtype=bool)
    if area.shape != value.shape:
        raise ValueError('Emission area must retain one identical support for all frames')
    if not all(np.array_equal(area[0], item) for item in area[1:]):
        raise ValueError('Emission area may not introduce frame-dependent gate edges')
    return np.where(area, value, 0.).astype(np.float32)


def imperfect_training_gate(gate, source_rc, seed):
    """TRAIN-only common perturbation: shift, erosion, missing tail, extra blobs.

    Uses the frozen detector gate and known source only. Every realization is
    one HxW array shared by all frames. Evaluation never calls this function.
    """
    original = np.asarray(gate, dtype=np.float32)
    if original.ndim != 2 or not np.isfinite(original).all() or (original < 0).any() or (original > 1).any():
        raise ValueError('Imperfect augmentation requires one real finite [0,1] gate')
    rng = np.random.default_rng(seed)
    value = original.copy()
    operations = []
    if rng.random() < .5:
        shift = tuple(map(int, rng.integers(-3, 4, size=2)))
        value = ndimage.shift(value, shift, order=1, mode='constant', cval=0., prefilter=False)
        operations.append({'operation': 'shift', 'row_col_px': list(shift)})
    if rng.random() < .35:
        radius = int(rng.integers(1, 4))
        value = ndimage.minimum_filter(value, size=2 * radius + 1, mode='constant', cval=0.)
        operations.append({'operation': 'erosion', 'radius_px': radius})
    if rng.random() < .35 and np.any(value > .05):
        points = np.argwhere(value > .05)
        direction = points.mean(axis=0) - np.asarray(source_rc, dtype=float)
        norm = float(np.linalg.norm(direction))
        if norm > 1e-9:
            direction /= norm
            projection = points @ direction
            quantile = float(rng.uniform(.60, .92))
            cutoff = float(np.quantile(projection, quantile))
            rr, cc = np.indices(value.shape)
            retained = (rr * direction[0] + cc * direction[1]) <= cutoff
            value *= ndimage.gaussian_filter(retained.astype(np.float32), 1., mode='constant')
            operations.append({'operation': 'missing_tail', 'retained_projection_quantile': quantile})
    if rng.random() < .35:
        rr, cc = np.indices(value.shape)
        center = rng.uniform([0, 0], np.asarray(value.shape) - 1)
        radius = float(rng.uniform(2., 7.))
        amplitude = float(rng.uniform(.3, 1.))
        blob = amplitude * np.exp(-((rr - center[0])**2 + (cc - center[1])**2) / (2 * radius**2))
        value = np.maximum(value, blob)
        operations.append({'operation': 'extra_false_blob', 'row_col': center.tolist(), 'radius_px': radius, 'amplitude': amplitude})
    return np.clip(value, 0., 1.).astype(np.float32), {'operations': operations, 'same_gate_all_frames': True,
        'uses_clean_or_true_wind': False, 'evaluation_allowed': False}


class PlumeInputPipeline:
    def __init__(self, *, mode, project=PROJECT, detector_seal=None, gate_parameters=None, device='cpu'):
        if mode not in MODES:
            raise ValueError('Unknown input-pipeline branch')
        self.project, self.mode, self.device = Path(project).resolve(), mode, device
        self.model, self.checkpoint, self.seal = None, None, None
        self.parameters = parameters(gate_parameters)
        self.held = {}
        if mode in ('gated', 'ungated'):
            if gate_parameters is not None:
                raise ValueError('Ordinary downstream modes must use the sealed detector gate parameters')
            seal = Path(detector_seal).resolve() if detector_seal else self.project / 'outputs/les/detector/selection_seal.json'
            if not seal.is_relative_to(self.project):
                raise ValueError('The detector freeze must be returned inside the project')
            value = read_json(seal)
            if (value.get('schema') != 'plume_wind_les_detector_seal_v1' or value.get('status') != 'frozen'
                    or value.get('addendum_sha256') != ADDENDUM_SHA):
                raise ValueError('Freeze the actual detector before downstream model work')
            self.parameters = parameters(value['gate_parameters'])
            if parameter_sha256(self.parameters) != value.get('gate_parameter_sha256'):
                raise ValueError('The sealed gate parameters changed')
            frozen_time = datetime.datetime.fromisoformat(value['frozen_utc'])
            if frozen_time.tzinfo is None:
                raise ValueError('Detector freeze needs an actual timezone-aware timestamp')
            budget = value.get('training_budget', {})
            if (budget.get('limit_card_hours') != 6 or budget.get('all_training_attempts_accounted') is not True
                    or not isinstance(budget.get('actual_card_hours'), (int, float))
                    or not 0 < budget['actual_card_hours'] <= 6. + 1e-9):
                raise ValueError('The frozen detector lacks its complete six-card-hour training audit')
            path = inside(self.project, value['checkpoint']['path'])
            completion = inside(self.project, value['completion']['path'])
            if record(path) != {k: value['checkpoint'][k] for k in ('sha256', 'bytes')} or record(completion) != {k: value['completion'][k] for k in ('sha256', 'bytes')}:
                raise ValueError('The frozen detector checkpoint or completion changed')
            self.model, self.checkpoint = load_detector(path, device=device, project=self.project)
            if self.checkpoint['calibration_fingerprints'] != value['calibration_fingerprints']:
                raise ValueError('The frozen detector uses different calibration data')
            if self.checkpoint['_completion'].get('protocol_uid') != value.get('protocol_uid'):
                raise ValueError('The frozen detector belongs to a different physical protocol')
            self.seal = value
            self.held = {str(seal): record(seal), str(path): record(path), str(completion): record(completion)}
            detector = {'seal': {'path': seal.relative_to(self.project).as_posix(), **record(seal)},
                        'checkpoint': value['checkpoint'], 'completion': value['completion'],
                        'context': self.checkpoint['context'], 'frozen_utc': value['frozen_utc']}
        else:
            if detector_seal is not None:
                raise ValueError('Bypass/oracle profiles do not masquerade as the frozen detector')
            detector = None
        sources = {name: record(self.project / name) for name in
            ('src/plume_wind/input_pipeline.py', 'src/plume_wind/detector.py',
             'src/plume_wind/gating.py', 'src/plume_wind/nets.py')}
        self.profile = {'schema': 'plume_wind_les_input_pipeline_profile_v1', 'mode': mode,
            'addendum_sha256': ADDENDUM_SHA, 'detector': detector,
            'gate_parameters': self.parameters if mode != 'bypass' else None,
            'gate_parameter_sha256': parameter_sha256(self.parameters) if mode != 'bypass' else None,
            'detection_enabled': mode in ('gated', 'ungated'), 'gate_enabled': mode in ('gated', 'oracle'),
            'diagnostic_only': mode == 'oracle', 'source_files': sources,
            'area_policy': 'expanded detector gate support; shared all frames',
            'denoise_support_policy': 'hard zero outside gate support; do not multiply feather twice'}
        self.profile_sha256 = canonical_sha(self.profile)
        self.held.update({str(self.project / name): value for name, value in sources.items()})

    def verify(self):
        for name, expected in self.held.items():
            if record(name) != expected:
                raise RuntimeError('Frozen input-pipeline source/model/gate changed: ' + name)

    def observe(self, noisy, source_rc, *, clean=None, role=None):
        self.verify()
        frames = np.asarray(noisy, dtype=np.float32)
        if frames.ndim != 3 or frames.shape[0] != 3 or not np.isfinite(frames).all():
            raise ValueError('Input pipeline requires a finite observed triplet')
        if self.mode == 'bypass':
            if clean is not None:
                raise ValueError('Ordinary bypass must not consume clean truth')
            gate = np.ones(frames.shape[1:], dtype=np.float32)
            result = {'frames': frames.copy(), 'gate': gate, 'area': None, 'probabilities': None,
                'detected': True, 'later_models_must_skip': False, 'mode': 'bypass',
                'gate_enabled': False, 'detection_enabled': False, 'diagnostic_only': False}
        elif self.mode == 'oracle':
            if clean is None or role not in ('train', 'cal', 'val'):
                raise ValueError('True-area gate is a TRAIN/CAL/VAL diagnostic, never a final or external method')
            result = transform_probabilities(frames, source_rc, true_area(clean).astype(np.float32),
                                             mode='oracle', gate_parameters=self.parameters)
        else:
            if clean is not None:
                raise ValueError('Clean truth is forbidden in ordinary detector inference')
            probability = probability_maps(self.model, frames, context=self.checkpoint['context'], device=self.device)
            result = transform_probabilities(frames, source_rc, probability, mode=self.mode, gate_parameters=self.parameters)
        result['pipeline_profile_sha256'] = self.profile_sha256
        self.verify()
        return result
