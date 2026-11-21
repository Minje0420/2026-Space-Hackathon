"""Deterministic common plume gate; no learned model and no truth in inference.

Input probabilities must be the detector's three floating probability maps,
not the old boolean apply_seg output. One spatial gate is shared by all frames
so its boundary cannot manufacture apparent temporal motion.
"""
from __future__ import annotations
import hashlib
import json
import math
import numpy as np
from scipy import ndimage

GATE_VERSION = 'source_connected_union_dilate_feather_v1'
DEFAULTS = {'threshold': 0.3, 'source_radius_px': 6.0, 'min_source_connected_pixels': 4,
            'widen_px': 6, 'feather_sigma_px': 2.0}

def parameters(value=None):
    value = dict(DEFAULTS) if value is None else {**DEFAULTS, **value}
    if set(value) != set(DEFAULTS):
        raise ValueError('Unknown deterministic gate parameter')
    for name in ('threshold', 'source_radius_px', 'feather_sigma_px'):
        if type(value[name]) not in (int, float) or not math.isfinite(value[name]):
            raise ValueError('Gate parameters must be finite explicit numbers')
        value[name] = float(value[name])
    if not 0 < value['threshold'] < 1 or value['source_radius_px'] < 0 or value['feather_sigma_px'] < 0:
        raise ValueError('Invalid probability threshold/radius/feather width')
    for name in ('min_source_connected_pixels', 'widen_px'):
        if type(value[name]) is not int or value[name] < (1 if name == 'min_source_connected_pixels' else 0):
            raise ValueError('Connected area/widening must be nonnegative integer pixel quantities')
    return value

def parameter_sha256(value=None):
    payload = {'version': GATE_VERSION, 'parameters': parameters(value), 'comparison': 'probability_strictly_above_threshold',
               'connectivity': 8, 'feather': 'gaussian_constant_zero_truncate4', 'common_gate_all_frames': True}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()

def build_gate(probabilities, source_rc, params=None):
    p = np.asarray(probabilities)
    if p.ndim != 3 or p.shape[0] != 3 or min(p.shape[1:]) < 1 or not np.issubdtype(p.dtype, np.floating):
        raise ValueError('Detector must supply three floating probability maps, not boolean masks')
    if not np.isfinite(p).all() or (p < 0).any() or (p > 1).any():
        raise ValueError('Detector probabilities must be finite in [0,1]')
    cfg = parameters(params)
    if len(source_rc) != 2 or not all(type(value) in (int, float, np.float32, np.float64, np.int32, np.int64) and math.isfinite(float(value)) for value in source_rc):
        raise ValueError('A known finite source row/column is required')
    source = tuple(map(float, source_rc))
    if not all(-.5 <= coordinate < side - .5 for coordinate, side in zip(source, p.shape[1:])):
        raise ValueError('Known source lies outside the image pixel grid')
    union = np.any(p > cfg['threshold'], axis=0)
    labels, _ = ndimage.label(union, structure=np.ones((3, 3), dtype=bool))
    rows, cols = np.indices(union.shape)
    near = (rows - source[0])**2 + (cols - source[1])**2 <= cfg['source_radius_px']**2
    ids = np.unique(labels[near]);ids = ids[ids != 0]
    connected = np.isin(labels, ids) & union if len(ids) else np.zeros_like(union)
    count = int(connected.sum())
    detected = count >= cfg['min_source_connected_pixels']
    if not detected:
        gate = np.zeros(union.shape, dtype=np.float32)
        widened = np.zeros_like(union)
    else:
        radius = cfg['widen_px']
        if radius:
            yy, xx = np.ogrid[-radius:radius+1, -radius:radius+1]
            widened = ndimage.binary_dilation(connected, structure=xx**2 + yy**2 <= radius**2)
        else:
            widened = connected
        gate = widened.astype(np.float32)
        if cfg['feather_sigma_px']:
            gate = ndimage.gaussian_filter(gate, cfg['feather_sigma_px'], mode='constant', cval=0.0, truncate=4.0)
        gate = np.clip(gate, 0.0, 1.0).astype(np.float32, copy=False)
    return {'gate': gate, 'source_connected_mask': connected.copy(), 'detected': bool(detected), 'union_pixels': int(union.sum()),
            'source_connected_pixels': count, 'widened_pixels': int(widened.sum()), 'gate_nonzero_pixels': int((gate > 0).sum()),
            'version': GATE_VERSION, 'parameters': cfg, 'parameter_sha256': parameter_sha256(cfg),
            'common_gate_all_frames': True, 'truth_used': False}

def apply_gate(frames, gate):
    frames, gate = np.asarray(frames), np.asarray(gate)
    if frames.ndim != 3 or frames.shape[0] != 3 or gate.shape != frames.shape[1:]:
        raise ValueError('Exactly one HxW gate must be shared by the observed triplet')
    if not np.issubdtype(frames.dtype, np.floating) or not np.isfinite(frames).all() or not np.isfinite(gate).all() or (gate < 0).any() or (gate > 1).any():
        raise ValueError('Finite floating frames and a finite [0,1] common gate are required')
    return np.asarray(frames * gate[None], dtype=np.float32)

def plume_mass_loss(clean, gate):
    """True gas attenuated by the soft gate across ALL three frames; diagnostic only."""
    clean, gate = np.asarray(clean, dtype=np.float64), np.asarray(gate, dtype=np.float64)
    if clean.ndim != 3 or clean.shape[0] != 3 or gate.shape != clean.shape[1:] or not np.isfinite(clean).all() or not np.isfinite(gate).all() or (gate < 0).any() or (gate > 1).any():
        raise ValueError('Mass-loss diagnosis requires the complete clean triplet and its one soft gate')
    mass = np.clip(clean, 0.0, None)
    total = float(mass.sum())
    if total <= 0:
        raise ValueError('Positive-plume mass loss cannot silently discard a zero-mass sequence')
    return float(np.sum(mass * (1.0 - gate[None])) / total)

def mass_loss_summary(clean, gates):
    clean, gates = np.asarray(clean), np.asarray(gates)
    if clean.ndim != 4 or clean.shape[1] != 3 or gates.shape != (clean.shape[0], *clean.shape[2:]) or len(clean) < 1:
        raise ValueError('Every positive sequence, including no detections, needs its gate in the mass-loss denominator')
    values = np.asarray([plume_mass_loss(frames, gate) for frames, gate in zip(clean, gates)], dtype=np.float64)
    return {'n': len(values), 'median_fraction': float(np.median(values)), 'p95_fraction': float(np.percentile(values, 95)),
            'fractions': values.tolist(), 'includes_no_detection_loss1': True, 'soft_attenuation_included': True}
