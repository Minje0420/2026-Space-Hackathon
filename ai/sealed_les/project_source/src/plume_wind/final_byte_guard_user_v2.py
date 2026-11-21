"""Prospective final transport: immutable raw bytes only; no semantic cache.

The reviewed 43df ByteSession implements every accessor/FD/END operation.
This module only authenticates a sealed permission map and adds exact own-cache
array paths to its public whitelist before the original session is entered.
"""
from __future__ import annotations
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat

SCHEMA = 'plume_wind_les_user_final_byte_policy_v2'
END_SCHEMA = 'plume_wind_les_user_final_byte_input_END_v2'
GUARD_SHA = '43df42645a4eae055848c122ca37ee3f8de1ef7067e153dbb1afc2af9bf0ee2f'
RAW = ('raw.npy', 'probabilities.npy', 'gate.npy', 'detected.npy')
MODEL_SCHEMA = 'plume_wind_les_pipeline_aux_completion_v1'
TASKS = ('denoise', 'vel', 'regress')
RECIPES = ('finetune', 'scratch', 'mixed')

def need(ok, message):
    if not ok: raise ValueError(message)

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()

def record(path):
    with Path(path).open('rb') as stream:
        return {'sha256': hashlib.file_digest(stream, 'sha256').hexdigest(), 'bytes': os.fstat(stream.fileno()).st_size}

def read(path):
    return json.loads(Path(path).read_text())

def inside(root, relative):
    need(isinstance(relative, str) and relative and '\\' not in relative and not Path(relative).is_absolute()
         and all(p not in ('', '.', '..') for p in relative.split('/')), 'Exact ordinary relative path required')
    root = Path(root).absolute(); path = root / relative
    need(not any(p.is_symlink() for p in (path, *path.parents)), 'Links cannot authorize final byte reuse')
    return path

def expected(value):
    need(isinstance(value, dict) and re.fullmatch('[0-9a-f]{64}', value.get('sha256', ''))
         and type(value.get('bytes')) is int and value['bytes'] >= 0, 'Actual SHA256 and byte size required')
    return {k: value[k] for k in ('sha256', 'bytes')}

def checked(ref, root, holds=None):
    path = inside(root, ref['path']); value = expected(ref)
    need(record(path) == value, 'Final byte authority changed: ' + ref['path'])
    if holds is not None:
        need(ref['path'] not in holds or holds[ref['path']] == value, 'Conflicting final byte authority')
        holds[ref['path']] = value
    return path

def guard_module(project):
    path = inside(Path(project).parent, 'control/les_eval_byte_guard_v1.py')
    need(record(path)['sha256'] == GUARD_SHA, 'Original reviewed ByteSession source changed')
    # A single module instance owns its original overlap lock and accessor state.
    import sys
    name = '_les_final_original_43df'
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec); sys.modules[name] = module
        try: spec.loader.exec_module(module)
        except BaseException:
            del sys.modules[name]; raise
    need(Path(sys.modules[name].__file__) == path, 'ByteSession module identity changed')
    return sys.modules[name]

def _cache(ref, group, project, holds, manifests, visiting):
    """Authenticate metadata only. Original ObservationCache still runs later."""
    directory = ref['path']; path = inside(project, directory)
    need(directory.startswith('outputs/les/input_cache/') and len(Path(directory).parts) == 4,
         'Only an explicit returned observation-cache directory is eligible')
    need(directory not in visiting, 'Observation-cache ancestry cycle')
    manifest_ref = manifests.get(directory)
    need(manifest_ref is not None and manifest_ref['path'] == directory + '/manifest.json'
         and manifest_ref['sha256'] == ref['manifest_sha256'], 'Every actual cache manifest must be explicitly bound')
    m = read(checked(manifest_ref, project, holds))
    need(m.get('schema') == 'plume_wind_les_pipeline_observations_v1' and m.get('status') == 'complete'
         and m.get('test_only') is False and m.get('diagnostic_only') is False
         and m.get('protocol_uid') == group['protocol_uid'] and m.get('size') == 128,
         'Incomplete, diagnostic or foreign observation cache')
    need(all(ref[k] == m[k] for k in ('input', 'samples', 'sample_order_sha256')),
         'Actual cache role/population/fingerprint/order differs from trained provenance')
    inp = m['input']; name = inp['name']
    need((name, inp['source'], inp['role'], m['samples']) in (
        ('aux_train_001', 'les', 'train', 8000), ('aux_train_rb_001', 'les', 'train', 8000),
        ('aux_train_000', 'old', 'train', 8000), ('les_cal_rb', 'les', 'cal', 300)),
        'Only the exact full12 TRAIN / OLD / CAL source roles are eligible')
    need(re.fullmatch('[0-9a-f]{64}', inp.get('fingerprint', '')) and
         re.fullmatch('[0-9a-f]{64}', m['sample_order_sha256']), 'Missing actual input/order fingerprint')
    for rel, value in inp['files'].items():
        need(holds.get(rel) == expected(value), 'Cache source expectation absent from final model/input holds')
    profile = m['pipeline_profiles'].get(group['branch'])
    need(profile == group['pipeline_profile'] and digest(profile) == group['pipeline_profile_sha256'],
         'A seed may use only its own detector/G/branch observations')
    if m.get('base_cache'):
        return _cache(m['base_cache'], group, project, holds, manifests, visiting | {directory})
    need(set(m.get('dependencies', {})) == set(), 'Base cache may not hide a derived model chain')
    checked({'path': directory + '/meta.jsonl', **m['files']['meta.jsonl']}, project, holds)
    # Validate explicit index/order metadata without reading any array body.
    rows = [json.loads(line) for line in (path/'meta.jsonl').read_text().splitlines()]
    need([row.get('index') for row in rows] == list(range(m['samples']))
         and digest(rows) == m['sample_order_sha256'], 'Cache metadata order is incomplete')
    values = {}
    for name in RAW:
        rel = directory + '/' + name; value = expected(m['files'][name]); actual = inside(project, rel).stat()
        need(stat.S_ISREG(actual.st_mode) and actual.st_nlink == 1 and actual.st_size == value['bytes'],
             'Own-cache arrays must initially be ordinary single-link exact-size files')
        need(holds.get(rel) == value, 'Cache byte expectation absent from strict final model holds')
        values[rel] = value
    return values

