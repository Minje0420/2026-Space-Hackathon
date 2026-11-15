"""Presealed native-only conditional-Q suboperations from legacy cached vectors.

No flow inference, reaggregation, detector or gate is used by these fixed
baselines. The historical learned-RG baseline needs its first real RG forward;
the E05/LK baselines use the unchanged global physics functions. No inference
occurs when constructing/validating the concrete metadata specifications.
"""
from __future__ import annotations
import copy
import json
import math
import os
from pathlib import Path

import les_runtime as runtime
from v3_velocity import digest_json

REQUEST_SCHEMA = 'plume_wind_real_cached_baselines_request_v1'
FAMILY = 'real_native_cached_baseline_v1'
ROLES = ('oldbest', 'e05', 'lk')
KEYS = {
    'oldbest': 'e06_dn_prior1_fine|wmedian|strict|none|-|fb0|learned:rg',
    'e05': 'e05|median|strict|none|thresh|fb0|ime',
    'lk': 'lk|median|strict|none|thresh|fb0|ime'}
CACHE_SHA = {
    'selected': 'ec9d8d9dec27866b38b34c0695fb402fd39cfa72885e002aca322e100d8cf1b1',
    'e05': 'fdded2d942773e165d6da4d7a281ded12694e6b67cd93f1e7506c515a44f3b46',
    'lk': '1bdd5dbecfd3dddfb73425fa5c93a27b31a3be6fcfed3daeb85b43701518a403'}
PINS = {
    'outputs/v3/selection_seal.json': '15c9ccc9d4f586bd429b452e3d2d61f908b7e8d776ac1d2be021388543481a1c',
    'outputs/v2/e06_large_data8000_plume09_30k/best.pt': '9e1cf33913e606e7482b22fd6912ebe35a684a111c9a816388dbba8d7f99ab44',
    'outputs/v2/e05_large_plume09_30k/best.pt': '1132c0b716a517c0f98421f4ce16b28ff65d802f3204d28276f568efaffd9ed5',
    'outputs/v3/aux/dn_w32_s7/best.pt': '4cdd7aebfb1f9c8896ef3b8fa5810e87f3aadcbbbb0284e1798300accc0b632a',
    'outputs/v3/aux/rg_w32_s7/best.pt': 'b9b7c6d133542db12a70ca418a2c3661b561548b4a56ab0cbff31f8971e3325a',
    'outputs/v3/aux/rg_w32_s7/completion.json': '6e667cafb236375174f3492dc810b82deca10d201d873ed2944dd3aa56173c10',
    'outputs/v3/aux/rg_w32_s7/train.provenance.json': 'fda1b0c4c67a5e6b87f2b2042c907a31500fd35da59ae1ea14c0d357fde464dc',
    'outputs/v3/aux/rg_w32_s7/train.status.json': '98e09815ccd2561ed21297cd0db08616803c5a997bc8c79e2a3c6001c628a504',
    'outputs/v3/aux/rg_w32_s7/history.json': '544db090adc464f8b5e209457e4a711e8553fc6cb492f3d750738138c39daad3',
    'verification/final_once/les_real_component_server.py': '4d1eb0ad467e6aa428a333cf60b10943c1df4a1ff7d4bbe95fe11258ec82cf27',
    'verification/final_once/v3_speed_regularize_server.py': '4efeb6a129490fdd4810c34dad6451c059d2bb0b1487deec8481bf415d336297',
    'src/plume_wind/nets.py': '822362bc16bda2f25f00f4910063aef5b5dcdac32e85847baeb67cbd2c182bd1',
    'src/plume_wind/v3.py': 'e0531642ad62547b222aef4bea621ebddc139d3913e0de4061363553b1d44382',
    'configs/v2.json': '862da6e67a1c10d00f2bdbe87f797cb8d0345f7df2d15cb19a1765310111dce2'}


class BindingError(ValueError):
    """Integrity/proof mismatch must stop, never become a numerical no-output."""


def need(value, message):
    if not value:
        raise BindingError(message)


