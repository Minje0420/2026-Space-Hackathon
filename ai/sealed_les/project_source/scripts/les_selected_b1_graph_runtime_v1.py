"""Additive selected-runtime factory; original scientific profile/bank unchanged.

Reuses the accepted c687 GraphForward, not its all-model attach function.
This context grants no dataset/model/final admission and performs no selection.
The final caller must validate its actual selected CAL and stored VAL/TVAL
bridge before sealing/using this execution binding for protected prediction.
"""
from __future__ import annotations
from contextlib import contextmanager
import copy
import hashlib
import importlib
import inspect
import json
import os
from pathlib import Path
import threading
import types

OPS_SHA = 'c687949635106326bcedde552c79aa034cd40a4642509290fc7ee30815b4deee'
RUNNER_SHA = 'ca557f21b1b39930aa1a489b578964192cf47936abe8f3863be936d59cf75f41'
CAL_SHA = '8dcef12aaadaddf88fec3065e074f0774fa9abd00000b42cffab9da37468abe0'
TERMINAL_SHA = 'c0edcc2d23241c024bf7986a776706dfdef756d9d49bc1980c37fada49246851'
BINDING_SCHEMA = 'plume_wind_selected_DN_RG_B1_graph_execution_v1'
_ACTIVE = False


def need(ok, message):
    if not ok: raise ValueError(message)


def record(path):
    with Path(path).open('rb') as stream:
        return {'sha256': hashlib.file_digest(stream, 'sha256').hexdigest(),
                'bytes': os.fstat(stream.fileno()).st_size}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


def ordinary(root, relative):
    need(isinstance(relative, str) and relative and '\\' not in relative
         and not Path(relative).is_absolute() and all(x not in ('', '.', '..') for x in relative.split('/')),
         'Ordinary exact project/run-relative path required')
    path = Path(root).absolute() / relative
    need(not any(p.is_symlink() for p in (path, *path.parents)), 'Runtime source/evidence may not use links')
    return path


def ref(path, root):
    path = Path(path).absolute()
    return {'path': path.relative_to(Path(root).absolute()).as_posix(), **record(path)}


def checked(value, root):
    path = ordinary(root, value['path'])
    need(record(path) == {k:value[k] for k in ('sha256', 'bytes')}, 'Changed runtime source/evidence: '+value['path'])
    return path


def read(path):
    return json.loads(Path(path).read_text())


def execution_binding(project, registered_profiles, *, selected_bridge_evidence=()):
    """Metadata only: call later with actual existing selected refs, never future hashes.

    registered_profiles are the original registered scientific profile refs,
    project-relative. Bridge refs are run-relative actual evidence, validated
    by the caller's selected-CAL/VAL/TVAL procedure, not certified here.
    """
    project=Path(project).absolute();run=project.parent
    sources=[]
    for path, expected in ((project/'scripts/les_b1_graph_ops_v2.py',OPS_SHA),
                           (project/'scripts/les_b1_graph_runner_v2.py',RUNNER_SHA),
                           (Path(__file__).absolute(),None)):
        value=ref(path,run)
        need(expected is None or value['sha256']==expected,'Accepted graph source changed')
        sources.append(value)
    proof=[]
    for filename, expected in (('COMPARISON.json',CAL_SHA),('TERMINAL_VERIFIED.json',TERMINAL_SHA)):
        value=ref(run/'control/B1_AUX_GRAPH_CAL_BENCHMARK_actual_v2'/filename,run)
        need(value['sha256']==expected,'Accepted graph CAL/normal-END proof changed')
        proof.append(value)
    profiles=[]
    for profile_ref in registered_profiles:
        path=checked(profile_ref,project);document=read(path);profile=document['profile']
        need(document['profile_sha256']==digest(profile),'Original registered profile changed')
        spec=checked(profile['spec'],project)
        bank=project/'outputs/les/pipeline/calibration'/(document['profile_sha256']+'.json')
        value=read(bank)
        need(value.get('pipeline_profile_sha256')==document['profile_sha256']
             and value.get('fit_split')=='les_cal_rb' and value.get('samples')==300,
             'Use only the actual existing full-CAL scientific bank')
        profiles.append({'profile':ref(path,project),'profile_sha256':document['profile_sha256'],
                         'spec':ref(spec,project),'bank':ref(bank,project)})
    need(profiles and len({x['spec']['path'] for x in profiles})==len(profiles),'Distinct actual selected profiles required')
    bridges=[ref(checked(value,run),run) for value in selected_bridge_evidence]
    return {'schema':BINDING_SCHEMA,'scientific_profile_key_bank_unchanged':True,
            'sources':sorted(sources,key=lambda v:v['path']),'accepted_reference_CAL':proof,
            'profiles':sorted(profiles,key=lambda v:v['spec']['path']),
            'selected_bridge_evidence':bridges,'captured_roles':['denoise','regress'],
            'input_shapes':{'denoise':[1,3,128,128],'regress':[1,6,128,128]},
            'dtype':'torch.float32','tensor_batch':1,'dummy_capture':'three ZERO warmups + one ZERO capture',
            'M1_RAFT_VEL_legacy_and_unsupported':'original eager'}


