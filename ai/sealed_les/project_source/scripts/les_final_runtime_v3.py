"""One future final/nonprotected runtime: original byte/verifier, timing, CPU RG.

This module creates no policy, selection, request, job or protected admission.
Graph execution is opt-in and requires actual qualified/bridged evidence.
"""
from contextlib import contextmanager,ExitStack
import copy,hashlib,importlib,json,os,sys,threading
from pathlib import Path

SCHEMA='plume_wind_final_runtime_binding_v3'
BRIDGE_SCHEMA='plume_wind_selected_final_runtime_bridge_v1'
MODES=('eager','assembly_qualification','graph_cal_bridge','graph_validation_bridge','graph_ready')
PROVEN={
 'plume_wind/scripts/les_final_guarded_user_v2.py':'79abb4767cb5901a5b8dd8994d1b8950440539562b9adbb9a890e7d5334553b8',
 'plume_wind/scripts/les_final_user_v2.py':'b0210de520452f565735791941de4330aa80ebabbe9b3af9c055ca54f6deec07',
 'plume_wind/src/plume_wind/final_byte_guard_user_v2.py':'49859a23f1089fe388bfff753783caa39d615dc41910638b63b4c63434fe17df',
 'plume_wind/scripts/les_empty_timing_adapter_v1.py':'ed98b3ca2f019781697f4ad0293e27c30278122c9d3ad2289e6c10b04dbda376',
 'plume_wind/scripts/les_legacy_baseline_rg_cpu_v2.py':'9bb0b8f3feeed9df98fc2820bfd88a48df27b182e797bdee5de1e42739220f86',
 'control/readonly_input_verification_v1.py':'b7de8ff976c668ce9ca61cb85cde02c102c39af445754c87f803a7bce5c66c82',
 'control/les_eval_byte_guard_v1.py':'43df42645a4eae055848c122ca37ee3f8de1ef7067e153dbb1afc2af9bf0ee2f',
 'control/run_les_gpu_pool_job_v1.py':'08be31aed3b19e9030ffca92986e35b9d62d0f7600c8c4c502090053d308eba2',
 'control/card_walltime_budget_v2.py':'22f4d0e2c9c29aa347600f7456aa6856ecbae09a0a41febc159e1c9acb73b395',
 'control/les_gpu_ledger.py':'4ef5450ace7a49d35fbf6f32551933b32b55b2839afc2523ce6ec41c83596459',
 'control/run_les_gpu_job.py':'4a77b3ed66a4348f3eaf340cf23b18486bf2e4ef50a9cb628ef4edba13149128',
 'plume_wind/scripts/les_real_baselines.py':'e1f00d14061463c5943941cacfd1c60bd8d933899944878c81e280c09852188a',
 'plume_wind/src/plume_wind/les_nets.py':'d65e38bca9aa8db87913a2c6e19aa55472f623ca85d688a950ab7d2ba100f564',
 'plume_wind/src/plume_wind/les_raft.py':'f1b536ca30845c61d91ee96a627bdab9af91993cf6c4b6ae8aebd30be8f3f7af',
 'plume_wind/scripts/les_selected_b1_graph_runtime_v1.py':'f3979554dcdef1265b8216a6c4ad6f685c08c0becc6d536cdc2ad7aa61f8a8a3'}
PROOFS={
 'control/FIXED_BASELINE_PIPELINE_BRIDGES_COMPLETE_v1.json':'be58a3b552057b19b69f5b549949786b624428155c5575afa79aa500936b2f0c',
 'control/VERIFIER_CAL300_PARITY_actual_v1/PARITY_VERIFIED.json':'501585c74c5cd0449dd302dd1af2d8e3826499f794d467501830095e41d496dd'}
_ACTIVE=False

def need(ok,msg):
 if not ok:raise ValueError(msg)
def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def record(p):
 with Path(p).open('rb')as f:return{'sha256':hashlib.file_digest(f,'sha256').hexdigest(),'bytes':os.fstat(f.fileno()).st_size}
