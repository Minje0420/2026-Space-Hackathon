"""Full detector/DN/VEL/RG seed-chain admission; no prediction or fitting.

Every weight, input cache, CAL coefficient and result must already exist. The
three integers7/17/27 alone never establish full-pipeline reproduction.
"""
from __future__ import annotations
import copy,datetime as dt,hashlib,importlib.util,json,os,sys
from pathlib import Path,PurePosixPath
ROOT=Path(__file__).resolve().parents[1]
SEEDS=(7,17,27)
SCHEMA='plume_wind_les_user_full_chain_scope_v1'
REQUEST='plume_wind_les_user_full_chain_scope_request_v1'
LOCK='plume_wind_les_primary_options_after_predeclared_training_v1'
ORIGINAL_CHAIN_SHA='f0a72cfa990b364cafd8cf0e4c89c89d54bd69a9c70e27cd90248b83f12d8361'
JOB_POLICY_SHA='5fa714813f06f88f34373004b32cdbe2ee1ad39571845ab6bfccd963a6612af5'
C_AUTHORITY_SHA='c6c62a605457e2929f99d20f67a1d9eee12e5d931276f03efb55e23ebea2beb8'
PUBLISHER_SHA='391fedcbf289399f826ff53c00fedc91ad4b090a731edc6578a81653e174c1b1'
BASE_SHA='dba715da6f7623d9e7aa39571b3c888a144f0bddb1f74a5263e38eeaab3aab55'
PRIMARY_SEAL='outputs/les/detector/selection_seal.json'
PUBLICATION='outputs/les/detector/replicas/publication.json'
TARGETS=tuple(f'les_tval_rb_n{n:03d}' for n in (25,50,100,200))


def need(ok,msg):
 if not ok:raise ValueError(msg)
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def read(p):return json.loads(Path(p).read_text())
def stamp(s):
 v=dt.datetime.fromisoformat(s);need(v.tzinfo is not None,'Timezone-aware causal timestamps required');return v

def inside(root,name):
 need(isinstance(name,str) and name and '\\' not in name and not Path(name).is_absolute(),'Portable project-relative evidence required')
 need(all(s not in ('','.','..') for s in name.split('/')),'Unsafe chain evidence path')
 root=Path(root).resolve();p=root.joinpath(*PurePosixPath(name).parts)
 need(p.resolve().is_relative_to(root) and not any(q.is_symlink() for q in (p,*p.parents)),'Linked/outside chain evidence forbidden')
 return p

def record(p):
 p=Path(p);need(p.is_file() and not p.is_symlink(),'Completed ordinary artifact required: '+str(p))
 with p.open('rb') as f:h=hashlib.file_digest(f,'sha256').hexdigest()
 return {'sha256':h,'bytes':p.stat().st_size}
def reference(p,project):return {'path':Path(p).relative_to(project).as_posix(),**record(p)}
def check(ref,project,held):
 need(isinstance(ref,dict) and isinstance(ref.get('sha256'),str) and len(ref['sha256'])==64 and type(ref.get('bytes'))is int,'Actual SHA/size required, never future placeholders')
 p=inside(project,ref.get('path'));expected={k:ref[k] for k in ('sha256','bytes')};need(record(p)==expected,'Frozen chain artifact changed: '+ref['path'])
 need(ref['path'] not in held or held[ref['path']]==expected,'Conflicting chain artifact identities');held[ref['path']]=expected;return p

def hold_files(mapping,project,held):
 for name,value in mapping.items():check({'path':name,**value},project,held)

def verify_holds(held,project):
 for n,v in held.items():need(record(inside(project,n))==v,'Chain hold changed: '+n)


def _detectors(ref,project,held):
 """Execute only the exact reviewed archived publisher, portable after return."""
 path=check(ref,project,held);need(ref['path']==PUBLICATION,'Use the complete canonical two-child publication')
 doc=read(path);need(doc.get('schema')=='plume_wind_les_m1_replica_publication_v1' and doc.get('status')=='complete','Both actual detector children must be published')
 plan=read(check(doc['plan'],project,held));sources=plan['controller_sources']
 for name,expected in (('m1_replica_seals.py',PUBLISHER_SHA),('m1_replica_seal_plan.py',BASE_SHA)):
  need(sources[name]['sha256']==expected,'Unreviewed detector publication controller');check(sources[name],project,held)
 old=sys.modules.get('m1_replica_seal_plan')
 try:
  spec=importlib.util.spec_from_file_location('m1_replica_seal_plan',inside(project,sources['m1_replica_seal_plan.py']['path']));base=importlib.util.module_from_spec(spec);sys.modules['m1_replica_seal_plan']=base;spec.loader.exec_module(base)
  spec=importlib.util.spec_from_file_location('_bound_m1_replica_publisher',inside(project,sources['m1_replica_seals.py']['path']));module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
  result=module.verify_published(project);need(result.get('status')=='verified','Actual detector publication verification failed')
 finally:
  if old is None:sys.modules.pop('m1_replica_seal_plan',None)
  else:sys.modules['m1_replica_seal_plan']=old
 hold_files(doc['holds'],project,held);primary=doc['primary_detector_seal'];need(primary['path']==PRIMARY_SEAL,'Canonical primary detector required')
 seals={7:primary}
 for child in doc['children']:
  value=read(check(child,project,held));seals[value['seed']]=child
 need(set(seals)==set(SEEDS),'Detector publication must expose exact7/17/27')
 for seed,ref in seals.items():
  value=read(check(ref,project,held));need(value.get('status')=='frozen','Unfrozen detector')
  if seed!=7:need(value.get('validation_not_used_for_selection')is True and value.get('validation_metrics')is None,'Replica detector VAL selection/copied primary metrics forbidden')
 return doc,seals