def permission_map(policy_ref, request, methods, uid, holds, project):
    """Metadata authorization, not a replacement for any strict model loader."""
    policy = read(checked(policy_ref, project, holds))
    need(policy.get('schema') == SCHEMA and policy.get('protocol_uid') == uid
         and policy.get('protected_inference') is True and policy.get('training_allowed') is False
         and policy.get('fit_allowed') is False, 'Wrong explicit final transport authority')
    need(policy.get('reproducibility') == request.get('reproducibility'), 'Final transport must bind the actual full-chain reproduction proof')
    need(policy.get('guard', {}).get('path') == 'control/les_eval_byte_guard_v1.py'
         and expected(policy['guard'])['sha256'] == GUARD_SHA, 'Only original43df byte accessors are reviewed')
    checked(policy['guard'], Path(project).parent)
    required = {'scripts/les_final_user_v2.py', 'scripts/les_final_guarded_user_v2.py', 'src/plume_wind/final_byte_guard_user_v2.py'}
    need(set(policy.get('transport_sources', {})) == required, 'Exact final transport source closure required')
    for rel, value in policy['transport_sources'].items(): checked({'path': rel, **value}, project, holds)
    selected_profiles = []; required_tasks = {}
    for method in methods:
        if method['family'] != 'les_pipeline_emission': continue
        profile = read(checked(method['profile'], project, holds))['profile']; selected_profiles.append(profile)
        if any(value and value.get('training_domain') == 'les_pipeline_training' for value in profile['models'].values()):
            branch = profile['input_pipeline']['mode']
            tasks = {'denoise'} if profile['specification']['flow']['method'] == 'none' else set(TASKS)
            required_tasks.setdefault(branch,set()).update(tasks)
    groups = policy.get('own_cache_groups', []); permitted = {}; covered_models = set(); group_ids = set()
    for group in groups:
        need(group.get('seed') in (7, 17, 27) and group.get('branch') in ('gated', 'ungated')
             and group.get('protocol_uid') == uid and group['branch'] in required_tasks,
             'Explicit actual selected own-seed production group required')
        profile = group['pipeline_profile']; identity = (group['seed'], group['pipeline_profile_sha256'])
        need(identity not in group_ids and digest(profile) == group['pipeline_profile_sha256']
             and profile.get('mode') == group['branch'] and profile.get('diagnostic_only') is False,
             'Duplicate/changed/oracle own-seed group'); group_ids.add(identity)
        seal_ref = profile['detector']['seal']; seal = read(checked(seal_ref, project, holds))
        need(seal.get('status') == 'frozen' and seal.get('protocol_uid') == uid
             and seal.get('checkpoint') == profile['detector']['checkpoint']
             and seal.get('gate_parameter_sha256') == profile.get('gate_parameter_sha256'), 'Own detector/G seal changed')
        manifest_refs = {str(Path(ref['path']).parent.as_posix()): ref for ref in group['cache_manifests']}
        need(len(manifest_refs) == len(group['cache_manifests']), 'Duplicate cache manifest authority')
        slots = {}; cache_refs = []; dependencies = []
        for model in group['models']:
            checkpoint = model['checkpoint']; folder = str(Path(checkpoint['path']).parent.as_posix())
            need(checkpoint['path'] == folder + '/best.pt', 'Only actual complete best checkpoint authority')
            c = read(checked(model['completion'], project, holds)); p = read(checked(model['provenance'], project, holds))
            need(model['completion']['path'] == folder + '/completion.json'
                 and model['provenance']['path'] == folder + '/train.provenance.json'
                 and c.get('schema') == MODEL_SCHEMA and c.get('status') == 'complete'
                 and c.get('test_only') is False and p.get('test_only') is False
                 and p.get('seed') == group['seed'] and p.get('branch') == group['branch']
                 and p.get('protocol_uid') == uid and p.get('pipeline_profile') == profile
                 and p.get('pipeline_profile_sha256') == group['pipeline_profile_sha256'],
                 'Actual completed same-seed model/gate provenance required')
            need(c['artifacts']['best.pt'] == expected(checkpoint)
                 and c['artifacts']['train.provenance.json'] == expected(model['provenance'])
                 and holds.get(checkpoint['path']) == expected(checkpoint), 'Model artifact authority differs from final strict holds')
            slot = (p['task'], p['recipe']); need(slot not in slots, 'Duplicate own-seed model slot')
            slots[slot] = checkpoint['path']; covered_models.add(checkpoint['path'])
            cache_refs += [*p['training_caches'], p['calibration_cache']]
            dependencies += [value['path'] for value in p.get('dependencies', {}).values()]
        need(set(slots) == {(t, r) for t in required_tasks[group['branch']] for r in RECIPES},
             'Exact configured full-flow9 or stripe-DN3 closure is mandatory')
        need(set(dependencies) <= set(slots.values()), 'A recursive learned dependency belongs to another seed/model group')
        reached = set(); source_names = set()
        for ref in cache_refs:
            values = _cache(ref, group, project, holds, manifest_refs, set())
            for rel, value in values.items():
                need(rel not in permitted or permitted[rel] == value, 'Conflicting own-cache byte identity')
                permitted[rel] = value; reached.add(str(Path(rel).parent.as_posix()))
        for directory in reached:
            source_names.add(read(inside(project,directory+'/manifest.json'))['input']['name'])
        need(len(reached) == 4 and source_names == {'aux_train_001','aux_train_rb_001','aux_train_000','les_cal_rb'},
             'All four actual stat001/RB001/CAL_RB/OLD base caches are required')
    # Do not quietly omit a configured learned helper from policy accounting.
    for profile in selected_profiles:
        for value in profile['models'].values():
            if value and value.get('training_domain') == 'les_pipeline_training':
                need(value['path'] in covered_models, 'Configured completed own-seed helper is outside byte permission scope')
    for branch in required_tasks:
        own = [g for g in groups if g['branch'] == branch]
        need(len(own) == 3 and {g['seed'] for g in own} == {7,17,27}, 'Selected learned branch needs exactly three actual configured seed closures')
        need(len({g['pipeline_profile']['detector']['seal']['sha256'] for g in own}) == 3,
             'Replica seeds cannot reuse the primary detector/G seal')
    whitelist = policy.get('whitelist'); need(isinstance(whitelist, dict) and whitelist, 'Exact frozen raw whitelist required')
    guard = guard_module(project)
    for rel, value in whitelist.items():
        need(guard.permitted_relative(rel) or permitted.get(rel) == expected(value), 'Unknown or derived output path cannot be cached')
        need(holds.get(rel) == expected(value), 'Whitelist bytes must be inherited from original final/model input holds')
    need(all(whitelist.get(rel) == value for rel, value in permitted.items()), 'Do not omit actual own-cache raw arrays')
    need(all(whitelist.get(rel) == value for rel,value in holds.items()
             if rel.startswith('data/') and guard.permitted_relative(rel)),
         'Every already-held frozen TRAIN/CAL/protected raw dependency must retain its exact whitelist expectation')
    return policy, whitelist