def read(p):return json.loads(Path(p).read_text())
def inside(root,rel):
 need(isinstance(rel,str)and rel and not Path(rel).is_absolute()and'\\'not in rel and all(x not in('','.','..')for x in rel.split('/')),'Exact ordinary relative runtime path required')
 p=Path(root).absolute()/rel;need(not any(x.is_symlink()for x in(p,*p.parents)),'Runtime sources/proofs may not use links');return p
def ref(p,root):
 p=Path(p).absolute();return{'path':p.relative_to(Path(root).absolute()).as_posix(),**record(p)}
def checked(v,root):
 name=v['path'];raw=Path(name)
 if raw.is_absolute():name=raw.relative_to(Path(root).absolute()).as_posix()
 p=inside(root,name);need(record(p)=={k:v[k]for k in('sha256','bytes')},'Runtime source/proof changed: '+name);return p

def _closed_evaluation(project,request_ref,owner_pid=None):
 """Original normal metadata closure, no model/array reads or rescore."""
 run=Path(project).parent;qpath=checked(request_ref,run);q=read(qpath)
 need(q.get('approved')is True and q.get('kind')=='evaluation','Actual completed evaluation request required')
 J=run/'control/gpu_jobs'/q['job_id'];pool=read(J/'POOL_COMPLETE.json');state=read(J/'state.json');job=read(J/'job.json')
 need(pool.get('status')=='complete'and pool.get('source_and_input_START_END_verified')is True and pool.get('request_sha256')==request_ref['sha256']and state.get('status')=='complete','Actual original normal source/input END required')
 sys.path.insert(0,str(run/'control'));ledger=importlib.import_module('les_gpu_ledger');backend=importlib.import_module('run_les_gpu_job')
 need(not ledger.alive(job['owner'])and all(backend.registered_identity(p)is None for p in J.glob('phase_*.process.json')),'Completed proof still has a live owner/registered child')
 registrations=[read(p)for p in J.glob('phase_*.process.json')]
 need(len(registrations)==1 and registrations[0]['expected_exec_argv']==q['argv']and(owner_pid is None or registrations[0]['identity']['pid']==owner_pid),'Numeric proof does not belong to this original registered process')
 need(len(state.get('phases',[]))==1 and state['phases'][0]['returncode']==0 and state['phases'][0]['argv']==q['argv'],'Original normal completed command differs')
 return q

def validate_graph_qualification(project,value):
 run=Path(project).parent;end=read(checked(value['numeric_END'],run));q=_closed_evaluation(project,value['request'],end['byte_session']['owner_pid'])
 need(end.get('schema')=='plume_wind_selected_graph_own17_CAL_qualification_v1'and end.get('status')=='complete_own17_selected_graph_CAL300_existing_Gold_qualification','New selected-factory fullCAL qualification not complete')
 expected_driver='2154f1d41d20c941545bb1aac1bfd3dbbd29906965f801f647eb9bfce376a8e5'
 need(expected_driver in q.get('source_files',{}).values()and q['source_files'].get(str(Path(project)/'scripts/les_selected_b1_graph_runtime_v1.py'))==PROVEN['plume_wind/scripts/les_selected_b1_graph_runtime_v1.py'],'Actual qualification source contract differs')
 r=end['result'];g=end['graph_context']
 need(r.get('samples')==300 and r.get('methods')==1280 and r.get('observed_arrays')==2700 and r.get('CSV_byte_identical')==1280 and r.get('maximum_CSV_absolute_difference')==0,'Qualification must compare original full300/all1280 exactly')
 need(g.get('status')=='verified'and g.get('aliases_restored')and g.get('instance_forwards_restored')and end.get('original_profile_key_bank_unchanged')is True and end.get('fit_calls')==0 and end.get('graph_models_exercised')==6,'Qualification graph/source/bank END failed')
 need(end['byte_session']['status']=='verified'and end['byte_session']['aliases_restored'],'Qualification original byte END failed')
 for role in('denoise','regress'):
  rows=[x for x in g['models']if x['role']==role];need(len(rows)==3,'Qualification must exercise DN3/RG3')
  need(all(x['graph_captures']==1 and x['actual_copy_replays']>0 and x['dummy_zero_warmup_forwards']==3 and x['dummy_zero_capture_forwards']==1 and x['actual_warmup_or_capture_inputs']==0 and x['eager_fallback_calls']==0 for x in rows),'Qualification cannot pass through eager-only fallback or real-input warmup')
 return end