def _primary_winners(refs,project,held):
 import les_final as final,les_report as report
 items,uid,_,_=final.load_selection_reports(refs,project,held)
 general=report.choose_general(items,'les_val_rb',primary=True,project=project);target,_=report.choose_target(items,TARGETS,primary=True,project=project)
 need(general is not None and target is not None,'Lock requires actual complete primary VAL_RB/allfourTVAL_RB winners')
 return uid,{'general':{'key':general['record']['key'],'method_binding_sha256':general['record']['method_binding_sha256']},
  'target':{'key':target['key'],'method_binding_sha256':target['method_binding_sha256']}}


def job_policy(project,held):
 for name,sha in (('scripts/les_replica_chain.py',ORIGINAL_CHAIN_SHA),
                  ('scripts/les_user_preauthorized_jobs_v1.py',JOB_POLICY_SHA)):
  ref=reference(Path(project)/name,project);need(ref['sha256']==sha,'Original causality library changed');check(ref,project,held)
 import les_user_preauthorized_jobs_v1 as policy
 need(Path(policy.__file__).resolve()==(Path(project)/'scripts/les_user_preauthorized_jobs_v1.py').resolve(),'Unexpected causality library')
 return policy


def full_recipe_authority(ref,project,held):
 doc=read(check(ref,project,held))
 need(ref['sha256']==C_AUTHORITY_SHA and doc.get('schema')=='plume_wind_USER_PREAUTHORIZED_FULL_RECIPE_v1'
      and doc.get('approved')is True and doc.get('seeds')==[17,27]
      and doc.get('selection_lock_required_before_this_unselected_training')is False
      and doc.get('old_f0a_selection_causality_claimed')is False,
      'Use the actual pre-ADMIT user authority, not a postdated winner lock')
 stamp(doc['created_utc'])
 # Its historical source inventory describes its issuing moment. It is not a
 # current-source allowlist. Actual model/trainer/snapshot checks remain below.
 return doc


def build_options_lock(selection_reports,authority_ref,project=ROOT):
 held={};uid,selections=_primary_winners(selection_reports,project,held)
 authority=full_recipe_authority(authority_ref,project,held);need(authority['protocol_uid']==uid,'Authority protocol differs')
 job_policy(project,held);check(reference(Path(project)/'scripts/les_replica_chain_user_v1.py',project),project,held)
 return {'schema':LOCK,'status':'chosen_after_primary_validation_before_protected_evaluation','protocol_uid':uid,
  'created_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'selections':selections,
  'selection_reports':selection_reports,'replica_validation_used_for_selection':False,'holds':held,
  'full_recipe_authority':authority_ref,'pre_training_winner_lock_claimed':False,
  'purpose':'Choose primary-only scientific options after unselected user-preauthorized full-recipe training; fix them before every protected operation'}


def _selection_lock(ref,project,held):
 lock=read(check(ref,project,held));need(lock.get('schema')==LOCK and lock.get('status')=='chosen_after_primary_validation_before_protected_evaluation'
  and lock.get('pre_training_winner_lock_claimed')is False and lock.get('replica_validation_used_for_selection')is False,'Honest post-primary-VAL/pre-protected logical-option lock required')
 stamp(lock['created_utc']);hold_files(lock.get('holds',{}),project,held)
 authority=full_recipe_authority(lock['full_recipe_authority'],project,held)
 need(stamp(authority['created_utc'])<stamp(lock['created_utc']),'Winner lock cannot precede the actual full-recipe declaration')
 uid,selections=_primary_winners(lock['selection_reports'],project,held)
 need(lock.get('selections')==selections and lock.get('protocol_uid')==uid,'Locked methods differ from actual primary-only chooser')
 return lock


def _load_result(ref,project,held,facts):
 need(set(ref)=={'wave','key','method_binding_sha256'},'Explicit complete wave+method identity required')
 directory=inside(project,ref['wave']);manifest=read(directory/'run_manifest.json')
 need(manifest.get('split') in ('les_cal_rb','les_val_rb',*TARGETS),'Protected/foreign data cannot enter replica checking')
 import les_report as report
 values,source=report.load_wave(directory,facts,project);check(source,project,held)
 matches=[i for i in values if i['record']['key']==ref['key'] and i['record']['method_binding_sha256']==ref['method_binding_sha256']]
 need(len(matches)==1,'Missing/duplicate actual replica result');item=matches[0]
 need(item['family']=='les_pipeline_emission' and item['record']['diagnostic_only']is False,'Ordinary full pipeline results required; oracle forbidden')
 for p in directory.rglob('*'):
  if p.is_file() and '__pycache__' not in p.parts and not p.name.endswith('.pyc'):check(reference(p,project),project,held)
 import les_pipeline as pipeline
 method=pipeline.resolve_final_method(item['method'],project)
 hold_files(method['held_files'],project,held)
 profile=read(check(method['profile'],project,held))['profile']
 return item,profile


def _strict_model(path,project):
 from plume_wind.pipeline_nets import load_pipeline_aux
 model,ck,evidence=load_pipeline_aux(path,device='cpu',project=project);del model
 need(ck.get('_protocol_verified')is True and evidence.get('training_domain')=='les_pipeline_training' and evidence.get('diagnostic_only')is False,'Completed ordinary LES pipeline model required')
 return ck,evidence


def _cache(ref,branch,project,held):
 from plume_wind.pipeline_nets import ObservationCache
 c=ObservationCache(inside(project,ref['path']),project,required_role='cal' if ref['input']['role']=='cal' else 'train')
 need(c.reference()==ref,'Actual own-G cache reference changed');c.verify()
 for name,value in c.held.items():check({'path':Path(name).relative_to(project).as_posix(),**value},project,held)
 return c.manifest,c.profile(branch)


