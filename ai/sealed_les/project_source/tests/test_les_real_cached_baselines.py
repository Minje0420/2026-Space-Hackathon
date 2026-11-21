"""Artificial isolated conditional-baseline fixtures; no real data/models."""
import copy
import json
import math
from pathlib import Path

import numpy as np
import pytest

from test_les_real_inferred_source import inferred, prepared, seal_inferred
from test_les_real import fake_detector, save
from real_baseline_fixture import prepare_baselines
import les_real as real
import les_real_baselines as baseline
import les_runtime as runtime


def described(f):
    q = f['prepared']; p = q['root']
    prepare_baselines(f)
    req = runtime.read_json(q['request']); req['source_authority'] = f['authority'](); save(q['request'], req)
    return real.final_real_operations(q['methods'], real.reference(q['request'], p), p)


def fake_primary_rejection(q, monkeypatch):
    fake_detector(q, monkeypatch)
    def rejected(frames, probabilities, spec, out, **kwargs):
        method = spec['methods'][0]
        suffix = method['key'].split('|', 1)[1]
        gate = np.zeros(frames.shape[1:], np.float32)
        np.save(out / 'method_0_gate.npy', gate, allow_pickle=False)
        stages = real.known_stage_outcomes({'detected': False}, {'downstream_called': False, 'velocities': {}, 'fields': None},
            {'flow_denoiser': None, 'mass_denoisers': {}}, 'raft', 'gated', suffix, None, 'method_0_gate.npy')
        return [{'roles': method['roles'], 'key': method['key'], 'method_binding_sha256': method['method_binding_sha256'],
            'detected': False, 'status': 'skipped_detector_rejected', 'estimate_kg_h': None,
            'stage_outcomes': stages, 'downstream_estimate_case_calls': 0, 'emission_accuracy_evaluated': False}]
    monkeypatch.setattr(real, 'known_outputs', rejected)


def test_metadata_binds_all_three_frozen_keys_native_vectors_and_helper_proofs(inferred, monkeypatch):
    import plume_wind.nets as nets
    monkeypatch.setattr(nets, 'load_aux', lambda *_a, **_k: pytest.fail('Metadata tried to load RG'))
    value = described(inferred); spec = value['operations'][0]['signature']['real_spec']; nodes = spec['baseline_suboperations']
    assert [node['signature']['role'] for node in nodes] == ['oldbest', 'e05', 'lk']
    assert [node['signature']['key'] for node in nodes] == [baseline.KEYS[r] for r in baseline.ROLES]
    assert all(n['signature']['native_scale'] == 1 and n['signature']['shape'] == list(real.SHAPE) for n in nodes)
    assert all(n['signature']['source_authority']['status'] == real.INFERRED_STATUS for n in nodes)
    assert nodes[0]['signature']['mass_filter'] == nodes[0]['signature']['calibration'] == 'none'
    assert nodes[0]['signature']['regressor'] and all(not n['signature']['regressor'] for n in nodes[1:])
    assert all('outputs/v3/aux/rg_w32_s7/best.pt' in n['signature']['dependencies'] for n in nodes)
    assert all(n['signature_sha256'] == real.digest_json(n['signature']) for n in nodes)
    assert 'scripts/les_real_baselines.py' in spec['holds']
    assert not (inferred['prepared']['root'] / 'outputs/les/real').exists()


@pytest.mark.parametrize('change', ['omit', 'missing_selected', 'native2', 'wrong_key', 'calibrated_key', 'extra_option'])
def test_requests_cannot_omit_or_change_the_concrete_baseline_choices(inferred, change):
    described(inferred); q = inferred['prepared']; p = q['root']; req = runtime.read_json(q['request'])
    if change == 'omit': req.pop('conditional_baselines')
    elif change == 'missing_selected': req['conditional_baselines']['cached_components'].pop('selected')
    elif change == 'native2': req['conditional_baselines']['native_scale'] = 2
    elif change == 'wrong_key': req['conditional_baselines']['keys']['oldbest'] = baseline.KEYS['e05']
    elif change == 'calibrated_key': req['conditional_baselines']['keys']['oldbest'] += '_cal'
    else: req['conditional_baselines']['threshold_override'] = .2
    save(q['request'], req)
    with pytest.raises(baseline.BindingError):
        real.final_real_operations(q['methods'], real.reference(q['request'], p), p)


@pytest.mark.parametrize('which', ['cache_bytes', 'rebased_cache', 'weight', 'source', 'config'])
def test_fixed_cache_weight_source_or_config_mutation_cannot_be_rebound(inferred, which):
    described(inferred); q = inferred['prepared']; p = q['root']; req = runtime.read_json(q['request'])
    targets = {'cache_bytes': 'outputs/v3/real/les_transition/selected.json',
               'rebased_cache': 'outputs/v3/real/les_transition/selected.json',
               'weight': 'outputs/v3/aux/rg_w32_s7/best.pt', 'source': 'src/plume_wind/v3.py', 'config': 'configs/v2.json'}
    path = p / targets[which]
    if 'cache' in which:
        value = runtime.read_json(path); value['scales'][0]['east_north_mps'] = [99., 1.]; save(path, value)
        if which == 'rebased_cache':
            req['conditional_baselines']['cached_components']['selected'] = real.reference(path, p)
    else:
        with path.open('ab') as stream: stream.write(b' changed')
    save(q['request'], req)
    with pytest.raises(ValueError):
        real.final_real_operations(q['methods'], real.reference(q['request'], p), p)