def session(project, whitelist):
    guard = guard_module(project)
    ordinary = {p: v for p, v in whitelist.items() if guard.permitted_relative(p)}
    value = guard.ByteSession(project, ordinary)
    # Whitelist was independently authorized by permission_map. No callback,
    # FD guard, path traversal rule or END implementation is overridden.
    for relative, ref in whitelist.items():
        if relative not in ordinary: value.whitelist[str(inside(project, relative))] = expected(ref)
    return value

def transport_backend(producer_argv):
    """Admission follows actual original device argv, not algorithm labels."""
    need(isinstance(producer_argv,list) and all(isinstance(v,str) for v in producer_argv)
         and producer_argv.count('--device') == 1 and not any(v.startswith('--device=') for v in producer_argv),
         'One explicit original producer device argument is required')
    index = producer_argv.index('--device')
    need(index >= 4 and index+1 < len(producer_argv) and producer_argv[index+1] in ('cpu','cuda'),
         'Only original producer CPU/CUDA choices may determine admission')
    return 'gpu_evaluation' if producer_argv[index+1] == 'cuda' else 'cpu'

def bind_nodes(nodes, policy_ref, project):
    for node in nodes:
        if node['kind'] not in ('pipeline_emission', 'real_pipeline'): continue
        need('producer_argv' not in node and node.get('argv'), 'Final transport cannot be nested/replaced')
        node['producer_argv'] = list(node['argv'])
        node['byte_execution'] = {'schema': SCHEMA, 'policy': policy_ref,
            'admission_backend': transport_backend(node['producer_argv']),
            'input_verifier_receipt': 'outputs/les/final_byte_operations/' + node['id'] + '/input_verifier/END_VERIFIED.json',
            'receipt': 'outputs/les/final_byte_operations/' + node['id'] + '/END_VERIFIED.json'}
        node['argv'] = [*node['argv'][:3], str(Path(project)/'scripts/les_final_guarded_user_v2.py'), '--operation-id', node['id']]