def ledger_events(ref,project,held,*,producer_project=None,require_live=False):
 doc=read(check(ref,project,held));need(doc.get('schema')=='plume_wind_les_gpu_ledger_prefix_v1' and doc.get('status')=='verified_prefix','Actual audited full GPU ledger prefix required')
 previous='0'*64;events=doc.get('events',[]);need(events,'Empty GPU job proof')
 for i,original in enumerate(events):
  e=dict(original);h=e.pop('event_sha256');need(e.get('seq')==i and e.get('previous_sha256')==previous and digest(e)==h,'GPU ledger prefix hash chain damaged');previous=h
 if require_live or producer_project is not None and str(Path(project).resolve())==producer_project:
  need(producer_project==str(Path(project).resolve()),'Issue a new scope only at the actual producer project with its live ledger')
  import fcntl
  live=Path(project).parent/'control/LES_GPU_LEDGER.jsonl'
  need(live.is_file() and not live.is_symlink(),'The actual live GPU ledger must exist when issuing a scope')
  with Path(str(live)+'.lock').open('a+b') as lock:
   fcntl.flock(lock,fcntl.LOCK_SH)
   actual=[json.loads(line) for line in live.read_text().splitlines()]
  previous='0'*64
  for i,original in enumerate(actual):
   e=dict(original);h=e.pop('event_sha256');need(e.get('seq')==i and e.get('previous_sha256')==previous and digest(e)==h,'Actual live GPU ledger hash chain damaged');previous=h
  need(len(actual)>=len(events) and actual[:len(events)]==events,'Claimed job prefix is not the actual live ledger prefix')
 return events


def normalized_training(p):
 e=p['effective_protocol'];origin=copy.deepcopy(p['initialization'])
 origin.pop('seed',None)
 if origin.get('kind')=='random_scratch':origin.pop('state_sha256',None)
 keys=('task','branch','recipe','model','sampling','presence_policy','q_velocity_labels','imperfect_training_gates','optimizer','selection','protocol_uid','calibration_fingerprint','source_files','addendum_sha256')
 need(e.get('selection',{}).get('split')=='les_cal_rb' and e['selection'].get('samples')==300,'Only full CAL_RB may select C checkpoints')
 return {**{k:copy.deepcopy(e[k]) for k in keys},'initialization':origin,'training_files':p['training_files'],'calibration_files':p['calibration_files'],
  'underlying_cache_schedule':[{'input':r['input'],'samples':r['samples']} for r in p['training_caches']]}


def logical_options(profile,key):
 parts=key.removesuffix('_cal').split('|');need(len(parts)==7,'Fixed seven-field logical method required')
 spec=copy.deepcopy(profile['specification']);spec.pop('tag',None);spec.pop('detector_seal',None)
 for name in ('checkpoint','denoiser'):
  if name in spec['flow']:spec['flow'][name]=bool(spec['flow'][name])
 if isinstance(spec['flow'].get('confidence'),dict) and spec['flow']['confidence'].get('alpha_receipt'):
  spec['flow']['confidence']['alpha_receipt']='own_full_CAL_RB_only'
 for field in ('mass_denoisers','regressors'):spec[field]={name:True for name in spec.get(field,{})}
 confidence=copy.deepcopy(profile.get('confidence'))
 if confidence:
  confidence={k:confidence[k] for k in ('policy','mode','config','gate_enabled')}
 return {'key_fields_except_seed_tag':parts[1:],'calibrated':key.endswith('_cal'),'specification':spec,
  'source_files':profile['source_files'],'speed_policy':profile['speed_policy'],'calibration_domain':profile['calibration_domain'],
  'final_emission_area':profile['final_emission_area'],'gate_ablation':profile['gate_ablation'],'confidence':confidence,
  'input_area_policy':profile['input_pipeline']['area_policy'],'denoise_support_policy':profile['input_pipeline']['denoise_support_policy']}


def used_roles(profile,key):
 p=key.removesuffix('_cal').split('|');roles={};spec=profile['specification'];need(len(p)==7,'Bad scientific key')
 flow_needed=p[1]!='sec' or not p[6].startswith('stripe')
 if p[3]!='none':roles['mass:'+p[3]]='denoise'
 if flow_needed:
  if spec['flow']['method']=='velnet':roles['flow']='vel'
  if spec['flow'].get('denoiser'):roles['flow_denoiser']='denoise'
 if p[6].startswith('learned:'):roles['regress:'+p[6].split(':',1)[1]]='regress'
 for name in roles:need(profile['models'].get(name),'Selected method refers to absent actual model: '+name)
 return roles,flow_needed


def dependency_closure(profile,key,project,held):
 """Separate direct Q slots from every actual recursive training dependency."""
 direct,flow_needed=used_roles(profile,key);nodes={}
 def visit(rel,task,anchor,*,direct_role=None,stack=()):
  need(rel not in stack,'C training dependency cycle')
  path=inside(project,rel);check(reference(path,project),project,held)
  provenance=read(check(reference(path.parent/'train.provenance.json',project),project,held))
  need(provenance.get('task')==task,'Training dependency has another actual task')
  node=nodes.setdefault(rel,{'task':task,'roles':set(),'training_roles':set()})
  need(node['task']==task,'One checkpoint cannot masquerade as two tasks')
  if direct_role is not None:node['roles'].add(direct_role)
  else:node['training_roles'].add('training:'+anchor)
  for name,dep in sorted(provenance.get('dependencies',{}).items()):
   need(name in ('denoiser','velocity') and dep['task']==('denoise' if name=='denoiser' else 'vel'),'Unknown C training dependency role')
   child=inside(project,dep['path'])
   need(record(child)['sha256']==dep['record']['sha256'],'Actual training dependency bytes differ from parent provenance')
   visit(dep['path'],dep['task'],anchor+'/'+name,stack=(*stack,rel))
 for role,task in sorted(direct.items()):visit(profile['models'][role]['path'],task,role,direct_role=role)
 result={path:{'task':node['task'],'roles':sorted(node['roles']),'training_roles':sorted(node['training_roles'])} for path,node in nodes.items()}
 return result,flow_needed