def describe(value, source, fixed_files, shape, baselines, project, held, api):
    """Return all three concrete specs from actual metadata; load no model/array."""
    need(source.get('source_rc') is not None and source.get('status') != 'unknown',
         'Conditional Q baselines require the predeclared source authority')
    need(isinstance(value, dict) and set(value) == {'schema', 'native_scale', 'keys', 'cached_components'}
         and value.get('schema') == REQUEST_SCHEMA and type(value.get('native_scale')) is int
         and value['native_scale'] == 1 and value.get('keys') == KEYS,
         'Declare all three exact frozen baseline keys at native scale1 before sealing')
    refs = value['cached_components']
    need(isinstance(refs, dict) and set(refs) == set(CACHE_SHA), 'All three actual historical tracking caches are required')
    originals = {row['role']: row['reference'] for row in baselines}
    need(refs['e05'] == originals['e05'] and refs['lk'] == originals['lk'],
         'Conditional baselines must reuse the unchanged original E05/LK tracking evidence')
    dependencies = {}
    for name, expected in PINS.items():
        ref = api.hold(api.inside(project, name), project, held)
        need(ref['sha256'] == expected, 'Frozen baseline source/weight/proof changed: ' + name)
        dependencies[name] = ref
    seal = runtime.read_json(api.inside(project, 'outputs/v3/selection_seal.json'))
    need(seal.get('key') == KEYS['oldbest'], 'Historical selected method differs')
    plan_path = api.inside(project, seal.get('plan_path'))
    plan_ref = api.hold(plan_path, project, held)
    need(plan_ref['sha256'] == seal.get('plan_sha256'), 'Historical transition plan changed')
    plan = runtime.read_json(plan_path)
    need(plan.get('key') == KEYS['oldbest'] and isinstance(plan.get('holds'), dict),
         'Historical plan lacks the exact oldbest definition')
    for name, ref in dependencies.items():
        if name != 'outputs/v3/selection_seal.json':
            need(plan['holds'].get(name) == ref['sha256'], 'Baseline dependency differs from the original seal: ' + name)
    # Bind the actual archived helper proof/snapshot closure without loading it.
    # Historical evaluation data are not inference inputs and are not re-read.
    prefixes = ('outputs/v3/aux/rg_w32_s7/', 'outputs/v3/aux/dn_w32_s7/',
                'outputs/v2/e06_large_data8000_plume09_30k/', 'outputs/v2/e05_large_plume09_30k/')
    for name, expected in plan['holds'].items():
        if name.startswith(prefixes) and name not in dependencies:
            ref = api.hold(api.inside(project, name), project, held)
            need(ref['sha256'] == expected, 'Historical learned-component proof changed: ' + name)
            dependencies[name] = ref
    completion = runtime.read_json(api.inside(project, 'outputs/v3/aux/rg_w32_s7/completion.json'))
    rg = dependencies['outputs/v3/aux/rg_w32_s7/best.pt']
    need(completion.get('status') == 'complete' and completion.get('task') == 'regress'
         and completion.get('smoke') is False and completion.get('val_split') == 'cal300'
         and completion.get('val_count') == 300 and completion.get('checkpoint_sha256') == rg['sha256'],
         'The first real RG forward requires the original complete CAL-only regressor')
    config = runtime.read_json(api.inside(project, 'configs/v2.json'))
    need(isinstance(config.get('emission'), dict), 'Frozen emission configuration is absent')
    specs = []
    for role in ROLES:
        component = 'selected' if role == 'oldbest' else role
        ref = refs[component]
        path = api.checked_ref(ref, project, held)
        need(path == api.inside(project, 'outputs/v3/real/les_transition/' + component + '.json')
             and ref['sha256'] == CACHE_SHA[component], 'Use the exact preserved native tracking component, not a substitute cache')
        cache = runtime.read_json(path)
        need(cache.get('schema') == 'plume_wind_les_transition_real_component_v1'
             and cache.get('status') == 'complete' and cache.get('component') == component
             and cache.get('frames_sha256') == fixed_files['data/real/native_2p5m/frames.npy']
             and cache.get('metadata_sha256') == fixed_files['data/real/native_2p5m/metadata.json']
             and cache.get('seal_sha256') == PINS['outputs/v3/selection_seal.json']
             and cache.get('control_sha256') == PINS['verification/final_once/les_real_component_server.py']
             and cache.get('full_q_pipeline_validated') is False and cache.get('q_estimated_kg_h') is None
             and cache.get('source_rc_used') is False and cache.get('true_q_used') is False
             and cache.get('real_emission_accuracy_claim') is False and cache.get('real_flow_accuracy_claim') is False,
             'Historical source-free component identity/scope changed')
        scales = cache.get('scales', [])
        need([row.get('scale') for row in scales] == [1, 2, 3, 4, 8], 'Preserve every original tracking scale')
        variant = 'wmedian|strict' if role == 'oldbest' else 'median|strict'
        need(all(row.get('variant') == variant for row in scales), 'Cached reliability/aggregation differs from the fixed baseline')
        native = scales[0]; vector = native.get('east_north_mps')
        need(native.get('shape_hw') == list(shape[1:]) and native.get('gsd_m') == 2.5
             and native.get('status') == 'ok' and isinstance(vector, list) and len(vector) == 2
             and all(type(x) in (int, float) and math.isfinite(x) for x in vector)
             and math.hypot(*vector) > 0 and [row.get('pair') for row in native.get('pairs', [])] == [[0, 1], [1, 2]]
             and [row.get('dt_s') for row in native['pairs']] == [15., 12.],
             'The complete native vector/time/geometry must exist before final execution')
        expected_weights = {} if role == 'lk' else {
            'outputs/v2/e05_large_plume09_30k/best.pt': PINS['outputs/v2/e05_large_plume09_30k/best.pt']}
        if role == 'oldbest':
            expected_weights = {name: PINS[name] for name in ('outputs/v2/e06_large_data8000_plume09_30k/best.pt',
                                                             'outputs/v3/aux/dn_w32_s7/best.pt')}
        need(cache.get('weight_sha256') == expected_weights, 'Cached upstream weight lineage differs')
        payload = {'family': FAMILY, 'role': role, 'key': KEYS[role], 'native_scale': 1,
            'cached_component': ref, 'cached_vector_east_north_mps': copy.deepcopy(vector),
            'cached_variant': variant, 'tracking_scales_retained': [1, 2, 3, 4, 8],
            'source_authority': copy.deepcopy(source), 'files': copy.deepcopy(fixed_files),
            'shape': list(shape), 'times_s': [0., 15., 27.], 'gsd_m': 2.5, 'input_units': 'ppm*m',
            'mass_filter': 'none', 'calibration': 'none', 'fallback': False,
            'detector_and_gate': 'bypass_even_if_primary_M1_rejects',
            'emission_config': copy.deepcopy(config['emission']),
            'dependencies': copy.deepcopy(dependencies), 'historical_plan': plan_ref,
            'regressor': role == 'oldbest', 'no_flow_model_or_LK_rerun': True,
            'real_Q_accuracy_verified': False, 'real_flow_accuracy_verified': False}
        signature = digest_json(payload)
        specs.append({'id': 'real_cached_' + role + '_' + signature[:16], 'signature': payload,
                      'signature_sha256': signature, 'operation_file': 'baseline_' + role + '_operation.json',
                      'result_file': 'baseline_' + role + '_result.json'})
    return specs


