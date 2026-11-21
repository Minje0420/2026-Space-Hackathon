"""Metadata/CSV-only v4 completion audit; never opens arrays or checkpoints.

Missing future artifacts remain pending. Scientific completion and verified PC
delivery are separate. This program never updates an agent goal's status.
"""
from __future__ import annotations
import argparse,ast,csv,hashlib,json,math,statistics,struct,time
from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path,PurePosixPath

ROLES=('train','cal','val','test');FAMILIES={('fine','neutral'),('fine','convective'),('wide','neutral'),('wide','convective')}
TOL=(10,15,20,25,30,40,50);SUBSETS={'all','gsd_ge10','snr_ge4','gsd_ge10_snr_ge4'}
FORBIDDEN={'.npy','.npz','.pt','.pth','.nc','.h5','.hdf5','.tif','.tiff','.png','.jpg','.bin'}
FAMILY_NAMES={tier+'_'+stability for tier,stability in FAMILIES}
BUDGET_STOP_REASON='budget_forecast48exceeds50_after_four_families'
EXAMPLE_ARRAY_SHAPES={
 'noisy':[3,128,128],'noise_unit':[3,128,128],'clean':[3,128,128],'velocity':[2,128,128],
 'column':[128,128],'valid':[128,128],'global_velocity':[2],'transect_flux':[184],
 'transect_index':[128,128],'transect_axis':[2],'gsd_m':[],'dt_s':[2],'emission_kgph':[],
 'prepared_gate':[128,128],'prepared_detected':[],'prepared_area':[3,128,128],
 'prepared_gated':[3,128,128],'prepared_mass_general':[3,128,128],'prepared_source':[2],'prepared_gsd':[],
 'mass_emission_config_json':[],'mass_scalar_factors_json':[],
 **{f'predicted_velocity_seed{s}':[2,128,128]for s in(7,17,27)}}

def example_manifest_errors(complete,replay):
 errors=[]
 for key in('complete','as_run_capture','no_test_data','one_small_example_only','new_mass_replay_without_old_helper_weights'):
  if complete.get(key)is not True:errors.append('example completion flag absent: '+key)
 if complete.get('neural_inference_during_export')is not False or complete.get('dataset')!='tval2_n200'or complete.get('gsd_m')!=25:
  errors.append('example as-run validation identity differs')
 shapes=complete.get('array_shapes',{});dtypes=complete.get('array_dtypes',{})
 if set(shapes)!=set(EXAMPLE_ARRAY_SHAPES)or set(dtypes)!=set(EXAMPLE_ARRAY_SHAPES):errors.append('example must contain the exact complete25field shape/dtype manifest')
 for key,shape in EXAMPLE_ARRAY_SHAPES.items():
  if shapes.get(key)!=shape:errors.append('example required shape differs: '+key)
  dtype=dtypes.get(key,'')
  expected='bool'if key in('valid','prepared_area','prepared_detected')else'int16'if key=='transect_index'else'float64'if key in('prepared_source','prepared_gsd')else'float32'
  if key.startswith('mass_'):
   if not isinstance(dtype,str)or not dtype.startswith('<U'):errors.append('example JSON dtype differs: '+key)
  elif dtype!=expected:errors.append('example dtype differs: '+key)
 if not(replay.get('passed')is True and replay.get('method_rows')==9 and replay.get('all7_flags_and_no_output_patterns_identical')is True
  and replay.get('neural_weights_loaded_for_replay')is False and replay.get('true_arrays_used_for_mass')is False):
  errors.append('nine-path example replay proof incomplete')
 difference=replay.get('maximum_finite_relative_difference')
 if difference is not None and(not isinstance(difference,(int,float))or not math.isfinite(difference)or not 0<=difference<=1e-4):
  errors.append('example replay relative difference exceeds1e-4')
 return errors

def reduced_pool_exception(train,final,checkpoint24,checkpoint24_complete,cost_evidence=None,les_ceiling=50):
 """The authorized budget stop preserves every already accepted extra flow."""
 return(24<=train<48 and final.get('minimum48_unmet_due_to_budget')is True
  and final.get('stop_reason')in(BUDGET_STOP_REASON,'budget_forecast48exceeds55_after_four_families')
  and final.get('les_stage_complete')is True and final.get('final_train_runs')==train
  and final.get('accepted_train_runs')==train
  and float(final.get('forecast_pool_card_hours',{}).get('48',0)or 0)>les_ceiling
  and checkpoint24.get('accepted_train_runs',0)>=24
  and set((cost_evidence or checkpoint24).get('forecast_observed_families',[]))==FAMILY_NAMES
  and checkpoint24_complete.get('status')=='complete'
  and checkpoint24_complete.get('new_train_flow_runs')==24)

def actual_training_step(rows,seed):
 return max([r.get('step',0)for r in rows if r.get('seed')==seed
  and all(isinstance(r.get(k),(int,float))and math.isfinite(r[k])for k in('loss','grad_norm'))]or[0])

def audit_batch_draws(root,folder,complete,config,source_roles):
 """Stream observed metadata; retain only offsets for exact resume comparisons."""
 result={'passed':False,'errors':[],'rows_read':0,'unique_optimizer_steps':0,'exact_resume_duplicate_rows':0,
  'attempts':0,'samples':0,'target_draw_samples':0,'Q100_200_samples':0,'source_run_ids':[],
  'spacing_seconds_histogram':{},'gsd_m_histogram':{},'payloads_hashes_or_neural_calls':False}
 def require(value,message):
  if not value:raise ValueError(message)
 def finite(value):return type(value)in(int,float)and math.isfinite(value)
 offsets={};sources=set();spacings=Counter();gsds=Counter();attempt=None;seen_attempts=set();next_step=1
 try:
  total=complete.get('optimizer_steps');args=config.get('arguments',{});batch=args.get('batch_size')
  require(type(total)is int and total>0 and args.get('steps')==total,'completed/configured optimizer steps differ')
  require(type(batch)is int and batch>0,'configured batch size is invalid')
  configured=config.get('train_source_run_ids',[])
  require(type(configured)is list and bool(configured)and len(configured)==len(set(configured))and all(source_roles.get(x)=='train'for x in configured),'configured source pool is not unique train-only IDs')
  require(complete.get('training_source_run_ids')==configured,'COMPLETE/configured source order differs')
  path=inside(root,complete.get('batch_draws_file',''))
  require(path==Path(folder).resolve()/'BATCH_DRAWS.jsonl'and path.suffix.lower()=='.jsonl'and path.is_file(),'own BATCH_DRAWS.jsonl link is missing or differs')
  require(complete.get('batch_draws_recording')=='observed_batch_metadata','final draw evidence must be observed, never reconstructed')
  result.update(file=str(path.relative_to(Path(root).resolve())),configured_source_count=len(configured),expected_optimizer_steps=total,batch_size=batch)
  fields=('frame_indices','dt1_s','dt2_s','gsd_m','target_draw','emission_kgph')
  physical=('source_run_id','sample_count','target_draw_count','low_emission_count_100_200',*fields)
  with path.open(encoding='utf-8-sig')as stream,path.open(encoding='utf-8-sig')as prior:
   while True:
    offset=stream.tell();line=stream.readline()
    if not line:break
    result['rows_read']+=1;require(bool(line.strip()),'blank draw row')
    row=json.loads(line);step=row.get('step');resume=row.get('resume_from_optimizer_step');stamp=row.get('attempt_started_unix')
    require(row.get('schema')=='plume_wind_training_batch_draws_v1'and row.get('recording')=='observed_batch_metadata','draw row is not observed metadata')
    require(type(step)is int and 1<=step<=total,'draw optimizer step outside completed run')
    require(type(resume)is int and 0<=resume<total and finite(stamp)and stamp>0,'invalid observed attempt/resume metadata')
    key=(stamp,resume)
    if key!=attempt:
     require(key not in seen_attempts and resume<=len(offsets),'resume attempt repeats or starts beyond recorded coverage')
     seen_attempts.add(key);attempt=key;next_step=resume+1
    require(step==next_step,'optimizer steps are not contiguous inside an attempt');next_step+=1
    require(row.get('source_run_id')in configured,'draw source is outside configured train pool')
    require(type(row.get('sample_count'))is int and row['sample_count']==batch,'draw sample count differs from configured batch')
    require(all(type(row.get(k))is list and len(row[k])==batch for k in fields),'per-sample metadata lengths differ')
    flags=row['target_draw'];q=row['emission_kgph']
    require(all(type(x)is bool for x in flags)and type(row.get('target_draw_count'))is int and row['target_draw_count']==sum(flags)>=math.ceil(batch/3),'target-draw count or minimum fraction differs')
    require(all(finite(x)and 50<=x<=3000 for x in q)and all(not flag or 100<=value<=200 for flag,value in zip(flags,q)),'emission draw range or target Q100..200 differs')
    low=sum(100<=x<=200 for x in q)
    require(type(row.get('low_emission_count_100_200'))is int and row['low_emission_count_100_200']==low,'Q100..200 count differs')
    for i in range(batch):
     frames=row['frame_indices'][i];dt1=row['dt1_s'][i];dt2=row['dt2_s'][i];gsd=row['gsd_m'][i]
     require(type(frames)is list and len(frames)==3 and all(type(x)is int and x>=0 for x in frames),'stored frame indices invalid')
     require(all(finite(x)and 2<=x<=40 and x%2==0 for x in(dt1,dt2)),'training spacing is not even seconds in2..40')
     require(dt1==2*(frames[1]-frames[0])and dt2==2*(frames[2]-frames[1]),'frame indices and spacing differ')
     require(finite(gsd)and gsd in(2.5,5.,10.,25.,32.5),'unapproved training GSD')
    if step in offsets:
     prior.seek(offsets[step]);original=json.loads(prior.readline())
     require(all(row[k]==original[k]for k in physical),'resume repeats different physical draws')
     result['exact_resume_duplicate_rows']+=1
    else:
     require(step==len(offsets)+1,'complete optimizer-step coverage has a gap')
     offsets[step]=offset;sources.add(row['source_run_id']);result['samples']+=batch
     result['target_draw_samples']+=sum(flags);result['Q100_200_samples']+=low
     spacings.update(str(int(x))for x in row['dt1_s']+row['dt2_s']);gsds.update(str(float(x))for x in row['gsd_m'])
   require(len(offsets)==total and next_step==total+1,'completed draw coverage is incomplete')
   require(attempt==(complete.get('batch_draws_attempt_started_unix'),complete.get('batch_draws_resume_from_step')),'COMPLETE does not bind the final observed attempt')
  result['passed']=True
 except Exception as exc:result['errors'].append(str(exc))
 result.update(unique_optimizer_steps=len(offsets),attempts=len(seen_attempts),source_run_ids=sorted(sources),
  spacing_seconds_histogram=dict(spacings),gsd_m_histogram=dict(gsds),target_draw_fraction=result['target_draw_samples']/result['samples']if result['samples']else None)
 return result

def batch_draws_self_test():
 """CPU metadata fixtures: valid resume repeats and rejected evidence defects."""
 import copy,tempfile
 base=Path(__file__).resolve().parent
 with tempfile.TemporaryDirectory(prefix='v4_draw_audit_',dir=base)as temporary:
  assert Path(temporary).resolve().parent==base
  root=Path(temporary);folder=root/'model/final/seed7';folder.mkdir(parents=True);path=folder/'BATCH_DRAWS.jsonl'
  config={'arguments':{'batch_size':5,'steps':3},'train_source_run_ids':['train_a']}
  complete={'optimizer_steps':3,'training_source_run_ids':['train_a'],'batch_draws_file':'model/final/seed7/BATCH_DRAWS.jsonl','batch_draws_recording':'observed_batch_metadata'}
  def draw(step,stamp=100.,resume=0):
   dt1=[2.,4.,6.,8.,40.];dt2=list(reversed(dt1))
   return{'schema':'plume_wind_training_batch_draws_v1','recording':'observed_batch_metadata','step':step,'source_run_id':'train_a','sample_count':5,
    'target_draw_count':2,'low_emission_count_100_200':2,'target_draw':[True,True,False,False,False],'emission_kgph':[150.,170.,50.,1000.,3000.],
    'frame_indices':[[10*step+i,10*step+i+int(a/2),10*step+i+int((a+b)/2)]for i,(a,b)in enumerate(zip(dt1,dt2))],
    'dt1_s':dt1,'dt2_s':dt2,'gsd_m':[2.5,5.,10.,25.,32.5],'attempt_started_unix':stamp,'resume_from_optimizer_step':resume}
  def check(rows):
   path.write_text(''.join(json.dumps(x)+'\n'for x in rows),encoding='utf-8')
   bound={**complete,'batch_draws_attempt_started_unix':rows[-1]['attempt_started_unix'],'batch_draws_resume_from_step':rows[-1]['resume_from_optimizer_step']}
   return audit_batch_draws(root,folder,bound,config,{'train_a':'train','val_a':'val'})
  plain=[draw(1),draw(2),draw(3)];valid=check(plain)
  assert valid['passed']and valid['samples']==15 and valid['unique_optimizer_steps']==3 and valid['target_draw_samples']==6 and len(valid['gsd_m_histogram'])==5
  resumed=[draw(1),draw(2),draw(2,101.,1),draw(3,101.,1)];valid=check(resumed)
  assert valid['passed']and valid['exact_resume_duplicate_rows']==1 and valid['attempts']==2 and valid['samples']==15
  for field,value in [('recording','reconstructed_seed7_frozen_pool_metadata'),('sample_count',4),('source_run_id','val_a'),('target_draw_count',1),
                      ('dt1_s',[3.,4.,6.,8.,40.]),('gsd_m',[7.5,5.,10.,25.,32.5]),('emission_kgph',[300.,170.,50.,1000.,3000.]),
                      ('frame_indices',[[1,2]]*5),('target_draw',[False]*5)]:
   invalid=copy.deepcopy(plain);invalid[0][field]=value;assert not check(invalid)['passed'],field
  assert not check([plain[0],plain[2]])['passed']
  assert not check(plain[:-1])['passed']
  invalid=copy.deepcopy(resumed);invalid[2]['emission_kgph'][3]=900.;assert not check(invalid)['passed']
  invalid=copy.deepcopy(resumed);invalid[2]['attempt_started_unix']=100.;invalid[2]['resume_from_optimizer_step']=0;assert not check(invalid)['passed']

def return_ready_binding_errors(proof,ready):
 """Bind PC assertions to the exact server package receipt, without binary IO."""
 errors=[]
 if ready.get('ready')is not True:errors.append('server FINAL_RETURN_READY is absent or not ready')
 if not ready.get('scientific_audit_sha256')or proof.get('scientific_audit_sha256')!=ready.get('scientific_audit_sha256'):
  errors.append('scientific audit SHA differs from server package receipt')
 archive=ready.get('archive',{});verified_archive=proof.get('archive',{})
 for key in('path','sha256','bytes'):
  if archive.get(key)is None or verified_archive.get(key)!=archive.get(key):errors.append('archive '+key+' differs from server package receipt')
 count=ready.get('files')
 if type(count)is not int or count<=0 or type(proof.get('files_verified'))is not int or proof.get('files_verified')!=count:
  errors.append('verified member count differs from server package receipt')
 example=ready.get('small_example',{});verified_example=proof.get('small_example',{})
 for key in('path','complete','gsd_m'):
  if example.get(key)is None or verified_example.get(key)!=example.get(key):errors.append('small example '+key+' differs from server package receipt')
 return errors