def _underlying_train001(p,project,held):
 need(all(n in p['training_files'] for n in ('data/les/aux_train_001.npz','data/les/aux_train_rb_001.npz')),'Final C reproduction requires full12 plain TRAIN001 and RB001, not initial three-pilot000 alone')
 les_caches=[r for r in p['training_caches'] if r['input']['source']=='les']
 need(len(les_caches)==2 and {r['input']['name'] for r in les_caches}=={'aux_train_001','aux_train_rb_001'} and all(r['samples']==8000 for r in les_caches),'Final Source_C needs exactly equal-sized full001/RB001 caches for the unchanged round-robin50:50 LES sampling')
 generation=read(inside(project,'data/les/generation/aux_train_001.json'))
 need(generation.get('status')=='complete' and generation.get('samples')==8000 and generation.get('role')=='train' and len(generation.get('runs',{}))==12 and generation.get('test_only')is False,'Underlying TRAIN001 must contain all12 accepted TRAIN runs')
 files={}
 for rel in ('data/les/aux_train_001.npz','data/les/aux_train_001.meta.jsonl','data/les/generation/aux_train_001.json'):
  value=reference(inside(project,rel),project);check(value,project,held);files[rel]={k:value[k] for k in ('sha256','bytes')}
 if 'data/les/aux_train_rb_001.npz' in p['training_files']:
  paired=read(inside(project,'data/les/generation/aux_train_rb_001.json')).get('paired_plain',{})
  need(paired.get('name')=='aux_train_001' and paired.get('npz_sha256')==files['data/les/aux_train_001.npz']['sha256'] and paired.get('meta_sha256')==files['data/les/aux_train_001.meta.jsonl']['sha256'],'RB TRAIN001 changed its exact underlying plain realization')
 return files


def _training_arguments(argv,project):
 import train_les_pipeline_aux as trainer
 args=trainer.parser().parse_args(argv[4:]);trainer.validate(args)
 return {k:v for k,v in vars(args).items() if k!='resume'}


def _event_job(p,seed,sealref,lockref,publication,events,project,*,context=None,held=None):
 if seed!=7:
  need(context is not None and held is not None,'Own C jobs need explicit actual preauthorization and execution evidence')
  policy=job_policy(project,held);evidence=context.get('C_jobs',{}).get(p['job_id'])
  need(evidence is not None,'Missing actual own C execution declaration')
  result=policy.verify_c_job(p,seed,sealref,publication,events,
   authority_ref=context['full_recipe_authority'],authority_original_path=context['authority_original_path'],
   wrapped_evidence=evidence.get('wrapped_execution'),project=project,held=held)
  actual=policy.completed_job(events,p['job_id'])
  policy.input_bound(actual['ADMIT'],PurePosixPath(publication['producer_project'])/PUBLICATION,record(inside(project,PUBLICATION))['sha256'])
  return result
 job=p.get('job_id');ad=[x for x in events if x.get('job_id')==job and x['event']=='ADMIT'];starts=[x for x in events if x.get('job_id')==job and x['event']=='START'];ends=[x for x in events if x.get('job_id')==job and x['event']=='END']
 need(len(ad)==len(starts)==len(ends)==1 and ad[0].get('kind')=='training' and ends[0].get('command_returncode')==0,'Actual completed C training ADMIT/START/END required')
 executed=[e for e in events if e.get('job_id')==job and e['event']=='PROCESS_START'];finished=[e for e in events if e.get('job_id')==job and e['event']=='PROCESS_END']
 need(len(executed)==len(finished)==1 and finished[0].get('returncode')==0,'Actual successful training process argv/END required, not a borrowed job id')
 argv=executed[0].get('expected_exec_argv',[]);original=PurePosixPath(publication['producer_project'])
 need(len(argv)>=4 and argv[1:3]==['-B','-u'] and argv[3]==str(original/'scripts/train_les_pipeline_aux.py'),'Training job executed a different entrypoint')
 need(_training_arguments(argv,project)==p.get('args'),'Completed model arguments differ from the actual executed training process')
 trainer='scripts/train_les_pipeline_aux.py';expected_source=p['effective_protocol']['source_files'].get(trainer)
 need(expected_source is not None and record(inside(project,trainer))==expected_source and ad[0].get('source_files',{}).get(str(original/trainer))==expected_source['sha256'],'Actual job/model trainer source differs')
 seal=read(inside(project,sealref['path']));need(stamp(ad[0]['utc'])>=stamp(seal['frozen_utc']) and stamp(starts[0]['utc'])>=stamp(ad[0]['utc']) and stamp(ends[0]['utc'])>=stamp(starts[0]['utc']),'C model trained before its own detector freeze')
 original=PurePosixPath(publication['producer_project']);required=[sealref,publication['primary_detector_seal'],publication['primary_class_choice']]
 if seed!=7:required += [lockref,{'path':PUBLICATION,**record(inside(project,PUBLICATION))}]
 for cache in [*p['training_caches'],p['calibration_cache']]:
  need(ad[0].get('input_files',{}).get(str(original/cache['path']/'manifest.json'))==cache['manifest_sha256'],'Training job did not bind the own-G TRAIN/CAL cache manifest before execution')
 for ref in required:need(ad[0].get('input_files',{}).get(str(original/ref['path']))==ref['sha256'],'C request did not hold actual detector/class/publication/fixed-options before training')
 if seed!=7:need(stamp(ad[0]['utc'])>=stamp(read(inside(project,lockref['path']))['created_utc']),'Replica C training predates fixed primary options')
 return {'job_id':job,'ADMIT':ad[0]['event_sha256'],'END':ends[0]['event_sha256']}