def write_new(path, value):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write('\n'); stream.flush(); os.fsync(stream.fileno())


def event(path, value):
    with Path(path).open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(value, sort_keys=True, allow_nan=False) + '\n')
        stream.flush(); os.fsync(stream.fileno())


def reserve(specs, out, outer_operation_id, project):
    """All three durable STARTs before any baseline or primary model forward.

    The existing outer final-operation claim prevents retry/reentry. These flat
    internal markers are signed suboperations, not unregistered graph families.
    """
    need([s['signature']['role'] for s in specs] == list(ROLES), 'Reserve exactly all three presealed baseline suboperations')
    need(not any((out / s['operation_file']).exists() or (out / s['result_file']).exists() for s in specs)
         and not (out / 'baseline_operations.jsonl').exists(), 'A baseline suboperation was already attempted; never retry')
    seal_sha = runtime.file_record(Path(project) / 'outputs/les/selection_seal.json')['sha256']
    for spec in specs:
        need(digest_json(spec['signature']) == spec['signature_sha256'], 'Presealed baseline signature changed')
        value = {'schema': 'plume_wind_real_baseline_suboperation_v1', 'status': 'started',
                 'outer_operation_id': outer_operation_id, 'id': spec['id'], 'utc': runtime.now(),
                 'signature': spec['signature'], 'signature_sha256': spec['signature_sha256'],
                 'selection_seal_sha256': seal_sha}
        write_new(out / spec['operation_file'], value)
        event(out / 'baseline_operations.jsonl', {'event': 'START', 'id': spec['id'], 'utc': runtime.now(),
                                                'signature_sha256': spec['signature_sha256']})