def _policy(binding):
 graph=copy.deepcopy(binding.get('graph_binding'))
 if graph is not None:graph.pop('selected_bridge_evidence',None)
 return{'sources':binding['sources'],'graph_binding':graph,'selected_methods':binding['selected_methods'],'graph_enabled':binding['mode']!='eager','EMPTY_times':'original per-row0,dt1,dt1+dt2','legacy_RG':'strict sameweight original CPU apply; CUDA flow/DN unchanged','original_M1_RAFT_VEL_eager':True}

def validate_bridge(project,value,binding):
 run=Path(project).parent;d=read(checked(value,run));need(d.get('schema')==BRIDGE_SCHEMA and d.get('status')=='complete_original_fixed_method_numerical_bridge','Actual selected runtime bridge required')
 need(d.get('runtime_policy_sha256')==binding['runtime_policy_sha256']and d.get('rtol')==1e-6 and d.get('atol')==1e-6 and all(d.get(k)is True for k in('within_tolerance','exact_counts','exact_NaN_pattern','exact_detection_pattern','source_and_input_START_END_verified')),'Selected runtime bridge numeric/count/source acceptance differs')
 need((d.get('profile_sha256'),d.get('key'))in{(x['profile_sha256'],x['key'])for x in binding['selected_methods']},'Bridge belongs to another actual fixed method')
 sizes={'les_cal_rb':300,'les_val':600,'les_val_rb':600,'les_val_empty':300,**{f'les_tval{rb}_n{n:03d}':300 for rb in('','_rb')for n in(25,50,100,200)}}
 need(d.get('split')in sizes and d.get('samples')==sizes[d['split']],'Full original nonprotected bridge population required')
 _closed_evaluation(project,d['request'])
 for k in('original_CSV','candidate_CSV'):checked(d[k],run)
 return d

def execution_binding(project,*,mode='eager',graph_binding=None,qualification=None,selected_methods=(),bridges=()):
 """Metadata only, all refs must exist; never creates an approval or future SHA."""
 project=Path(project).absolute();run=project.parent;need(mode in MODES,'Unknown explicit runtime mode');sources=[]
 for rel,sha in PROVEN.items():
  p=inside(run,rel);value=ref(p,run);need(value['sha256']==sha,'Proven runtime source changed: '+rel);sources.append(value)
 for rel in('plume_wind/scripts/les_final_runtime_v3.py','plume_wind/scripts/les_final_guarded_user_v3.py','plume_wind/scripts/les_final_user_v3.py'):
  sources.append(ref(inside(run,rel),run))
 proofs=[]
 for rel,sha in PROOFS.items():
  value=ref(inside(run,rel),run);need(value['sha256']==sha,'Accepted actual runtime proof changed');proofs.append(value)
 need(read(inside(run,next(iter(PROOFS))))['status']=='all3_exact_plain600_and_original_EMPTY300_normal_complete','Actual baseline runtime proof is incomplete')
 value={'schema':SCHEMA,'mode':mode,'sources':sorted(sources,key=lambda x:x['path']),'accepted_proofs':proofs,'graph_binding':copy.deepcopy(graph_binding),'graph_qualification':copy.deepcopy(qualification),'selected_methods':copy.deepcopy(list(selected_methods)),'bridges':copy.deepcopy(list(bridges)),'graph_for_legacy_or_real':False}
 if mode=='eager':need(graph_binding is None and qualification is None and not selected_methods and not bridges,'Eager mode cannot conceal graph authorities')
 else:
  need(graph_binding and qualification,'Graph modes require actual profiles and qualification')
  need(mode=='assembly_qualification'or selected_methods,'Selected runtime bridges need actual fixed logical methods')
  if mode=='assembly_qualification':need(not selected_methods and not bridges,'Assembly qualification performs no winner selection or production activation')
  validate_graph_qualification(project,qualification)
  need(len({(x['profile_sha256'],x['key'])for x in selected_methods})==len(selected_methods),'Distinct actual fixed methods required')
  for p in graph_binding['profiles']:
   doc=read(checked(p['profile'],project));need(doc['profile']['specification']['mode']!='bypass','Historical baselines never acquire graph execution')
  graph=importlib.import_module('les_selected_b1_graph_runtime_v1');need(graph_binding==graph.execution_binding(project,[x['profile']for x in graph_binding['profiles']],selected_bridge_evidence=graph_binding['selected_bridge_evidence']),'Original graph execution binding changed')
 value['runtime_policy_sha256']=digest(_policy(value))
 parsed=[validate_bridge(project,b,value)for b in bridges]
 for selected in selected_methods:
  own=[d for d in parsed if(d['profile_sha256'],d['key'])==(selected['profile_sha256'],selected['key'])]
  if mode in('graph_validation_bridge','graph_ready'):need(any(d['split']=='les_cal_rb'for d in own),'Selected fullCAL300 bridge must pass before VAL/TVAL bridge')
  if mode=='graph_ready':
   required={'les_cal_rb','les_val_rb',*[f'les_tval_rb_n{n:03d}'for n in(25,50,100,200)]}
   need(required<={d['split']for d in own},'All actual selected CAL/VAL/four target bridges must pass before protected graph execution')
 return value