def verify_receipt(node, marker, project, seal_sha):
    transport = node['byte_execution']; path = inside(project, transport['receipt']); end = read(path)
    byte = end.get('byte_session', {})
    need(end.get('schema') == END_SCHEMA and end.get('status') == 'verified' and end.get('operation_id') == node['id']
         and end.get('signature_sha256') == node['signature_sha256'] and end.get('policy') == transport['policy']
         and end.get('selection_seal_sha256') == seal_sha and end.get('official_marker') == marker
         and end.get('producer_argv') == node['producer_argv'] and end.get('fit_training_allowed') is False,
         'Original completion is insufficient without its exact final byte END')
    backend = transport_backend(node['producer_argv'])
    need(transport.get('admission_backend') == backend and end.get('admission_backend') == backend
         and (backend != 'gpu_evaluation' or bool(end.get('authority',{}).get('job_id'))),
         'Actual CUDA producer requires its original shared GPU admission and charged budget')
    need(byte.get('status') == 'verified' and byte.get('test_only') is False and byte.get('aliases_restored') is True
         and not byte.get('escaped_aliases') and byte.get('body_error') is None
         and byte.get('models_semantic_proofs_tensors_metrics_or_roles_cached') is False
         and byte.get('END_original_checks') == byte.get('first_original_checks')
         and byte.get('shared_hashlib_open_or_implicit_environment_hooks') is False,
         'Byte END failed, leaked an alias or cached semantic state')
    aliases = [('verify_v3_inputs.file_sha','sha'),('verify_les_inputs.file_sha','sha'),('les_runtime.sha256_file','sha'),
               *[(name+'.record','record') for name in ('plume_wind.detector','plume_wind.input_pipeline',
                 'plume_wind.pipeline_nets','les_pipeline','les_pipeline_batch')]]
    need(byte.get('accessors') == [{'alias':name,'kind':kind} for name,kind in aliases],
         'Final byte END did not use the unchanged eight reviewed accessors')
    semantic=end.get('input_verification',{})
    semantic_path=checked(semantic.get('END'),project);semantic_end=read(semantic_path)
    need(semantic_path==inside(project,transport['input_verifier_receipt'])
         and semantic_path==path.parent/'input_verifier/END_VERIFIED.json'
         and semantic_end.get('status')=='verified' and semantic_end.get('aliases_restored')is True
         and not semantic_end.get('invalidations') and semantic_end.get('body_error')is None
         and semantic_end.get('verification_error')is None
         and semantic_end.get('numerical_model_or_score_results_cached')is False
         and semantic_end.get('original_END_checks')
         and all(v.get('status')=='original_END_equal_to_original_START'for v in semantic_end['original_END_checks'])
         and semantic.get('helper',{}).get('sha256')=='b7de8ff976c668ce9ca61cb85cde02c102c39af445754c87f803a7bce5c66c82'
         and semantic.get('CAL_parity',{}).get('sha256')=='501585c74c5cd0449dd302dd1af2d8e3826499f794d467501830095e41d496dd'
         and semantic_end.get('pid')==byte.get('owner_pid')
         and not (semantic_path.parent/'FAILED_PRESERVED.json').exists(),
         'A byte-only END is insufficient: original input START/forced END equality and restoration are also mandatory')
    start_path = checked(end['START'], project); start = read(start_path)
    need(start_path == path.parent/'START.json' and start.get('operation_id') == node['id']
         and start.get('producer_argv') == node['producer_argv'] and start.get('pid') == byte.get('owner_pid')
         and start.get('selection_seal',{}).get('sha256') == seal_sha
         and not (path.parent/'FAILED_PRESERVED.json').exists(), 'Final byte END lacks its exact exclusive successful START')
    return {'path': transport['receipt'], **record(path)}