def native_shadow_provenance_errors(info,flow):
 """Only the declared dual-output observer is checked; stock is not universal."""
 shadow=info.get('native_diagnostic_shadow',{})
 if shadow.get('enabled')is not True:return[]
 errors=[];provenance=info.get('solver_provenance',{})
 if not(shadow.get('workflow')=='one_future_train_full_store_dual_output'and shadow.get('case_id')==flow
  and shadow.get('role')==info.get('role')=='train'and shadow.get('required_samples')==601):errors.append('declared shadow identity/workflow differs')
 for field,expected in(('all_raw_dumps_retained',True),('raw_suppression',False),('full_physics_gates_unchanged',True),('legacy_converter_is_publisher',True)):
  if shadow.get(field)is not expected:errors.append('declared dual-output flag differs: '+field)
 for actual,declared in(('solver_executable_path','store_binary'),('solver_executable_sha256','store_binary_sha256'),
  ('other_phase_solver_executable_path','stock_other_phase_binary'),('other_phase_solver_executable_sha256','stock_other_phase_binary_sha256'),
  ('conversion_source_sha256','converter_source_sha256')):
  if not shadow.get(declared)or provenance.get(actual)!=shadow.get(declared):errors.append('mixed-phase provenance differs: '+actual)
 if shadow.get('converter_sha256')!=shadow.get('converter_source_sha256'):errors.append('declared converter bindings differ')
 if provenance.get('completed')is not True or provenance.get('turbulence_resolving')is not True:errors.append('completed physical solver provenance absent')
 backend=str(info.get('integration_backend','')).lower()
 if'torch'not in backend or'cuda'not in backend:errors.append('dual-output accepted arrays must identify original Torch CUDA publisher')
 return errors

def native_shadow_provenance_self_test():
 shadow={'enabled':True,'workflow':'one_future_train_full_store_dual_output','case_id':'fake_train','role':'train','required_samples':601,
  'all_raw_dumps_retained':True,'raw_suppression':False,'full_physics_gates_unchanged':True,'legacy_converter_is_publisher':True,
  'store_binary':'/own/observer','store_binary_sha256':'b'*64,'stock_other_phase_binary':'/own/stock','stock_other_phase_binary_sha256':'a'*64,
  'converter_sha256':'c'*64,'converter_source_sha256':'c'*64}
 provenance={'completed':True,'turbulence_resolving':True,'solver_executable_path':'/own/observer','solver_executable_sha256':'b'*64,
  'other_phase_solver_executable_path':'/own/stock','other_phase_solver_executable_sha256':'a'*64,'conversion_source_sha256':'c'*64}
 info={'role':'train','integration_backend':'torch CUDA float64','native_diagnostic_shadow':shadow,'solver_provenance':provenance}
 assert not native_shadow_provenance_errors({},'ordinary_no_shadow')
 assert not native_shadow_provenance_errors(info,'fake_train')
 assert native_shadow_provenance_errors({**info,'solver_provenance':{**provenance,'solver_executable_sha256':'a'*64}},'fake_train')
 assert native_shadow_provenance_errors({**info,'native_diagnostic_shadow':{**shadow,'raw_suppression':True}},'fake_train')

def native2d_provenance_errors(info,flow,authority,authority_sha256):
 """Bind native2D metadata without reopening arrays, binaries or GPU work."""
 producer=info.get('native_2d_producer',{});publication=info.get('native_2d_publication',{})
 if not producer and not publication:return[]
 errors=[];provenance=info.get('solver_provenance',{});workflow=producer.get('workflow')
 expected_publisher={'one_future_train_native2d_trial_v1':'native_2d_reader_v2','future_native2d_v1':'native_2d_reader_v3'}.get(workflow)
 if not expected_publisher or producer.get('publisher')!=expected_publisher:errors.append('unrecognized native2D workflow/publisher')
 if info.get('native_diagnostic_shadow',{}).get('enabled')is True:errors.append('native2D publisher cannot also declare diagnostic Torch shadow')
 if not authority or authority.get('enabled')is not True or authority.get('workflow')!=workflow or authority.get('publisher')!=expected_publisher:
  errors.append('native2D authority receipt absent or differs')
 if workflow=='one_future_train_native2d_trial_v1':
  if producer.get('case_id')!=flow or authority.get('case_id')!=flow or info.get('role')!='train':errors.append('one-case native2D trial identity differs')
  if producer.get('allowlist_sha256')!=authority_sha256:errors.append('native2D trial allowlist binding differs')
 elif workflow=='future_native2d_v1':
  if flow not in authority.get('allowed_case_ids',[])or flow in authority.get('excluded_existing_case_ids',[]):errors.append('native2D case is not in future-only admission list')
  if producer.get('case_id')!=flow or producer.get('role')!=info.get('role')or info.get('role')not in authority.get('allowed_roles',[]):errors.append('native2D future case/role declaration differs')
  if not producer.get('case_plan_sha256')or producer.get('case_plan_sha256')!=authority.get('allowed_case_plan_sha256',{}).get(flow):errors.append('native2D future case-plan authority differs')
  if not producer.get('launcher_source_sha256')or producer.get('launcher_source_sha256')!=authority.get('future_launcher_sha256'):errors.append('native2D future launcher source binding differs')
  activation=authority.get('activation_unix');started=producer.get('launcher_started_unix')
  if type(activation)not in(int,float)or type(started)not in(int,float)or not math.isfinite(activation)or not math.isfinite(started)or started<activation:
   errors.append('native2D launcher did not start after adoption cutoff')
  if producer.get('adoption_sha256')!=authority_sha256 or not str(producer.get('adoption_path','')).endswith('/les/native_diag_prototype/native2d_future_v1/ADOPTION.json'):
   errors.append('native2D future adoption binding differs')
 for field in('store_binary','store_binary_sha256','reader_path','reader_source_sha256','stock_other_phase_binary','stock_other_phase_binary_sha256',
              'qualified_reader_reference_sha256','observer_diagnostic_source_sha256','native_source_files','mode','required_samples','required_direct_native_path_per_tracer','native_path_tolerance'):
  if producer.get(field)is None or producer.get(field)!=authority.get(field):errors.append('native2D authority field differs: '+field)
 if producer.get('mode')!='2d_keep_pack_suppress_3d_payload_v1'or producer.get('required_samples')!=601 or producer.get('required_direct_native_path_per_tracer')!=601 or producer.get('native_path_tolerance')!=5e-5:
  errors.append('native2D required output/checking contract differs')
 for actual,declared in(('solver_executable_path','store_binary'),('solver_executable_sha256','store_binary_sha256'),
  ('other_phase_solver_executable_path','stock_other_phase_binary'),('other_phase_solver_executable_sha256','stock_other_phase_binary_sha256'),('conversion_source_sha256','reader_source_sha256')):
  if not producer.get(declared)or provenance.get(actual)!=producer.get(declared):errors.append('native2D solver/reader provenance differs: '+actual)
 if provenance.get('completed')is not True or provenance.get('turbulence_resolving')is not True:errors.append('completed native2D solver provenance absent')
 if'native cuda'not in str(info.get('integration_backend','')).lower():errors.append('native2D accepted arrays must identify native CUDA publisher')
 expected={'publisher':expected_publisher,'mode':'live_native_path_fd_fstat','producer_mode':producer.get('mode'),
  'CPU_only_export':True,'CUDA_initialized':False,'reintegrated_or_resampled':False,'native_path_check_source':'direct_live_FD_fstat',
  'producer_binary_sha256':producer.get('store_binary_sha256'),'producer_observer_source_sha256':producer.get('observer_diagnostic_source_sha256'),
  'reader_reference_sha256':producer.get('qualified_reader_reference_sha256'),'direct_native_path_samples_per_tracer':{s:601 for s in('s1','s2','s3')},
  'guard_zero_frames':601,'expected_samples':601}
 for field,value in expected.items():
  if publication.get(field)!=value:errors.append('native2D publication certificate differs: '+field)
 if info.get('stored_end_s')not in publication.get('native_restart_marked_stamps',[]):errors.append('native2D final full restart certificate absent')
 for key in('maximum_peak_normalized_abs_error','maximum_relative_l1_error'):
  value=info.get('native_column_agreement',{}).get(key)
  if type(value)not in(int,float)or not math.isfinite(value)or not 0<=value<=5e-5:errors.append('native2D native_path agreement exceeds tolerance: '+key)
 return errors

def verified_external55_case_plans(root,sources):
 """Recognize only the approved, actually completed new-wind validation case.

 The original campaign, replacement history, role/QA and budget gates remain
 authoritative. Only JSON/source metadata is opened, never arrays or weights.
 """
 case='les_val_wide_convective_w4p600001_s271111610_newwind1'
 plan_sha='4ca3709983914346a121049427aa0797f181d71c07556aada6a93dbde58efab7'
 proposal_sha='eeb663921d65c26fceadd32d7d9beaa8b207be6fcc83976ffcd335d315c586a1'
 old_sha='9b4daed8f0a87582ef6f0d0bb60c69cb9df72368b1a8317c41752cedec93f637'
 base='control/external_val_newwind/'
 groups=defaultdict(list)
 for row in sources:
  if row.get('origin')=='v4'and row.get('accepted')is True:groups[row.get('flow_run_id')].append(row)
 rows=groups.get(case,[])
 if not rows:return {},{}
 def require(value,message):
  if not value:raise ValueError('External55 validation provenance: '+message)
 def document(relative):
  value=read(inside(root,relative),None)
  require(isinstance(value,dict),'required JSON object absent: '+relative)
  return value
 def binding(relative):return metadata_sha(inside(root,relative))
 def finite(value):return type(value)in(int,float)and math.isfinite(value)
 registry=document('les/EXTERNAL_REPLACEMENTS_20261117.json')
 registered=[row for row in registry.get('runs',[])if row.get('run_id')==case]
 require(registry.get('schema')=='v4_external_independent_replacements_v1'and len(registered)==1,'registry case must appear exactly once')
 registered=registered[0]
 relative='simulator_cases/'+case
 require(registered.get('case')==relative and registered.get('plan_sha256')==plan_sha
  and registered.get('root_approved_proposal_sha256')==proposal_sha,'registry plan/proposal binding differs')
 plan=document(relative+'/case.plan.json')
 require(binding(relative+'/case.plan.json')==plan_sha,'approved immutable case-plan SHA differs')
 expected={'run_id':case,'flow_run_id':case,'role':'val','tier':'wide','stability':'convective','seed':271111610,'wind_forcing_mps':4.600001}
 require(all(plan.get(key)==value for key,value in expected.items()),'case identity/role/recipe differs')
 require(all(registered.get(key)==value for key,value in expected.items()if key!='flow_run_id'),'registry identity/role/recipe differs')
 require(plan.get('tracer_count')==3 and plan.get('stored_samples')==601 and plan.get('dt_out_s')==2
  and {r.get('tracer_id')for r in plan.get('tracers',[])}=={'s1','s2','s3'},'unchanged three-tracer601-frame recipe required')
 proposal=document(base+'PROPOSAL_APPROVED.json')
 require(binding(base+'PROPOSAL_APPROVED.json')==proposal_sha,'approved proposal SHA differs')
 recipe=proposal.get('new_recipe',{})
 require(recipe.get('case_id')==case and all(recipe.get(k)==expected[k]for k in('seed','wind_forcing_mps','role','tier','stability')),'approved proposal identity differs')
 admission=document(base+'EXTERNAL55_ADMISSION.json')
 require(admission.get('schema')=='v4_new_external55_case_admission_v1'and admission.get('root_approved')is True
  and admission.get('new_case_id')==case and admission.get('case_plan_sha256')==plan_sha
  and admission.get('proposal_sha256')==proposal_sha and admission.get('existing_case_restart')is False,'admission identity/approval differs')
 require(admission.get('LES_ceiling_card_hours')==55 and admission.get('total_ceiling_card_hours')==80
  and admission.get('LES_rate_bound')==2 and admission.get('total_rate_bound')==2
  and admission.get('max_hours_formula')=='min((55-L-0.2)/2,(80-T-0.2)/2)'
  and admission.get('verified_legacy49_8_stop_allowance')is None,'55/80 two-card guard contract differs')
 L=admission.get('admission_LES_card_hours');T=admission.get('admission_total_card_hours');hours=admission.get('max_hours')
 require(all(finite(v)for v in(L,T,hours))and 0<=L<=T<80 and hours>0
  and hours<=min((55-L-.2)/2,(80-T-.2)/2)+1e-9,'admission duration exceeds authorized guarded budget')
 deployed=document(base+'SOURCE_DEPLOYED.json')
 expected_sources={'les/run_case_external55.py':'6435aaa2fe82b98bcaec1519e25635ad4306a83dc844cc806fa853f7ab447fb7',
  'les/external55_budget_guard.py':'71c49a5bc6bb751bf5868396369e280a55bb13c485f982738c21ad0076ba1a7e'}
 source_records=deployed.get('files',[])
 require(len(source_records)==2 and {r.get('path'):r.get('sha256')for r in source_records}==expected_sources,'deployed external55 source receipt differs')
 require(all(binding(path)==sha for path,sha in expected_sources.items()),'external55 source SHA differs')
 require(deployed.get('no_old_program_or_ADOPTION_modified')is True
  and deployed.get('canonical_run_case_unchanged_sha256')=='d21bbda832009698930fb96f9e5cbaa5a6adac7cba340d653bc445da6fcb169e'
  and deployed.get('qualifications',{}).get('passed')is True
  and deployed.get('native_boundary_qualification',{}).get('passed')is True,'source/no-old-restart qualifications absent')
 final=document('les/FINAL_RUN_COUNT.json')
 closure_path='les/SUPPLEMENTAL_COMPLETION_20261117_VAL_NEWWIND.json'
 closure=document(closure_path)
 require(final.get('schema')=='v4_supplemental_final_run_count_v1'and final.get('les_stage_complete')is True
  and final.get('supplemental_closure')==closure_path and final.get('supplemental_closure_sha256')==binding(closure_path),'canonical supplemental closure binding differs')
 require(closure.get('schema')=='v4_supplemental_LES_completion_v1'and closure.get('all_physical_QA_accepted')is True
  and closure.get('old_campaign_naturally_terminal')is True and closure.get('no_old_program_restart_or_signal')is True,'completion event provenance absent')
 original_path=base+'ORIGINAL_CAMPAIGN_FINAL_RUN_COUNT.json'
 require(final.get('original_terminal_marker')==original_path and final.get('original_terminal_marker_sha256')==old_sha
  and closure.get('old_terminal_marker_sha256')==old_sha and binding(original_path)==old_sha
  and document(original_path).get('les_stage_complete')is False,'original incomplete campaign history differs')
 job=document(relative+'/v4_job/status.json');accepted=document(relative+'/v4_job/ACCEPTED.json')
 qa_path='les_runs/'+case+'/les_check.json';qa=document(qa_path)
 require(job.get('status')=='complete','external case has no successful terminal status')
 ids={case+'_'+tracer for tracer in('s1','s2','s3')}
 require(len(rows)==3 and {r.get('run_id')for r in rows}==ids and {r.get('tracer_id')for r in rows}=={'s1','s2','s3'}
  and all(r.get('role')=='val'and r.get('path')=='les_runs/'+case+'/'+r['tracer_id']and r.get('frames')==601 for r in rows),'actual accepted catalog identity/three tracers differs')
 require(accepted.get('run_id')==case and len(accepted.get('entries',[]))==3
  and {r['run_id']:r for r in accepted['entries']}=={r['run_id']:r for r in rows},'ACCEPTED publication differs from actual catalog')
 qrows=qa.get('runs',[])
 require(qa.get('all_pass')is True and len(qrows)==3 and {r.get('run_id')for r in qrows}==ids
  and all(r.get('pass')is True and r.get('role')=='val'for r in qrows),'all three original physical QA passes required')
 actual_binding={'job_sha256':binding(relative+'/v4_job/status.json'),'qa_sha256':binding(qa_path),
  'accepted_sha256':binding(relative+'/v4_job/ACCEPTED.json'),'case_plan_sha256':plan_sha}
 require(closure.get('external_case')==actual_binding,'supplemental job/QA/ACCEPTED/plan SHA binding differs')
 flow_qa=closure.get('accepted_flow_QA',{}).get(case,{})
 require(flow_qa=={'role':'val','plan_sha256':plan_sha,'job_sha256':actual_binding['job_sha256'],
  'QA_sha256':actual_binding['qa_sha256'],'three_tracers_passed':True},'supplemental accepted-flow QA binding differs')
 actual_counts={role:sum(bool(group)and group[0].get('role')==role for group in groups.values())for role in ROLES}
 require(actual_counts=={'train':25,'cal':6,'val':12,'test':6}and closure.get('actual_counts')==actual_counts
  and final.get('accepted_counts')==actual_counts and final.get('final_train_runs')==final.get('accepted_train_runs')==25
  and final.get('selected_training_pool_runs')==24 and final.get('selected_training_pool_tracers')==72,'collected counts/frozen24 training distinction differs')
 require(closure.get('manifest_sha256')==binding('data/LES_SOURCES.json'),'standard catalog changed after closure')
 require(finite(closure.get('actual_LES_card_hours'))and closure['actual_LES_card_hours']<=55
  and finite(closure.get('actual_total_card_hours'))and closure['actual_total_card_hours']<=80,'completion exceeds55/80 budget')
 return {case:{**plan,'case':relative}},{'case':case,'case_plan_sha256':plan_sha,'proposal_sha256':proposal_sha,
  'supplemental_closure':closure_path,'supplemental_closure_sha256':binding(closure_path),
  'registry':'les/EXTERNAL_REPLACEMENTS_20261117.json','actual_counts':actual_counts,
  'original_campaign_and_failed_histories_unchanged':True,'arrays_or_weights_opened_or_rehashed':False}