def validate_binding(project,binding):
 need(binding.get('schema')==SCHEMA,'Actual explicit runtime binding required')
 rebuilt=execution_binding(project,mode=binding['mode'],graph_binding=binding['graph_binding'],qualification=binding['graph_qualification'],selected_methods=binding['selected_methods'],bridges=binding['bridges'])
 need(rebuilt==binding,'Runtime source/proof/policy binding changed');return binding

def _request(project,binding,authority):
 project=Path(project).absolute();run=project.parent;p=Path(authority['path']);need(p.is_absolute()and p.is_relative_to(run/'control'),'Actual ordinary evaluation request required');checked({'path':p.relative_to(run).as_posix(),**{k:authority[k]for k in('sha256','bytes')}},run);q=read(p)
 need(q.get('approved')is True and q.get('kind')=='evaluation','Actual evaluation authority required')
 for v in binding['sources']:need(q.get('source_files',{}).get(str(run/v['path']))==v['sha256'],'Runtime source missing from actual request SOURCE')
 proofs=list(binding['accepted_proofs'])+list(binding['bridges'])
 if binding['graph_qualification']:proofs+=list(binding['graph_qualification'].values())
 for v in proofs:need(q.get('input_files',{}).get(str(run/v['path']))==v['sha256'],'Actual runtime proof missing from request INPUT')
 return q

@contextmanager
def _legacy_factory(producer):
 """Original real producer constructs several methods sequentially."""
 original=producer.construct;module=importlib.import_module('les_legacy_baseline_rg_cpu_v2');active=None;reports=[];thread=threading.get_ident()
 cached=importlib.import_module('les_real_baselines');original_cached=cached.compute;real_calls=[]
 def cached_compute(frames,spec,*,device,project):
  signature=spec['signature']
  if signature.get('regressor'):
   need(signature.get('key')=='e06_dn_prior1_fine|wmedian|strict|none|-|fb0|learned:rg','Only the exact cached historical RG baseline may route to CPU')
   real_calls.append({'key':signature['key'],'original_strict_loader_and_apply_regress':True,'device':'cpu','first_helper_forward_not_replayed':True})
   return original_cached(frames,spec,device='cpu',project=project)
  return original_cached(frames,spec,device=device,project=project)
 def construct(*a,**kw):
  nonlocal active
  need(threading.get_ident()==thread,'Original sequential execution thread changed')
  if active is not None:
   previous=active;active=None;previous.__exit__(None,None,None)
  state=original(*a,**kw);spec=state['profile']['specification']
  if spec['mode']=='bypass'and spec['tag']=='e06_dn_prior1_fine':
   active=module.legacy_baseline_rg_cpu(state);reports.append(active.__enter__())
  return state
 producer.construct=construct;cached.compute=cached_compute
 try:
  yield {'pipeline_contexts':reports,'real_cached_CPU_calls':real_calls}
  need(producer.construct is construct and cached.compute is cached_compute,'Legacy CPU runtime binding changed')
 finally:
  producer.construct=original;cached.compute=original_cached
  if active is not None:active.__exit__(None,None,None)