def _normalized_d(p):
 effective=copy.deepcopy(p['effective_protocol']);effective.pop('seed',None);effective.pop('gated_input_protocol',None)
 args={k:v for k,v in p['args'].items() if k not in ('name','seed','train_cache')}
 return {'effective_protocol':effective,'args':args,'training_files':p['training_files'],
  'calibration_files':p['calibration_files'],'source_files':p['source_files'],'initialization':p['initialization']}


def _d_flow_provider(info,seed,profile,project,held,context,publication,sealref,events):
 from plume_wind.les_raft import load_les_raft,ARTIFACTS
 path=check(reference(inside(project,info['path']),project),project,held)
 model,_,ck=load_les_raft(path,device='cpu',project=project);del model
 p=read(path.parent/'train.provenance.json');completion=read(path.parent/'completion.json')
 need(ck.get('_protocol_verified')is True and ck.get('_checkpoint_sha256')==info['sha256']
      and p['effective_protocol']['seed']==seed and p['protocol_uid']==profile['protocol_uid'],
      'Actual completed D seed/checkpoint/protocol differs')
 need(info.get('completion')=={'kind':'les_weak_forward_flow','completion_sha256':record(path.parent/'completion.json')['sha256'],
      'forward_truth':'approximate','backward_truth':'none','pixel_epe_claim':False},'Scored D proof differs from actual weak-forward completion')
 need(p.get('forward_truth')=='approximate' and p.get('backward_truth')=='none' and p.get('pixel_epe_claim')is False
      and p.get('selection_split')=='les_cal' and p.get('selection_count')==300,'D must retain full CAL-only forward-proxy selection; no backward/EPE claim')
 gate=p.get('gated_input_protocol',{});need(gate.get('branch')=='gated' and profile['input_pipeline']['mode']=='gated'
      and gate.get('pipeline_profile')==profile['input_pipeline'] and gate['pipeline_profile']['detector']['seal']==sealref
      and gate.get('CAL_gate_augmentation')is False and gate.get('real_plume_training')is False,
      'D actual own M1/G or ordinary CAL policy differs')
 cache=gate['cache_reference'];manifest,input_profile=_cache(cache,'gated',project,held)
 need(input_profile==profile['input_pipeline'] and cache['input']['role']=='train'
      and cache['input']['name']=='aux_train_001' and cache['input']['source']=='les' and cache['samples']==8000
      and not manifest.get('base_cache') and not manifest.get('dependencies'),'D needs its exact full stat001 own-G BASE cache')
 need(set(p['training_files'])=={'data/les/aux_train_001.npz','data/les/aux_train_001.meta.jsonl','data/les/generation/aux_train_001.json'},'D training population differs')
 generation=read(check(reference(inside(project,'data/les/generation/aux_train_001.json'),project),project,held))
 need(generation.get('samples')==8000 and generation.get('role')=='train' and len(generation.get('runs',{}))==12
      and generation.get('status')=='complete' and generation.get('test_only')is False,'D source must be the actual full12 TRAIN001')
 for name in (*ARTIFACTS,'completion.json'):check(reference(path.parent/name,project),project,held)
 for rel,row in p['source_files'].items():check({'path':(path.parent/'source_snapshot'/rel).relative_to(project).as_posix(),**row},project,held)
 hold_files(p['training_files'],project,held);hold_files(p['calibration_files'],project,held)
 for mapping in (gate['cache_held_files'],gate['pipeline_held_files']):
  for absolute,row in mapping.items():
   origin=PurePosixPath(publication['producer_project']);relative=PurePosixPath(absolute).relative_to(origin).as_posix()
   check({'path':relative,**row},project,held)
 policy=job_policy(project,held);declaration=context.get('D_jobs',{}).get(p['name'])
 need(declaration is not None,'Explicit actual D job identity and execution evidence required')
 job_id=declaration['job_id'];need(job_id==p['name'],'D result borrowed another job identity')
 primary=declaration['primary_request'];primary_path=check(primary,project,held);primary_q=read(primary_path)
 need(primary_q['job_id']==declaration['primary_job_id'],'D primary request/job mismatch')
 if seed==7:
  need(job_id==declaration['primary_job_id'],'Actual primary D must identify itself')
  rows=policy.completed_job(events,job_id)
  need(rows['ADMIT'].get('request_sha256')==primary['sha256'],'Primary D request not actually admitted')
  trainer='scripts/train_les_raft_gated_stageD_v1.py';source=p['source_files'][trainer]
  check({'path':trainer,**source},project,held)
  argv,execution=policy.inner_training_argv(rows,publication['producer_project'],trainer,source,
   wrapped_evidence=declaration.get('wrapped_execution'),project=project,held=held)
  import train_les_raft_gated_stageD_v1 as dtrainer
  args=vars(dtrainer.parser().parse_args(argv[4:]));need(args.pop('resume',False)is False,'D resumed recipe forbidden')
  need(args==p['args'] and primary_q['argv']==argv,'Primary D actual request/provenance differ')
  seal=read(check(sealref,project,held));need(stamp(rows['ADMIT']['utc'])>=stamp(seal['frozen_utc']),'Primary D predates own M1')
  policy.input_bound(rows['ADMIT'],PurePosixPath(publication['producer_project'])/sealref['path'],sealref['sha256'])
  policy.input_bound(rows['ADMIT'],PurePosixPath(publication['producer_project'])/cache['path']/'manifest.json',cache['manifest_sha256'])
  job={'job_id':job_id,'ADMIT':rows['ADMIT']['event_sha256'],'END':rows['END']['event_sha256'],'execution':execution}
 else:
  job=policy.verify_d_job(p,job_id,seed,sealref,publication,events,primary_job_id=declaration['primary_job_id'],
   primary_request_ref=primary,primary_request_original_path=declaration['primary_request_original_path'],
   wrapped_evidence=declaration.get('wrapped_execution'),project=project,held=held)
  actual=policy.completed_job(events,job_id)
  policy.input_bound(actual['ADMIT'],PurePosixPath(publication['producer_project'])/PUBLICATION,record(inside(project,PUBLICATION))['sha256'])
 return {'method':'raft','fixed_external_provider':False,'training_domain':'les_weak_forward_flow',
  'checkpoint':{'path':info['path'],'sha256':info['sha256']},'completion':reference(path.parent/'completion.json',project),
  'normalized_training':_normalized_d(p),'own_G_cache':cache,'own_detector_seal':sealref,'job':job,
  'forward_truth':'approximate','backward_truth':'none','pixel_epe_claim':False,'source_files':p['source_files']}