def compute(frames, spec, *, device, project):
    """Called only after final START. Sources/math are the original functions."""
    signature = spec['signature']; vector = signature['cached_vector_east_north_mps']
    source = signature['source_authority']['source_rc']
    if signature['regressor']:
        from plume_wind.nets import load_aux, apply_regress
        ref = signature['dependencies']['outputs/v3/aux/rg_w32_s7/best.pt']
        completion = signature['dependencies']['outputs/v3/aux/rg_w32_s7/completion.json']
        try:
            model, ck = load_aux(Path(project) / ref['path'], device)
        except Exception as exc:
            raise BindingError('Strict original RG proof/model loading failed: ' + str(exc)) from exc
        need(ck.get('_protocol_verified') is True and ck.get('task') == 'regress'
             and ck.get('_checkpoint_sha256') == ref['sha256']
             and ck.get('_completion_sha256') == completion['sha256'], 'Loaded RG differs from the presealed complete model')
        return apply_regress(model, frames, source, vector[0], vector[1], signature['gsd_m'], device)
    from plume_wind.v3 import threshold_mask, sequence_emissions_both
    masks = [threshold_mask(frame, source, signature['emission_config']) for frame in frames]
    return sequence_emissions_both(frames, masks, source, vector[0], vector[1],
                                  signature['gsd_m'], signature['emission_config'])[0]['ime']


def execute(frames, specs, out, *, device, project, verify_inputs):
    results = []
    starts = [json.loads(line) for line in (out / 'baseline_operations.jsonl').read_text().splitlines()]
    need([row.get('event') for row in starts] == ['START'] * 3
         and [row.get('id') for row in starts] == [s['id'] for s in specs], 'All three STARTs must precede the first helper')
    for spec in specs:
        verify_inputs()
        signature = spec['signature']; value = None; error = None
        try:
            computed = compute(frames, spec, device=device, project=project)
            if math.isfinite(float(computed)) and float(computed) > 0:
                value = float(computed)
        except BindingError:
            raise
        except Exception as exc:
            error = {'type': type(exc).__name__, 'message': str(exc)}
        # Frozen input/source mismatches stop here, outside numerical handling.
        verify_inputs()
        outcome = {'schema': 'plume_wind_real_cached_baseline_result_v1', 'id': spec['id'],
            'signature_sha256': spec['signature_sha256'], 'role': signature['role'], 'key': signature['key'],
            'native_scale': 1, 'source_authority': signature['source_authority'],
            'source_status': signature['source_authority']['status'],
            'cached_component': signature['cached_component'],
            'cached_vector_east_north_mps': signature['cached_vector_east_north_mps'],
            'estimate_kg_h': value, 'status': 'failed_no_output' if error else 'finite_estimate' if value is not None else 'no_output',
            'error': error, 'detector_and_gate_bypassed': True, 'conditional_on_inferred_source': signature['source_authority']['status'] == 'inferred_campaign_2025_source',
            'actual_upstream_flow_or_DN_forwards': 0, 'LK_reruns': 0,
            'first_regressor_inference_attempted': signature['regressor'],
            'native_regressor_transfer_unvalidated': signature['regressor'],
            'emission_truth_available': False, 'real_Q_accuracy_verified': False, 'real_flow_accuracy_verified': False,
            'five_stage_scopes': ['fixed_baseline_presence_bypass', 'fixed_baseline_gate_bypass',
                'historical_flow_DN_reused_no_mass_DN' if signature['regressor'] else 'no_DN_configured',
                'historical_cached_global_vector_reused', 'first_RG_conditional_inference' if signature['regressor'] else 'unchanged_global_IME_physics']}
        path = out / spec['result_file']; write_new(path, outcome)
        marker = out / spec['operation_file']; started = runtime.read_json(marker)
        need(started.get('status') == 'started' and started.get('signature') == signature,
             'Baseline suboperation marker changed')
        need(started['selection_seal_sha256'] == runtime.file_record(Path(project) / 'outputs/les/selection_seal.json')['sha256'],
             'Final selection seal changed during conditional baseline inference')
        started.update(status='complete', completed_utc=runtime.now(), result=runtime.file_record(path))
        runtime.atomic_json(marker, started)
        event(out / 'baseline_operations.jsonl', {'event': 'END', 'id': spec['id'], 'utc': runtime.now(),
                                                'result': runtime.file_record(path), 'outcome_status': outcome['status']})
        results.append(outcome)
    return results


