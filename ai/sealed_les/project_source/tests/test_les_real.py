"""Artificial once-only event fixtures; no observed data or real NN forward."""
import copy
import json
from pathlib import Path
import sys
import types

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import les_real as real
import les_final as final
import les_runtime as runtime


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    """All bytes are explicitly artificial, including the tiny observed stand-in."""
    shape = (3, 6, 5)
    monkeypatch.setattr(real, 'SHAPE', shape)
    for name in real.SOURCES:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# artificial source fixture only\n')
    frames = tmp_path / 'data/real/native_2p5m/frames.npy'
    frames.parent.mkdir(parents=True)
    np.save(frames, np.full(shape, .25, np.float32), allow_pickle=False)
    metadata = frames.with_name('metadata.json')
    save(metadata, {'times_s': [0., 15., 27.], 'gsd_m': 2.5, 'input_units': 'ppm*m', 'source_rc_status': 'unknown_not_supplied'})
    monkeypatch.setattr(real, 'FIXED_FILES', {p.relative_to(tmp_path).as_posix(): runtime.file_record(p)['sha256'] for p in (frames, metadata)})
    audit = tmp_path / 'verification/real_source_authority_2025/audit.txt'
    audit.parent.mkdir(parents=True)
    audit.write_text('Artificial unresolved source audit; no coordinate is a label.')
    monkeypatch.setattr(real, 'PRIMARY_FILES', {audit.relative_to(tmp_path).as_posix(): runtime.file_record(audit)['sha256']})
    best = tmp_path / 'outputs/les/detectors/artificial/best.pt'
    best.parent.mkdir(parents=True)
    best.write_bytes(b'artificial completed model stand-in; not torch weights')
    completion = best.with_name('completion.json')
    save(completion, {'protocol_uid': 'artificial'})
    detector_seal = tmp_path / 'outputs/les/detector/selection_seal.json'
    save(detector_seal, {'schema': 'plume_wind_les_detector_seal_v1', 'status': 'frozen',
        'protocol_uid': 'artificial', 'addendum_sha256': runtime.ADDENDUM_SHA256,
        'checkpoint': real.reference(best, tmp_path), 'completion': real.reference(completion, tmp_path),
        'gate_parameters': {}, 'gate_parameter_sha256': 'artificial'})
    baseline = []
    for role in ('e05', 'lk'):
        path = tmp_path / f'outputs/v3/real/{role}/result.json'
        save(path, {'artificial': True, 'component': role,
            'frames_sha256': runtime.file_record(frames)['sha256'],
            'metadata_sha256': runtime.file_record(metadata)['sha256'],
            'full_q_pipeline_validated': False, 'q_estimated_kg_h': None,
            'real_emission_accuracy_claim': False, 'real_flow_accuracy_claim': False,
            'scales': [{'scale': n} for n in (1, 2, 3, 4, 8)]})
        baseline.append({'role': role, 'reference': real.reference(path, tmp_path)})
    request = tmp_path / 'verification/real_plan.json'
    save(request, {'schema': real.REQUEST_SCHEMA, 'status': 'ready', 'protocol_uid': 'artificial',
         'source_authority': {'status': 'unknown'}, 'detector_seal': real.reference(detector_seal, tmp_path),
         'baseline_references': baseline})
    methods = [{'key': 'artificial_selected|median|strict|none|detected|fb0|ime',
                'method_binding_sha256': 'a' * 64, 'family': 'les_pipeline_emission',
                'roles': ['general', 'target'], 'held_files': {}}]
    result = real.final_real_operations(methods, real.reference(request, tmp_path), tmp_path)
    node = result['operations'][0]
    plan_path = tmp_path / 'verification/final_plan.json'
    plan = {'general': {'key': methods[0]['key']}, 'target': {'key': methods[0]['key']},
            'holds': result['held_files'], 'operations': [node]}
    save(plan_path, plan)
    seal_path = tmp_path / 'outputs/les/selection_seal.json'
    save(seal_path, {'status': 'sealed', 'protocol_uid': 'artificial',
        'addendum_sha256': runtime.ADDENDUM_SHA256, 'plan': real.reference(plan_path, tmp_path),
        'general': plan['general'], 'target': plan['target'], 'holds': plan['holds'],
        'allowed_final_operations': {node['id']: {'split': real.SPLIT, 'signature_sha256': node['signature_sha256']}}})
    monkeypatch.setattr(final, 'validate_plan', lambda p, root: final.verify_holds(p['holds'], root))
    return {'root': tmp_path, 'node': node, 'request': request, 'methods': methods,
            'frames': frames, 'metadata': metadata, 'seal': seal_path, 'plan': plan_path,
            'best': best, 'completion': completion}