def _flow_provider(profile,needed,seed,project,held,*,context=None,publication=None,sealref=None,events=None):
 if not needed:
  info=profile['models'].get('flow')
  if info and info.get('completion',{}).get('kind')=='les_weak_forward_flow':
   need(context is not None and publication is not None and sealref is not None and events is not None,'Configured D still needs its actual own-seed proof')
   value=_d_flow_provider(info,seed,profile,project,held,context,publication,sealref,events)
   return {**value,'used_for_selected_Q':False,'configured_provider_verified':True,
    'reason':'Selected stripe does not consume motion; the actually configured D provider remains reproduced and is not claimed to make zero NN calls'}
  return {'used_for_selected_Q':False,'reason':'Selected stripe estimator does not consume motion; this does not assert zero upstream NN calls'}
 flow=profile['specification']['flow'];method=flow['method']
 if method in ('none','velnet'):return {'method':method,'fixed_external_provider':False}
 need(method in ('lk','raft'),'Unsupported hidden flow provider')
 if method=='lk':return {'method':'lk','fixed_external_provider':True,'source_files':profile['source_files']}
 info=profile['models']['flow'];path=inside(project,info['path']);check(reference(path,project),project,held)
 completion=path.parent/'completion.json'
 if completion.exists() and read(completion).get('schema')=='plume_wind_les_raft_completion_v1':
  need(context is not None and publication is not None and sealref is not None and events is not None,'D needs actual integrated job/own-G evidence')
  return _d_flow_provider(info,seed,profile,project,held,context,publication,sealref,events)
 import les_pipeline as pipeline
 state=pipeline.construct(inside(project,profile['spec']['path']),device='cpu',project=project)
 need(state['profile']==profile,'Actual fixed flow provider differs from the scored profile')
 for name,value in state['held'].items():check({'path':Path(name).relative_to(project).as_posix(),**value},project,held)
 return {'method':'raft','fixed_external_provider':True,'checkpoint':{'path':info['path'],'sha256':info['sha256']},'scope':'unchanged legacy E05/E06 tracking reference; not newly trained for these seeds'}