def inside(root,relative):
 p=(Path(root)/relative).resolve()
 if not p.is_relative_to(Path(root).resolve()):raise ValueError('Audit path escapes own v4 root')
 return p
def read(path,default=None):
 p=Path(path)
 if p.suffix.lower()in FORBIDDEN:raise ValueError('Audit never opens image/LES/checkpoint arrays: '+str(p))
 return json.loads(p.read_text(encoding='utf-8-sig'))if p.is_file()else default
def lines(path):
 p=Path(path)
 if not p.is_file():return[]
 out=[]
 for line in p.read_text(encoding='utf-8-sig').splitlines():
  if line.strip():out.append(json.loads(line))
 return out
def atomic(path,value):
 p=Path(path);p.parent.mkdir(parents=True,exist_ok=True);q=p.with_name(p.name+'.pending')
 q.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8');q.replace(p)
def metadata_sha(path):
 p=Path(path)
 if p.suffix.lower()not in{'.py','.json','.jsonl','.txt','.md','.csv'}:raise ValueError('Only metadata/source files may be hashed by audit')
 return hashlib.sha256(p.read_bytes()).hexdigest()

def example_metadata_status(root):
 """Inspect only JSON/CSV and stat bindings, never the example/cache NPZ body."""
 root=Path(root);complete=read(inside(root,'example/COMPLETE.json'),{})
 if not complete:return{'complete':False,'errors':['example/COMPLETE.json missing'],'no_NPZ_payload_read':True}
 replay=read(inside(root,'example/MASS_REPLAY_VERIFIED.json'),{});errors=example_manifest_errors(complete,replay)
 relative='example/complete_25m_example.npz';binding=complete.get('files',{}).get(relative,{})
 try:
  folder=inside(root,'example');archives=sorted(str(p.relative_to(root))for p in folder.iterdir()if p.is_file()and p.suffix.lower()in('.npz','.npy'))
  path=inside(root,relative);size=path.stat().st_size
  if archives!=[relative]or not 0<size<=10*1024**2:errors.append('example must contain exactly one NPZ at most10MiB')
  sha=binding.get('sha256','')
  if binding.get('bytes')!=size or not isinstance(sha,str)or len(sha)!=64 or any(x not in'0123456789abcdef'for x in sha.lower()):errors.append('example NPZ source hash/size binding absent')
  if complete.get('array_archive')!={'path':relative,**binding}:errors.append('example array archive binding differs')
  required={relative,'example/metadata.json','example/predictions.csv','example/replay_mass_paths.py','example/README_KO.txt','example/replayed_mass_paths.csv','example/MASS_REPLAY_VERIFIED.json'}
  if not required<=set(complete.get('files',{})):errors.append('example portable source/text member absent')
  for member in required:
   record=complete.get('files',{}).get(member,{})
   if inside(root,member).stat().st_size!=record.get('bytes'):errors.append('example member stat binding differs: '+member)
  meta=read(inside(root,'example/metadata.json'),{});source=complete.get('source_capture',{});capture=read(inside(root,'example_preparation/CAPTURE.json'),{})
  if not(meta.get('set')=='tval2_n200'and meta.get('index')==complete.get('index')and meta.get('source_role')=='val'and meta.get('metadata',{}).get('gsd_m')==25):errors.append('example metadata validation identity differs')
  sourcepath='example_preparation/tval2_n200_first25m.npz'
  if source.get('path')!=sourcepath or source.get('bytes')!=inside(root,sourcepath).stat().st_size:errors.append('as-run cache stat binding differs')
  index=complete.get('index',-1)
  if not(type(index)is int and index>=0 and capture.get('complete')is True and capture.get('dataset')=='tval2_n200'and capture.get('role')=='val'
   and capture.get('index')==index and capture.get('gsd_m')==25 and capture.get('test_data')is False and capture.get('capture')==sourcepath
   and capture.get('batch_size')==8 and capture.get('batch_begin')==index//8*8 and capture.get('batch_begin')<=index<capture.get('batch_stop',-1)<=capture.get('batch_begin')+8):errors.append('as-run cache validation/B8 identity differs')
  if any(source.get(key)!=capture.get(key)for key in('index','batch_begin','batch_stop')):errors.append('example/cache selected row binding differs')
  with inside(root,'example/replayed_mass_paths.csv').open(newline='',encoding='utf-8-sig')as stream:rows=list(csv.DictReader(stream))
  methods={f'seed{seed}_{path}'for seed in(7,17,27)for path in('blend_cal','ime_p95_cal','direct_flux')}
  if len(rows)!=9 or{row.get('method')for row in rows}!=methods or not all(row.get('all7_flags_identical')=='True'and row.get('finite_pattern_identical')=='True'for row in rows):errors.append('example replay CSV nine-path flags differ')
 except Exception as exc:errors.append('example metadata/stat contract exception: '+repr(exc))
 return{'complete':not errors,'errors':errors,'required_array_fields':len(EXAMPLE_ARRAY_SHAPES),'NPZ_binding':binding,
  'array_shapes':complete.get('array_shapes',{}),'array_dtypes':complete.get('array_dtypes',{}),'replay_rows':replay.get('method_rows'),
  'no_NPZ_payload_read':True,'completion_is_delivery_evidence_only':True}
def uuid(value,index_map=None):
 value=str(value)
 if value.isdigit():value=(index_map or{}).get(value,'unresolved-index-'+value)
 return value.removeprefix('GPU-').lower()
def merge_seconds(spans):
 merged=[]
 for start,end in sorted(spans):
  if not(math.isfinite(start)and math.isfinite(end)and end>=start):raise ValueError('Invalid GPU time interval')
  if merged and start<=merged[-1][1]:merged[-1]=(merged[-1][0],max(merged[-1][1],end))
  else:merged.append((start,end))
 return sum(b-a for a,b in merged)
def budget(events,now,index_map=None,les_ceiling=50):
 starts={};spans=defaultdict(list);stages=defaultdict(lambda:defaultdict(list));errors=[]
 for event in events:
  key=(uuid(event['device'],index_map),str(event['job_id']),int(event['pid']))
  if key[0].startswith('unresolved-index-'):errors.append('physical GPU UUID unresolved '+key[0])
  stamp=float(event['time_unix'])
  if event['event']=='start':
   if key in starts:errors.append('duplicate start '+str(key))
   starts[key]=(stamp,str(event['stage']))
  elif event['event']=='end':
   if key not in starts:errors.append('unmatched end '+str(key));continue
   begin,stage=starts.pop(key);spans[key[0]].append((begin,stamp));stages[stage][key[0]].append((begin,stamp))
 for key,(begin,stage)in starts.items():spans[key[0]].append((begin,now));stages[stage][key[0]].append((begin,now))
 total=sum(merge_seconds(x)for x in spans.values())/3600
 stage_hours={stage:sum(merge_seconds(x)for x in devices.values())/3600 for stage,devices in stages.items()}
 return{'total_card_hours':total,'stage_card_hours':stage_hours,'LES_card_hours':stage_hours.get('les',0.),
  'open_jobs':[{'physical_uuid':key[0],'job_id':key[1],'pid':key[2],'started':value[0],'stage':value[1]}for key,value in starts.items()],
  'errors':errors,'total_within80':total<=80+1e-9,'LES_within50':stage_hours.get('les',0.)<=50+1e-9,
  'authorized_LES_card_hours':les_ceiling,'LES_within_authorized_budget':stage_hours.get('les',0.)<=les_ceiling+1e-9,
  'rule':'Union per physical card across stages; stage unions overlap and must not be summed to obtain total'}

def logical_budget(events,now,index_map=None):
 mapped=[]
 for row in events:
  item=dict(row);stage=str(row['stage']);job=str(row['job_id'])
  logical='stage6d'if stage=='stage6d'or job.startswith('stage4_stage6d_true_velocity_ceiling_')else'stage1'if stage=='les'else'stage3'if stage=='train'else'stage5'if stage=='interval'or job.lower().startswith('stage5b_')else'stage4'if job.startswith('stage4_')else'stage3'if'checkpoint'in job or'pilot'in job else'stage2'
  item['stage']=logical;mapped.append(item)
 return budget(mapped,now,index_map)['stage_card_hours']

def exclude_verified_no_cuda_joins(events,proofs):
 """Remove only closed, canonical-final joins proved to have done no CUDA work."""
 excluded=set();accepted=[];rejected=[]
 for proof in proofs:
  row=proof.get('receipt',{});pid=row.get('pid');seed=row.get('seed');reason=[]
  matches=[(i,e)for i,e in enumerate(events)if e.get('pid')==pid]
  if proof.get('canonical_contract_valid')is not True:reason.append('canonical final/admission/filename contract differs')
  if type(pid)is not int or pid<=0 or seed not in(7,17,27):reason.append('join PID/seed differs')
  if row.get('CUDA_initialized')is not False or row.get('GPU_work_started')is not False or row.get('outcome')!='joined existing canonical complete':reason.append('explicit no-CUDA join evidence absent')
  start=row.get('started_unix');end=row.get('ended_unix')
  times_ok=type(start)in(int,float)and type(end)in(int,float)and math.isfinite(start)and math.isfinite(end)and end>=start
  if not times_ok:reason.append('join interval invalid')
  if len(matches)!=2 or sorted(e.get('event')for _,e in matches)!=['end','start']or any(e.get('stage')!='train'or e.get('job_id')!='final_seed'+str(seed)for _,e in matches):
   reason.append('closed original-controller final-seed ledger pair absent')
  elif times_ok:
   first=next(e['time_unix']for _,e in matches if e['event']=='start');last=next(e['time_unix']for _,e in matches if e['event']=='end')
   if not(first<=last and abs(first-start)<=120 and abs(last-end)<=120):reason.append('join/ledger launch-and-exit window differs')
   if len({str(e.get('device'))for _,e in matches})!=1:reason.append('join ledger physical card binding differs')
  if reason:rejected.append({'file':proof.get('file'),'pid':pid,'reasons':reason});continue
  excluded.update(i for i,_ in matches);accepted.append({'file':proof.get('file'),'pid':pid,'seed':seed,'started_unix':start,'ended_unix':end,'GPU_work_started':False})
 return[e for i,e in enumerate(events)if i not in excluded],{'validated_joins':accepted,'rejected_unproven_joins':rejected,'excluded_ledger_rows':len(excluded),
  'rule':'Only validated closed no-CUDA final-seed joins excluded; all raw ledger rows retained and unproven jobs fully charged'}

def external55_continuation_errors(c,e):
 """Validate the stronger external55 two-card contract from metadata only."""
 errors=[]
 def need(ok,message):
  if not ok:raise ValueError(message)
 try:
  need(c.get('schema')=='v4_effective_budget55_continuation_v1'and c.get('phase')=='external55_active','external55 activation/schema differs')
  need(c.get('effective_LES_ceiling_card_hours')==55 and c.get('total_card_hours')==80 and c.get('mandatory_test_runs')==6,'authorized55/80/test6 ceilings differ')
  old=c.get('old_campaign_identity',{})
  need(c.get('old_campaign_naturally_terminal_verified')is True and old.get('pid')==1836625 and old.get('start_ticks')=='173330446'and old.get('alive')is False,'old campaign terminal identity proof differs')
  terminal=e['original_terminal'];counts=c['actual_counts_at_admission']
  need(e['original_terminal_sha256']==c.get('original_terminal_marker_sha256')and terminal.get('stop_reason')==old.get('terminal_status'),'preserved original terminal marker binding differs')
  need(terminal.get('les_stage_complete')is False and terminal.get('missing_accepted_counts',{}).get('val')==1 and terminal.get('accepted_train_runs')==counts.get('train'),'historical missing-val terminal marker differs')
  need(counts.get('cal')==6 and counts.get('val')==11 and counts.get('test')==6 and c.get('old_campaign_canonical_FINAL_RUN_COUNT_not_modified')is True,'actual admission counts or preserved canonical terminal marker differs')
  need(c.get('no_other_live_LES_at_admission')is True and c.get('open_LES_ledger_intervals_at_boundary')==0,'no-other-LES admission boundary proof absent')
  L,T,h=(float(c[k])for k in('admission_LES_card_hours','admission_total_card_hours','max_hours'))
  bound=min((55-L-.2)/2,(80-T-.2)/2)
  need(all(math.isfinite(x)for x in(L,T,h,bound))and 0<=L<=T and 0<h<=bound+1e-9,'floored external55 duration exceeds two-card55/80 bound')
  need(c.get('LES_rate_bound')==c.get('total_rate_bound')==2 and c.get('max_hours_formula')=='min((55-L-0.2)/2,(80-T-0.2)/2)','two-physical-card rate/formula differs')
  need(math.isclose(float(c['guarded_LES_upper_bound_card_hours']),L+2*h,rel_tol=1e-11,abs_tol=1e-8)and L+2*h<=54.8+1e-8,'two-card LES upper bound differs')
  need(math.isclose(float(c['guarded_total_upper_bound_card_hours']),T+2*h,rel_tol=1e-11,abs_tol=1e-8)and T+2*h<=79.8+1e-8,'two-card total upper bound differs')
  need(c.get('guard_check_period_seconds')==.2 and c.get('elapsed_clock')=='monotonic'and'External55Guard'in c.get('guard_mechanism',''),'external55 monotonic guard mechanism differs')
  need(c.get('no_legacy_STOP_allowance')is True and c.get('verified_legacy49_8_stop_allowance')is None and c.get('legacy_STOP_file_modified_or_removed')is False,'external55 cohort cannot claim a legacy STOP exception')
  need(c.get('no_existing_process_restart_or_stop_or_duplicate')is True and c.get('no_event_ledger_accounting_offsets')is True,'existing process or raw-ledger protection differs')
  need(c.get('admission_floor_bytes')==30_000_000_000 and c.get('resume_bytes')==35_000_000_000 and c.get('stricter_case_reserve_gib')==80,'disk30/35GB and stricter80GiB protection differs')
  need(float(c['free_bytes_at_admission'])>=float(c['required_gib_at_admission'])*1024**3,'admission free space below declared required reserve')
  admission=e['admission'];proposal=e['proposal'];deployment=e['source_deployment'];qualification=e['qualification'];boundary=e['native_boundary_qualification']
  need(admission.get('schema')=='v4_new_external55_case_admission_v1'and admission.get('root_approved')is True and admission.get('existing_case_restart')is False,'explicit fresh-case admission missing')
  for key,a in(('new_case_id','new_case_id'),('new_case_plan_sha256','case_plan_sha256'),('admission_LES_card_hours','admission_LES_card_hours'),('admission_total_card_hours','admission_total_card_hours'),('max_hours','max_hours'),('LES_rate_bound','LES_rate_bound'),('total_rate_bound','total_rate_bound')):
   need(c.get(key)==admission.get(a),'fresh-case admission binding differs: '+key)
  need(admission.get('LES_ceiling_card_hours')==55 and admission.get('total_ceiling_card_hours')==80 and admission.get('verified_legacy49_8_stop_allowance')is None,'fresh-case ceilings/STOP allowance differs')
  need(e['proposal_sha256']==c.get('root_approved_proposal_sha256')==admission.get('proposal_sha256'),'root-approved source proposal binding differs')
  need(proposal.get('schema')=='v4_new_wind_validation_replacement_proposal_v1'and proposal.get('new_recipe',{}).get('case_id')==c.get('new_case_id')and proposal.get('new_recipe',{}).get('role')=='val','approved new-wind validation recipe differs')
  boundary_policy=proposal.get('launch_boundary',{});acceptance=proposal.get('unchanged_acceptance',{})
  need(boundary_policy.get('LES_ceiling_card_hours')==55 and boundary_policy.get('total_ceiling_card_hours')==80 and boundary_policy.get('do_not_signal_GPU1_training')is True and boundary_policy.get('must_not_duplicate_existing_jobs')is True,'approved launch boundary differs')
  need(acceptance.get('flux_over_emission_abs_error_max')==.15 and acceptance.get('upwind_mass_share_max')==.01 and acceptance.get('absolute_mass_drift_max')==.25 and acceptance.get('three_tracers_must_all_pass')is True and acceptance.get('MethaNet_gate_unchanged')is True and acceptance.get('stored_window_must_not_be_selected_posthoc')is True,'approved original physical-QA gates differ')
  need(e['case_plan_sha256']==c.get('new_case_plan_sha256')and e['case_plan'].get('role')=='val','new wind validation case-plan binding differs')
  need(c.get('new_case_id')not in e['native_adoption'].get('allowed_case_ids',[])and c.get('stock_native_fallback')is True,'external launcher cannot take a frozen native-adoption case')
  identity=c.get('new_identity',{});pid=c.get('new_pid')
  need(type(pid)is int and pid>0 and identity.get('pid')==pid and str(identity.get('start_ticks','')).isdigit(),'new external55 launcher identity differs')
  argv=identity.get('cmdline','').split();root=e['root_argument'];case=root+'/simulator_cases/'+c['new_case_id']
  def arg(name):return argv[argv.index(name)+1]
  need(root+'/les/run_case_external55.py'in argv and arg('--root')==root and arg('--case')==case and float(arg('--max-hours'))==h,'recorded external55 command differs')
  need(arg('--external55-authorization')==root+'/'+e['admission_relative'],'external55 admission command/path differs')
  records={r['path']:{'sha256':r['sha256'],'bytes':r['bytes']}for r in c.get('source_records',[])}
  need(set(records)=={'les/run_case_external55.py','les/external55_budget_guard.py'}and records==e['source_records'],'actual external55 source bindings differ')
  deployed_records={r['path']:{'sha256':r['sha256'],'bytes':r['bytes']}for r in deployment.get('files',[])}
  need(deployed_records==records and deployment.get('no_old_program_or_ADOPTION_modified')is True,'actual source deployment/old-program protection differs')
  need(records['les/run_case_external55.py']['sha256']==c.get('launcher_source_sha256')==qualification.get('launcher_sha256'),'launcher deployment/qualification hash binding differs')
  need(records['les/external55_budget_guard.py']['sha256']==c.get('guard_source_sha256')==boundary.get('guard_sha256'),'final external55 guard source/boundary qualification differs')
  need(e['qualified_guard_base_sha256']==qualification.get('guard_sha256'),'unchanged qualified guard base differs after removing only the native-adoption rejection block')
  need(e['canonical_source_sha256']==c.get('canonical_run_case_baseline_sha256')==deployment.get('canonical_run_case_unchanged_sha256'),'unchanged canonical launcher source differs')
  need(qualification.get('schema')=='v4_external55_fresh_launcher_qualification_v1'and qualification.get('passed')is True,'external55 base qualification absent')
  for flag in('changed_manual_stop_respected','same_bytes_new_mtime_stop_respected','STOP_GPU_total_budget_and_frozenfail_always_respected','unproven_marker_respected','unknown_future_marker_respected','positive_two_card_55_80_duration_enforced','all_original_solver_QA_bytes_preserved_after_reversing4explicit_guard_changes'):
   need(qualification.get(flag)is True,'external55 safety qualification absent: '+flag)
  need(boundary.get('schema')=='v4_external55_native_adoption_boundary_qualification_v1'and boundary.get('passed')is True,'final native-boundary qualification absent')
  for flag in('allowed_case_rejected_before_GPU','allowed_case_rejected_even_if_adoption_disabled','new_independent_case_outside_allowlist_accepted_by_guard'):
   need(boundary.get(flag)is True,'native boundary qualification absent: '+flag)
  need(boundary.get('existing_frozen_ADOPTION_or_canonical_source_modified')is False,'frozen adoption/canonical source was changed by qualification')
 except Exception as exc:errors.append(str(exc)or repr(exc))
 return errors
def utilization(samples,project_start=None):
 if len(samples)<2:return{'available':False,'sample_count':len(samples)}
 samples=sorted(samples,key=lambda x:x['time_unix']);gaps=[b['time_unix']-a['time_unix']for a,b in zip(samples,samples[1:])if b['time_unix']>a['time_unix']]
 limit=max(30.,3*statistics.median(gaps));sums=defaultdict(lambda:[0.,0.,0.])
 for left,right in zip(samples,samples[1:]):
  dt=float(right['time_unix'])-float(left['time_unix'])
  if dt<=0 or dt>limit:continue
  for gpu in left['gpus']:
   key=uuid(gpu['uuid']);value=float(gpu['utilization']);sums[key][0]+=dt;sums[key][1]+=dt*value;sums[key][2]+=dt*(value>=80)
 span=float(samples[-1]['time_unix'])-float(samples[0]['time_unix'])
 duration=float(samples[-1]['time_unix'])-float(project_start or samples[0]['time_unix'])
 return{'available':True,'sample_count':len(samples),'observation_start_unix':samples[0]['time_unix'],'observation_end_unix':samples[-1]['time_unix'],
  'maximum_included_gap_seconds':limit,'physical_cards':{key:{'time_weighted_mean_utilization_pct':x[1]/x[0],
   'fraction_observed_seconds_at_least80pct':x[2]/x[0],'observed_seconds':x[0],
   'coverage_of_observation_window':x[0]/span if span else 0.,'coverage_of_project_elapsed':x[0]/duration if duration>0 else 0.}
   for key,x in sums.items()if x[0]},'rule':'Left-sample time weighting; long missing sampling gaps are excluded, never imputed'}

class Audit:
 def __init__(self,root,partial=False):
  self.root=Path(root).resolve();self.partial=partial;self.checks=[];self.facts={};self.meta_cache={}
 def doc(self,name,default=None):return read(inside(self.root,name),default)
 def budget_authority(self):
  receipt=self.doc('control/BUDGET_AUTHORIZATION_20261117.json',{})
  if not receipt:return{'user_authorized_LES_card_hours':50,'total_card_hours':80,'authority':'original_goal'}
  if not(receipt.get('schema')=='v4_budget_authorization_v1'and receipt.get('user_authorized_LES_card_hours')==55
   and receipt.get('total_card_hours')==80 and receipt.get('mandatory_test_runs')==6):raise ValueError('LES budget authorization metadata differs')
  return receipt
 def early_training_authority(self):
  if hasattr(self,'_early_training_authority'):return self._early_training_authority
  name='model/EARLY_FINAL_TRAINING_ADMISSION.json';admission=self.doc(name,{})
  result={'enabled':admission.get('enabled')is True,'valid':False,'errors':[],'admission':admission,'path':name}
  if not result['enabled']:self._early_training_authority=result;return result
  try:
   assert admission['schema']=='v4_early_final_training_admission_v1'and admission['user_authorized']is True
   assert admission['does_not_declare_les_stage_complete']is True and admission['les_stage_complete_claim']is False
   assert admission['final_train_runs']==24 and admission['source_tracer_count']==72
   assert admission['seeds']==[7,17,27]and admission['optimizer_steps_per_seed']==24000 and admission['minimum_selectable_step']==20000
   assert admission['selection_set']=='cal2'and admission['selection_uses_emission']is False
   assert admission['training_roles']==['train']and admission['evaluation_choice_roles']==['cal']
   assert admission['allow_while_val_test_pending']is True
   for field in('train_pool','calibration_descriptor','design_choice','checkpoint24_complete'):
    assert metadata_sha(inside(self.root,admission[field]))==admission[field+'_sha256'],field+' metadata binding differs'
   pool=self.doc(admission['train_pool']);ids=pool['source_run_ids'];flows=pool['flow_run_ids']
   assert pool['schema']=='plume_wind_frozen_final_source_pool_v1'and pool['role']=='train'and pool['origin']=='v4'
   assert len(ids)==len(set(ids))==72 and len(flows)==len(set(flows))==24
   assert pool['physical_flow_count']==24 and pool['tracer_count']==72 and set(pool['source_bindings'])==set(ids)
   checkpoint=self.doc(admission['checkpoint24_complete']);assert checkpoint['status']=='complete'and checkpoint['new_train_flow_runs']==24
   assert checkpoint['training_source_run_ids']==ids
   assert pool['checkpoint24_complete']==admission['checkpoint24_complete']and pool['checkpoint24_complete_sha256']==admission['checkpoint24_complete_sha256']
   catalog={r['run_id']:r for r in self.doc('data/LES_SOURCES.json',{}).get('sources',[])}
   selected=[catalog[rid]for rid in ids]
   assert all(r.get('origin')=='v4'and r.get('accepted')is True and r.get('role')=='train'and r.get('files')==pool['source_bindings'][r['run_id']]for r in selected)
   assert{r['flow_run_id']for r in selected}==set(flows)
   assert all({r['tracer_id']for r in selected if r['flow_run_id']==flow}=={'s1','s2','s3'}for flow in flows)
   choice=self.doc(admission['design_choice']);assert choice['chosen_design']==admission['design']and choice['choice_set']=='cal2'and choice['choice_uses_emission']is False
   reference={'path':name,'sha256':metadata_sha(inside(self.root,name)),'train_pool':admission['train_pool'],
    'train_pool_sha256':admission['train_pool_sha256'],'final_train_runs':24,'does_not_declare_les_stage_complete':True}
   result.update(valid=True,reference=reference,source_run_ids=ids,flow_run_ids=flows)
  except Exception as exc:result['errors'].append(str(exc)or repr(exc))
  self._early_training_authority=result;return result
 def external55_evidence(self,c):
  argv=c['new_identity']['cmdline'].split();root_argument=argv[argv.index('--root')+1]
  if root_argument!=self.root.as_posix():raise ValueError('External55 command root differs from audited own root')
  admission_argument=argv[argv.index('--external55-authorization')+1]
  admission_relative=PurePosixPath(admission_argument).relative_to(PurePosixPath(root_argument)).as_posix()
  if not admission_relative.startswith('control/'):raise ValueError('External55 admission is outside own control metadata')
  guard_path=inside(self.root,'les/external55_budget_guard.py');guard_source=guard_path.read_text(encoding='utf-8')
  tree=ast.parse(guard_source);constructor=next(n for n in ast.walk(tree)if isinstance(n,ast.FunctionDef)and n.name=='__init__')
  index,node=next((i,n)for i,n in enumerate(constructor.body)if isinstance(n,ast.Assign)and any(isinstance(t,ast.Name)and t.id=='adoption'for t in n.targets))
  following=constructor.body[index+1]
  if not isinstance(following,ast.If):raise ValueError('Expected isolated native-adoption rejection block absent')
  lines=guard_source.splitlines(keepends=True);qualified_base=''.join(lines[:node.lineno-1]+lines[following.end_lineno:])
  source_records={}
  for name in('les/run_case_external55.py','les/external55_budget_guard.py'):
   path=inside(self.root,name);source_records[name]={'sha256':metadata_sha(path),'bytes':path.stat().st_size}
  terminal=inside(self.root,c['original_terminal_marker']);proposal=inside(self.root,'control/external_val_newwind/PROPOSAL_APPROVED.json')
  deployed=inside(self.root,'control/external_val_newwind/SOURCE_DEPLOYED.json');deployment=read(deployed)
  case_plan=inside(self.root,'simulator_cases/'+c['new_case_id']+'/case.plan.json')
  return{'root_argument':root_argument,'admission_relative':admission_relative,'admission':self.doc(admission_relative),
   'original_terminal':read(terminal),'original_terminal_sha256':metadata_sha(terminal),
   'proposal':read(proposal),'proposal_sha256':metadata_sha(proposal),'source_deployment':deployment,'source_deployment_sha256':metadata_sha(deployed),
   'qualification':deployment['qualifications'],'native_boundary_qualification':deployment['native_boundary_qualification'],
   'case_plan':read(case_plan),'case_plan_sha256':metadata_sha(case_plan),
   'native_adoption':self.doc('les/native_diag_prototype/native2d_future_v1/ADOPTION.json'),
   'source_records':source_records,'canonical_source_sha256':metadata_sha(inside(self.root,'les/run_case.py')),
   'qualified_guard_base_sha256':hashlib.sha256(qualified_base.encode('utf-8')).hexdigest()}
 def check(self,stage,name,ok,details=None,evidence=None,exception=False):
  self.checks.append({'stage':stage,'name':name,'status':'exception'if exception and ok else'pass'if ok else'pending_or_failed',
   'details':details,'evidence':evidence or[]})
 def safe(self,stage,method):
  try:method()
  except Exception as exc:self.check(stage,'metadata_contract_exception',False,repr(exc))
 def meta(self,relative):
  if relative not in self.meta_cache:self.meta_cache[relative]=lines(inside(self.root,relative))
  return self.meta_cache[relative]
 def record_ok(self,rec):
  if set(rec.get('subsets',{}))!=SUBSETS or'25'not in rec.get('per_pixel_size',{}):return False
  for value in list(rec['subsets'].values())+list(rec['per_pixel_size'].values()):
   n,reported=value['n'],value['reported'];counts=[value['success'][str(k)]for k in TOL]
   if not(0<=reported<=n and counts==sorted(counts)and all(type(x)is int and 0<=x<=reported for x in counts)):return False
  for field in('n','reported'):
   if sum(x[field]for x in rec['per_pixel_size'].values())!=rec['subsets']['all'][field]:return False
  return all(sum(x['success'][str(k)]for x in rec['per_pixel_size'].values())==rec['subsets']['all']['success'][str(k)]for k in TOL)
 def csv_spot(self,folder,rec,metadata):
  path=inside(self.root,str((folder/rec['prediction_csv']).relative_to(self.root)))
  with path.open(newline='',encoding='utf-8-sig')as f:reader=csv.DictReader(f);rows=list(reader);fields=reader.fieldnames
  legacy_fields=['index','gsd_m','snr','emission_true_kgph','emission_estimate_kgph','relative_error']
  if fields not in(legacy_fields,legacy_fields+['base_scene_index']):return False
  has_base_scene=fields==legacy_fields+['base_scene_index']
  if len(rows)!=len(metadata):return False
  errors=[];gsd=[];snr=[]
  for i,(row,meta)in enumerate(zip(rows,metadata)):
   if int(row['index'])!=i or meta['index']!=i:return False
   if has_base_scene:
    expected_base=meta.get('base_scene_index',meta.get('base_index',i))
    try:actual_base=int(row['base_scene_index'])
    except(ValueError,TypeError):return False
    if type(expected_base)is not int or actual_base!=expected_base:return False
   truth=float(row['emission_true_kgph']);estimate=float(row['emission_estimate_kgph']or'nan');signed=float(row['relative_error']or'nan')
   if truth<=0 or not math.isclose(truth,float(meta['emission_mean_kgph']),rel_tol=1e-12):return False
   expected=(estimate-truth)/truth
   if not(math.isnan(signed)and math.isnan(expected))and not math.isclose(signed,expected,rel_tol=1e-12,abs_tol=1e-13):return False
   if float(row['gsd_m'])!=float(meta['gsd_m'])or float(row['snr'])!=float(meta['snr']):return False
   errors.append(abs(expected));gsd.append(float(row['gsd_m']));snr.append(float(row['snr']))
  subsets={'all':[True]*len(rows),'gsd_ge10':[x>=10 for x in gsd],'snr_ge4':[x>=4 for x in snr],
   'gsd_ge10_snr_ge4':[x>=10 and y>=4 for x,y in zip(gsd,snr)]}
  subsets.update({'gsd:'+key:[x==float(key)for x in gsd]for key in rec['per_pixel_size']})
  for group,mask in subsets.items():
   values=[e for e,m in zip(errors,mask)if m];finite=[x for x in values if math.isfinite(x)]
   stored=rec['per_pixel_size'][group[4:]]if group.startswith('gsd:')else rec['subsets'][group]
   if stored['n']!=len(values)or stored['reported']!=len(finite):return False
   if any(stored['success'][str(k)]!=sum(x<=k/100 for x in finite)for k in TOL):return False
  return True

 def velocity_csv_spot(self,folder,stored,metadata):
  """One primary dense velocity CSV per set, using stored numeric fields only."""
  path=folder/'velocity/seed7.csv'
  with path.open(newline='',encoding='utf-8-sig')as f:rows=list(csv.DictReader(f))
  if len(rows)!=len(metadata):return False
  float32=lambda x:struct.unpack('f',struct.pack('f',x))[0]
  parsed=[]
  metric_keys=('mass_weighted_vector_epe_mps','mass_weighted_speed_error_mps','global_vector_epe_mps','global_speed_absolute_error_mps','direction_error_deg')
  for index,(row,meta)in enumerate(zip(rows,metadata)):
   if int(row['index'])!=index or meta['index']!=index:return False
   for key in('gsd_m','snr','noise_sigma_ppm_m'):
    if float(row[key])!=float(meta[key]):return False
   if row['stability']!=meta.get('stability',meta.get('les_stability','unknown')):return False
   item={key:float(row[key])if row.get(key)else None for key in(*metric_keys,'global_speed_true_mps','global_speed_relative_error')}
   item.update(gsd_m=float(row['gsd_m']),noise_sigma_ppm_m=float(row['noise_sigma_ppm_m']),stability=row['stability'])
   for tol in(10,20,30):
    flag=row[f'within_{tol}_pct']in('True','true','1');relative=item['global_speed_relative_error']
    if flag!=(relative is not None and math.isfinite(relative)and relative<=float32(tol/100)):return False
    item[f'within_{tol}_pct']=flag
   parsed.append(item)
  groups={'all':parsed}
  groups.update({f'gsd_{g:g}m':[r for r in parsed if r['gsd_m']==g]for g in sorted({r['gsd_m']for r in parsed})})
  for label,lo,hi in(('below2',0,2),('2to4',2,4),('4to7',4,7),('above7',7,math.inf)):
   groups['transport_'+label]=[r for r in parsed if r['global_speed_true_mps']is not None and lo<=r['global_speed_true_mps']<hi]
  for label,lo,hi in(('below50',0,50),('50to100',50,100),('100to200',100,200),('200to400',200,400),('400plus',400,math.inf)):
   groups['noise_'+label]=[r for r in parsed if lo<=r['noise_sigma_ppm_m']<hi]
  groups.update({'stability_'+s:[r for r in parsed if r['stability']==s]for s in sorted({r['stability']for r in parsed})})
  if set(groups)!=set(stored):return False
  for name,selected in groups.items():
   rec=stored[name];reported=sum(r['global_vector_epe_mps']is not None for r in selected)
   if rec.get('n')!=len(selected)or rec.get('reported')!=reported or rec.get('no_output')!=len(selected)-reported:return False
   if any(rec.get(f'global_speed_within_{tol}_pct')!=sum(r[f'within_{tol}_pct']for r in selected)for tol in(10,20,30)):return False
   for key in metric_keys:
    values=[r[key]for r in selected if r[key]is not None]
    for suffix,expected in(('mean',statistics.mean(values)if values else None),('median',statistics.median(values)if values else None)):
     actual=rec.get(key+'_'+suffix)
     if expected is None:
      if actual is not None:return False
     elif actual is None or not math.isclose(actual,expected,rel_tol=1e-11,abs_tol=1e-11):return False
  return True

 def stage1(self):
  budget_authority=self.budget_authority();les_ceiling=budget_authority['user_authorized_LES_card_hours']
  early_training=self.early_training_authority();user_fixed_pool=early_training['valid']
  campaign=self.doc('les/CAMPAIGN.json',{});sources=self.doc('data/LES_SOURCES.json',{}).get('sources',[])
  plans={x['run_id']:x for x in campaign.get('runs',[])}
  for row in self.doc('les/REPLACEMENTS.json',[]):plans[row['run_id']]=row
  external_plans,external_proof=verified_external55_case_plans(self.root,sources)
  if set(plans)&set(external_plans):raise ValueError('External55 completed case duplicates original campaign/replacements')
  plans.update(external_plans);self.facts['external55_validation_registry']=external_proof
  oldseed=set(campaign.get('original_metadata_only_seeds',[]));oldforce=set(campaign.get('original_metadata_only_forcings',[]))
  planned=list(plans.values());seeds=[x['seed']for x in planned];forces=[float(x['wind_forcing_mps'])for x in planned]
  self.check('stage1','planned_independence',bool(planned)and len(seeds)==len(set(seeds))and len(forces)==len(set(forces))and not(set(seeds)&oldseed)and not(set(forces)&oldforce),
   {'planned_runs_including_replacements':len(planned),'old_seed_inventory':len(oldseed),'old_forcing_inventory':len(oldforce)},['les/CAMPAIGN.json','les/REPLACEMENTS.json'])
  groups=defaultdict(list)
  for source in sources:
   if source.get('origin')=='v4'and source.get('accepted'):groups[source['flow_run_id']].append(source)
  counts=Counter();families=defaultdict(set);bad=[];tracers=[];mismatches=[];shadow_records=[];shadow_errors=[];native2d_records=[];native2d_errors=[]
  native_base='les/native_diag_prototype/'
  trial_allow=self.doc(native_base+'native2d_trial_v1/NATIVE2D_TRIAL_ALLOWLIST.json',{})
  future_adoption=self.doc(native_base+'native2d_future_v1/ADOPTION.json',{})
  authority_sha={name:metadata_sha(inside(self.root,native_base+relative))if value else None for name,relative,value in(
   ('one_future_train_native2d_trial_v1','native2d_trial_v1/NATIVE2D_TRIAL_ALLOWLIST.json',trial_allow),
   ('future_native2d_v1','native2d_future_v1/ADOPTION.json',future_adoption))}
  backend_flows=defaultdict(set)
  explanations=self.doc('les/METHANET_EXPLANATIONS.json',{})
  for flow,rows in sorted(groups.items()):
   plan=plans.get(flow)
   if not plan:bad.append({'flow':flow,'error':'accepted flow absent from campaign/replacements'});continue
   role=plan['role'];counts[role]+=1;families[role].add((plan['tier'],plan['stability']))
   if len(rows)!=3 or{r['tracer_id']for r in rows}!={'s1','s2','s3'}or{r['role']for r in rows}!={role}:bad.append({'flow':flow,'error':'three separate same-role tracers required'})
   for row in rows:
    folder=inside(self.root,row['path']);info=read(folder/'run.json',{});qa=read(folder/'les_check.json',{})
    good=qa.get('pass')is True and info.get('role')==role and info.get('run_id')==row['run_id']and info.get('tracer_id')==row['tracer_id']and float(info.get('dt_out_s',-1))==2
    good&=info.get('seed')==plan['seed']and math.isclose(float(info.get('wind_forcing_mps',math.nan)),float(plan['wind_forcing_mps']),rel_tol=0,abs_tol=1e-10)
    good&=bool(qa.get('methanet_binding'))and qa.get('role')==role and qa.get('checker_files',{}).get('scripts/les_check.py')is not None
    for filename in('column.npy','flux_x.npy','flux_y.npy','run.json'):
     good&=row.get('files',{}).get(filename)==qa.get('run_binding',{}).get('files',{}).get(filename)
    if not good:bad.append({'flow':flow,'tracer':row['tracer_id'],'error':'identity/QA/MethaNet/frozen file binding differs'})
    producer=info.get('native_2d_producer',{});publication=info.get('native_2d_publication',{})
    backend=str(info.get('integration_backend','')).lower()
    category='native2D_production'if producer or publication else'Torch_CUDA_shadow_publisher'if info.get('native_diagnostic_shadow',{}).get('enabled')is True else'original_Torch_CUDA'if'torch'in backend and'cuda'in backend else'other_or_undeclared'
    backend_flows[category].add(flow)
    if producer or publication:
     workflow=producer.get('workflow');authority=trial_allow if workflow=='one_future_train_native2d_trial_v1'else future_adoption if workflow=='future_native2d_v1'else{}
     errors=native2d_provenance_errors(info,flow,authority,authority_sha.get(workflow))
     if errors:native2d_errors.append({'flow':flow,'tracer':row['tracer_id'],'errors':errors})
     native2d_records.append({'flow_run_id':flow,'tracer_id':row['tracer_id'],'role':role,'metadata_consistent':not errors,
      'workflow':workflow,'publisher':producer.get('publisher'),'integration_backend':info.get('integration_backend'),
      'STORE_binary_sha256':producer.get('store_binary_sha256'),'other_phase_binary_sha256':producer.get('stock_other_phase_binary_sha256'),
      'reader_source_sha256':producer.get('reader_source_sha256'),'authority_sha256':authority_sha.get(workflow),
      'adoption_path':producer.get('adoption_path'),'launcher_started_unix':producer.get('launcher_started_unix'),
      'native_path_agreement':info.get('native_column_agreement',{}),'direct_native_path_samples_per_tracer':publication.get('direct_native_path_samples_per_tracer'),
      'guard_zero_frames':publication.get('guard_zero_frames'),'QA_pass':qa.get('pass')is True})
    if info.get('native_diagnostic_shadow',{}).get('enabled')is True:
     errors=native_shadow_provenance_errors(info,flow);shadow=info['native_diagnostic_shadow']
     if errors:shadow_errors.append({'flow':flow,'tracer':row['tracer_id'],'errors':errors})
     shadow_records.append({'flow_run_id':flow,'tracer_id':row['tracer_id'],'metadata_consistent':not errors,
      'integration_backend':info.get('integration_backend'),'STORE_binary':shadow.get('store_binary'),'STORE_binary_sha256':shadow.get('store_binary_sha256'),
      'other_phase_binary':shadow.get('stock_other_phase_binary'),'other_phase_binary_sha256':shadow.get('stock_other_phase_binary_sha256'),
      'converter_source_sha256':shadow.get('converter_source_sha256'),'QA_bulk_speed_mps':qa.get('bulk_speed_mps'),
      'QA_flux_closure_by_distance':qa.get('flux_over_emission_by_distance_fraction'),'QA_mass_drift':qa.get('mass_drift_over_period'),
      'QA_MethaNet_ratio':qa.get('residence_ratio_to_methanet')})
    speed=math.hypot(float(row['bulk_east_mps']),float(row['bulk_north_mps']))
    if not math.isfinite(speed)or speed<=0:bad.append({'flow':flow,'error':'invalid measured transport'})
    reason=qa.get('methanet_mismatch_explanation')or info.get('methanet_mismatch_explanation')or explanations.get(row['run_id'])or explanations.get(flow)
    if qa.get('methanet_gross_mismatch'):
     policy=info.get('methanet_reference_policy',{})
     if policy.get('outside_public_range')and policy.get('outside_range_interpretation'):reason=reason or policy['outside_range_interpretation']
     mismatches.append({'run_id':row['run_id'],'ratio':qa.get('residence_ratio_to_methanet'),'explanation':reason})
     if not reason:bad.append({'flow':flow,'error':'flagged factor-two MethaNet comparison unexplained'})
    tracers.append({'flow_run_id':flow,'tracer_id':row['tracer_id'],'role':role,'tier':plan['tier'],'stability':plan['stability'],
     'seed':plan['seed'],'forcing_mps':plan['wind_forcing_mps'],'transport_mps':speed,'MethaNet_ratio':qa.get('residence_ratio_to_methanet'),
     'roughness_m':info.get('roughness_m'),'initial_shear_power':info.get('initial_shear_power'),'QA_pass':qa.get('pass')is True,
     'output_backend_category':category,'integration_backend':info.get('integration_backend')})
  final=self.doc('les/FINAL_RUN_COUNT.json',{});train=counts['train'];forecast=final.get('forecast_pool_card_hours',{})
  checkpoint24=self.doc('les/CHECKPOINT_24.json',{});checkpoint24_complete=self.doc('model/checkpoints/checkpoint24/COMPLETE.json',{})
  progress=self.doc('les/PROGRESS.json',{})
  cost_evidence=progress if set(progress.get('forecast_observed_families',[]))==FAMILY_NAMES else checkpoint24
  exception=reduced_pool_exception(train,final,checkpoint24,checkpoint24_complete,cost_evidence,les_ceiling)
  below60=48<=train<60 and final.get('stop_reason')in('budget_forecast60exceeds50_but48fits','budget_forecast60exceeds55_but48fits')and float(forecast.get('60',0)or 0)>les_ceiling
  self.check('stage1','final_train_pool',train>=60 or below60 or exception or(user_fixed_pool and train>=24),{'actual_accepted_inventory':train,'target':60,'normal_minimum':48,'valid24budget_exception':exception,'explicit_user_fixed24_training_pool':user_fixed_pool,'final_marker':final},['les/FINAL_RUN_COUNT.json','model/EARLY_FINAL_TRAINING_ADMISSION.json'],exception=exception or user_fixed_pool)
  self.check('stage1','required_cal_val_test_counts',all(counts[x]>=n for x,n in{'cal':6,'val':12,'test':6}.items()),dict(counts),['data/LES_SOURCES.json'])
  self.check('stage1','four_physical_families_per_role',all(families[x]==FAMILIES for x in ROLES),{x:sorted(families[x])for x in ROLES})
  self.check('stage1','accepted_three_tracer_QA_and_metadata',bool(tracers)and not bad,bad,['les_runs/*/s*/les_check.json'])
  self.check('stage1','declared_dual_output_shadow_phase_provenance',not shadow_errors,{'declared_tracers':len(shadow_records),'errors':shadow_errors,
   'scope':'Metadata consistency only for declared diagnostic shadow; no stock hash assumed for every phase; no payload or binary rehash'},['les_runs/*/s*/run.json'])
  trial_result=self.doc(native_base+'native2d_trial_v1/TRIAL_RESULT.json',{})
  isolated=self.doc(native_base+'io_write_qualification/FINAL_COMPACT_SUMMARY.json',{})
  reader_qualification=self.doc(native_base+'io_reader_qualification/QUALIFICATION.json',{})
  if native2d_records:
   qualified=(isolated.get('status')=='PASS_ISOLATED_QUALIFICATION_ONLY'and isolated.get('families')==4
    and isolated.get('configured_intermediate_and_final_checkpoint_coverage')is True
    and isolated.get('native_wallclock_exact_certificate_and_full_restart_bytes')is True
    and isolated.get('physical_timestep_tables_exact_except_CPUDT')is True
    and not isolated.get('remaining_isolated_qualification_blockers')
    and reader_qualification.get('status')=='pass'and reader_qualification.get('unchanged_les_check_all_three_pass')is True
    and reader_qualification.get('CUDA_initialized')is False)
   qualified&=all(r['STORE_binary_sha256']==isolated.get('binary_sha256')for r in native2d_records)
   qualified&=trial_result.get('status')=='pass'and trial_result.get('frames')==601 and trial_result.get('tracers')==3
   qualified&=trial_result.get('standard_catalog_publication')is True and trial_result.get('initial_final_full_restart_files_confirmed_by_postQA_cleanup_sizes')is True
   qualified&=trial_result.get('direct_native_path_samples_per_tracer')=={s:601 for s in('s1','s2','s3')}and trial_result.get('guard_zero_frames')==601
   qualified&=set(trial_result.get('unchanged_QA_gates',{}))=={'s1','s2','s3'}and all(q.get('pass')is True for q in trial_result.get('unchanged_QA_gates',{}).values())
   trial_rows=[r for r in native2d_records if r['workflow']=='one_future_train_native2d_trial_v1']
   qualified&={r['flow_run_id']for r in trial_rows}=={trial_result.get('case_id')}and{r['tracer_id']for r in trial_rows}=={'s1','s2','s3'}
   qualified&=all(r['reader_source_sha256']==trial_result.get('reader_source_sha256')and r['STORE_binary_sha256']==trial_result.get('store_binary_sha256')for r in trial_rows)
   qualified&=all(r['native_path_agreement']==trial_result.get('native_path_agreement',{}).get(r['tracer_id'])for r in trial_rows)
   if not qualified:native2d_errors.append({'error':'native2D isolated qualification / production-trial metadata incomplete or differs'})
  self.check('stage1','declared_native2D_production_provenance',not native2d_errors,
   {'declared_tracers':len(native2d_records),'errors':native2d_errors,'scope':'Declared producer/reader/authority metadata, direct-check certificates and unchanged existing QA bindings; no array/binary rehash'},
   ['les_runs/*/s*/run.json',native_base+'native2d_trial_v1/TRIAL_RESULT.json',native_base+'io_write_qualification/FINAL_COMPACT_SUMMARY.json',native_base+'io_reader_qualification/QUALIFICATION.json',native_base+'native2d_future_v1/ADOPTION.json'])
  self.check('stage1','campaign_terminal_marker',final.get('les_stage_complete')is True and final.get('final_train_runs')==train,final)
  self.facts['LES']={'counts_physical_runs':dict(counts),'accepted_tracers':len(tracers),'tracers':tracers,'MethaNet_flagged':mismatches,
   'authorized_LES_card_hours':les_ceiling,'budget_authorization':budget_authority,
   'valid24budget_exception':exception,'valid24user_fixed_training_pool':user_fixed_pool,'user_fixed_training_authority':early_training,
   'checkpoint48_performed':False if exception or user_fixed_pool else None,
   'final_pool_marker':final,'checkpoint24_cost_evidence':checkpoint24,
   'budget_stop_family_cost_evidence':{key:cost_evidence.get(key)for key in('forecast_observed_families','forecast_pool_card_hours','forecast_raw_pool_card_hours','forecast_cost_incident_exclusions','time_unix','unix')},
   'timeout_and_STORE_recovery':self.doc('les/TIMEOUT_RECOVERY_v1.json',{}),
   'diagnostic_dual_output_shadow':{'phase_records':shadow_records,'summary':self.doc('les/native_diag_prototype/FULL_STORE_SHADOW_SUMMARY.json',{}),
    'published_arrays':'Original Torch CUDA converter; shadow output is diagnostic only','provenance_check':'Existing run.json/QA bindings plus declared phase metadata consistency; binaries and arrays not rehashed'},
   'output_backend_history':{'physical_run_ids':{key:sorted(value)for key,value in backend_flows.items()},
    'counts_physical_runs':{key:len(value)for key,value in backend_flows.items()},'native2D_phase_records':native2d_records,
    'native2D_trial':trial_result,'native2D_isolated_qualification':isolated,
    'native2D_reader_qualification':{key:reader_qualification.get(key)for key in('status','reader_source_sha256','CUDA_initialized','unchanged_les_check_all_three_pass','numerical_comparison','io_contract_checks')},
    'future_adoption':future_adoption,'future_adoption_sha256':authority_sha.get('future_native2d_v1'),
    'interpretation':'Original Torch publisher, diagnostic shadow and native2D production are distinct; phases overlap and logical omitted bytes are not hardware I/O or matched production speedup'},
   'failures_and_repairs':self.doc('les/PROGRESS.json',{}).get('failures',{}),'replacement_count':len(self.doc('les/REPLACEMENTS.json',[]))}
  history=[]
  for flow,plan in plans.items():
   folder=inside(self.root,plan['case'])/'v4_job'
   for path in folder.glob('status*.json'):
    status=read(path,{})
    if status.get('status')=='failed'or status.get('publication_recovered_without_resimulation'):
     history.append({'flow_run_id':flow,'evidence':str(path.relative_to(self.root)),'status':status.get('status'),
      'error':status.get('error'),'publication_recovered_without_resimulation':status.get('publication_recovered_without_resimulation',False)})
  self.facts['LES']['failure_and_publication_history']=history

 def stage2(self):
  plan=self.doc('control/FINAL_PLAN.json',{});names=['cal2',*plan.get('validation_sets',[]),*plan.get('new_test_sets',[])];valid=[];errors=[]
  for name in names:
   info=self.doc('data/evaluation/'+name+'/DATASET.json')
   if not info:continue
   expected=300 if name not in('val2','test2','test2_i20','les_val_rb')else 600
   size=info.get('samples',info.get('count'));role=info['role'];old=name.startswith('les_')
   expectedrole='cal'if name=='cal2'else'test'if name in plan.get('new_test_sets',[])else'val'
   if expectedrole=='test':
    size_ok=isinstance(size,int)and 0<size<=expected and info.get('pre_drop_samples')==expected and info.get('dropped_samples')==expected-size
   else:size_ok=size==expected
   okay=size_ok and role==expectedrole and(old or info.get('source_origin')=='v4')
   meta=self.meta(info['metadata']);okay&=len(meta)==size and[r['index']for r in meta]==list(range(size))
   okay&=all(r.get('evaluation_role',r.get('les_role',r.get('role')))==role for r in meta)
   okay&=all(r.get('choice_eligible',False)==(name=='cal2')and r.get('training_eligible',False)is False for r in meta)
   for key in('noisy','velocity','column','valid','global_velocity','gsd_m','dt_s'):
    relative=info.get('arrays',{}).get(key);file=inside(self.root,relative)if relative else None;binding=info.get('files',{}).get(relative,{})
    okay&=bool(file and file.is_file()and file.stat().st_size==binding.get('bytes')and len(binding.get('sha256',''))==64)
   if not okay:errors.append(name)
   valid.append({'name':name,'samples':size,'role':role,'source_origin':'main_validation_reporting_only'if old else'v4','metadata':info['metadata']})
  self.check('stage2','frozen_new_and_legacy_evaluation_descriptors',len(valid)==29 and not errors,{'present':len(valid),'expected':29,'invalid':errors},['data/evaluation/*/DATASET.json'])
  qualification={name:self.doc('model/qualification/'+name)for name in('SOFTWARE_QUALIFICATION.json','PAIR_TRUTH_GPU_PARITY.json')}
  self.check('stage2','GPU_synthesis_and_pair_truth_qualification',all(v and v.get('status')=='PASS'for v in qualification.values()),qualification,['model/qualification'])
  self.facts['datasets']=valid

 def stage3(self):
  early=self.early_training_authority();user_fixed=early['valid']
  if early['enabled']:self.check('stage3','user_fixed24_training_admission',user_fixed,early,['model/EARLY_FINAL_TRAINING_ADMISSION.json','model/FINAL_SOURCE_POOL_24.json'])
  plan=self.doc('control/FINAL_PLAN.json',{});choice=self.doc('model/DESIGN_CHOICE.json',{});comps=choice.get('comparisons',[])
  self.check('stage3','two_designs_cal2_velocity_choice',choice.get('choice_set')=='cal2'and choice.get('choice_uses_emission')is False and{r['design']for r in comps}=={'middle_anchor','forward_pairs'}and choice.get('chosen_design')in{r['design']for r in comps},choice,['model/DESIGN_CHOICE.json'])
  weights=[];bad=[];configs=[];training_configs=[];draw_evidence={}
  roles={r['run_id']:r['role']for r in self.doc('data/LES_SOURCES.json',{}).get('sources',[])}
  for relative in plan.get('checkpoint_paths',[]):
   folder=inside(self.root,relative).parent;complete=read(folder/'COMPLETE.json');config=read(folder/'CONFIG.json')
   if complete:
    draw_evidence[relative]=audit_batch_draws(self.root,folder,complete,config or{},roles)
    self.check('stage3','observed_batch_draws_'+folder.name,draw_evidence[relative]['passed'],draw_evidence[relative],[str((folder/'BATCH_DRAWS.jsonl').relative_to(self.root))])
   if not complete or not config:continue
   maxstep=actual_training_step([row for file in(folder/'train.log.jsonl',folder/'resume.log.jsonl')for row in lines(file)],complete['seed'])
   okay=complete.get('status')=='complete'and complete.get('schedule')=='final'and complete.get('optimizer_steps',0)>=20000 and complete.get('selected_checkpoint_step',0)>=20000 and maxstep>=complete.get('optimizer_steps',math.inf)
   okay&=complete.get('selection_set')=='cal2'and complete.get('selection_uses_emission')is False and complete.get('training_role')=='train'
   okay&=inside(self.root,relative).is_file()and inside(self.root,relative).stat().st_size==complete.get('best_weight_bytes')and len(complete.get('best_weight_sha256',''))==64
   okay&=config.get('calibration_set')=='cal2'and config.get('model',{}).get('design')==choice.get('chosen_design')and complete.get('best_cal2_velocity',{}).get('n')==300
   if not okay:bad.append(relative)
   okay&=draw_evidence[relative]['passed']
   okay&=bool(config.get('train_source_run_ids'))and all(roles.get(rid)=='train'for rid in config.get('train_source_run_ids',[]))
   okay&=config.get('training_images_cached_npz')is False and config.get('cpu_workers')==0
   okay&=complete.get('training_images_synthesised_on_gpu')is True and complete.get('CPU_workers')==0
   expected_flows=24 if user_fixed else self.facts.get('LES',{}).get('counts_physical_runs',{}).get('train')
   okay&=complete.get('new_train_flow_runs')==expected_flows
   if user_fixed:
    okay&=config.get('arguments',{}).get('source_list')==early['reference']['train_pool']
    okay&=config.get('train_source_run_ids')==early['source_run_ids']and complete.get('training_source_run_ids')==early['source_run_ids']
    okay&=config.get('early_final_training_admission')==early['reference']and complete.get('early_final_training_admission')==early['reference']
    okay&=complete.get('optimizer_steps')==early['admission']['optimizer_steps_per_seed']==24000
   okay&=config.get('target_training_fraction_minimum')=='ceil(batch_size/3)/batch_size'and'all3terms use column*valid'in config.get('loss_validity','')
   if not okay and relative not in bad:bad.append(relative)
   operational={'root','output','seed','device','resume'}
   training_configs.append({'arguments':{k:v for k,v in config.get('arguments',{}).items()if k not in operational},'train_source_run_ids':sorted(config.get('train_source_run_ids',[]))})
   configs.append(config['model']);weights.append({'path':relative,'seed':complete['seed'],'sha256':complete['best_weight_sha256'],'bytes':complete['best_weight_bytes'],'completed_steps':complete['optimizer_steps'],'selected_step':complete['selected_checkpoint_step'],'max_logged_step':maxstep,'model_config':config['model'],'cal2_velocity':complete.get('best_cal2_velocity'),'training_arguments':config.get('arguments',{}),'new_train_flow_runs':complete.get('new_train_flow_runs')})
  self.check('stage3','three_actual20k_seed_runs',len(weights)==3 and{r['seed']for r in weights}=={7,17,27}and not bad,{'weights':weights,'invalid':bad},plan.get('checkpoint_paths',[]))
  self.check('stage3','same_final_model_configuration',len(configs)==3 and len({json.dumps(x,sort_keys=True)for x in configs})==1,configs)
  self.check('stage3','same_final_training_configuration_and_source_pool',len(training_configs)==3 and len({json.dumps(x,sort_keys=True)for x in training_configs})==1,training_configs)
  checkpoints={};exception=self.facts.get('LES',{}).get('valid24budget_exception',False)
  for threshold in(24,48):
   if threshold==48 and(exception or user_fixed):
    reason='explicit user authorization of frozen24-flow final training pool'if user_fixed else'valid24-run LES budget exception'
    self.check('stage3','checkpoint48_val2_report',True,'Not performed: '+reason+'; not claimed as a48-run result',exception=True);continue
   folder=inside(self.root,'model/checkpoint_reports/checkpoint'+str(threshold));report=read(folder/'velocity_results.json');complete=self.doc('model/checkpoints/checkpoint'+str(threshold)+'/COMPLETE.json',{})
   okay=bool(report and report.get('FP32')is True and report.get('subsets',{}).get('all',{}).get('n')==600 and'gsd_25m'in report.get('subsets',{}))and complete.get('new_train_flow_runs')==threshold and complete.get('status')=='complete'
   self.check('stage3','checkpoint'+str(threshold)+'_val2_report',okay,report,['model/checkpoint_reports/checkpoint'+str(threshold)])
   checkpoints[str(threshold)]=report
  self.facts['model']={'choice':choice,'weights':weights,'run_count_checkpoint_reports':checkpoints,
   'user_fixed_training_authority':early,
   'final_batch_draws':draw_evidence,'batch_draw_audit_required_only_after_final_COMPLETE':True,
   'predeclared_selection_rule':self.doc('model/CAL2_SELECTION_RULE.json',{}),
   'common_pilot_source_pool':self.doc('model/PILOT_SOURCE_POOL.json',{}),
   'training_guards_deployment':self.doc('model/orchestration/STAGE3_GUARDS_DEPLOYED.json',{}),
   'training_guards_CPU_property_tests':self.doc('model/qualification/STAGE3_TRAINING_GUARDS.json',{})}

 def stage4(self):
  plan=self.doc('control/FINAL_PLAN.json',{});names=plan.get('validation_sets',[])+plan.get('new_test_sets',[])
  methods={'seed'+str(seed)+'_'+p for seed in(7,17,27)for p in plan.get('new_model_mass_paths',[])}|set(plan.get('fixed_comparisons',[]))|set(plan.get('additional_diagnostics',[]))
  expected={(name,method)for name in names for method in methods};evidence=self.doc('stage4/report/CSV_RECOUNT_VERIFIED.json',{})
  recounted={(r['set'],r['method'])for r in evidence.get('records',[])if r.get('all7_subsets_GSD_match')}
  self.check('stage4','all28x31_CSV_recount_evidence',len(methods)==31 and evidence.get('passed')is True and recounted==expected,{'verified':len(recounted),'expected':len(expected)},['stage4/report/CSV_RECOUNT_VERIFIED.json'])
  markers={name:self.doc('stage4/'+name,{})for name in('VALIDATION_COMPLETE.json','TEST_COMPLETE.json','COMPLETE.json')}
  self.check('stage4','validation_test_and_whole_completion_markers',markers['VALIDATION_COMPLETE.json'].get('N_sets')==11
   and markers['VALIDATION_COMPLETE.json'].get('CSV_recount_verified')is True
   and markers['TEST_COMPLETE.json'].get('N_sets')==17 and markers['TEST_COMPLETE.json'].get('CSV_recount_verified')is True
   and markers['COMPLETE.json'].get('datasets')==28 and markers['COMPLETE.json'].get('emission_methods_per_set')==31
   and markers['COMPLETE.json'].get('all_csv_counts_verified')is True and markers['COMPLETE.json'].get('test2_and_ttest2_once')is True,markers,['stage4/*COMPLETE.json'])
  records={};bad=[];spots=[]
  for name in names:
   folder=inside(self.root,'stage4/results/'+name);result=read(folder/'RESULTS.json')
   if not result:continue
   good=result.get('FP32')is True and result.get('selection_eligible')is False and result.get('calibration_refit')is False and set(result.get('records',{}))==methods
   good&=all(self.record_ok(rec)and rec['subsets']['all']['n']==result['N']for rec in result['records'].values())
   vel=result.get('velocity_metrics',{});requiredvel={'all','gsd_25m','transport_below2','transport_2to4','transport_4to7','transport_above7','noise_below50','noise_50to100','noise_100to200','noise_200to400','noise_400plus'}
   velcomp=plan.get('velocity_comparisons',['sealed_target','sealed_general','stageD','truth_velocity'])
   good&=set(vel)=={'seed7','seed17','seed27',*velcomp}and all(requiredvel<=set(x)for x in vel.values())
   good&=all('uniform extension'in result.get('velocity_output_kind',{}).get(m,'')for m in velcomp)
   meta=self.meta(result['dataset']['metadata']);spot=self.csv_spot(folder,result['records']['seed7_blend_cal'],meta)
   velocity_spot=self.velocity_csv_spot(folder,vel['seed7'],meta)
   spots.append({'set':name,'method':'seed7_blend_cal','emission_passed':spot,'velocity_seed7_passed':velocity_spot})
   if not(good and spot and velocity_spot):bad.append(name)
   records[name]={'N':result['N'],'role':result['source_role'],'emission_records':result['records'],'velocity_metrics':vel,'checkpoint_sources':result['checkpoint_sources']}
  self.check('stage4','all28_full_records_and_velocity_groups',len(records)==28 and not bad,{'present':len(records),'invalid':bad,'spots':spots},['stage4/results/*/RESULTS.json'])
  seal=self.doc('control/SEALED_FINAL.json',{});claims=[];errors=[]
  for name in plan.get('new_test_sets',[]):
   claim=self.doc('control/stage4_test_once/'+name+'.json');done=self.doc('stage4/results/'+name+'/TEST_ONCE_COMPLETE.json')
   if not claim or not done:continue
   good=claim.get('dataset')==name and claim.get('role')=='test'and claim.get('automatic_retry')is False and set(claim.get('methods',[]))==methods and set(claim.get('checkpoints',[]))==set(plan.get('checkpoint_paths',[]))and done.get('status')=='complete'and done.get('dataset')==name and set(done.get('all_methods',[]))==methods and claim.get('started_unix',0)>=seal.get('sealed_unix',math.inf)
   if not good:errors.append(name)
   claims.append({'set':name,'started_unix':claim.get('started_unix'),'complete':good})
  self.check('stage4','seventeen_new_test_once_dataset_operations',len(claims)==17 and not errors,{'claims':claims,'invalid':errors},['control/stage4_test_once','stage4/results/*/TEST_ONCE_COMPLETE.json'])
  source_errors=[]
  if claims:
   for relative,expectedsha in seal.get('backend',{}).get('source_sha256',{}).items():
    if metadata_sha(inside(self.root,relative))!=expectedsha:source_errors.append(relative)
  weights={r['path']:r for r in self.facts.get('model',{}).get('weights',[])}
  good=seal.get('sealed')is True and seal.get('test_once')is True and seal.get('selection_set')=='cal2'and seal.get('selection_uses_emission')is False and seal.get('post_test_changes_allowed')is False and seal.get('primary_seed')==7 and seal.get('backend',{}).get('FP32')is True
  base_tests={'test2',*[f'ttest2_n{n:03d}'for n in(25,50,100,200,400)]}
  good&=set(seal.get('checkpoints',[]))==set(plan.get('checkpoint_paths',[]))and set(seal.get('allowed_test_sets',[]))in(base_tests,set(plan.get('new_test_sets',[])))and bool(seal.get('backend',{}).get('source_sha256'))and not source_errors
  requiredsource={'model/evaluate_stage4.py','model/velocity_net.py','model/emission_paths.py','interval/scripts/gpu_interval.py','interval/scripts/gpu_mass.py'}
  good&=requiredsource<=set(seal.get('backend',{}).get('source_sha256',{}))and seal.get('backend',{}).get('batch_size')==8
  good&=seal.get('backend',{}).get('mass_scalar_factors')=={'blend_cal':.7856113166809677,'ime_p95_cal':.8290084705838434,'stageD':.8349489843975278}
  good&=all(relative in weights and binding['sha256']==weights[relative]['sha256']and binding['bytes']==weights[relative]['bytes']and binding['seed']==weights[relative]['seed']and binding['optimizer_steps']==weights[relative]['completed_steps']for relative,binding in seal.get('checkpoint_records',{}).items())and len(seal.get('checkpoint_records',{}))==3
  self.check('stage4','final_seal_weights_source_configuration_unchanged',good,{'changed_source_files':source_errors,'seal_present':bool(seal),'final_weights_not_rehashed':True},['control/SEALED_FINAL.json'])
  composite=self.doc('stage6d/NEW_MODEL_COMPOSITE_SEAL.json',{})
  mass_sha='2abd86fe1000cfaaad9f909a8e6c300bcef98d7ed4e2c8a4141b06b60ac005ab'
  bundles=composite.get('bundles',{});composite_errors=[]
  adapted=composite.get('sealed')is True and composite.get('test_once')is True and composite.get('post_test_changes_allowed')is False
  adapted&=composite.get('mass_package_aggregate_sha256')==mass_sha and composite.get('calibration_roles')==['cal'] and composite.get('reporting_choice')is False
  adapted&=set(bundles)=={'v4_seed7','v4_seed17','v4_seed27'} and composite.get('parent_checkpoint_records')==seal.get('checkpoint_records')
  for source,bundle in bundles.items():
   config=self.doc('stage6d/new_models/'+source+'/CONFIG.json',{})
   adapted&=bundle.get('selection_roles')==['cal'] and bundle.get('mass_package_aggregate_sha256')==mass_sha
   adapted&=config.get('source_tag')==source and config.get('selection_roles')==['cal'] and config.get('metadata_noise_used')is False
   adapted&=config.get('old_mass_path')in('blend_cal','ime_p95_cal')
   adapted&=set(r.get('family')for r in config.get('calibration_records',[]))=={'cal2','tcal','tcal_main','les_cal_rb'}
  if claims:
   for relative,expectedsha in composite.get('source_sha256',{}).items():
    if metadata_sha(inside(self.root,relative))!=expectedsha:composite_errors.append(relative)
   adapted&=all(c.get('started_unix',0)>=composite.get('created_unix',math.inf)for c in claims)
  adapted&=not composite_errors
  self.check('stage4','velocity_plus_calibrated_mass_frozen_before_tests',adapted,{'source_errors':composite_errors,'bundle_count':len(bundles)},['stage6d/NEW_MODEL_COMPOSITE_SEAL.json'])
  prereg=self.doc('stage7/COMPOSITE_PRE_REGISTRATION_SEAL.json',{});generation=self.doc('stage7/GENERATION_COMPLETE.json',{})
  registered=prereg.get('sealed')is True and prereg.get('preregistered_before_test_generation')is True
  registered&=len(prereg.get('full_method_list',[]))==31 and set(prereg.get('full_method_list',[]))==methods
  registered&=len(prereg.get('allowed_test_sets',[]))==17 and set(prereg.get('allowed_test_sets',[]))==set(plan.get('new_test_sets',[]))
  registered&=set(composite.get('full_method_list',[]))==methods and set(composite.get('allowed_test_sets',[]))==set(plan.get('new_test_sets',[]))
  prereg_path=inside(self.root,'stage7/COMPOSITE_PRE_REGISTRATION_SEAL.json')
  prereg_sha=metadata_sha(prereg_path)if prereg_path.is_file()else None
  registered&=generation.get('preregistration_sha256')==prereg_sha and generation.get('frozen_together_before_scoring')is True and set(generation.get('sets',[]))==set(plan.get('new_test_sets',[]))
  self.check('stage4','stage7_comparisons_registered_before_test_generation',registered,{'methods':len(prereg.get('full_method_list',[])),'test_sets':len(prereg.get('allowed_test_sets',[])),'preregistration_sha256':prereg_sha},['stage7/COMPOSITE_PRE_REGISTRATION_SEAL.json','stage7/GENERATION_COMPLETE.json'])
  families={name:self.doc('stage7/generation/'+name+'/GENERATION_COMPLETE.json',{})for name in('test2','ttest2')};aligned=True;paired_facts={}
  for family,receipt in families.items():
   family_names=receipt.get('sets',[]);identities=[]
   aligned&=receipt.get('preregistration_sha256')==prereg_sha
   predrop=600 if family=='test2'else 300
   aligned&=receipt.get('pre_drop_count')==predrop and isinstance(receipt.get('count_each'),int)and receipt.get('count_each',0)>0
   aligned&=receipt.get('dropped_count')==predrop-receipt.get('count_each',0)
   for name in family_names:
    descriptor=self.doc('data/evaluation/'+name+'/DATASET.json',{});meta=self.meta(descriptor['metadata'])if descriptor else[]
    base=[r.get('base_scene_index')for r in meta];identities.append(base)
    aligned&=bool(base)and len(base)==receipt.get('count_each')and len(base)==len(set(base))and all(isinstance(i,int)for i in base)
   aligned&=bool(identities)and all(value==identities[0]for value in identities)
   paired_facts[family]={'sets':family_names,'common_scenes':len(identities[0])if identities else 0,'generation_receipt':receipt}
  pair_report=self.doc('stage7/report/COMPLETE.json',{})
  aligned&=pair_report.get('status')=='complete'and pair_report.get('pair_count')==11 and pair_report.get('methods')==31
  aligned&=pair_report.get('no_posthoc_scene_drops')is True and pair_report.get('all7_tolerances')is True and pair_report.get('25m_separate')is True
  self.check('stage4','stage7_same_scene_fixed_spacing_once_and_paired_report',aligned,{'families':paired_facts,'report':pair_report},['stage7/generation','stage7/report/COMPLETE.json','stage7/report/PAIRED_SUMMARY.csv'])
  self.facts['stage7']={'pre_registration':prereg,'generation':generation,'paired_report':pair_report,'families':paired_facts}
  self.facts['stage4']={'datasets':records,'new_test_claims':claims,'seal':seal,'composite_mass_seal':composite,'recount_count':len(recounted)}

 def stage5A(self):
  complete=self.doc('interval/COMPLETE_A.json',{});evidence=self.doc('interval/report_A/CSV_RECOUNT_VERIFIED.json',{});catalog=self.doc('interval/sets/ALL_SETS.json',{})
  methods={'sealed_target','sealed_general','stageD','e05','lk','truth_velocity'};specs=catalog.get('sets',[]);expected={(s['name'],m)for s in specs for m in methods}
  covered={(r['set'],r['method'])for r in evidence.get('records',[])if r.get('recount_matches')}
  bad=[];spots=[]
  for index,spec in enumerate(specs):
   name=spec['name'];selected=sorted(methods)[index%6]
   relative=spec['metadata'];relative=relative if relative.startswith('interval/')else'interval/'+relative
   meta=self.meta(relative)
   for method in methods:
    folder=inside(self.root,'interval/results/'+method+'/'+name);payload=read(folder/'results.json')
    if not payload or not self.record_ok(payload['records'][0])or payload.get('samples')!=spec['samples']:bad.append((name,method));continue
    if method==selected:spots.append(self.csv_spot(folder,payload['records'][0],meta))
  self.check('stage5A','77sets_sixmethods_462_verified_CSVs',complete.get('method_set_pairs')==462 and evidence.get('all_complete')is True and len(specs)==77 and covered==expected and not bad and len(spots)==77 and all(spots),{'coverage':len(covered),'bad':bad,'CSV_spots':len(spots)},['interval/COMPLETE_A.json','interval/report_A/CSV_RECOUNT_VERIFIED.json'])
  proof=self.doc('interval/qualification300/SHARED_FIELDS_shared_fields_v1.json',{})
  self.check('stage5A','same_network_outputs300_CPU_GPU_numerical_parity',proof.get('passed')is True and proof.get('N')==300 and set(proof.get('methods',{}))==methods and all(x.get('passed')and x.get('all7_counts_identical')for x in proof.get('methods',{}).values()),{'scope':proof.get('scope'),'no_end_to_end_neural_identity_claim':True},['interval/qualification300/SHARED_FIELDS_shared_fields_v1.json'])
  self.check('stage5A','complete_Korean_interval_reports',all(inside(self.root,'interval/report_A/'+x).is_file()for x in('REPORT_KO.txt','APPENDIX_ALL7_KO.txt','summary.csv','best_intervals.csv','displacement_summary.csv')),None,['interval/report_A'])
  self.facts['stage5A']={'complete_marker':complete,'best_intervals':self.csv_rows('interval/report_A/best_intervals.csv'),'summary_path':'interval/report_A/summary.csv','report':'interval/report_A/REPORT_KO.txt','appendix':'interval/report_A/APPENDIX_ALL7_KO.txt'}

 def csv_rows(self,relative):
  p=inside(self.root,relative)
  if not p.is_file():return[]
  with p.open(newline='',encoding='utf-8-sig')as f:return list(csv.DictReader(f))
 def true_velocity_mass_ceiling(self):
  base='stage6d/true_velocity_ceiling';complete=self.doc(base+'/COMPLETE.json',{});sets={};errors=[]
  expected={'val2',*[f'tval2_n{n:03d}'for n in(25,50,100,200,400)]}
  expected|={f'new_les_dt{arm}_{family}_{level}_i{interval:02d}'for interval in(2,4,6,8,12,16,20,24,30,40,50)
   for arm,family,level in [('A','val2','base'),*[('A','tval2',f'n{n:03d}')for n in(25,50,100,200)],*[('B','tval2',f'r{n:03d}')for n in(50,200)]]}
  okay=(complete.get('schema')=='v4_true_velocity_frozen_mass_reporting_complete_v1'and complete.get('complete')is True
   and complete.get('reporting_scope')=='all-new-reporting'
   and complete.get('dataset_count')==83 and len(complete.get('datasets',[]))==83 and set(complete.get('datasets',[]))==expected
   and complete.get('mass_package_aggregate_sha256')=='2abd86fe1000cfaaad9f909a8e6c300bcef98d7ed4e2c8a4141b06b60ac005ab'
   and complete.get('package_manifest_sha256')=='ee2808fa5b5a70ff70d28cac43e81d90f9164f7d146f6f2ebe0ce4f3656d23a5'
   and complete.get('method')=='true_field_frozen_mass_v1'and complete.get('all7_tolerances')==list(TOL)
   and complete.get('25m_separately')is True and complete.get('no_output_counts_as_failure')is True
   and complete.get('selection_eligible')is False and complete.get('calibration_refit')is False
   and complete.get('protected_test_data_read')is False and complete.get('preregistered_methods_or_seals_changed')is False)
  source=inside(self.root,'stage6d/true_velocity_mass_ceiling.py')
  source_sha=metadata_sha(source)if source.is_file()else None
  okay&=bool(source_sha)and complete.get('script_sha256')==source_sha
  source_roles={r['run_id']:r['role']for r in self.doc('data/LES_SOURCES.json',{}).get('sources',[])if r.get('origin')=='v4'and r.get('accepted')is True}
  listed={r.get('name'):r for r in complete.get('records',[])}
  okay&=len(complete.get('records',[]))==83 and set(listed)==expected and complete.get('report')==base+'/REPORT_KO.txt'
  if complete:
   for name in sorted(expected):
    try:
     folder=inside(self.root,base+'/per_set/'+name);doc=read(folder/'results.json',{});record=doc.get('record',{})
     dataset=doc['dataset'];allowed='data/evaluation/'+name if name in{'val2',*[f'tval2_n{n:03d}'for n in(25,50,100,200,400)]}else'interval/partB/sets/'+name
     assert doc['schema']=='v4_true_velocity_frozen_mass_reporting_result_v1'and dataset==allowed and doc['name']==name and doc['role']=='val'and doc['source_origin']=='v4'
     assert doc['complete']is True and doc['selection_eligible']is False and doc['calibration_refit']is False and doc['protected_test_data_read']is False
     assert doc['mass_package_aggregate_sha256']==complete['mass_package_aggregate_sha256']and doc['script_sha256']==source_sha
     assert doc['FP32_inputs']is True and doc['FP64_emission_scoring']is True and doc['no_NN_weights_loaded']is True
     info=self.doc(dataset+'/DATASET.json');assert info['name']==name and info['role']=='val'and info['source_origin']=='v4'and info['choice_eligible']is False
     assert doc['descriptor_sha256']==metadata_sha(inside(self.root,dataset+'/DATASET.json'))
     assert doc['metadata_binding']=={'path':info['metadata'],**info['files'][info['metadata']]}
     for key in('noisy','velocity'):
      assert doc['array_bindings'][key]=={'path':info['arrays'][key],**info['files'][info['arrays'][key]]}
     assert doc['n']==info['samples']and record['method']=='true_field_frozen_mass_v1'and self.record_ok(record)
     assert record['diagnostic_only']is True and record['selection_eligible']is False and record['calibration_refit']is False
     meta=self.meta(info['metadata'])
     assert all(source_roles.get(r.get('les_run_id',r.get('run_id')))=='val'and all(r.get(k)in(None,'val')for k in('role','evaluation_role','les_role'))for r in meta)
     assert self.csv_spot(folder,record,meta)
     assert listed[name]['descriptor_sha256']==doc['descriptor_sha256']and listed[name]['all']==record['subsets']['all']and listed[name]['gsd_25m']==record['per_pixel_size']['25']
     sets[name]={'n':doc['n'],'all':record['subsets']['all'],'gsd_25m':record['per_pixel_size']['25'],'result':str((folder/'results.json').relative_to(self.root)),'CSV_all7_recount_verified':True}
    except Exception as exc:errors.append({'set':name,'error':str(exc)or repr(exc)})
  okay&=not errors and len(sets)==83 and inside(self.root,base+'/REPORT_KO.txt').is_file()
  self.check('stage5B','frozen_mass_true_velocity_ceiling83_validation_reporting_sets',okay,{'verified_sets':len(sets),'expected':83,'errors':errors,
   'scope':'Supplemental6newvalidation+77newinterval sets only;31preregistered test methods unchanged; scalar CSV recount, no model/array access'},[base+'/COMPLETE.json',base+'/REPORT_KO.txt'])
  self.facts['stage6d_true_velocity_ceiling']={'complete':okay,'sets':sets,'expected_sets':83,'report':base+'/REPORT_KO.txt','errors':errors,
   'mass_package_aggregate_sha256':complete.get('mass_package_aggregate_sha256'),'reporting_role':'val','selection_eligible':False,'protected_test_data_read':False}
 def stage5B(self):
  complete=self.doc('interval/partB/COMPLETE.json',{});catalog=self.doc('interval/partB/ALL_SETS.json',{});specs=catalog.get('sets',[])
  methods={'seed7_'+p for p in('blend_cal','ime_p95_cal','direct_flux','mass_v1','mass_v1_recalibrated','mass_hybrid')}|{'true_field_'+p for p in('blend_cal','ime_p95_cal','direct_flux')}
  evidence=self.doc('interval/partB/report/CSV_RECOUNT_VERIFIED.json',{});covered={(r['set'],r['method'])for r in evidence.get('records',[])if r.get('all7_subsets_GSD_match')and r.get('displacement_bins_match')}
  expected={(s['name'],m)for s in specs for m in methods};bad=[];spots=[]
  for spec in specs:
   folder=inside(self.root,'interval/partB/results/'+spec['name']);result=read(folder/'results.json')
   if not result:bad.append(spec['name']);continue
   good=result.get('primary_seed')==7 and result.get('FP32')is True and result.get('selection_eligible')is False and set(result.get('records',{}))==methods and all(self.record_ok(x)for x in result.get('records',{}).values())
   info=read(inside(self.root,spec['dataset'])/'DATASET.json');meta=self.meta(info['metadata'])
   spot=self.csv_spot(folder,result['records']['seed7_blend_cal'],meta);spots.append(spot)
   if not(good and spot):bad.append(spec['name'])
  self.check('stage5B','154sets_primary6paths_plus3diagnostics',complete.get('status')=='complete'and len(specs)==154 and covered==expected and evidence.get('passed')is True and not bad and len(spots)==154 and all(spots),{'verified_method_sets':len(covered),'expected':1386,'invalid':bad,'spots':len(spots)},['interval/partB/COMPLETE.json','interval/partB/report/CSV_RECOUNT_VERIFIED.json'])
  self.check('stage5B','complete_Korean_interval_reports',all(inside(self.root,'interval/partB/report/'+x).is_file()for x in('REPORT_KO.txt','APPENDIX_ALL7_KO.txt','summary.csv','best_intervals.csv','displacement_summary.csv')),None,['interval/partB/report'])
  self.facts['stage5B']={'complete_marker':complete,'best_intervals':self.csv_rows('interval/partB/report/best_intervals.csv'),'report':'interval/partB/report/REPORT_KO.txt','appendix':'interval/partB/report/APPENDIX_ALL7_KO.txt'}
  self.true_velocity_mass_ceiling()

 def resources(self):
  events=lines(inside(self.root,'control/gpu_jobs.jsonl'));state=self.doc('control/PROGRESS.json',{});index={str(x['index']):x['uuid']for x in state.get('gpus',[])}
  proofs=[];early=self.early_training_authority()
  for path in inside(self.root,'model/final').glob('seed*.join.*.json'):
   receipt=read(path,{});seed=receipt.get('seed');complete_path='model/final/seed'+str(seed)+'/COMPLETE.json'
   complete=self.doc(complete_path,{});config=self.doc('model/final/seed'+str(seed)+'/CONFIG.json',{})
   valid=early['valid']and receipt.get('complete')==complete_path and path.name=='seed'+str(seed)+'.join.'+str(receipt.get('pid'))+'.json'
   valid&=complete.get('status')=='complete'and complete.get('schedule')=='final'and complete.get('seed')==seed and complete.get('optimizer_steps')==24000
   valid&=complete.get('selection_set')=='cal2'and complete.get('selection_uses_emission')is False
   valid&=complete.get('early_final_training_admission')==early.get('reference')and config.get('early_final_training_admission')==early.get('reference')
   valid&=complete.get('training_source_run_ids')==early.get('source_run_ids')and config.get('train_source_run_ids')==early.get('source_run_ids')
   proofs.append({'file':str(path.relative_to(self.root)),'receipt':receipt,'canonical_contract_valid':valid})
  measured_events,join_proof=exclude_verified_no_cuda_joins(events,proofs)
  authority=self.budget_authority();now=time.time();result=budget(measured_events,now,index,authority['user_authorized_LES_card_hours']);self.facts['resources']=result
  result['budget_authorization']=authority
  continuation=self.doc('control/BUDGET55_EFFECTIVE_CONTINUATION_20261117.json',{})
  result['effective_budget55_continuation']=continuation
  result['effective_budget55_continuation_valid']=False
  result['effective_budget55_continuation_mechanism']=None
  if continuation.get('phase')=='external55_active':
   try:
    evidence=self.external55_evidence(continuation);external_errors=external55_continuation_errors(continuation,evidence)
    result['effective_external55_provenance']={k:evidence[k]for k in('admission_relative','original_terminal_sha256','proposal_sha256','source_deployment_sha256','case_plan_sha256','source_records','canonical_source_sha256','qualified_guard_base_sha256')}
   except Exception as exc:external_errors=[str(exc)or repr(exc)]
   result['effective_budget55_continuation_valid']=not external_errors
   result['effective_budget55_continuation_mechanism']='external55_two_physical_card_walltime_guard'
   self.check('resources','effective_external55_two_card_guard_contract',not external_errors,{'receipt':continuation,'errors':external_errors,'scope':'Historical activation/source/qualification metadata only; no current process polling or GPU work'},
    ['control/BUDGET55_EFFECTIVE_CONTINUATION_20261117.json','control/external_val_newwind/EXTERNAL55_ADMISSION.json','control/external_val_newwind/PROPOSAL_APPROVED.json','control/external_val_newwind/SOURCE_DEPLOYED.json'])
  elif continuation.get('phase')=='active':
   try:
    assert continuation['schema']=='v4_effective_budget55_continuation_v1'and continuation['effective_LES_ceiling_card_hours']==55 and continuation['total_card_hours']==80
    assert continuation['mandatory_test_runs']==6 and continuation['old_campaign_naturally_terminal_verified']is True
    assert continuation['old_campaign_identity']['alive']is False and continuation['no_other_live_LES']is True and continuation['no_old_program_restart']is True
    L,T,h=(float(continuation[key])for key in('admission_LES_card_hours','admission_total_card_hours','max_hours'))
    assert all(math.isfinite(x)and x>=0 for x in(L,T,h))and math.isclose(h,min(55-L-.2,(80-T-.2)/2),rel_tol=1e-9,abs_tol=1e-9)
    assert math.isclose(float(continuation['guarded_LES_upper_bound_card_hours']),L+h,rel_tol=1e-9,abs_tol=1e-9)and L+h<=55
    assert math.isclose(float(continuation['guarded_total_upper_bound_card_hours']),T+2*h,rel_tol=1e-9,abs_tol=1e-9)and T+2*h<=80
    assert continuation['guard']['mechanism']=='existing run_case --max-hours'and continuation['guard']['only_new_owned_children_may_stop']is True
    continuation_valid=True
   except Exception:continuation_valid=False
   result['effective_budget55_continuation_valid']=continuation_valid
   result['effective_budget55_continuation_mechanism']='canonical_single_LES_card_plus_two_total_card_guard'
   self.check('resources','effective_user55_new_run_guard_contract',continuation_valid,continuation,['control/BUDGET55_EFFECTIVE_CONTINUATION_20261117.json'])
  result['conservative_raw_ledger_budget']=budget(events,now,index,authority['user_authorized_LES_card_hours']);result['no_CUDA_join_exclusions']=join_proof
  result['logical_stage_card_hours']=logical_budget(measured_events,now,index)
  result['logical_stage_rule']='stage1:LES;stage3:train/pilot/checkpoint;stage5:interval or stage5B prefix;stage6d:explicit stage6d or stage4_stage6d_true_velocity_ceiling prefix;stage4:remaining stage4 prefix;stage2:remaining synthesis/qualification'
  self.check('resources','physical_card_union_budget',result['total_within80']and result['LES_within_authorized_budget']and not result['errors'],result,['control/gpu_jobs.jsonl','control/BUDGET_AUTHORIZATION_20261117.json'])
  self.check('resources','all_required_GPU_jobs_closed',not result['open_jobs'],result['open_jobs'])
  util=utilization(lines(inside(self.root,'logs/gpu_utilization.jsonl')),min([x['time_unix']for x in events]or[time.time()]))
  self.facts['GPU_utilization']=util;self.check('resources','utilization_history_reportable',util['available'],util,['logs/gpu_utilization.jsonl'])

 def result(self):
  for stage,method in(('stage1',self.stage1),('stage2',self.stage2),('stage3',self.stage3),('stage4',self.stage4),('stage5A',self.stage5A),('stage5B',self.stage5B),('resources',self.resources)):self.safe(stage,method)
  stages={stage:all(x['status']in('pass','exception')for x in self.checks if x['stage']==stage)for stage in('stage1','stage2','stage3','stage4','stage5A','stage5B','resources')}
  self.facts['small_example']=example_metadata_status(self.root)
  scientific=all(stages.values());snapshot=inside(self.root,'report/SCIENTIFIC_AUDIT_V4.json')
  base={'schema':'plume_wind_velocity_v4_completion_audit_v1','time_utc':datetime.now(timezone.utc).isoformat(),'partial_mode':self.partial,
   'stage_complete':stages,'scientific_complete':scientific,'checks':self.checks,'facts':self.facts,
   'verification_scope':'Only JSON/JSONL/CSV/source metadata; no NN, image arrays, LES arrays, nc, checkpoints or main protected payloads opened; finalweight hashes reused from trainingCOMPLETE',
   'goal_status_not_updated':True}
  if scientific and not snapshot.exists():atomic(snapshot,base)
  proof=self.doc('control/FINAL_RETURN_VERIFIED.json',{});ready=self.doc('control/FINAL_RETURN_READY.json',{})
  ready_errors=return_ready_binding_errors(proof,ready)
  expected_weights={r['seed']:r for r in self.facts.get('model',{}).get('weights',[])}
  delivered={r['seed']:r for r in proof.get('weights_verified',[])}
  delivery=bool(scientific and self.facts['small_example']['complete']and snapshot.is_file()and not ready_errors and proof.get('verified')is True and proof.get('scientific_audit_sha256')==metadata_sha(snapshot)
   and proof.get('files_verified',0)>0 and bool(proof.get('archive',{}).get('path'))and len(proof.get('archive',{}).get('sha256',''))==64 and proof.get('archive',{}).get('bytes',0)>0
   and set(delivered)=={7,17,27}and all(delivered[s]['sha256']==expected_weights[s]['sha256']and delivered[s]['bytes']==expected_weights[s]['bytes']for s in delivered)
   and proof.get('small_example',{}).get('path')=='example/complete_25m_example.npz'and proof.get('small_example',{}).get('complete')is True and proof.get('small_example',{}).get('gsd_m')==25
   and proof.get('image_array_files_outside_example')==0 and proof.get('raw_les_arrays_returned')==0)
  return{**base,'scientific_audit_snapshot':'report/SCIENTIFIC_AUDIT_V4.json'if snapshot.exists()else None,
   'scientific_audit_sha256':metadata_sha(snapshot)if snapshot.exists()else None,'return_complete':delivery,
   'goal_complete_verified':scientific and delivery,'return_proof':proof or None,
   'return_ready_receipt':'control/FINAL_RETURN_READY.json'if ready else None,'return_ready_binding_errors':ready_errors,
   'completed_components':[s for s,v in stages.items()if v],'pending_components':[s for s,v in stages.items()if not v]}

def self_test():
 batch_draws_self_test()
 native_shadow_provenance_self_test()
 events=[{'event':kind,'time_unix':stamp,'pid':pid,'job_id':job,'stage':stage,'device':device}for kind,stamp,pid,job,stage,device in[
  ('start',0,1,'a','les','GPU-abc'),('start',1800,2,'b','train','abc'),('end',3600,1,'a','les','GPU-abc'),('end',5400,2,'b','train','abc')]]
 x=budget(events,5400);assert x['total_card_hours']==1.5 and x['LES_card_hours']==1 and x['stage_card_hours']['train']==1 and not x['errors']
 assert merge_seconds([(0,80*3600)])/3600==80
 final={'minimum48_unmet_due_to_budget':True,'stop_reason':BUDGET_STOP_REASON,'les_stage_complete':True,'final_train_runs':27,'accepted_train_runs':27,'forecast_pool_card_hours':{'48':50.01}}
 checkpoint={'accepted_train_runs':24,'forecast_observed_families':sorted(FAMILY_NAMES)};complete={'status':'complete','new_train_flow_runs':24}
 assert reduced_pool_exception(27,final,checkpoint,complete)
 assert not reduced_pool_exception(27,{**final,'forecast_pool_card_hours':{'48':50.}},checkpoint,complete)
 assert not reduced_pool_exception(27,final,{**checkpoint,'forecast_observed_families':sorted(FAMILY_NAMES)[:3]},complete)
 assert not reduced_pool_exception(27,final,checkpoint,{**complete,'status':'running'})
 assert not reduced_pool_exception(27,{**final,'stop_reason':'some budget reason'},checkpoint,complete)
 assert not reduced_pool_exception(48,{**final,'final_train_runs':48,'accepted_train_runs':48},checkpoint,complete)
 assert actual_training_step([{'step':20000,'seed':7,'cal2':{}},{'step':19000,'seed':7,'loss':1.,'grad_norm':2.},{'step':20000,'seed':17,'loss':1.,'grad_norm':2.}],7)==19000
 ready={'ready':True,'scientific_audit_sha256':'a'*64,'archive':{'path':'/own/return_packages/final.tar.gz','sha256':'b'*64,'bytes':1234},'files':17,'small_example':{'path':'example/complete_25m_example.npz','complete':True,'gsd_m':25}}
 proof={'scientific_audit_sha256':ready['scientific_audit_sha256'],'archive':{**ready['archive'],'local_path':'C:/own/final.tar.gz'},'files_verified':17,'small_example':dict(ready['small_example'])}
 assert not return_ready_binding_errors(proof,ready)
 assert return_ready_binding_errors(proof,{})
 for field,changes in(('archive',{'path':'/another/package.tar.gz'}),('archive',{'sha256':'c'*64}),('archive',{'bytes':1235}),('small_example',{'path':'example/arbitrary.npz'}),('small_example',{'complete':False}),('small_example',{'gsd_m':10})):
  assert return_ready_binding_errors({**proof,field:{**proof[field],**changes}},ready)
 assert return_ready_binding_errors({**proof,'files_verified':16},ready)
 assert return_ready_binding_errors({**proof,'scientific_audit_sha256':'d'*64},ready)
 try:read(Path('synthetic_unopened_test.npy'));raise AssertionError('array allowed')
 except ValueError:pass
 print(json.dumps({'passed':True,'scope':'CPU metadata only: observed batch draws/strict resume duplicates/ranges,physical-card overlap,80h boundary,24-to47 authorized budget exception,actual-step log,server package receipt binding and prohibited-array-open guards'}))

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path);p.add_argument('--partial',action='store_true');p.add_argument('--output',default='report/AUDIT_V4.json');p.add_argument('--require-return',action='store_true');p.add_argument('--self-test',action='store_true');a=p.parse_args()
 if a.self_test:self_test();return
 if not a.root:p.error('--root required')
 root=a.root.resolve();requirements=read(root/'REQUIREMENTS.json');plan=read(root/'control/FINAL_PLAN.json')
 if root.name!='20261116_plume_wind_velocity_v4'or not requirements or not plan:p.error('Own root REQUIREMENTS.json and FINAL_PLAN.json required')
 result=Audit(root,a.partial).result();atomic(inside(root,a.output),result)
 print(json.dumps({'scientific_complete':result['scientific_complete'],'return_complete':result['return_complete'],'goal_complete_verified':result['goal_complete_verified'],'completed_components':result['completed_components'],'pending_components':result['pending_components']}))
 if not a.partial and not(result['goal_complete_verified']if a.require_return else result['scientific_complete']):raise SystemExit(2)
if __name__=='__main__':main()
