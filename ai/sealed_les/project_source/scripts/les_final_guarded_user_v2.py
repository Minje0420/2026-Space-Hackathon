"""Execute one sealed original final command with byte/input verification reuse.

Candidate only. This is not a planner, selector, queue, retry mechanism or new
calculator. Root admission is separate from the immutable selection seal.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
LEDGER_SHA = '4ef5450ace7a49d35fbf6f32551933b32b55b2839afc2523ce6ec41c83596459'
POOL_SHA = '08be31aed3b19e9030ffca92986e35b9d62d0f7600c8c4c502090053d308eba2'
WALLTIME_SHA = '22f4d0e2c9c29aa347600f7456aa6856ecbae09a0a41febc159e1c9acb73b395'
INPUT_HELPER_SHA = 'b7de8ff976c668ce9ca61cb85cde02c102c39af445754c87f803a7bce5c66c82'
INPUT_PARITY_SHA = '501585c74c5cd0449dd302dd1af2d8e3826499f794d467501830095e41d496dd'
sys.path[:0] = [str(ROOT/'src'), str(ROOT/'scripts')]
import les_final_user_v2 as final
from plume_wind import final_byte_guard_user_v2 as byte

def new_json(path, value):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(value, stream, sort_keys=True, indent=1, allow_nan=False)
        stream.write('\n'); stream.flush(); os.fsync(stream.fileno())


@contextmanager
def verified_input_byte_context(project, whitelist, receipt, authority):
    """One byte context outside the unchanged, CAL-proven input verifier.

    Also usable by a separately admitted nonprotected CAL bridge. It performs
    no prediction, fitting or final admission; those remain the caller's job.
    """
    project=Path(project).resolve(); run=project.parent
    request_path=Path(authority['path'])
    byte.inside(run,request_path.relative_to(run).as_posix())
    final.need(byte.record(request_path)==byte.expected(authority),'Actual request changed before verifier context')
    q=byte.read(request_path)
    helper=run/'control/readonly_input_verification_v1.py'
    byte.inside(run,helper.relative_to(run).as_posix())
    final.need(byte.record(helper)['sha256']==INPUT_HELPER_SHA
               and q.get('approved')is True and q.get('kind')=='evaluation'
               and q.get('source_files',{}).get(str(helper))==INPUT_HELPER_SHA,
               'The actual evaluation request must bind the unchanged CAL-proven verifier helper')
    for source in (Path(__file__),Path(final.__file__),Path(byte.__file__)):
        final.need(q.get('source_files',{}).get(str(source))==byte.record(source)['sha256'],
                   'Shared context and exact final name-routing sources must be declared by the actual request')
    parity=[]
    for name,digest in q.get('input_files',{}).items():
        if digest==INPUT_PARITY_SHA:
            path=Path(name);byte.inside(run,path.relative_to(run).as_posix())
            final.need(byte.record(path)['sha256']==INPUT_PARITY_SHA,'Actual accepted CAL parity changed')
            parity.append({'path':str(path),**byte.record(path)})
    final.need(parity,'Actual accepted CAL300 parity must be a declared immutable request input')
    for rel,value in whitelist.items():
        final.need(q.get('input_files',{}).get(str(project/rel))==value['sha256'],
                   'Every byte permission must retain its exact actual request input expectation')
    module_name='_les_final_original_input_verifier_b7de'
    if module_name not in sys.modules:
        spec=importlib.util.spec_from_file_location(module_name,helper)
        module=importlib.util.module_from_spec(spec);sys.modules[module_name]=module
        try:spec.loader.exec_module(module)
        except BaseException:sys.modules.pop(module_name,None);raise
    module=sys.modules[module_name]
    final.need(Path(module.__file__)==helper,'Unexpected immutable-verifier module identity')
    importlib.import_module('les_pipeline');importlib.import_module('les_pipeline_validation')
    byte.guard_module(project).fixed_targets(project)
    for name in ('verify_v3_inputs','verify_les_inputs'):
        verifier=importlib.import_module(name).verify_inputs
        final.need(Path(inspect.getsourcefile(verifier)).resolve()==(project/'scripts'/(name+'.py')).resolve(),
                   'This shared context requires original verifier functions, not another active verifier session')
    receipt=Path(receipt)
    final.need(not receipt.exists(),'Unique per-operation original-verifier receipt required')
    context={'byte_session':byte.session(project,whitelist),'helper':{'path':str(helper),**byte.record(helper)},
             'CAL_parity':sorted(parity,key=lambda v:v['path'])[0]}
    with context['byte_session']:
        with module.ImmutableVerificationSession(project,receipt):
            yield context
        # Forced original semantic END runs while the ONE byte context is active.
        end_path=receipt/'END_VERIFIED.json';end=byte.read(end_path)
        final.need(end.get('status')=='verified' and end.get('aliases_restored')is True
                   and not end.get('invalidations') and end.get('body_error')is None and end.get('verification_error')is None
                   and end.get('numerical_model_or_score_results_cached')is False
                   and end.get('original_END_checks')
                   and all(x.get('status')=='original_END_equal_to_original_START'for x in end['original_END_checks']),
                   'Successful original START/forced END equality and alias restoration are mandatory')
        context['semantic_END']={'path':str(end_path),**byte.record(end_path)}
    report=context['byte_session'].report()
    final.need(report.get('status')=='verified' and report.get('aliases_restored')is True
               and not report.get('escaped_aliases'),'The original byte END must also finish and restore its aliases')


def pool_source_authority(job, request_path, request_sha256, augmented, run):
    """Authenticate the actual additional immutable PoolJob source records."""
    pool = run/'control/run_les_gpu_pool_job_v1.py'
    final.need(byte.record(pool)['sha256'] == POOL_SHA, 'Reviewed shared-card backend source changed')
    ref = job.get('pool_authority')
    final.need(isinstance(ref,dict) and Path(ref.get('path','')).is_absolute(), 'Actual pool authority ref required')
    path = Path(ref['path'])
    final.need(path.is_relative_to(run/'control'), 'Pool authority must be ordinary actual CONTROL evidence')
    byte.inside(run,path.relative_to(run).as_posix())
    final.need(byte.record(path) == byte.expected(ref), 'Actual pool authority changed')
    authority = byte.read(path)
    final.need(authority.get('approved') is True and authority.get('shared_cards_user_override') is True
               and authority.get('walltime_api_path') == str(run/'control/card_walltime_budget_v2.py')
               and authority.get('requests',{}).get(job['job_id']) ==
                   {'path':str(request_path),'sha256':request_sha256,'bytes':byte.record(request_path)['bytes']},
               'The exact approved shared-card authority must bind this request and physical card-union budget API')
    result = dict(augmented)
    for name, digest in ((str(pool),POOL_SHA),(str(path),ref['sha256'])):
        final.need(name not in result or result[name] == digest, 'Conflicting pool source authority')
        result[name] = digest
    return result,ref


def inherited_pool_slot(job, run):
    """Observe the existing inherited per-job slot; never acquire/release it."""
    import stat
    path=run/'control/gpu_pool_slots'/('gpu'+str(job['gpu']))/job['job_id']/'job.lock'
    byte.inside(run,path.relative_to(run).as_posix())
    value=path.stat()
    final.need(stat.S_ISREG(value.st_mode) and value.st_uid==os.getuid() and value.st_nlink==1,
               'Ordinary own per-job shared-card slot required')
    identity=(value.st_dev,value.st_ino)
    found=False
    for name in os.listdir('/proc/self/fd'):
        try:
            held=os.fstat(int(name))
            if (held.st_dev,held.st_ino)==identity:found=True
        except (OSError,ValueError):pass
    final.need(found,'The registered final process must retain its actual inherited per-job slot FD')
    return {'path':str(path),'device':value.st_dev,'inode':value.st_ino,'inherited_fd_observed':True}

def admission(node, plan):
    """Verify actual Root request identity; original backend performs admission."""
    run = ROOT.parent; job_id = os.environ.get('PLUME_WIND_LES_JOB_ID')
    transport_backend = byte.transport_backend(node['producer_argv'])
    final.need(node['byte_execution'].get('admission_backend') == transport_backend,
               'Sealed admission backend differs from actual original producer device')
    final.need(transport_backend != 'gpu_evaluation' or bool(job_id),
               'Every original --device cuda operation requires the shared GPU backend, including CPU-labelled LK')
    if job_id:
        final.need(__import__('re').fullmatch('[A-Za-z0-9_.-]+', job_id), 'Unsafe shared job identity')
        job_path = run/'control/gpu_jobs'/job_id/'job.json'; job = byte.read(job_path)
        owner = job['owner']['argv']; request_path = Path(owner[owner.index('--request')+1])
        final.need(request_path.parent == run/'control' and not request_path.is_symlink(), 'Exact Root shared request required')
        sha = job['source_files'].get(str(request_path))
    else:
        # Only an actually CPU original argv may use a direct CPU authority.
        # Algorithm labels cannot exempt a CUDA argv from its GPU reservation.
        request_path = Path(os.environ.get('PLUME_WIND_LES_FINAL_CPU_REQUEST', ''))
        sha = os.environ.get('PLUME_WIND_LES_FINAL_CPU_REQUEST_SHA256')
        final.need(transport_backend == 'cpu' and request_path.is_absolute()
                   and request_path.parent == run/'control', 'CPU final operation needs its own actual Root request')
        job_path = None
    byte.inside(run,request_path.relative_to(run).as_posix())
    final.need(byte.record(request_path)['sha256'] == sha, 'Actual Root request changed')
    q = byte.read(request_path)
    final.need(q.get('approved') is True and q.get('kind') == 'evaluation' and q.get('argv') == node['argv']
               and q.get('cwd') == str(ROOT), 'Root admission must name this exact sealed final argv')
    helper=run/'control/readonly_input_verification_v1.py'
    final.need(byte.record(helper)['sha256']==INPUT_HELPER_SHA
               and q.get('source_files',{}).get(str(helper))==INPUT_HELPER_SHA
               and INPUT_PARITY_SHA in q.get('input_files',{}).values(),
               'Declare the exact accepted immutable verifier and CAL parity before the exclusive final START')
    if not job_id:
        final.need(q.get('schema') == 'plume_wind_les_final_CPU_request_v1' and q.get('operation_id') == node['id']
                   and q.get('training_allowed') is False and q.get('fit_allowed') is False
                   and q.get('protected_inference_allowed') is True, 'Explicit once-only protected CPU authority required')
    if job_id:
        final.need(q.get('job_id') == job_id, 'Another backend job cannot authorize this operation')
        augmented = dict(q['source_files'])
        for p, digest in ((str(request_path), sha), (str(run/'control/LES_GPU_HANDOVER.json'),
                            byte.record(run/'control/LES_GPU_HANDOVER.json')['sha256'])):
            final.need(p not in augmented or augmented[p] == digest, 'Conflicting source authority')
            augmented[p] = digest
        if job.get('shared_card_pool') is True:
            augmented,pool_ref=pool_source_authority(job,request_path,sha,augmented,run)
            final.need(q['source_files'].get(str(run/'control/run_les_gpu_pool_job_v1.py')) == POOL_SHA,
                       'A final pool request must declare the actual reviewed pool backend source')
            wall=run/'control/card_walltime_budget_v2.py'
            final.need(byte.record(wall)['sha256']==WALLTIME_SHA and q['source_files'].get(str(wall))==WALLTIME_SHA,
                       'A final pool request must hold the actual physical card-union budget source')
            final.need(q.get('gpu')==job.get('gpu'),'Actual final shared-card request GPU differs')
            pool_slot=inherited_pool_slot(job,run)
        final.need(job.get('source_files') == augmented, 'Original backend augmented source map changed')
        ledger_path = run/'control/les_gpu_ledger.py'
        final.need(byte.record(ledger_path)['sha256'] == LEDGER_SHA
                   and q['source_files'].get(str(ledger_path)) == LEDGER_SHA, 'Original shared ledger source changed')
        sys.path.insert(0,str(run/'control')); ledger_module = importlib.import_module('les_gpu_ledger')
        final.need(Path(ledger_module.__file__) == ledger_path, 'Unexpected ledger module')
        ledger = ledger_module.BudgetLedger(run/'control/LES_GPU_LEDGER.jsonl')
        with ledger.locked(): events = [e for e in ledger._read() if e.get('job_id') == job_id]
        admits = [e for e in events if e.get('event') == 'ADMIT']
        children = [e['identity'] for e in events if e.get('event') == 'PROCESS_START' and e.get('identity',{}).get('pid') == os.getpid()]
        final.need(len(admits) == 1 and admits[0]['request'] == str(request_path)
                   and admits[0]['request_sha256'] == sha and admits[0]['source_files'] == augmented
                   and not any(e.get('event') == 'END' for e in events)
                   and ledger_module.alive(job['owner']) and len(children) == 1 and ledger_module.alive(children[0]),
                   'One live original ADMIT and its registered original child are required')
        if job.get('shared_card_pool') is True:
            final.need(admits[0].get('user_override_shared_cards') is True
                       and admits[0].get('accounting') == 'logical_job_interval_only; physical_budget=card_union_v2',
                       'A pool job must retain honest physical-union accounting and the explicit shared-card user authority')
    union = dict(q.get('input_files', {}))
    for p, digest in q.get('source_files', {}).items():
        final.need(p not in union or union[p] == digest, 'Source/input authority conflict'); union[p] = digest
    for relative, value in plan['holds'].items():
        final.need(union.get(str(ROOT/relative)) == value['sha256'], 'Root request omitted a sealed input/model/source')
        if relative.endswith('.py') and relative.startswith(('src/','scripts/')):
            final.need(q.get('source_files',{}).get(str(ROOT/relative)) == value['sha256'], 'Sealed code must remain an actual Root source expectation')
    guard = plan['byte_execution']['guard']
    final.need(q['source_files'].get(str(run/guard['path'])) == guard['sha256'], 'Original byte library absent from Root source closure')
    result={'path': str(request_path), **byte.record(request_path), 'job_id': job_id,
            'backend_job': {'path': str(job_path), **byte.record(job_path)} if job_path else None}
    if job_id and job.get('shared_card_pool')is True:
        result.update(pool_authority=pool_ref,inherited_pool_slot=pool_slot,
                      accounting='physical_card_union_v2; legacy_events_are_logical_intervals')
    return result

def execute(operation_id):
    seal_path = ROOT/'outputs/les/selection_seal.json'; seal_ref = final.reference(seal_path, ROOT)
    seal = byte.read(seal_path)
    final.need(seal.get('status') == 'sealed', 'Seal selection before protected execution')
    plan_path = byte.checked(seal['plan'], ROOT); plan = byte.read(plan_path)
    nodes = [n for n in plan['operations'] if n['id'] == operation_id]
    final.need(len(nodes) == 1, 'One concrete sealed operation required'); node = nodes[0]
    final.need(node.get('byte_execution') and node['kind'] in ('pipeline_emission', 'real_pipeline'), 'Not an authorized byte-transport operation')
    allowed = seal['allowed_final_operations'].get(operation_id)
    final.need(allowed == {'split': node['split'], 'signature_sha256': node['signature_sha256']}, 'Seal operation/signature differs')
    final.need(node['argv'] == [str(ROOT.parent/'.venv/bin/python'), '-B', '-u', str(Path(__file__)), '--operation-id', operation_id], 'Wrapper argv differs from sealed transport')
    for dependency in node['requires']: final.verify_completed_operation(next(n for n in plan['operations'] if n['id'] == dependency), ROOT)
    # Preload exact original calculator and all known aliases BEFORE the session.
    producer_name = 'les_real' if node['kind'] == 'real_pipeline' else 'les_pipeline'
    producer = importlib.import_module(producer_name)
    importlib.import_module('les_pipeline_validation')
    guard = byte.guard_module(ROOT); guard.fixed_targets(ROOT)
    final.need(node['producer_argv'][:4] == [str(ROOT.parent/'.venv/bin/python'), '-B', '-u', str(ROOT/'scripts'/(producer_name+'.py'))], 'Original producer identity changed')
    authority = admission(node, plan)
    policy, whitelist = byte.permission_map(plan['byte_execution']['policy'], plan['request'], plan['methods'], plan['protocol_uid'], dict(plan['holds']), ROOT)
    directory = byte.inside(ROOT, node['byte_execution']['receipt']).parent
    final.need(not (ROOT/'outputs/les/final_operations'/(operation_id+'.json')).exists(),
               'An original protected operation already has an attempt; never repeat it through byte transport')
    # Exclusive directory is the no-retry claim; preserve every failed attempt.
    directory.mkdir(parents=True, exist_ok=False)
    start_path = directory/'START.json'
    start = {'operation_id': operation_id, 'utc': final.runtime.now(), 'pid': os.getpid(),
             'start_ticks': Path('/proc/self/stat').read_text().split(') ')[1].split()[19],
             'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
             'producer_argv': node['producer_argv'], 'selection_seal': seal_ref, 'authority': authority}
    new_json(start_path, start); context = None
    try:
        semantic_receipt=byte.inside(ROOT,node['byte_execution']['input_verifier_receipt']).parent
        final.need(semantic_receipt==directory/'input_verifier','The sealed original-verifier receipt path differs')
        with verified_input_byte_context(ROOT,whitelist,semantic_receipt,authority) as context:
            final.validate_plan(plan, ROOT)
            final.need(final.reference(seal_path, ROOT) == seal_ref, 'Selection seal changed before prediction')
            producer.main(node['producer_argv'][4:])
            marker = final.verify_original_completed_operation(node, ROOT)
            final.verify_holds(plan['holds'], ROOT)
        final.need(final.reference(seal_path, ROOT) == seal_ref, 'Selection seal changed during protected operation')
        byte.guard_module(ROOT)
        final.need(byte.record(authority['path']) == {k:authority[k] for k in ('sha256','bytes')},
                   'Root admission request changed during protected operation')
        receipt = {'schema': byte.END_SCHEMA, 'status': 'verified', 'operation_id': operation_id,
            'utc': final.runtime.now(), 'signature_sha256': node['signature_sha256'],
            'selection_seal_sha256': seal_ref['sha256'], 'policy': node['byte_execution']['policy'],
            'producer_argv': node['producer_argv'], 'fit_training_allowed': False,
            'admission_backend': byte.transport_backend(node['producer_argv']),
            'official_marker': marker, 'START': final.reference(start_path, ROOT),
            'byte_session': context['byte_session'].report(), 'authority': authority,
            'input_verification':{'END':final.reference(Path(context['semantic_END']['path']),ROOT),
                                  'helper':context['helper'],'CAL_parity':context['CAL_parity']}}
        new_json(directory/'END_VERIFIED.json', receipt)
        byte.verify_receipt(node, marker, ROOT, seal_ref['sha256'])
        return receipt
    except BaseException as exc:
        new_json(directory/'FAILED_PRESERVED.json', {'utc': final.runtime.now(), 'error': repr(exc),
            'traceback': traceback.format_exc(), 'byte_session': context['byte_session'].report()if context else {'status':'not_started'}, 'never_auto_retry': True})
        raise

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument('--operation-id', required=True)
    execute(parser.parse_args(argv).operation_id)

if __name__ == '__main__': main()