def fake_detector(prepared, monkeypatch, *, context='three'):
    import plume_wind.detector as detector
    root = prepared['root']; node = prepared['node']; calls = []
    marker = root / 'outputs/les/final_operations' / (node['id'] + '.json')
    def load(*args, **kwargs):
        assert runtime.read_json(marker)['status'] == 'started'
        calls.append('load')
        return object(), {'_protocol_verified': True, '_checkpoint_sha256': runtime.file_record(prepared['best'])['sha256'],
            '_completion_sha256': runtime.file_record(prepared['completion'])['sha256'],
            '_completion': {'protocol_uid': 'artificial'}, 'context': context}
    def predict(model, frames, **kwargs):
        assert runtime.read_json(marker)['status'] == 'started'
        calls.append('probability_maps')
        return np.full(frames.shape, .375, np.float32)
    monkeypatch.setattr(detector, 'load_detector', load)
    monkeypatch.setattr(detector, 'probability_maps', predict)
    return calls


def test_preparation_has_one_shared_native_event_and_no_inference(prepared):
    node = prepared['node']
    assert node['kind'] == 'real_pipeline' and node['split'] == real.SPLIT
    assert node['five_stages_accounted'] and node['requires'] == []
    spec = node['signature']['real_spec']
    assert spec['input_binding']['source_authority']['source_rc'] is None
    assert spec['input_binding']['emission_truth_available'] is False
    assert spec['input_binding']['development_observed'] is True
    assert len(spec['methods']) == 1 and spec['methods'][0]['roles'] == ['general', 'target']
    assert not (prepared['root'] / 'outputs/les/final_operations').exists()


@pytest.mark.parametrize('context,forwards', [('three', 1), ('single', 3)])
def test_unknown_source_saves_only_native_probabilities_and_never_calls_downstream(prepared, monkeypatch, context, forwards):
    calls = fake_detector(prepared, monkeypatch, context=context)
    monkeypatch.setattr(real, 'known_outputs', lambda *_a, **_kw: pytest.fail('Missing source reached downstream models'))
    ref = real.execute(prepared['node']['id'], project=prepared['root'])
    assert calls == ['load', 'probability_maps']
    assert runtime.read_json(prepared['root'] / ref['path'])['status'] == 'complete'
    out = prepared['root'] / prepared['node']['expected_outputs'][0]
    manifest = runtime.read_json(out / 'run_manifest.json')
    assert len(manifest['stages']) == 5 and manifest['stages'][0]['model_forward_calls'] == forwards
    assert manifest['stages'][0]['plume_presence_decision'] is None
    assert all(v['downstream_model_calls'] == 0 for v in manifest['stages'][1:])
    assert manifest['method_results'][0]['estimate_kg_h'] is None
    assert set(p.name for p in out.iterdir()) == {'probabilities.npy', 'run_manifest.json'}
    prob = np.load(out / 'probabilities.npy', allow_pickle=False)
    assert prob.dtype == np.float32 and prob.shape == real.SHAPE and np.all(prob == .375)
    with pytest.raises(ValueError, match='existing real inference attempt'):
        real.execute(prepared['node']['id'], project=prepared['root'])
    assert calls == ['load', 'probability_maps']