@contextmanager
def inference_runtime_context(project,binding,authority,producer_argv):
 """No byte nesting: use inside verified_runtime_context, or its proven scope."""
 global _ACTIVE
 need(not _ACTIVE,'Runtime inference contexts cannot nest');project=Path(project).absolute();validate_binding(project,binding);q=_request(project,binding,authority)
 commands=copy.deepcopy(list(producer_argv))if producer_argv and isinstance(producer_argv[0],list)else[list(producer_argv)]
 need(commands,'At least one exact original producer command required')
 for argv in commands:need(len(argv)>=4 and argv[:3]==[str(project.parent/'.venv/bin/python'),'-B','-u']and argv[3]in(str(project/'scripts/les_pipeline.py'),str(project/'scripts/les_real.py'))and'--fit'not in argv,'Only unchanged non-fitting original pipeline/real producer argv allowed')
 real=any(a[3].endswith('/les_real.py')for a in commands);protected=any('--final'in a for a in commands)or real
 need(not protected or binding['mode']in('eager','graph_ready'),'Bridge/qualification modes never authorize protected operations')
 splits=[a[a.index('--split')+1]if'--split'in a else None for a in commands]
 if not protected:need(q.get('runtime_commands')==commands,'Nonprotected runtime commands must be explicit actual request execution metadata')
 if binding['mode']=='assembly_qualification':
  need(len(commands)==2 and splits==['les_val','les_cal_rb']and not protected,'Assembly qualifier is exact baseline600 then existing-Gold CAL300')
  first=read(Path(commands[0][commands[0].index('--spec')+1]));second=read(Path(commands[1][commands[1].index('--spec')+1]))
  need(first['mode']=='bypass'and first['tag']=='e06_dn_prior1_fine'and commands[0][commands[0].index('--only')+1]=='e06_dn_prior1_fine|wmedian|strict|none|-|fb0|learned:rg'and second['tag']=='m3_s17_gated_reference_raw','Only actual fixed baseline and existing own17 reference Gold qualify assembly')
 if binding['mode']=='graph_cal_bridge':need(splits==['les_cal_rb']and not protected,'CAL bridge mode covers only original full nonprotected CAL')
 if binding['mode']=='graph_validation_bridge':need(all(s in('les_val','les_val_rb','les_val_empty',*[f'les_tval{rb}_n{n:03d}'for rb in('','_rb')for n in(25,50,100,200)])for s in splits)and not protected,'Validation bridge scope differs')
 producer=importlib.import_module('les_pipeline');timing=importlib.import_module('les_empty_timing_adapter_v1');graph_END=None
 report={'schema':'plume_wind_final_runtime_context_END_v3','status':'running','runtime_policy_sha256':binding['runtime_policy_sha256'],'mode':binding['mode'],'original_math_profile_key_bank_unchanged':True,'graphs_disabled_for_real_and_legacy':True};_ACTIVE=True
 try:
  with timing.empty_observation_times()as views:
   with _legacy_factory(producer)as legacy:
    graph_argv=None
    if binding['mode']!='eager'and not real:
     for candidate in commands:
      spec=Path(candidate[candidate.index('--spec')+1]);spec=spec if spec.is_absolute()else project/spec
      if read(spec)['mode']!='bypass':graph_argv=candidate;break
    with ExitStack()as stack:
     if graph_argv:graph_END=stack.enter_context(importlib.import_module('les_selected_b1_graph_runtime_v1').selected_graph_context(project,binding['graph_binding'],authority,graph_argv))
     yield report
   need(all(x['weights_unchanged']and x['aliases_restored']for x in legacy['pipeline_contexts']),'Legacy CPU tensor/alias END failed')
  need(graph_END is None or(graph_END['status']=='verified'and graph_END['aliases_restored']and graph_END['instance_forwards_restored']),'Selected graph END failed')
  report.update(status='verified',producer_commands=commands,immutable_EMPTY_timing_views=views,legacy_CPU_contexts=legacy,graph_context=graph_END,graph_disabled_reason='real entry or historical bypass or explicit eager mode'if graph_END is None else None,aliases_restored=True)
  validate_binding(project,binding);_request(project,binding,authority)
 except BaseException as exc:report.update(status='failed_preserved',body_error=repr(exc));raise
 finally:_ACTIVE=False

