"""Shared LES execution bindings; numerical scoring stays in unchanged v3.py.

Each evaluation split is independently frozen. Later split registrations and
TRAIN pool growth do not refresh an existing split or invalidate its results.
This module adds no success definition and performs no pixel-flow EPE scoring.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import re
import sys

for _thread_name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ[_thread_name] = '1'

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]

import numpy as np

from plume_wind.data import load_config, sha256_file
from plume_wind.v3 import SUBSETS, THRESHOLDS, subset_masks, success_record
from v3_velocity import atomic_json, digest_json, file_lock, safe_tag

COUNTS = {'les_cal': 300, 'les_val': 600, 'les_test': 250, 'gf5': 60, 'val600': 600, 'test': 250}
COUNTS.update({f'les_{kind}_n{noise:03d}': 300 for kind in ('tval', 'ttest') for noise in (25, 50, 100, 200)})
ROLES = {'les_cal': 'cal', 'les_val': 'val', 'les_test': 'test', 'gf5': 'external', 'val600': 'legacy_val', 'test': 'legacy_test'}
ROLES.update({name: ('val' if name.startswith('les_tval_') else 'test') for name in COUNTS if name.startswith('les_t')})
from verify_les_inputs import COUNTS as REGISTERED_COUNTS, ADDENDUM_SHA256
COUNTS.update(REGISTERED_COUNTS)
ROLES.update({name: ('cal' if name.startswith('les_cal_') else 'val' if name.startswith(('les_val_', 'les_tval_')) else 'test')
              for name in REGISTERED_COUNTS if name not in ROLES})
EMPTY_SPLITS = frozenset(('les_cal_empty', 'les_val_empty', 'les_test_empty'))
RESULT_SCHEMA = 'plume_wind_v3_grid_v1'
MODEL_DOMAIN = 'les_cal_only'


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def file_record(path):
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise ValueError(f'Missing/nonordinary scientific input: {path}')
    return {'sha256': sha256_file(path), 'bytes': path.stat().st_size}


def assert_held(held):
    for path, expected in held.items():
        if file_record(path) != expected:
            raise RuntimeError(f'Frozen scientific input/weight/source changed: {path}')


def protected(split):
    if split not in COUNTS:
        raise ValueError('Unknown complete LES/legacy evaluation split: ' + str(split))
    return ROLES[split] in ('test', 'external', 'legacy_test')


def require_split_policy(split, *, final=False, fit=False, training=False):
    if split not in COUNTS:
        raise ValueError('Unknown split')
    if training:
        raise ValueError('Evaluation splits may never be passed as a training cohort')
    if fit and split not in ('les_cal', 'les_cal_rb', 'les_cal_rb_native'):
        raise ValueError('LES correction factors and checkpoint selection require a full declared calibration split')
    if protected(split) != bool(final):
        raise ValueError('Use --final only for the sealed LES/target/GF5/reused-old final checks')
    if final and fit:
        raise ValueError('A final evaluation cannot fit correction factors')


def require_gate_tuning_split(split, *, allow_plain_fallback=False):
    """Gate choices may use positive RB CAL and empty CAL, never VAL/TEST."""
    allowed = {'les_cal_rb', 'les_cal_empty'}
    if allow_plain_fallback:
        allowed.add('les_cal')
    if split not in allowed:
        raise ValueError('Gate tuning requires full les_cal_rb/les_cal_empty; plain fallback must be explicit')
    return split


class FrozenSplit:
    """Full registered arrays and explicit split provenance; no partial limit API."""
    def __init__(self, split, project=ROOT):
        if split not in COUNTS:
            raise ValueError('Unknown split')
        empty = split in EMPTY_SPLITS
        if empty != isinstance(self, EmptySplit):
            raise ValueError('Use EmptySplit only for the explicit Q=0/no-motion cohorts; positive-Q scoring is separate')
        self.name, self.root = split, Path(project).resolve()
        from verify_les_inputs import verify_inputs
        legacy = split in ('val600', 'test')
        self.verification = verify_inputs(self.root, required_splits=() if legacy else (split,), register=False)
        if self.verification.get('status') != 'verified' or not self.verification.get('protocol_uid'):
            raise ValueError('LES inputs need explicit immutable registration first')
        if legacy:
            from verify_v3_inputs import verify_inputs as verify_original
            original = verify_original(self.root, freeze=False)
            source = self.root / 'data/v2'
            source_fp = original['split_fingerprints'][split]
            expected = original['fixed_files']
            source_kind = 'legacy_particle_synthetic_reused'
        else:
            source = self.root / ('data/external' if split == 'gf5' else 'data/les')
            source_fp = self.verification.get('split_fingerprints', {}).get(split)
            expected = self.verification.get('fixed_files', {})
            source_kind = ('external_les_synthetic' if split == 'gf5' else 'real_background_only' if empty
                           else 'simulation_with_real_background' if '_rb' in split else 'les_synthetic')
        if not source_fp:
            raise ValueError('The requested complete split has no immutable content fingerprint')
        paths = [source / (split + '_seq.npz'), source / (split + '_seq.meta.jsonl')]
        self.held = {str(path): file_record(path) for path in paths}
        for path in paths:
            relative = path.relative_to(self.root).as_posix()
            if self.held[str(path)] != expected.get(relative):
                raise RuntimeError('Frozen split bytes differ from the registered expectation: ' + relative)
        self.meta = [json.loads(line) for line in paths[1].read_text(encoding='utf-8').splitlines() if line.strip()]
        if len(self.meta) != COUNTS[split] or [row.get('index') for row in self.meta] != list(range(COUNTS[split])):
            raise ValueError('Full split count or immutable metadata order differs')
        with np.load(paths[0], allow_pickle=False) as archive:
            self.clean = np.asarray(archive['clean'])
            self.noisy = np.asarray(archive['noisy'])
        if self.clean.shape != (COUNTS[split], 3, 128, 128) or self.noisy.shape != self.clean.shape:
            raise ValueError('A complete evaluation must contain native128 image triplets')
        if not np.isfinite(self.clean).all() or not np.isfinite(self.noisy).all():
            raise ValueError('Evaluation image values must be finite')
        self.truth = np.asarray([row['emission_mean_kgph'] for row in self.meta], dtype=np.float64)
        if empty:
            if (not np.isfinite(self.truth).all() or np.any(self.truth != 0) or np.any(self.clean != 0)
                    or any(m.get('motion_truth') != 'absent_no_plume' or m.get('no_plume') is not True for m in self.meta)):
                raise ValueError('EmptySplit requires all Q=0, clean=0 and explicit absent plume/motion truth')
        elif not np.isfinite(self.truth).all() or (self.truth <= 0).any():
            raise ValueError('Every emission label must be finite/positive; no case may be discarded')
        self.binding = {'schema': 'plume_wind_les_input_binding_v1', 'protocol_uid': self.verification['protocol_uid'],
                        'split': split, 'samples': len(self.meta), 'role': ROLES[split], 'source_kind': source_kind,
                        'split_fingerprint': source_fp, 'sample_order_sha256': digest_json(self.meta),
                        'files': {path.relative_to(self.root).as_posix(): self.held[str(path)] for path in paths}}
        self.subsets = {} if empty else subset_masks(self.meta)
        self.verify_held()

    def __len__(self):
        return len(self.meta)

    def noisy_frames(self, index):
        return self.noisy[index]

    def verify_held(self):
        assert_held(self.held)


class EmptySplit(FrozenSplit):
    """Complete registered empty population; never a positive-Q scoring split."""


def _positive_split(split):
    if isinstance(split, EmptySplit) or getattr(split, 'name', None) in EMPTY_SPLITS or np.any(np.asarray(split.truth) <= 0):
        raise ValueError('Q=0 empty cohorts require false-alarm scoring, never relative emission error')


def make_empty_record(key, detections, split, estimates=None):
    if not isinstance(split, EmptySplit) and getattr(split, 'name', None) not in EMPTY_SPLITS:
        raise ValueError('False-alarm scoring requires an explicit complete empty split')
    n = len(split)
    if n < 1 or np.any(np.asarray(split.truth) != 0):
        raise ValueError('Empty false-alarm denominators require every Q=0 case')
    detected = None if detections is None else np.asarray(detections)
    if detected is not None and (detected.shape != (n,) or detected.dtype != np.bool_):
        raise ValueError('Detector decisions must be one boolean per ordered empty case')
    values = None if estimates is None else np.asarray(estimates, dtype=np.float64)
    if values is not None and values.shape != (n,):
        raise ValueError('Empty pipeline estimates must preserve the entire population')
    if detected is None and values is None:
        raise ValueError('Supply detector decisions or actual pipeline outputs')
    def metrics(mask):
        count = int(np.count_nonzero(mask))
        d = None if detected is None else int(np.count_nonzero(detected[mask]))
        q = None if values is None else int(np.count_nonzero(np.isfinite(values[mask])))
        return {'n': count, 'detector_false_alarms': d, 'detector_false_alarms_per100': None if d is None else 100*d/count,
                'detector_correct_rejections': None if d is None else count-d,
                'pipeline_outputs': q, 'pipeline_false_alarms_per100': None if q is None else 100*q/count,
                'pipeline_correct_rejections': None if q is None else count-q}
    return {'key': key, 'family': 'les_empty_false_alarm', 'positive_q_success_applicable': False,
            'all': metrics(np.ones(n, dtype=bool)),
            'per_pixel_size': {f'{gsd:g}': metrics(np.asarray([m['gsd_m'] == gsd for m in split.meta]))
                               for gsd in sorted({float(m['gsd_m']) for m in split.meta})}}


def load_any_aux(path, device='cpu'):
    """Distinguish a proven old-domain transfer model from a new LES model."""
    path = Path(path).resolve()
    completion = read_json(path.parent / 'completion.json')
    if completion.get('schema') == 'plume_wind_les_aux_completion_v1':
        from plume_wind.les_nets import load_les_aux
        model, checkpoint = load_les_aux(path, device=device, project=ROOT)
        domain = 'les_training'
    else:
        from plume_wind.nets import load_aux
        model, checkpoint = load_aux(path, device)
        domain = 'frozen_v3_transfer'
    if not checkpoint.get('_protocol_verified') or checkpoint.get('_checkpoint_sha256') != sha256_file(path):
        raise ValueError('Only a fully completed and provenance-verified auxiliary model may enter evaluation')
    return model, checkpoint, {'path': path.relative_to(ROOT).as_posix(), 'sha256': sha256_file(path),
                              'completion_sha256': sha256_file(path.parent / 'completion.json'),
                              'task': checkpoint['task'], 'training_domain': domain,
                              'protocol_fingerprint': checkpoint.get('protocol_fingerprint')}


def make_record(key, estimates, split):
    _positive_split(split)
    if len(key.split('|')) != 7:
        raise ValueError('A method key must keep the seven-field version3 format')
    values = np.asarray(estimates, dtype=np.float64)
    if values.shape != (len(split),):
        raise ValueError('A result must cover every ordered evaluation case, including failures')
    # This is the original scoring function. Missing/NaN estimates remain
    # failures in the original whole-population denominator.
    return {'key': key, 'subsets': success_record(values, split.truth, split.subsets)}


def per_pixel_size(estimates, split):
    _positive_split(split)
    values = np.asarray(estimates, dtype=np.float64)
    if values.shape != (len(split),):
        raise ValueError('Per-pixel-size reporting also needs the entire ordered population')
    result = {}
    sizes = sorted({float(row['gsd_m']) for row in split.meta})
    if any(not math.isfinite(gsd) or gsd <= 0 for gsd in sizes):
        raise ValueError('Pixel-size groups must have finite positive physical sizes')
    for gsd in sizes:
        chosen = np.array([row['gsd_m'] == gsd for row in split.meta])
        metadata = [row for row, keep in zip(split.meta, chosen) if keep]
        parts = success_record(values[chosen], split.truth[chosen], subset_masks(metadata))['all']
        result[f'{gsd:g}'] = {**parts, 'no_output': parts['n'] - parts['reported']}
    return result


def write_predictions(path, estimates, split):
    _positive_split(split)
    values = np.asarray(estimates, dtype=np.float64)
    if values.shape != (len(split),):
        raise ValueError('Cannot truncate a prediction CSV')
    with Path(path).open('x', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['index', 'gsd_m', 'snr', 'emission_true_kgph', 'emission_estimate_kgph', 'relative_error'])
        for index, row in enumerate(split.meta):
            writer.writerow([index, row['gsd_m'], row['snr'], split.truth[index], values[index],
                             (values[index] - split.truth[index]) / split.truth[index]])


def write_empty_predictions(path, detections, split, estimates=None):
    make_empty_record('empty_csv', detections, split, estimates)
    with Path(path).open('x', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(['index', 'gsd_m', 'plume_detected', 'emission_true_kgph', 'emission_estimate_kgph'])
        for i, row in enumerate(split.meta):
            writer.writerow([i, row['gsd_m'], '' if detections is None else bool(detections[i]), 0,
                             '' if estimates is None else estimates[i]])


def begin_final(operation_id, split, signature, *, project=ROOT):
    """Journal the immutable final operation before any per-case inference."""
    if not protected(split):
        raise ValueError('The final journal accepts final-check roles only')
    safe_tag(operation_id)
    project = Path(project).resolve()
    seal = project / 'outputs/les/selection_seal.json'
    authority = read_json(seal)
    basis = authority.get('basis')
    addendum = authority.get('addendum_sha256')
    valid_basis = (basis == 'les_val_rb_only' and addendum == ADDENDUM_SHA256)
    # Original plain seals remain readable. A new fallback seal must explain an
    # actual RB build failure and bind the overriding addendum authority.
    if basis == 'les_val_only':
        valid_basis = (addendum is None or (addendum == ADDENDUM_SHA256 and isinstance(authority.get('rb_fallback'), dict)
                      and authority['rb_fallback'].get('status') == 'build_failed_explained'
                      and bool(authority['rb_fallback'].get('evidence'))))
    if authority.get('status') != 'sealed' or not valid_basis:
        raise ValueError('Seal the general and target methods before final evaluation')
    if authority.get('protocol_uid') != signature.get('protocol_uid'):
        raise ValueError('Final operation uses a different frozen LES experiment')
    allowed = authority.get('allowed_final_operations', {}).get(operation_id)
    if (not isinstance(allowed, dict) or allowed.get('split') != split
            or allowed.get('signature_sha256') != digest_json(signature)):
        raise ValueError('Final model/data/method operation differs from the sealed dependency plan')
    directory = project / 'outputs/les/final_operations'
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / (operation_id + '.json')
    with file_lock(directory / '.admission.lock', nonblocking=True):
        if marker.exists():
            raise ValueError('Final operation already has an attempt; preserve evidence and do not auto-repeat')
        value = {'schema': 'plume_wind_les_final_operation_v1', 'status': 'started', 'utc': now(),
                 'operation_id': operation_id, 'split': split, 'signature': signature,
                 'selection_seal_sha256': sha256_file(seal)}
        with marker.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        with (project / 'outputs/les/test_ledger.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(value, sort_keys=True, allow_nan=False) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
    return marker


def end_final(marker, evidence):
    marker = Path(marker).resolve(strict=True)
    if (marker.parent.name != 'final_operations' or marker.parents[1].name != 'les'
            or marker.parents[2].name != 'outputs'):
        raise ValueError('Final completion requires a project final-operation marker')
    project = marker.parents[3]
    value = read_json(marker)
    if value.get('status') != 'started' or not evidence:
        raise ValueError('Final completion needs its actual started operation and output evidence')
    if sha256_file(project / 'outputs/les/selection_seal.json') != value.get('selection_seal_sha256'):
        raise RuntimeError('The sealed final dependency plan changed during inference')
    records = {}
    for path in evidence:
        path = Path(path)
        path = path if path.is_absolute() else project / path
        try:
            relative = path.resolve(strict=True).relative_to(project).as_posix()
        except ValueError as exc:
            raise ValueError('Final evidence must remain inside the returned project') from exc
        if relative in records:
            raise ValueError('Final evidence must not contain duplicate paths')
        records[relative] = file_record(path)
    value.update(status='complete', completed_utc=now(), evidence=records)
    atomic_json(marker, value)


def assert_scoring_unchanged(project=ROOT):
    source = Path(project) / 'src/plume_wind/v3.py'
    if sha256_file(source) != 'e0531642ad62547b222aef4bea621ebddc139d3913e0de4061363553b1d44382':
        raise RuntimeError('The original version3 physics/scoring source changed')
    if [round(value * 100) for value in THRESHOLDS] != [10, 15, 20, 25, 30, 40, 50]:
        raise RuntimeError('The original tolerance list changed')