def _request(project, authority, binding):
    run=project.parent;path=Path(authority['path']).absolute()
    checked({'path':path.relative_to(run).as_posix(),**{k:authority[k] for k in ('sha256','bytes')}},run)
    q=read(path)
    need(q.get('approved') is True and q.get('kind')=='evaluation','Actual approved evaluation request required')
    for source in binding['sources']:
        need(q.get('source_files',{}).get(str(run/source['path']))==source['sha256'],
             'Every actual runtime source must be a declared request SOURCE')
    for value in binding['accepted_reference_CAL']+binding['selected_bridge_evidence']:
        need(q.get('input_files',{}).get(str(run/value['path']))==value['sha256'],
             'Actual graph CAL/selected bridge evidence must be a request INPUT')
    for profile in binding['profiles']:
        for name in ('profile','spec','bank'):
            value=profile[name]
            need(q.get('input_files',{}).get(str(project/value['path']))==value['sha256'],
                 'Original scientific profile/spec/bank must remain exact request INPUTS')
    return q


class _ForwardGate:
    def __init__(self, model, role, ops, torch):
        self.original=model.forward;self.model=model;self.role=role;self.torch=torch
        self.had_instance_forward='forward' in vars(model)
        self.original_instance_forward=vars(model).get('forward')
        self.graph=ops.GraphForward(self.original,model,role)
        self.eager_calls=0;self.last_eager_reason=None

    def __call__(self,*args,**kwargs):
        torch=self.torch;channels=3 if self.role=='denoise' else 6
        valid=(len(args)==1 and not kwargs and isinstance(args[0],torch.Tensor)
               and not torch.is_autocast_enabled()
               and args[0].is_cuda and args[0].dtype==torch.float32
               and tuple(args[0].shape)==(1,channels,128,128)
               and tuple(args[0].stride())==(channels*16384,16384,128,1))
        if valid:
            return self.graph(*args,**kwargs)
        # Unsupported input: exactly one original eager forward, no graph work.
        self.eager_calls+=1;self.last_eager_reason='outside proven B1 FP32 contiguous 128-square input signature'
        return self.original(*args,**kwargs)


def construct_factory(original_construct, producer, ops, torch, nets, binding, states, gates, skipped):
    """Public factory around the original strict constructor; one original call.

    No class proxy, new ML implementation or model/semantic-result cache.
    """
    profiles={x['spec']['path']:x for x in binding['profiles']}
    def construct(spec_path,device='cpu',project=producer.ROOT,**kwargs):
        need(not kwargs.get('for_confidence_fit',False),'This selected runtime never fits confidence')
        state=original_construct(spec_path,device,project,**kwargs)
        relative=Path(spec_path).absolute().relative_to(Path(project).absolute()).as_posix()
        expected=profiles.get(relative)
        if expected is None:
            skipped.append({'spec':relative,'reason':'not an explicitly declared selected profile; unchanged eager'})
            return state
        need(state['profile_sha256']==expected['profile_sha256']
             and state['profile']==read(checked(expected['profile'],project))['profile'],
             'The original scientific profile must remain byte-for-byte structurally identical')
        profile_before=copy.deepcopy(state['profile']);models={}
        providers=state['providers'];records=state['profile']['models']
        roster=[('flow_denoiser','denoise',providers.get('flow_denoiser'))]
        roster += [('mass:'+name,'denoise',model) for name,model in providers['mass_denoisers'].items() if model is not None]
        roster += [('regress:'+name,'regress',model) for name,model in providers['regressors'].items()]
        for slot,role,model in roster:
            if model is None:continue
            exact_class=nets.UNet if role=='denoise' else nets.Regressor
            eligible=(records.get(slot,{}).get('training_domain')=='les_pipeline_training'
                      and type(model) is exact_class and model is not state['pipeline'].model)
            if not eligible:
                skipped.append({'slot':slot,'class':type(model).__module__+'.'+type(model).__qualname__,
                                'reason':'legacy or unsupported role/class; unchanged eager'})
                continue
            if id(model) in models:
                need(models[id(model)]==role,'One model cannot acquire conflicting graph roles')
                continue
            models[id(model)]=role
            need(not model.training and not hasattr(model,'_plume_graph_executor'),
                 'Only original eval instances without another graph hook are eligible')
            gate=_ForwardGate(model,role,ops,torch)
            def forward(this,*a,_gate=gate,**kw):return _gate(*a,**kw)
            replacement=types.MethodType(forward,model);model.forward=replacement
            gates.append((gate,replacement))
        # The exact original reuse issuer validates the modified forward identity.
        # Its profile, sources, dependencies, keys, scalar bank and weights stay unchanged.
        state=producer._issue_state(state,state['_reuse_models'])
        states.append((state,producer._state_identity(state),profile_before))
        return state
    return construct