def build_scope(request,project=ROOT,*,selections=None,require_live_ledger=True):
 project=Path(project).resolve();held={};need(request.get('schema')==REQUEST,'Wrong full-chain request schema')
 source=project/'scripts/les_replica_chain_user_v1.py';need(record(source)==record(__file__),'Actual additive integrated chain verifier source differs');check(reference(source,project),project,held)
 job_policy(project,held);full_recipe_authority(request['full_recipe_authority'],project,held)
 publication,seals=_detectors(request['detector_publication'],project,held);lock=_selection_lock(request['selection_lock'],project,held)
 need(lock['full_recipe_authority']==request['full_recipe_authority'],'Winner lock and actual job authority differ')
 uid=publication['protocol_uid'];need(request.get('protocol_uid')==uid==lock['protocol_uid'],'Full-chain physical protocol differs')
 expected=lock['selections'];need(set(expected)=={'general','target'},'Both independent primary purposes required')
 if selections is not None:
  actual={role:{'key':item['record']['key'],'method_binding_sha256':item['record']['method_binding_sha256']} for role,item in zip(('general','target'),selections)}
  need(actual==expected,'Scope does not bind the actual final general/target selections')
 events=ledger_events(request['ledger_prefix'],project,held,producer_project=publication['producer_project'],require_live=require_live_ledger);protocols=request.get('protocols',[])
 grouped={}
 for role,identity in expected.items():grouped.setdefault((identity['key'],identity['method_binding_sha256']),[]).append(role)
 need(len(protocols)==len(grouped),'One complete scope per distinct selected general/target method required')
 summaries=[];facts={};all_used={};seen=set();all_flow={}
 for protocol in protocols:
  identity=(protocol['primary']['key'],protocol['primary']['method_binding_sha256']);need(identity in grouped and identity not in seen and sorted(protocol['roles'])==sorted(grouped[identity]),'Scope chose another target/general combination');seen.add(identity)
  rows=protocol.get('seeds',[]);need(len(rows)==3 and {r.get('seed') for r in rows}==set(SEEDS),'Exact7/17/27 full chains required, not a union of seeds across components')
  primary_options=None;templates={};raw_train=None;external=None;seed_summary=[];primary_partition=None
  for row in sorted(rows,key=lambda x:x['seed']):
   seed=row['seed'];need(row['detector_seal']==seals[seed],'A replica reused the primary/another detector seal')
   seal=read(check(seals[seed],project,held));required={'les_cal_rb'}|({'les_val_rb'} if 'general'in protocol['roles'] else set())|(set(TARGETS) if 'target'in protocol['roles'] else set())
   results=[];profiles=[]
   for ref in row['results']:
    item,profile=_load_result(ref,project,held,facts);results.append(item);profiles.append(profile)
   need(len(results)==len(required) and {x['split'] for x in results}==required,'Each seed needs full CAL and every required validation regime, no truncation/alternative combo')
   profile=profiles[0];need(all(p==profile for p in profiles),'Replica results changed provider/weights across CAL/validation regimes')
   need(profile['protocol_uid']==uid and profile['diagnostic_only']is False and profile['input_pipeline']['mode'] in ('gated','ungated'),'Oracle/bypass is not a full detector reproduction')
   need(profile['input_pipeline']['detector']['seal']==seals[seed] and profile['input_pipeline']['detector']['checkpoint']==seal['checkpoint'],'Scored pipeline uses another seed detector')
   keys={x['record']['key'] for x in results};need(len(keys)==1,'Replica selected different options for individual target regimes');key=next(iter(keys));options=logical_options(profile,key)
   if seed==7:
    need(key==identity[0] and all(x['record']['method_binding_sha256']==identity[1] for x in results),'Seed7 scope differs from the actual selected method');primary_options=options
   else:need(options==primary_options,'Replica changed flow/area/estimator/confidence/calibration options instead of reproducing primary')
   direct_roles,_=used_roles(profile,key)
   expected_models,flow_needed=dependency_closure(profile,key,project,held)
   partition=sorted((node['task'],tuple(node['roles']),tuple(node['training_roles'])) for node in expected_models.values())
   if seed==7:primary_partition=partition
   else:need(partition==primary_partition,'Replica merged/split or changed the actual selected/training dependency graph')
   declared=row['components'];need(set(declared)=={'dn','vel','rg'},'Explicit used/unused DN/VEL/RG accounting required')
   taskname={'dn':'denoise','vel':'vel','rg':'regress'}
   checked_models={}
   for component,task in taskname.items():
    wanted={p:v for p,v in expected_models.items() if v['task']==task};declaration=declared[component]
    direct_use=any(v['roles'] for v in wanted.values());training_use=any(v['training_roles'] for v in wanted.values())
    need(declaration.get('used') is direct_use and declaration.get('training_required',False) is training_use,'Direct-Q use and training-only dependency accounting differ')
    if not wanted:
     need(declaration.get('used')is False and not declaration.get('models') and isinstance(declaration.get('reason'),str) and len(declaration['reason'].strip())>=30,'Unused selected-Q component needs a concrete reason, never a claim of zero NN calls');continue
    need(len(declaration.get('models',[]))==len(wanted),'Missing actual direct or training-only component')
    for modelref in declaration['models']:
     path=check(modelref['checkpoint'],project,held);rel=modelref['checkpoint']['path']
     need(rel in wanted and rel not in checked_models and sorted(modelref.get('roles',[]))==wanted[rel]['roles'] and sorted(modelref.get('training_roles',[]))==wanted[rel]['training_roles'],'A declared model does not match the actual direct/training dependency closure')
     ck,evidence=_strict_model(path,project);hold_files(evidence['held_files'],project,held);p=read(path.parent/'train.provenance.json')
     need(p['effective_protocol']['seed']==seed and p['task']==task and p['protocol_uid']==uid and p['branch']==profile['input_pipeline']['mode'] and p['pipeline_profile']==profile['input_pipeline'],'Cross-seed/domain/oracle C model')
     need(ck.get('_checkpoint_sha256')==modelref['checkpoint']['sha256'] and ck.get('pipeline_profile_sha256')==profile['input_pipeline_profile_sha256'],'Used completed weight/profile differs')
     own=_underlying_train001(p,project,held)
     if raw_train is None:raw_train=own
     else:need(own==raw_train,'Replicas changed underlying full12 TRAIN001 bytes')
     normalized=normalized_training(p)
     for role in [*wanted[rel]['roles'],*wanted[rel]['training_roles']]:
      if seed==7:templates[role]=normalized
      else:need(templates.get(role)==normalized,'Replica changed recipe/cohort/domain/init/architecture/hyperparameters/declared budget')
     need(p['calibration_cache']['input'].get('role')=='cal' and p['calibration_cache']['input'].get('name')=='les_cal_rb' and p['calibration_cache'].get('samples')==300,'C checkpoint selection requires its own full CAL_RB300 cache')
     need(all(r['input'].get('role')=='train' for r in p['training_caches']),'C input cache cannot use validation/calibration as training')
     for ref in [*p['training_caches'],p['calibration_cache']]:
      manifest,input_profile=_cache(ref,p['branch'],project,held)
      need(input_profile==profile['input_pipeline'] and input_profile['detector']['seal']==seals[seed] and input_profile['diagnostic_only']is False,'Cross-seed/oracle training or CAL G cache')
     job=_event_job(p,seed,seals[seed],request['selection_lock'],publication,events,project,context=request,held=held)
     checked_models[rel]={'task':task,'checkpoint':modelref['checkpoint'],'roles':wanted[rel]['roles'],'training_roles':wanted[rel]['training_roles'],'used_for_selected_Q':bool(wanted[rel]['roles']),'required_for_training_lineage':bool(wanted[rel]['training_roles']),'dependencies':p.get('dependencies',{}),'job':job}
     old=all_used.get(rel);need(old is None or old==seed,'A trained model was shared across reproduction seeds');all_used[rel]=seed
   for rel,model in checked_models.items():
    for dependency in model['dependencies'].values():
     target=dependency['path'];need(target in checked_models and checked_models[target]['task']==dependency['task'],'VEL/RG uses a hidden/shared/mismatched DN/VEL dependency')
     need(dependency['record']['sha256']==checked_models[target]['checkpoint']['sha256'],'Dependency checkpoint differs from the actual same-seed model')
    if model['task']=='regress':need(any(d['task']=='vel' for d in model['dependencies'].values()),'RG needs its actual same-seed observed VEL dependency')
   bank=None
   if key.endswith('_cal'):
    import les_pipeline as pipeline
    value=pipeline.load_bank(digest(profile),project);need(value is not None,'Each seed needs its own full-CAL coefficient bank')
    bank=reference(pipeline.bank_path(digest(profile),project),project);check(bank,project,held)
    need(row.get('calibration_bank')==bank,'Replica reused another seed calibration bank')
   else:need(row.get('calibration_bank') is None,'Uncorrected method must not hide a scalar fit')
   flow=_flow_provider(profile,flow_needed,seed,project,held,context=request,publication=publication,sealref=seals[seed],events=events)
   if seed==7:external=flow
   elif flow.get('fixed_external_provider'):need(flow==external,'Fixed legacy tracking/source changed across seeds')
   elif flow.get('training_domain')=='les_weak_forward_flow':
    need(external.get('training_domain')=='les_weak_forward_flow' and flow['normalized_training']==external['normalized_training'],
         'D replica changed the actual primary CAL-only weak-forward recipe/source/cohort/initializer')
   if flow.get('training_domain')=='les_weak_forward_flow':
    rel=flow['checkpoint']['path'];old=all_flow.get(rel);need(old is None or old==seed,'A trained D model was shared across reproduction seeds');all_flow[rel]=seed
   seed_summary.append({'seed':seed,'detector_seal':seals[seed],'components':declared,'actual_models':checked_models,'own_calibration_bank':bank,
    'result_references':row['results'],'pipeline_profile_sha256':digest(profile),'flow_provider':flow,'replica_validation_used_for_selection':False,'unused_refers_to_selected_Q_not_NN_call_count':True,
    'configured_models_not_used_by_selected_Q':{name:info for name,info in profile['models'].items() if name not in direct_roles},
    'configured_models_outside_reproduction_closure':{name:info for name,info in profile['models'].items() if info and info['path'] not in expected_models}})
  summaries.append({'primary':protocol['primary'],'roles':protocol['roles'],'logical_options':primary_options,'seeds':seed_summary})
 verify_holds(held,project)
 return {'schema':SCHEMA,'status':'complete','scope':'full_detector_and_all_selected_trained_components_7_17_27','protocol_uid':uid,
  'dependency_scope':'recursive_training_closure','causality_policy':'actual_user_preauthorization_then_primary_only_winner_lock_before_protected',
  'old_f0a_pretraining_winner_lock_claimed':False,'request':copy.deepcopy(request),'primary_selections':expected,'protocols':summaries,'holds':held,'protected_predictions_executed':False,'model_forward_calls':0,'actual_scope_verification':True}