def test_started_real_failure_is_preserved_and_never_retried(prepared, monkeypatch):
    import plume_wind.detector as detector
    def fail(*_a, **_kw):
        raise RuntimeError('Artificial model load failure after START')
    monkeypatch.setattr(detector, 'load_detector', fail)
    with pytest.raises(RuntimeError, match='Artificial model'):
        real.execute(prepared['node']['id'], project=prepared['root'])
    marker = prepared['root'] / 'outputs/les/final_operations' / (prepared['node']['id'] + '.json')
    assert runtime.read_json(marker)['status'] == 'started'
    with pytest.raises(ValueError, match='already attempted'):
        real.execute(prepared['node']['id'], project=prepared['root'])


def test_unsealed_or_changed_selection_fails_before_model_loading(prepared, monkeypatch):
    import plume_wind.detector as detector
    monkeypatch.setattr(detector, 'load_detector', lambda *_a, **_kw: pytest.fail('Model loaded before seal checks'))
    seal = runtime.read_json(prepared['seal']); seal['general'] = {'key': 'changed_after_real'}
    save(prepared['seal'], seal)
    with pytest.raises(ValueError, match='changed selection'):
        real.execute(prepared['node']['id'], project=prepared['root'])


@pytest.mark.parametrize('which', ['frames', 'metadata', 'best', 'completion'])
def test_actual_data_model_and_completion_bytes_are_immutable(prepared, monkeypatch, which):
    import plume_wind.detector as detector
    monkeypatch.setattr(detector, 'load_detector', lambda *_a, **_kw: pytest.fail('Changed input reached model loading'))
    with prepared[which].open('ab') as stream:
        stream.write(b'changed-artificial-input')
    with pytest.raises(ValueError):
        real.execute(prepared['node']['id'], project=prepared['root'])


@pytest.mark.parametrize('extra', [{'source_rc': [556, 141]}, {'source_rc': [532, 127]}, {'peak': [2, 3]}])
def test_unknown_source_cannot_smuggle_swapped_oldgps_or_peak_coordinates(prepared, extra):
    with pytest.raises(ValueError, match='guessed coordinate'):
        real.source_authority({'status': 'unknown', **extra}, prepared['root'], {})


@pytest.mark.parametrize('bad_field,bad_value', [('campaign_year', 2022), ('blind_author_tuple_swap', True),
    ('source_is_2022_trailer_gps', True), ('image_peak_used', True), ('image_candidate_comparison_used', True),
    ('independent_geolocation', False), ('event_frames_sha256', 'b' * 64)])
def test_future_known_source_requires_independent_same2025_primary_evidence(prepared, bad_field, bad_value):
    proof = {'schema': 'plume_wind_independent_2025_source_v1', 'status': 'verified', 'campaign_year': 2025,
        'coordinate_frame': 'native_650x340_row_col_pixel_centers',
        'event_frames_sha256': real.FIXED_FILES['data/real/native_2p5m/frames.npy'], 'independent_geolocation': True,
        'image_peak_used': False, 'image_candidate_comparison_used': False,
        'source_is_2022_trailer_gps': False, 'blind_author_tuple_swap': False, 'source_rc': [2., 3.],
        'primary_evidence': [real.reference(prepared['request'], prepared['root'])]}
    proof[bad_field] = bad_value
    path = prepared['root'] / 'verification/artificial_source.json'; save(path, proof)
    with pytest.raises(ValueError, match='independent same-event'):
        real.source_authority({'status': 'verified_independent_2025_source', 'evidence': real.reference(path, prepared['root'])}, prepared['root'], {})


def test_partial_native_shape_or_modified_metadata_is_not_silently_resized(prepared):
    binding = copy.deepcopy(prepared['node']['signature']['input_binding'])
    save(prepared['metadata'], {'times_s': [0., 15., 27.], 'gsd_m': 25., 'input_units': 'ppm*m', 'source_rc_status': 'unknown_not_supplied'})
    binding['files']['data/real/native_2p5m/metadata.json'] = runtime.file_record(prepared['metadata'])
    with pytest.raises(ValueError, match='native metadata'):
        real.load_native(binding, prepared['root'])