@pytest.mark.parametrize('field,value', [('source_rc_used', True), ('true_q_used', True),
    ('q_estimated_kg_h', 397.), ('full_q_pipeline_validated', True), ('real_emission_accuracy_claim', True)])
def test_semantically_relabelled_tracking_cache_is_rejected(inferred, monkeypatch, field, value):
    described(inferred); q = inferred['prepared']; p = q['root']; req = runtime.read_json(q['request'])
    path = p / 'outputs/v3/real/les_transition/selected.json'; cache = runtime.read_json(path); cache[field] = value; save(path, cache)
    ref = real.reference(path, p); req['conditional_baselines']['cached_components']['selected'] = ref; save(q['request'], req)
    monkeypatch.setattr(baseline, 'CACHE_SHA', {**baseline.CACHE_SHA, 'selected': ref['sha256']})
    with pytest.raises(baseline.BindingError, match='source-free component'):
        real.final_real_operations(q['methods'], real.reference(q['request'], p), p)


def test_all_three_durable_STARTs_precede_helper_and_primary_models_and_survive_M1_rejection(inferred, monkeypatch):
    q = seal_inferred(inferred); p = q['root']; fake_primary_rejection(q, monkeypatch); calls = []
    import plume_wind.detector as detector
    original_load = detector.load_detector
    def helper(frames, spec, **kwargs):
        out = p / q['node']['expected_outputs'][0]
        rows = [json.loads(line) for line in (out / 'baseline_operations.jsonl').read_text().splitlines()]
        assert [r['event'] for r in rows[:3]] == ['START', 'START', 'START']
        assert [r['id'] for r in rows[:3]] == [n['id'] for n in q['node']['signature']['real_spec']['baseline_suboperations']]
        assert frames.shape == real.SHAPE
        calls.append(spec['signature']['role']); return 123. if spec['signature']['role'] != 'lk' else math.nan
    def load(*args, **kwargs):
        assert calls == ['oldbest', 'e05', 'lk']; calls.append('primary_detector')
        return original_load(*args, **kwargs)
    monkeypatch.setattr(baseline, 'compute', helper); monkeypatch.setattr(detector, 'load_detector', load)
    real.execute(q['node']['id'], project=p)
    manifest = runtime.read_json(p / q['node']['expected_outputs'][0] / 'run_manifest.json')
    assert manifest['method_results'][0]['detected'] is False and manifest['method_results'][0]['estimate_kg_h'] is None
    rows = manifest['baseline_results']
    assert [r['role'] for r in rows] == list(baseline.ROLES)
    assert [r['estimate_kg_h'] for r in rows] == [123., 123., None]
    assert rows[2]['status'] == 'no_output'
    assert all(r['detector_and_gate_bypassed'] and not r['real_Q_accuracy_verified'] and not r['emission_truth_available'] for r in rows)
    assert all(r['source_status'] == real.INFERRED_STATUS and r['source_authority']['geolocation_accuracy'] == 'unknown' for r in rows)
    assert calls == ['oldbest', 'e05', 'lk', 'primary_detector']
    before = list(calls)
    with pytest.raises(ValueError, match='existing real inference attempt|already attempted'):
        real.execute(q['node']['id'], project=p)
    assert calls == before


def test_numerical_helper_error_is_reported_and_other_two_baselines_still_execute(inferred, monkeypatch):
    q = seal_inferred(inferred); p = q['root']; fake_primary_rejection(q, monkeypatch); called = []
    def helper(frames, spec, **kwargs):
        role = spec['signature']['role']; called.append(role)
        if role == 'oldbest': raise RuntimeError('Artificial native-regressor domain failure')
        return 42.
    monkeypatch.setattr(baseline, 'compute', helper)
    real.execute(q['node']['id'], project=p)
    value = runtime.read_json(p / q['node']['expected_outputs'][0] / 'run_manifest.json')
    assert called == list(baseline.ROLES)
    assert value['baseline_results'][0]['status'] == 'failed_no_output'
    assert value['baseline_results'][0]['error']['type'] == 'RuntimeError'
    assert all(row['estimate_kg_h'] == 42. for row in value['baseline_results'][1:])