def verify_scope(ref,project=ROOT,*,selections=None,held=None):
 current={} if held is None else held;path=check(ref,project,current);scope=read(path)
 need(scope.get('schema')==SCHEMA and scope.get('status')=='complete','Completed full-chain scope required; a three-seed union is insufficient')
 expected=build_scope(scope['request'],project,selections=selections,require_live_ledger=False);need(scope==expected,'Actual complete chain/result/protocol no longer matches its immutable scope')
 for n,v in scope['holds'].items():need(n not in current or current[n]==v,'Conflicting final chain holds');current[n]=v
 replicas=[]
 for protocol in scope['protocols']:
  for row in protocol['seeds']:
   if row['seed']==7:continue
   first=row['result_references'][0]
   for role in protocol['roles']:replicas.append({'role':f"replica_{role}_seed{row['seed']}",'key':first['key'],'method_binding_sha256':first['method_binding_sha256']})
 return {'status':'complete','protocol_uid':scope['protocol_uid'],'scope':scope['scope'],'reference':ref,'checked_seeds':list(SEEDS),'protocols_checked':len(scope['protocols']),'replica_methods':replicas}


def main(argv=None):
 import argparse
 parser=argparse.ArgumentParser(description=__doc__)
 action=parser.add_mutually_exclusive_group(required=True)
 action.add_argument('--lock-request');action.add_argument('--scope-request');action.add_argument('--verify')
 parser.add_argument('--output');args=parser.parse_args(argv)
 if args.verify:value=verify_scope(reference(Path(args.verify).resolve(),ROOT),ROOT)
 else:
  need(args.output,'Actual fresh portable evidence output required')
  request=read(args.lock_request or args.scope_request)
  value=build_options_lock(request['selection_reports'],request['full_recipe_authority'],ROOT)if args.lock_request else build_scope(request,ROOT)
  output=Path(args.output);output=(output if output.is_absolute()else ROOT/output).resolve()
  need(output.is_relative_to(ROOT/'verification'),'Evidence must remain project-local and portable')
  output.parent.mkdir(parents=True,exist_ok=True)
  fd=os.open(output,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
  with os.fdopen(fd,'w')as stream:
   json.dump(value,stream,sort_keys=True,indent=1,allow_nan=False);stream.write('\n');stream.flush();os.fsync(stream.fileno())
 print(json.dumps({'status':value['status'],'protocol_uid':value['protocol_uid'],'model_forward_calls':0,'training_or_protected_inference':False}))


if __name__=='__main__':main()