@contextmanager
def verified_runtime_context(project,whitelist,receipt,authority,binding,producer_argv):
 """Common composition for the actual selected bridge and later protected use."""
 # These original import-only modules otherwise create a late file_sha alias
 # during strict D model loading. No constructor/checkpoint/array/forward runs.
 for name in('plume_wind.les_nets','plume_wind.les_raft'):importlib.import_module(name)
 shared=importlib.import_module('les_final_guarded_user_v2')
 with shared.verified_input_byte_context(project,whitelist,receipt,authority)as context:
  with inference_runtime_context(project,binding,authority,producer_argv)as runtime_END:
   context['runtime_END']=runtime_END
   yield context
 need(context['runtime_END']['status']=='verified','Complete runtime END required')

_ROUTE_LOCK=threading.RLock()
_ROUTE_OWNER=None
_ROUTE_DEPTH=0

@contextmanager
def metadata_routing():
 """Only source/argv/receipt routing aliases around the original final core.

 Original b021 selection, preparation, scoring, once markers and seal logic
 run unchanged. Original4985 validates its existing exact byte policy first.
 """
 global _ROUTE_OWNER,_ROUTE_DEPTH
 current=threading.get_ident();need(_ROUTE_OWNER in(None,current),'Another thread owns final metadata routing')
 with _ROUTE_LOCK:
  if _ROUTE_DEPTH:
   _ROUTE_DEPTH+=1
   try:yield
   finally:_ROUTE_DEPTH-=1
   return
  byte=importlib.import_module('plume_wind.final_byte_guard_user_v2')
  old_permission,old_bind,old_verify=byte.permission_map,byte.bind_nodes,byte.verify_receipt
  def permission(policy_ref,request,methods,uid,holds,project):
   policy,whitelist=old_permission(policy_ref,request,methods,uid,holds,project)
   binding=policy.get('runtime_execution');need(binding,'New runtime routing requires explicit actual execution metadata');validate_binding(project,binding)
   prefix=Path(project).name+'/'
   for value in binding['sources']:
    if value['path'].startswith(prefix):
     rel=value['path'][len(prefix):];need(holds.get(rel)=={k:value[k]for k in('sha256','bytes')},'Runtime source absent from original immutable plan holds')
   return policy,whitelist
  def bind(nodes,policy_ref,project):
   policy=read(checked(policy_ref,project));binding=policy.get('runtime_execution');validate_binding(project,binding)
   old_bind(nodes,policy_ref,project)
   for node in nodes:
    if node['kind']not in('pipeline_emission','real_pipeline'):continue
    need(node['argv'][3]==str(Path(project)/'scripts/les_final_guarded_user_v2.py'),'Original final wrapper route differs')
    node['argv'][3]=str(Path(project)/'scripts/les_final_guarded_user_v3.py')
    node['byte_execution']['runtime_execution']=copy.deepcopy(binding)
  def verify(node,marker,project,seal_sha):
   result=old_verify(node,marker,project,seal_sha)
   binding=node['byte_execution'].get('runtime_execution');validate_binding(project,binding)
   end=byte.read(byte.inside(project,node['byte_execution']['receipt']));runtime=end.get('runtime_execution',{})
   need(runtime.get('binding')==binding and runtime.get('context_END',{}).get('status')=='verified'
        and runtime['context_END'].get('runtime_policy_sha256')==binding['runtime_policy_sha256']
        and runtime['context_END'].get('aliases_restored')is True,'Original completion lacks exact restored runtime END')
   return result
  _ROUTE_OWNER=current;_ROUTE_DEPTH=1;byte.permission_map=permission;byte.bind_nodes=bind;byte.verify_receipt=verify
  try:
   yield
   need(byte.permission_map is permission and byte.bind_nodes is bind and byte.verify_receipt is verify,'Metadata routing aliases changed')
  finally:
   byte.permission_map=old_permission;byte.bind_nodes=old_bind;byte.verify_receipt=old_verify;_ROUTE_OWNER=None;_ROUTE_DEPTH=0