def test_frozen_source_change_after_helper_STOPS_without_swallow_or_primary_forward(inferred, monkeypatch):
    q = seal_inferred(inferred); p = q['root']; called = []
    import plume_wind.detector as detector
    monkeypatch.setattr(detector, 'load_detector', lambda *_a, **_k: pytest.fail('Integrity failure reached primary model'))
    def helper(frames, spec, **kwargs):
        called.append(spec['signature']['role'])
        with (p / 'configs/v2.json').open('ab') as stream: stream.write(b' altered during helper')
        return 42.
    monkeypatch.setattr(baseline, 'compute', helper)
    with pytest.raises(ValueError, match='bytes changed'):
        real.execute(q['node']['id'], project=p)
    assert called == ['oldbest']
    out = p / q['node']['expected_outputs'][0]
    assert all(runtime.read_json(out / ('baseline_' + role + '_operation.json'))['status'] == 'started' for role in baseline.ROLES)
    assert not (out / 'run_manifest.json').exists()


def test_strict_model_proof_binding_failure_is_not_a_captured_no_output(inferred, monkeypatch):
    q = seal_inferred(inferred); p = q['root']; called = []
    def helper(frames, spec, **kwargs):
        called.append(spec['signature']['role']); raise baseline.BindingError('Artificial frozen checkpoint mismatch')
    monkeypatch.setattr(baseline, 'compute', helper)
    with pytest.raises(baseline.BindingError, match='checkpoint mismatch'):
        real.execute(q['node']['id'], project=p)
    assert called == ['oldbest']


def test_plain_baseline_matches_unchanged_original_global_physics_on_artificial_plume():
    from plume_wind.v3 import threshold_mask, sequence_emissions_both
    frames = np.zeros((3, 40, 48), np.float32)
    frames[:, 18:23, 6:36] = 1000.
    ecfg = {'mask_sigma': 2., 'mask_smooth_px': 1.5, 'near_source_px': 6., 'band_start_px': 3., 'nominal_plume_height_m': 300.}
    signature = {'regressor': False, 'cached_vector_east_north_mps': [2., .2],
                 'source_authority': {'source_rc': [20., 5.]}, 'gsd_m': 2.5, 'emission_config': ecfg}
    expected = sequence_emissions_both(frames, [threshold_mask(frame, [20., 5.], ecfg) for frame in frames],
                                        [20., 5.], 2., .2, 2.5, ecfg)[0]['ime']
    assert math.isfinite(expected) and expected > 0
    actual = baseline.compute(frames, {'signature': signature}, device='cpu', project=Path('/artificial_only'))
    assert actual == expected


def test_oldbest_first_RG_forward_uses_exact_raw_frames_source_vector_units_and_proof(monkeypatch):
    import plume_wind.nets as nets
    frames = np.ones((3, 40, 48), np.float32); seen = []
    signature = {'regressor': True, 'cached_vector_east_north_mps': [2., .5],
        'source_authority': {'source_rc': [20., 5.]}, 'gsd_m': 2.5,
        'dependencies': {'outputs/v3/aux/rg_w32_s7/best.pt': {'path': 'outputs/v3/aux/rg_w32_s7/best.pt', 'sha256': 'fixture_weight'},
                         'outputs/v3/aux/rg_w32_s7/completion.json': {'sha256': 'fixture_completion'}}}
    def load(path, device):
        seen.append('load'); return object(), {'task': 'regress', '_protocol_verified': True,
            '_checkpoint_sha256': 'fixture_weight', '_completion_sha256': 'fixture_completion'}
    def apply(model, raw, source, east, north, gsd, device):
        assert raw is frames and source == [20., 5.] and (east, north, gsd, device) == (2., .5, 2.5, 'cpu')
        seen.append('first_apply'); return 123.5
    monkeypatch.setattr(nets, 'load_aux', load); monkeypatch.setattr(nets, 'apply_regress', apply)
    assert baseline.compute(frames, {'signature': signature}, device='cpu', project=Path('/artificial_only')) == 123.5
    assert seen == ['load', 'first_apply']
    monkeypatch.setattr(nets, 'load_aux', lambda *_: (object(), {'task': 'regress', '_protocol_verified': False}))
    with pytest.raises(baseline.BindingError, match='presealed complete model'):
        baseline.compute(frames, {'signature': signature}, device='cpu', project=Path('/artificial_only'))
    assert seen == ['load', 'first_apply']


def test_conditional_baseline_output_tampering_fails_outer_verification(inferred, monkeypatch):
    q = seal_inferred(inferred); p = q['root']; fake_primary_rejection(q, monkeypatch)
    monkeypatch.setattr(baseline, 'compute', lambda *_a, **_k: 42.)
    real.execute(q['node']['id'], project=p)
    out = p / q['node']['expected_outputs'][0]; path = out / 'baseline_oldbest_result.json'
    value = runtime.read_json(path); value['real_Q_accuracy_verified'] = True; save(path, value)
    with pytest.raises(ValueError): real.verify_final_real_operation(q['node'], p)


def test_unknown_source_original_scope_cannot_smuggle_conditional_baselines(prepared):
    p = prepared['root']; req = runtime.read_json(prepared['request']); req['conditional_baselines'] = {}
    save(prepared['request'], req)
    with pytest.raises(ValueError, match='Unknown-source'):
        real.final_real_operations(prepared['methods'], real.reference(prepared['request'], p), p)