def test_completed_probability_or_output_inventory_mutation_is_detected(prepared, monkeypatch):
    fake_detector(prepared, monkeypatch)
    real.execute(prepared['node']['id'], project=prepared['root'])
    out = prepared['root'] / prepared['node']['expected_outputs'][0]
    (out / 'unregistered_gate.txt').write_text('artificial unexpected output')
    with pytest.raises(ValueError, match='inventory'):
        real.verify_final_real_operation(prepared['node'], prepared['root'])


def test_cuda_requires_shared_gpu_controller_before_any_attempt(prepared, monkeypatch):
    monkeypatch.delenv('PLUME_WIND_LES_JOB_ID', raising=False)
    with pytest.raises(ValueError, match='shared single-card'):
        real.execute(prepared['node']['id'], project=prepared['root'], device='cuda')
    assert not (prepared['root'] / 'outputs/les/final_operations').exists()


def test_final_real_plan_uses_the_new_real_adapter(prepared, monkeypatch):
    import les_pipeline
    monkeypatch.setattr(les_pipeline, 'final_real_operations', lambda *_a, **_kw: pytest.fail('Old pipeline callback used'), raising=False)
    held = {}
    value = final.real_dependency_plan({'real_operation_plan': real.reference(prepared['request'], prepared['root'])},
        prepared['methods'], 'artificial', held, prepared['root'])
    assert value['operations'][0]['kind'] == 'real_pipeline'
    assert value['input_bindings']['aviris3_real']['files'] == prepared['node']['signature']['input_binding']['files']


def test_future_verified_source_uses_cached_probability_gate_and_exact_selected_physics(prepared, monkeypatch, tmp_path):
    import les_pipeline as pipeline
    import plume_wind.input_pipeline as inputs
    import plume_wind.pipeline_estimation as estimation
    spec = copy.deepcopy(prepared['node']['signature']['real_spec'])
    spec['input_binding']['source_authority'] = {'status': 'verified_independent_2025_source', 'source_rc': [2., 3.]}
    method = spec['methods'][0]; method['pipeline_profile_sha256'] = 'artificial-profile'
    method['spec'] = {'path': 'verification/unused_artificial_spec.json'}
    selected = []; calls = []
    pipe = types.SimpleNamespace(mode='gated', profile={'detector': {'seal': spec['detector']['seal']}},
                                verify=lambda: calls.append('verify'))
    monkeypatch.setattr(pipeline, 'resolve_final_method', lambda m, p: m)
    monkeypatch.setattr(pipeline, 'construct', lambda *_a, **_kw: {'profile_sha256': 'artificial-profile',
        'pipeline': pipe, 'providers': {'artificial': True}, 'emission_config': {'fixture': True}})
    frames = np.ones(real.SHAPE, np.float32); probabilities = np.full(real.SHAPE, .7, np.float32)
    def transform(f, source, p, **kwargs):
        assert f is frames and p is probabilities and source == [2., 3.]
        calls.append('cached_gate')
        return {'gate': np.ones(real.SHAPE[1:], np.float32), 'detected': True}
    monkeypatch.setattr(inputs, 'transform_probabilities', transform)
    def estimate(observed, known, providers, ecfg, *, only):
        assert set(known) == {'source_rc', 'gsd_m', 'frame_times_s'} and known['gsd_m'] == 2.5
        assert providers == {'artificial': True} and ecfg == {'fixture': True}
        selected.append(only)
        return {'estimates': {only: 123.}, 'downstream_called': True, 'fields': None}
    monkeypatch.setattr(estimation, 'estimate_case', estimate)
    result = real.known_outputs(frames, probabilities, spec, tmp_path, project=prepared['root'])
    assert selected == [method['key'].split('|', 1)[1]]
    assert result[0]['estimate_kg_h'] == 123. and result[0]['emission_accuracy_evaluated'] is False
    assert calls == ['verify', 'cached_gate', 'verify']
