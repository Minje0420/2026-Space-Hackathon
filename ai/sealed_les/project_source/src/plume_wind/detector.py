"""One unchanged task-seg network, true probability maps and detector proofs.

The gate is deterministic. No clean image, true wind, emission label or known
source coordinates enter this neural network. The separate gate uses the
source coordinates. One-frame ablations see each frame independently.
"""
from __future__ import annotations
import hashlib
import json
import math
from pathlib import Path
import re
import sys

import numpy as np
import torch

from . import nets
from .gating import build_gate, plume_mass_loss, parameters

PROJECT = Path(__file__).resolve().parents[2]
SCHEMA = 'plume_wind_les_detector_completion_v1'
CHECKPOINT_SCHEMA = 'plume_wind_les_detector_checkpoint_v1'
ADDENDUM_SHA = 'b229b5fb8af30bed266690bc77272e7547c92a87fbe4022654a9cad1d4d137e5'
ARTIFACTS = ('best.pt', 'last.pt', 'resume.pt', 'initial_state.pt', 'history.json',
             'train.provenance.json', 'train.status.json', 'best_cal_report.json', 'effective_config.json')


def record(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('Missing/nonordinary detector evidence: ' + str(path))
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return {'sha256': digest, 'bytes': path.stat().st_size}


def canonical_sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def inside(root, relative):
    if not isinstance(relative, str) or '\\' in relative:
        raise ValueError('Invalid detector evidence path')
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Detector evidence escapes the project')
    raw = Path(root) / path
    if not raw.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError('Detector dependency escapes the project through a symlink')
    return raw


@torch.no_grad()
def probability_maps(model, frames, *, context='three', device='cpu'):
    """Return actual sigmoid probabilities [3,H,W], never booleans as scores."""
    frames = np.asarray(frames, dtype=np.float32)
    if frames.ndim != 3 or frames.shape[0] != 3 or min(frames.shape[1:]) < 1 or not np.isfinite(frames).all():
        raise ValueError('Detector needs exactly three finite observed concentration maps')
    model.eval()
    if context == 'three':
        array = np.ascontiguousarray(frames / nets.frame_scale(frames))
        logits = nets._padded(model, torch.from_numpy(array)[None].to(device))
        if tuple(logits.shape) != (1, *frames.shape):
            raise ValueError('Task-seg network must return three spatial logits')
        result = torch.sigmoid(logits[0]).float().cpu().numpy()
    elif context == 'single':
        outputs = []
        for frame in frames:
            # All three channels contain THIS frame, and its scale uses THIS
            # frame only. Other frames cannot leak temporal context via scale.
            repeated = np.repeat(frame[None], 3, axis=0)
            array = np.ascontiguousarray(repeated / nets.frame_scale(repeated))
            logits = nets._padded(model, torch.from_numpy(array)[None].to(device))
            if tuple(logits.shape) != (1, *frames.shape):
                raise ValueError('Single-frame ablation still uses the original task-seg model')
            outputs.append(torch.sigmoid(logits[0, 1]).float().cpu().numpy())
        result = np.stack(outputs)
    else:
        raise ValueError('Detector context must be three or single')
    if result.shape != frames.shape or not np.isfinite(result).all() or (result < 0).any() or (result > 1).any():
        raise ValueError('Detector probabilities are incomplete or nonfinite')
    return np.asarray(result, dtype=np.float32)


def true_area(clean, fraction=0.03):
    """Original project clean-plume threshold, declared as the area label."""
    from .v3 import truth_mask
    clean = np.asarray(clean)
    if clean.ndim != 3 or clean.shape[0] != 3 or not np.isfinite(clean).all():
        raise ValueError('Area labels need the complete finite clean triplet')
    return np.stack([truth_mask(frame, fraction) for frame in clean])


def gate_metrics(probabilities, clean, metadata, empty_probabilities, empty_metadata, gate_parameters=None, *, mask_fraction=0.03):
    """Full-population detector metrics. No-detection positives lose all gas."""
    p, c, ep = (np.asarray(x) for x in (probabilities, clean, empty_probabilities))
    if (p.shape != c.shape or p.ndim != 4 or p.shape[1] != 3 or len(p) != len(metadata)
            or ep.ndim != 4 or ep.shape[1:] != p.shape[1:] or len(ep) != len(empty_metadata)
            or not len(p) or not len(ep)):
        raise ValueError('Detector metrics require every ordered positive and empty sequence')
    cfg = parameters(gate_parameters)
    detected, lost, overlaps, upstream, gate_areas = [], [], [], [], []
    for prob, frames, meta in zip(p, c, metadata):
        source = (meta['source_row'], meta['source_col'])
        value = build_gate(prob, source, cfg)
        detected.append(value['detected'])
        lost.append(plume_mass_loss(frames, value['gate']))
        gate_areas.append(float(np.mean(value['gate'])))
        truth = true_area(frames, mask_fraction)
        predicted = prob > 0.5
        union = int(np.logical_or(predicted, truth).sum())
        overlaps.append(float(np.logical_and(predicted, truth).sum() / union) if union else 1.0)
        area = value['source_connected_mask']
        if value['detected'] and area.any() and meta.get('plume_velocity_east_north_mps') is not None:
            en = np.asarray(meta['plume_velocity_east_north_mps'], dtype=np.float64).mean(axis=0)
            if en.shape == (2,) and np.isfinite(en).all() and np.linalg.norm(en) > 0:
                direction = np.array([-en[1], en[0]]) / np.linalg.norm(en)
                points = np.argwhere(area)
                projection = points @ direction
                first = points[np.isclose(projection, projection.min(), rtol=0, atol=1e-7)].mean(axis=0)
                upstream.append(float(np.linalg.norm(first - np.asarray(source))))
    alarms = [build_gate(prob, (meta['source_row'], meta['source_col']), cfg)['detected']
              for prob, meta in zip(ep, empty_metadata)]
    snr4 = np.array([float(meta['snr']) >= 4 for meta in metadata], dtype=bool)
    detected = np.asarray(detected, dtype=bool)
    loss = np.asarray(lost, dtype=np.float64)
    recall4 = float(detected[snr4].mean()) if snr4.any() else None
    fpr = float(np.mean(alarms))
    median = float(np.median(loss))
    groups = {}
    for key, take in [('Q100_200', np.array([100 <= m['emission_mean_kgph'] <= 200 for m in metadata])),
                      ('Q_below100', np.array([m['emission_mean_kgph'] < 100 for m in metadata])),
                      ('Q_above200', np.array([m['emission_mean_kgph'] > 200 for m in metadata]))]:
        groups[key] = {'n': int(take.sum()), 'found': int(detected[take].sum()),
                       'recall': float(detected[take].mean()) if take.any() else None}
    snr_groups, noise_groups = {}, {}
    for label, lower, upper in (('below2', 0., 2.), ('2_to4', 2., 4.), ('4_to8', 4., 8.), ('8_andabove', 8., math.inf)):
        take = np.array([lower <= float(m['snr']) < upper for m in metadata])
        snr_groups[label] = {'n': int(take.sum()), 'found': int(detected[take].sum()),
                             'recall': float(detected[take].mean()) if take.any() else None}
    for label, lower, upper in (('below25', 0., 25.), ('25_to50', 25., 50.), ('50_to100', 50., 100.),
                               ('100_to200', 100., 200.), ('200_andabove', 200., math.inf)):
        take = np.array([lower <= float(m['noise_sigma_ppm_m']) < upper for m in metadata])
        noise_groups[label] = {'n': int(take.sum()), 'found': int(detected[take].sum()),
                               'recall': float(detected[take].mean()) if take.any() else None}
    violations = [max(0., (0.9 - recall4) / .9) if recall4 is not None else 1.,
                  max(0., (fpr - .05) / .05), max(0., (median - .03) / .03)]
    return {'n_positive': len(p), 'found': int(detected.sum()), 'missed': int((~detected).sum()),
        'recall': float(detected.mean()), 'snr_ge4': {'n': int(snr4.sum()), 'found': int(detected[snr4].sum()), 'recall': recall4},
        'n_empty': len(ep), 'false_alarms': int(sum(alarms)), 'false_alarms_per100': 100 * fpr,
        'mean_area_iou_at_probability05': float(np.mean(overlaps)), 'area_label_peak_fraction': mask_fraction,
        'mass_loss_median': median, 'mass_loss_p95': float(np.percentile(loss, 95)), 'mass_loss_fractions': lost,
        'mass_loss_full_positive_denominator': True, 'missed_positive_mass_loss1': True,
        'mean_soft_gate_area_fraction': float(np.mean(gate_areas)), 'emission_groups': groups,
        'snr_groups': snr_groups, 'noise_sigma_ppm_m_groups': noise_groups,
        'upwind_source_error_median_px_detected_only': float(np.median(upstream)) if upstream else None,
        'upwind_source_error_n': len(upstream), 'upwind_uses_true_wind_diagnostic_only': True,
        'gate_parameters': cfg, 'criteria_met': bool(recall4 is not None and recall4 >= .9 and fpr <= .05 and median < .03),
        'selection_key': [float(max(violations)), float(sum(violations)), -float(np.mean(overlaps)), float(np.mean(gate_areas))]}


def selected_history(history):
    if not history or any(not isinstance(row.get('optimizer_steps'), int) or row['optimizer_steps'] <= 0 for row in history):
        raise ValueError('Detector needs a real positive-step calibration history')
    steps = [row['optimizer_steps'] for row in history]
    if steps != sorted(set(steps)):
        raise ValueError('Detector optimizer history is incomplete or out of order')
    if any(len(row.get('selection_key', [])) != 4 or not np.isfinite(row['selection_key']).all() for row in history):
        raise ValueError('Detector selection key must be finite and complete')
    return min(history, key=lambda row: tuple(row['selection_key']))


def load_detector(path, *, device='cpu', project=PROJECT):
    """Strict completed candidate loader. Final gate use additionally needs seal."""
    project, path = Path(project).resolve(), Path(path).resolve()
    if not path.is_relative_to(project) or path.name != 'best.pt':
        raise ValueError('Detector loading requires a completed named best checkpoint inside the project')
    folder = path.parent
    completion = read_json(folder / 'completion.json')
    if (completion.get('schema') != SCHEMA or completion.get('status') != 'complete'
            or completion.get('test_only') is not False or completion.get('addendum_sha256') != ADDENDUM_SHA):
        raise ValueError('Artificial, partial or unrelated detector completion')
    for name in ARTIFACTS:
        if record(folder / name) != completion.get('artifacts', {}).get(name):
            raise ValueError('Detector completion artifact changed: ' + name)
    provenance = read_json(folder / 'train.provenance.json')
    history = read_json(folder / 'history.json')
    best = selected_history(history)
    if provenance.get('addendum_sha256') != ADDENDUM_SHA or provenance.get('task') != 'seg':
        raise ValueError('Detector provenance does not match the added task-seg experiment')
    if canonical_sha(provenance['effective_protocol']) != completion.get('protocol_fingerprint'):
        raise ValueError('Detector effective training protocol differs from its completion')
    if str(project / 'scripts') not in sys.path:
        sys.path.insert(0, str(project / 'scripts'))
    from verify_les_inputs import verify_inputs
    verification = verify_inputs(project, required_splits=['les_cal_rb', 'les_cal_empty'])
    if verification.get('test_only') or verification['protocol_uid'] != provenance['protocol_uid']:
        raise ValueError('Detector uses a different physical data protocol')
    for split in ('les_cal_rb', 'les_cal_empty'):
        if verification['split_fingerprints'].get(split) != provenance['calibration_fingerprints'].get(split):
            raise ValueError('Detector calibration cohort changed: ' + split)
    if set(provenance['calibration_fingerprints']) != {'les_cal_rb', 'les_cal_empty'}:
        raise ValueError('Detector selection may use only the declared positive and empty RB calibration cohorts')
    required_calibration = {f'data/les/{split}_seq.{suffix}' for split in ('les_cal_rb', 'les_cal_empty')
                            for suffix in ('npz', 'meta.jsonl')}
    allowed_calibration = required_calibration | {'data/les/generation/les_cal_rb.json', 'data/les/generation/les_cal_empty.json'}
    if (not required_calibration.issubset(provenance['calibration_files'])
            or set(provenance['calibration_files']) - allowed_calibration):
        raise ValueError('Detector calibration files include a missing or non-calibration cohort')
    for group, expected_map in (('training_files', verification['training_files']), ('calibration_files', verification['fixed_files'])):
        for name, expected in provenance[group].items():
            if record(inside(project, name)) != expected or expected_map.get(name) != expected:
                raise ValueError('Unregistered or wrong-role detector input: ' + name)
    old_files = provenance.get('old_training_files', {})
    recipe = provenance['effective_protocol']['recipe']
    if recipe == 'mixed' and not old_files or recipe != 'mixed' and old_files:
        raise ValueError('Old TRAIN is allowed only by the declared mixed detector recipe')
    if old_files:
        from verify_v3_inputs import verify_inputs as verify_old
        original = verify_old(project)
        for name, expected in old_files.items():
            if (not re.fullmatch(r'data/v2/aux_train_00[01]\.(npz|meta\.jsonl)', name)
                    or original['training_files'].get(name) != expected or record(inside(project, name)) != expected):
                raise ValueError('Detector mixed input is not original registered AUX000/001 TRAIN')
    initialization = provenance['initialization']
    initialization_files = provenance.get('initialization_files', {})
    if recipe == 'finetune':
        origin = inside(project, initialization['path'])
        if (initialization.get('kind') != 'verified_old_aux_checkpoint'
                or record(origin) != initialization['checkpoint']
                or record(origin.parent / 'completion.json') != initialization['completion']
                or initialization_files.get(initialization['path']) != initialization['checkpoint']
                or initialization_files.get((origin.parent / 'completion.json').relative_to(project).as_posix()) != initialization['completion']):
            raise ValueError('Detector initializer is missing its original checkpoint/completion proof')
        for name, expected in initialization_files.items():
            dependency = inside(project, name)
            if not dependency.is_relative_to(origin.parent) or record(dependency) != expected:
                raise ValueError('Detector initializer dependency changed')
        old_model, old_checkpoint = nets.load_aux(origin, 'cpu')
        initial_checkpoint = torch.load(folder / 'initial_state.pt', map_location='cpu', weights_only=False)
        if (not old_checkpoint.get('_protocol_verified') or old_checkpoint.get('task') != 'seg'
                or old_checkpoint.get('arch') != 'unet' or old_checkpoint.get('width') != 32
                or set(initial_checkpoint['model']) != set(old_checkpoint['model'])
                or any(not torch.equal(value, old_checkpoint['model'][name]) for name, value in initial_checkpoint['model'].items())):
            raise ValueError('Detector did not start from the exact completed old segmentation weights')
        del old_model, old_checkpoint, initial_checkpoint
    elif initialization_files:
        raise ValueError('Scratch or mixed detector initialization may not hide an old model')
    for name, expected in provenance['source_files'].items():
        if record(inside(project, name)) != expected or record(folder / 'source_snapshot' / name) != expected:
            raise ValueError('Detector source differs from the completed experiment')
    checkpoint = torch.load(path, map_location='cpu', weights_only=False)
    if (checkpoint.get('schema') != CHECKPOINT_SCHEMA or checkpoint.get('test_only') is not False
            or checkpoint.get('optimizer_steps') != best['optimizer_steps']
            or checkpoint.get('selection_key') != best['selection_key']
            or checkpoint.get('protocol_fingerprint') != completion.get('protocol_fingerprint')
            or checkpoint.get('calibration_fingerprints') != provenance['calibration_fingerprints']):
        raise ValueError('Detector weights/step/selection/calibration differ from completion')
    if completion.get('selected_step') != best['optimizer_steps'] or completion.get('completed_steps') != history[-1]['optimizer_steps']:
        raise ValueError('Detector terminal counters differ from its full calibration history')
    last = torch.load(folder / 'last.pt', map_location='cpu', weights_only=False)
    resume = torch.load(folder / 'resume.pt', map_location='cpu', weights_only=False)
    if last.get('optimizer_steps') != completion['completed_steps'] or resume.get('optimizer_steps') != completion['completed_steps']:
        raise ValueError('Detector last/resume optimizer counters differ from terminal completion')
    spec = provenance['model']
    if spec.get('arch') != 'unet' or spec.get('width') != 32 or spec.get('context') not in ('three', 'single'):
        raise ValueError('Undeclared detector architecture or temporal context')
    model = nets.build('seg', spec['arch'], spec['width'])
    model.load_state_dict(checkpoint['model'], strict=True)
    checkpoint.update(_protocol_verified=True, _checkpoint_sha256=record(path)['sha256'],
        _completion_sha256=record(folder / 'completion.json')['sha256'], context=spec['context'], _completion=completion)
    return model.to(device).eval(), checkpoint