def verify_results(specs, results, out, outer_operation_id, project):
    need(len(specs) == len(results) == 3, 'All three conditional baseline outcomes must be returned, including failures')
    journal = [json.loads(line) for line in (out / 'baseline_operations.jsonl').read_text().splitlines()]
    need([row.get('event') for row in journal] == ['START'] * 3 + ['END'] * 3
         and [row.get('id') for row in journal[:3]] == [s['id'] for s in specs]
         and [row.get('id') for row in journal[3:]] == [s['id'] for s in specs], 'Baseline START/END accounting changed')
    for spec, result in zip(specs, results):
        signature = spec['signature']; marker = runtime.read_json(out / spec['operation_file'])
        path = out / spec['result_file']
        need(marker.get('status') == 'complete' and marker.get('id') == spec['id']
             and marker.get('outer_operation_id') == outer_operation_id and marker.get('signature') == signature
             and marker.get('signature_sha256') == spec['signature_sha256'] == digest_json(signature)
             and marker.get('selection_seal_sha256') == runtime.file_record(Path(project) / 'outputs/les/selection_seal.json')['sha256']
             and marker.get('result') == runtime.file_record(path) and runtime.read_json(path) == result,
             'Conditional baseline proof/output differs from its sealed suboperation')
        need(result.get('id') == spec['id'] and result.get('key') == signature['key']
             and result.get('role') == signature['role'] and result.get('native_scale') == 1
             and result.get('signature_sha256') == spec['signature_sha256']
             and result.get('source_authority') == signature['source_authority']
             and result.get('cached_component') == signature['cached_component']
             and result.get('cached_vector_east_north_mps') == signature['cached_vector_east_north_mps']
             and result.get('source_status') == signature['source_authority']['status']
             and result.get('conditional_on_inferred_source') is (signature['source_authority']['status'] == 'inferred_campaign_2025_source')
             and result.get('detector_and_gate_bypassed') is True
             and all(result.get(k) is False for k in ('emission_truth_available', 'real_Q_accuracy_verified', 'real_flow_accuracy_verified'))
             and result.get('actual_upstream_flow_or_DN_forwards') == 0 and result.get('LK_reruns') == 0,
             'A baseline may not change source, cached motion, fixed key or scope')
        position = specs.index(spec)
        need(journal[position].get('signature_sha256') == spec['signature_sha256']
             and journal[position + 3].get('result') == runtime.file_record(path)
             and journal[position + 3].get('outcome_status') == result.get('status')
             and result.get('first_regressor_inference_attempted') is signature['regressor']
             and result.get('native_regressor_transfer_unvalidated') is signature['regressor']
             and result.get('five_stage_scopes') == ['fixed_baseline_presence_bypass', 'fixed_baseline_gate_bypass',
                'historical_flow_DN_reused_no_mass_DN' if signature['regressor'] else 'no_DN_configured',
                'historical_cached_global_vector_reused', 'first_RG_conditional_inference' if signature['regressor'] else 'unchanged_global_IME_physics'],
             'Baseline durable journal or stage-accounting scope changed')
        value = result.get('estimate_kg_h')
        need(value is None or type(value) in (float, int) and math.isfinite(value) and value > 0,
             'Conditional Q must be finite positive or explicit no-output')
        expected = 'failed_no_output' if result.get('error') else 'finite_estimate' if value is not None else 'no_output'
        need(result.get('status') == expected and (not result.get('error') or value is None),
             'Failed/no-output conditional baseline status is inconsistent')