@contextmanager
def selected_graph_context(project, binding, authority, producer_argv):
    """Reusable CAL/VAL bridge and future sealed-wrapper execution context.

    Enter inside the ONE existing byte/input-verifier context. Original
    runtime.begin_final remains the only prediction admission boundary.
    Graph creation is lazy: ZERO warmup/capture starts only at an actual
    eligible forward after the original BEGIN. No protected authority is
    created by this library; the final plan must validate the bridge refs.
    """
    global _ACTIVE
    need(not _ACTIVE,'Do not nest selected graph contexts')
    project=Path(project).absolute();run=project.parent
    need(binding==execution_binding(project,[x['profile'] for x in binding['profiles']],
         selected_bridge_evidence=binding['selected_bridge_evidence']),'Exact source/profile/bank/execution binding changed')
    q=_request(project,authority,binding)
    argv=list(producer_argv)
    need(argv[:4]==[str(run/'.venv/bin/python'),'-B','-u',str(project/'scripts/les_pipeline.py')]
         and '--fit' not in argv,'Only the unchanged non-fitting original emission producer is covered')
    need(argv.count('--spec')==1 and argv.count('--device')==1,'Explicit original spec/device argv required')
    spec=Path(argv[argv.index('--spec')+1]).absolute().relative_to(project).as_posix()
    need(spec in {p['spec']['path'] for p in binding['profiles']},'Actual producer spec is outside execution binding')
    if '--final' in argv:
        need(binding['selected_bridge_evidence'],
             'Future protected runtime additionally needs actual selected CAL and stored VAL/TVAL evidence in its sealed plan')
    producer=importlib.import_module('les_pipeline');runtime=importlib.import_module('les_runtime')
    nets=importlib.import_module('plume_wind.nets');torch=importlib.import_module('torch')
    ops=importlib.import_module('les_b1_graph_ops_v2')
    need(Path(ops.__file__).absolute()==project/'scripts/les_b1_graph_ops_v2.py'
         and record(ops.__file__)['sha256']==OPS_SHA,'Only the actual accepted GraphForward implementation may execute')
    for function in (producer.construct,runtime.assert_scoring_unchanged):
        path=Path(inspect.getsourcefile(function)).absolute()
        need(q['source_files'].get(str(path))==record(path)['sha256'],'Original/current context source must be held')
    original_construct=producer.construct;original_assert=runtime.assert_scoring_unchanged
    states=[];gates=[];skipped=[];flags=ops.flags();owner=threading.get_ident()
    report={'schema':'plume_wind_selected_B1_graph_context_END_v1','status':'running',
            'execution_binding_sha256':digest(binding),'prediction_or_semantic_results_cached':False,
            'scientific_profile_key_bank_unchanged':True,'original_M1_RAFT_VEL_legacy_eager':True}
    factory=construct_factory(original_construct,producer,ops,torch,nets,binding,states,gates,skipped)
    def check():
        original_assert()
        need(threading.get_ident()==owner and ops.flags()==flags,'Original execution thread/precision changed')
        for state,identity,profile in states:
            need(state['profile']==profile and state['profile_sha256']==digest(profile)
                 and producer._state_identity(state)==identity,'Original profile/model/provider identity changed')
        for gate,replacement in gates:need(gate.model.forward is replacement,'Instance graph hook was replaced')
    _ACTIVE=True;producer.construct=factory;runtime.assert_scoring_unchanged=check
    error=None
    try:
        yield report
        check()
        need(record(authority['path'])=={k:authority[k] for k in ('sha256','bytes')},'Actual request changed')
        need(binding==execution_binding(project,[x['profile'] for x in binding['profiles']],
             selected_bridge_evidence=binding['selected_bridge_evidence']),'Source/profile/bank changed during runtime')
    except BaseException as exc:
        error=repr(exc);raise
    finally:
        hooks_unchanged=producer.construct is factory and runtime.assert_scoring_unchanged is check
        producer.construct=original_construct;runtime.assert_scoring_unchanged=original_assert
        instance_hooks_unchanged=all(gate.model.forward is replacement for gate,replacement in gates)
        for gate,_ in reversed(gates):
            if gate.had_instance_forward:gate.model.forward=gate.original_instance_forward
            else:del gate.model.forward
        _ACTIVE=False
        report.update(status='verified' if error is None and hooks_unchanged and instance_hooks_unchanged else 'failed',
                      body_error=error,aliases_restored=True,instance_forwards_restored=True,
                      hooks_unchanged_until_restore=hooks_unchanged and instance_hooks_unchanged,
                      models=[dict(gate.graph.stats,eager_fallback_calls=gate.eager_calls,last_eager_reason=gate.last_eager_reason)for gate,_ in gates],
                      eager_skips=skipped,constructed_states=len(states))
        need(error is not None or report['status']=='verified','Graph hook identity changed before restoration')
