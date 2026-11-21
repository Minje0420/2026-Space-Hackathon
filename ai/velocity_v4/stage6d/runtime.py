"""Calibration-only mass adaptation for final v4 velocity checkpoints.

Imported on demand by future Stage4 children. It never loads validation/test
arrays to fit anything, does not select velocity checkpoints, and never writes
to the original main or frozen mass project. Stage4 owns GPU lifetime events.
"""
from pathlib import Path
import hashlib,importlib.util,json,os,sys,time
import numpy as np
import torch

PACKAGE_SHA='2abd86fe1000cfaaad9f909a8e6c300bcef98d7ed4e2c8a4141b06b60ac005ab'
NEW_PATHS=('mass_v1','mass_v1_recalibrated','mass_hybrid')
OLD_PATHS=('blend_cal','ime_p95_cal','direct_flux')
_PACKAGES={}
_CONFIGS={}
_VERIFIED_COMPOSITES=set()

def _read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def _rows(path):return [json.loads(s) for s in Path(path).read_text(encoding='utf-8-sig').splitlines() if s.strip()]
def _sha(path):
 with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def _write(path,value):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
 temporary=path.with_name(path.name+f'.{os.getpid()}.pending')
 temporary.write_text(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8');temporary.replace(path)
def _root(engine):return Path(engine.root).resolve()
def _own(root,path):
 p=(root/path).resolve()
 if not p.is_relative_to(root.resolve()):raise ValueError('Stage6d output escapes own v4 root')
 return p
def _calibration_module(root):
 folder=str(root/'stage6d')
 if folder not in sys.path:sys.path.insert(0,folder)
 import calibration
 return calibration
def _package(root):
 key=str(root)
 if key in _PACKAGES:return _PACKAGES[key]
 folder=root/'stage6d/mass_package'
 if not folder.is_dir():folder=root.parent/'20261116_plume_wind_mass_v1/package'
 manifest=_read(folder/'FROZEN_HASHES.json')
 if manifest['aggregate_sha256']!=PACKAGE_SHA:raise RuntimeError('Frozen mass package identity changed')
 spec=importlib.util.spec_from_file_location('stage6d_frozen_mass',folder/'__init__.py',submodule_search_locations=[str(folder)])
 module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
 _PACKAGES[key]=module
 return module
def _guard(root):
 if (root/'control/STOP_GPU').exists() or (root/'STOP_GPU').exists():raise RuntimeError('v4 GPU budget stop before Stage6d work')

def calibration_descriptors(root):
 """Exact-role descriptors only. No evaluation catalog or test role is read."""
 mass=root.parent/'20261116_plume_wind_mass_v1';result=[]
 for folder in ('tcal_main','tcal'):
  d=_read(mass/'data'/folder/'DATASET.json')
  if d['role']!='cal':raise RuntimeError('Mass target descriptor is not calibration-role')
  for sigma in (25,50,100,200,400):result.append({**d,'name':folder+f'_n{sigma:03d}','sigma':sigma})
 d=_read(mass/'data/les_cal_rb/DATASET.json')
 if d['role']!='cal':raise RuntimeError('Main archive descriptor is not calibration-role')
 result.append(d)
 d=_read(root/'data/evaluation/cal2/DATASET.json')
 if d['role']!='cal' or d['name']!='cal2' or not d.get('choice_eligible'):raise RuntimeError('Accepted frozen cal2 is required')
 d['arrays']={k:str(root/v) for k,v in d['arrays'].items()};d['metadata']=str(root/d['metadata']);result.append(d)
 return result

def _family(name):
 if name.startswith('tcal_main_'):return 'tcal_main'
 if name.startswith('tcal_'):return 'tcal'
 return name
def _tensor(array,device):return torch.as_tensor(np.array(array,copy=True),device=device)
def _inputs(rows,device):
 times=torch.tensor([r['frame_times_s'] for r in rows],device=device,dtype=torch.float32)
 gsd=torch.tensor([r['gsd_m'] for r in rows],device=device,dtype=torch.float32)
 source=torch.tensor([[r['source_row'],r['source_col']] for r in rows],device=device,dtype=torch.float32)
 return times,gsd,source


def _cache_reusable(path,name,expected_n):
 """A cache is reusable only after its atomic terminal JSON was published."""
 path=Path(path);terminal=path.with_suffix('.json')
 if not path.exists() and not terminal.exists():return False
 if not path.is_file() or not terminal.is_file():raise RuntimeError('Incomplete calibration cache; preserve and inspect: '+str(path))
 known=_read(terminal)
 if not(path.stat().st_size>0 and known.get('name')==name and known.get('role')=='cal' and known.get('n')==expected_n and known.get('no_reporting_data_read')is True):
  raise RuntimeError('Calibration cache terminal metadata differs: '+str(path))
 return True

@torch.no_grad()
def _gather(model,engine,descriptor,folder,batch_size=8):
 root=_root(engine);name=descriptor['name'];target=folder/(name+'.npz')
 if descriptor['role']!='cal':raise RuntimeError('Stage6d fitting attempted to read non-calibration data')
 rows=_rows(descriptor['metadata'])
 if _cache_reusable(target,name,len(rows)):return target
 if not all(r.get('les_role',r.get('role'))=='cal' for r in rows):raise RuntimeError('Calibration row role differs')
 arrays={k:np.load(v,mmap_mode='r',allow_pickle=False) for k,v in descriptor['arrays'].items() if k in ('clean','noise_unit','noisy')}
 from evaluate_stage4 import prepare_observed_mass,new_emission_predictions
 buffers={};started=time.time()
 for begin in range(0,len(rows),batch_size):
  _guard(root);rr=rows[begin:begin+batch_size];sl=slice(begin,begin+len(rr));device=engine.device
  if 'sigma' in descriptor:x=_tensor(arrays['clean'][sl],device)+float(descriptor['sigma'])*_tensor(arrays['noise_unit'][sl],device)
  else:x=_tensor(arrays['noisy'][sl],device)
  times,gsd,source=_inputs(rr,device)
  with torch.autocast(device_type=torch.device(device).type,enabled=False):
   field=model(x.float(),(times[:,1:]-times[:,:-1]).float(),gsd.float()).float()
   prepared=prepare_observed_mass(engine,x.float(),rr)
   old=new_emission_predictions(engine,field,prepared)
   new=_package(root).estimate_emission(x.float(),times,gsd,source,field,return_diagnostics=True)
  values={'new':new['emission_kgph'],'noise_hat':new['noise_hat_ppm_m'],'gsd':gsd,
          'truth':torch.tensor([r['emission_mean_kgph'] for r in rr],device=device,dtype=torch.float64),
          'old_blend_cal':old['blend_cal'],'old_ime_p95_cal':old['ime_p95_cal']}
  for key,value in values.items():buffers.setdefault(key,[]).append(value.detach())
 folder.mkdir(parents=True,exist_ok=True)
 with target.open('xb') as stream:np.savez(stream,**{k:torch.cat(v).cpu().numpy() for k,v in buffers.items()})
 _write(target.with_suffix('.json'),{'name':name,'role':'cal','n':len(rows),'elapsed_seconds':time.time()-started,'no_reporting_data_read':True})
 return target

@torch.no_grad()
def _choose_old(files,device):
 """Existing blend/IME reference chosen on cal20 only, with family weights."""
 family_counts={}
 for name,_ in files:family_counts[_family(name)]=family_counts.get(_family(name),0)+1
 scores={}
 for path in ('ime_p95_cal','blend_cal'):
  score=torch.zeros(7,device=device,dtype=torch.float64)
  for name,file in files:
   with np.load(file,allow_pickle=False) as archive:
    old=_tensor(archive['old_'+path],device).double();truth=_tensor(archive['truth'],device).double()
   errors=(old-truth).abs()/truth
   score+=torch.stack([(errors<=percent/100).double().mean() for percent in (20,15,10,25,30,40,50)])/family_counts[_family(name)]/len(family_counts)
  scores[path]=score.cpu().tolist()
 selected=max(scores,key=lambda key:tuple(scores[key]))
 return selected,{'selected':selected,'weighted_success_tie_order':[20,15,10,25,30,40,50],'scores':scores,'role':'cal','family_weighting':'equal tcal_main/tcal/les_cal_rb/cal2; equal noise levels within target families'}

@torch.no_grad()
def _ensure_new_models_locked(models,engine,checkpoint_sources):
 """Called before Stage4 validation arrays open, after final velocity choice."""
 root=_root(engine);binding={int(row['seed']):row for row in checkpoint_sources}
 for seed,model in sorted(models.items()):
  source=f'v4_seed{seed}';folder=root/'stage6d/new_models'/source;frozen=folder/'FROZEN.json'
  if frozen.exists():
   known=_read(frozen)
   if known['checkpoint']!=binding[seed] or known['mass_package_aggregate_sha256']!=PACKAGE_SHA:raise RuntimeError('Frozen model/mass adaptation binding differs')
   attach_model_route(model,seed,root);continue
  descriptors=calibration_descriptors(root);started=time.time()
  sys.path.insert(0,str(root/'stage7'))
  from wait_policy import stage_start,stage_finished,update_from_progress
  wait_stage='Stage6d calibration '+source
  stage_start(wait_stage,900,'One frozen velocity source; 5600 calibration cases, GPU inference and residual/route fitting; prior legacy5600cases/2cards took273s; conservative15min pernewseed',root=root)
  _write(folder/'START.json',{'source':source,'seed':seed,'calibration_sets':[d['name'] for d in descriptors],
    'velocity_checkpoint':binding[seed],'mass_package_aggregate_sha256':PACKAGE_SHA,'roles':['cal'],'time_unix':started,'velocity_checkpoint_selection_changed':False})
  files=[];completed_cases=0;total_cases=sum(len(_rows(d['metadata'])) for d in descriptors)
  for d in descriptors:
   target=_gather(model,engine,d,folder/'raw_cal');files.append((d['name'],target))
   completed_cases+=len(_rows(d['metadata']))
   update_from_progress(wait_stage,completed_cases,total_cases,time.time()-started,root=root)
  old_path,old_report=_choose_old(files,engine.device);_write(folder/'OLD_PATH_CHOICE.json',old_report)
  records=[]
  for name,file in files:
   chosen=folder/'fit_cal'/(name+'.npz');chosen.parent.mkdir(parents=True,exist_ok=True)
   expected_n=_read(file.with_suffix('.json'))['n']
   if not _cache_reusable(chosen,name,expected_n):
    with np.load(file,allow_pickle=False) as z:
     with chosen.open('xb') as stream:np.savez(stream,new=z['new'],old=z['old_'+old_path],noise_hat=z['noise_hat'],gsd=z['gsd'],truth=z['truth'])
    _write(chosen.with_suffix('.json'),{'name':name,'role':'cal','n':expected_n,'no_reporting_data_read':True,'source_raw_cal':str(file)})
   records.append({'name':name,'role':'cal','path':str(chosen)})
  source_binding={'checkpoint':binding[seed],'old_mass_path':old_path,'velocity_choice_set':'cal2','velocity_choice_uses_emission':False,'mass_choice_roles':['cal']}
  config,report=_calibration_module(root).fit_source(records,source,device=engine.device,source_binding=source_binding)
  config['old_mass_path']=old_path;_write(folder/'CONFIG.json',config);_write(folder/'CAL_REPORT.json',report)
  files_to_freeze=['CONFIG.json','OLD_PATH_CHOICE.json','CAL_REPORT.json']
  hashes={name:{'sha256':_sha(folder/name),'bytes':(folder/name).stat().st_size} for name in files_to_freeze}
  value={'schema':'stage6d_new_model_mass_bundle_v1','source':source,'checkpoint':binding[seed],
    'mass_package_aggregate_sha256':PACKAGE_SHA,'files':hashes,'calibration_records':records,'old_mass_path':old_path,
    'frozen_unix':time.time(),'elapsed_seconds':time.time()-started,'selection_roles':['cal'],'velocity_checkpoint_selection_changed':False}
  _write(frozen,value);attach_model_route(model,seed,root)
  stage_finished(wait_stage,root=root,details={'source':source,'calibration_cases':total_cases,'selection_roles':['cal'],'frozen':str(frozen.relative_to(root))})
 return {f'v4_seed{seed}':_read(root/'stage6d/new_models'/f'v4_seed{seed}'/'FROZEN.json') for seed in models}


@torch.no_grad()
def ensure_new_models(models,engine,checkpoint_sources):
 """One shared lock serializes helper and future Stage4 bundle fitting/reuse."""
 import fcntl  # Server-only calibration; other runtime helpers stay portable.
 root=_root(engine);folder=root/'stage6d/new_models';folder.mkdir(parents=True,exist_ok=True)
 _guard(root)
 with (folder/'.calibration.lock').open('a+b') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  _guard(root)
  return _ensure_new_models_locked(models,engine,checkpoint_sources)

ensure_new_models._shared_calibration_lock=True

def attach_model_route(model,seed,root):
 source=f'v4_seed{seed}';folder=Path(root)/'stage6d/new_models'/source
 if not (folder/'FROZEN.json').exists():raise RuntimeError('Calibrated model mass bundle must be frozen before reporting')
 frozen=_read(folder/'FROZEN.json');binding=frozen['files']['CONFIG.json']
 if (folder/'CONFIG.json').stat().st_size!=binding['bytes'] or _sha(folder/'CONFIG.json')!=binding['sha256']:
  raise RuntimeError('Frozen Stage6d model mass configuration changed')
 config=_read(folder/'CONFIG.json');_CONFIGS[(str(Path(root).resolve()),source)]=config
 model._stage6d_source_name=source
 return config

@torch.no_grad()
def new_model_outputs(model,engine,field,noisy,rows,prepared,old_emissions):
 root=_root(engine);source=getattr(model,'_stage6d_source_name',None)
 if source is None:raise RuntimeError('New velocity model has no frozen Stage6d calibration route')
 config=_CONFIGS[(str(root),source)]
 times,gsd,position=_inputs(rows,noisy.device)
 new=_package(root).estimate_emission(noisy.float(),times,gsd,position,field,return_diagnostics=True)
 old=old_emissions[config['old_mass_path']]
 result=_calibration_module(root).apply_rule(new['emission_kgph'],old,new['noise_hat_ppm_m'],gsd,config,return_diagnostics=True,source_name=source)
 return {'mass_v1':new['emission_kgph'],'mass_v1_recalibrated':result['new_recalibrated'],'mass_hybrid':result['predictions']}

def _stage7_pre_registration(root):
 """Immutable method/dataset list registered before any test scene existed."""
 path=root/'stage7/COMPOSITE_PRE_REGISTRATION_SEAL.json'
 receipt=_read(root/'stage7/PRE_REGISTRATION_CREATED.json')
 if path.stat().st_size!=receipt['bytes'] or _sha(path)!=receipt['sha256']:
  raise RuntimeError('Stage7 preregistered composite protocol changed')
 protocol=_read(path)
 if not(protocol.get('sealed') and protocol.get('preregistered_before_test_generation')):
  raise RuntimeError('Stage7 protocol was not sealed before test generation')
 expected_methods=[f'seed{seed}_{mass}' for seed in (7,17,27) for mass in (*OLD_PATHS,*NEW_PATHS)]
 expected_comparisons=['sealed_target','sealed_general','stageD','truth_velocity']+[f'{source}_{mass}' for source in ('stageD','sealed_target','sealed_general') for mass in ('mass_v1_recalibrated','mass_hybrid')]
 expected_methods+=expected_comparisons+['true_field_'+mass for mass in OLD_PATHS]
 expected_sets=['test2','test2_i20']+[f'{family}_n{level:03d}' for family in ('ttest2','ttest2_i20','ttest2_i30') for level in (25,50,100,200,400)]
 if protocol['full_method_list']!=expected_methods or protocol['comparison_methods']!=expected_comparisons or protocol['allowed_test_sets']!=expected_sets:
  raise RuntimeError('Stage7 comparison names or paired test set list differ')
 if protocol['mass_package_aggregate_sha256']!=PACKAGE_SHA:
  raise RuntimeError('Stage7 frozen mass package differs')
 for source,record in protocol['legacy_calibration_config_records'].items():
  component=_own(root,record['path'])
  if component.stat().st_size!=record['bytes'] or _sha(component)!=record['sha256']:
   raise RuntimeError('Stage7 frozen legacy calibration changed: '+source)
 return {'path':str(path.relative_to(root)),'sha256':receipt['sha256'],'bytes':receipt['bytes'],
         'full_method_list':protocol['full_method_list'],'comparison_methods':protocol['comparison_methods'],
         'allowed_test_sets':protocol['allowed_test_sets'],'legacy_calibration_config_records':protocol['legacy_calibration_config_records']}

def bind_composite_seal(root,parent_seal_path,parent_seal):
 """Seal mass configs before the first test claim, without editing parent seal."""
 root=Path(root).resolve();path=root/'stage6d/NEW_MODEL_COMPOSITE_SEAL.json'
 expected={f'v4_seed{int(value["seed"])}':value for value in parent_seal['checkpoint_records'].values()}
 bundles={source:_read(root/'stage6d/new_models'/source/'FROZEN.json') for source in expected}
 if path.exists():
  seal=_read(path)
  if seal['parent_checkpoint_records']!=parent_seal['checkpoint_records'] or seal['bundles']!=bundles or seal['mass_package_aggregate_sha256']!=PACKAGE_SHA:raise RuntimeError('Frozen composite model/mass seal differs')
  if str(path) not in _VERIFIED_COMPOSITES:
   if seal.get('stage7_pre_registration')!=_stage7_pre_registration(root):raise RuntimeError('Stage7 protocol differs from final composite seal')
   if _sha(parent_seal_path)!=seal['parent_final_seal_sha256']:raise RuntimeError('Parent final seal changed after composite sealing')
   for relative,expected_sha in seal['source_sha256'].items():
    if _sha(_own(root,relative))!=expected_sha:raise RuntimeError('Composite sealed source changed: '+relative)
   for source,bundle in bundles.items():
    for relative,record in bundle['files'].items():
     file=_own(root,Path('stage6d/new_models')/source/relative)
     if file.stat().st_size!=record['bytes'] or _sha(file)!=record['sha256']:raise RuntimeError('Frozen calibration component changed: '+str(file))
   _VERIFIED_COMPOSITES.add(str(path))
  return seal
 claims=root/'control/stage4_test_once'
 if claims.exists() and any(claims.glob('*.json')):raise RuntimeError('Cannot introduce Stage6d mass adaptation after test claims')
 for source,record in expected.items():
  bundle=bundles[source]
  if bundle['checkpoint']['sha256']!=record['sha256'] or bundle['checkpoint']['seed']!=record['seed']:raise RuntimeError('Model checkpoint and mass bundle differ')
  for relative,component in bundle['files'].items():
   file=_own(root,Path('stage6d/new_models')/source/relative)
   if file.stat().st_size!=component['bytes'] or _sha(file)!=component['sha256']:raise RuntimeError('Frozen calibration component changed before composite sealing')
 registration=_stage7_pre_registration(root)
 closure=['stage6d/runtime.py','stage6d/calibration.py','model/evaluate_stage4.py','model/evaluate_interval_partB.py','stage6d/mass_package/FROZEN_HASHES.json',
          'stage7/COMPOSITE_PRE_REGISTRATION_SEAL.json','stage7/evaluation.py','stage7/generate_paired_tests.py','stage7/paired_report.py','model/report_stage4.py']
 source_hashes={relative:_sha(root/relative) for relative in closure}
 package_manifest=_read(root/'stage6d/mass_package/FROZEN_HASHES.json')
 if package_manifest['aggregate_sha256']!=PACKAGE_SHA:raise RuntimeError('Portable frozen mass package identity differs')
 # Reuse the once-verified copy's fixed file bindings; the first later phase
 # verifies this small source closure once per process, never per batch.
 source_hashes.update({'stage6d/mass_package/'+relative:record['sha256'] for relative,record in package_manifest['files'].items()})
 source_hashes.update({record['path']:record['sha256'] for record in registration['legacy_calibration_config_records'].values()})
 seal={'schema':'stage6d_velocity_plus_mass_composite_seal_v1','sealed':True,'created_unix':time.time(),
   'parent_final_seal':str(Path(parent_seal_path).relative_to(root)),'parent_final_seal_sha256':_sha(parent_seal_path),
   'parent_checkpoint_records':parent_seal['checkpoint_records'],'mass_package_aggregate_sha256':PACKAGE_SHA,
   'bundles':bundles,'source_sha256':source_hashes,
   'stage7_pre_registration':registration,'full_method_list':registration['full_method_list'],
   'comparison_methods':registration['comparison_methods'],'allowed_test_sets':registration['allowed_test_sets'],
   'new_seed_mass_paths':list(NEW_PATHS),'truth_diagnostic_mass_paths':list(OLD_PATHS),
   'calibration_roles':['cal'],'reporting_choice':False,'test_once':True,'post_test_changes_allowed':False}
 _write(path,seal)
 _VERIFIED_COMPOSITES.add(str(path))
 return seal

def mock_calibration_smoke(root):
 """Small constant-field geometry and cal-only fit/apply, no neural replay."""
 import tempfile
 base=Path(root)/'stage6d';base.mkdir(parents=True,exist_ok=True)
 with tempfile.TemporaryDirectory(prefix='runtime_smoke_',dir=base) as tmp:
  p=Path(tmp)/'cal2.npz';n=100;truth=torch.linspace(100,300,n,device='cuda',dtype=torch.float64)
  new=.5*truth;old=.65*truth;g=torch.tensor([2.5,5.,10.,25.,32.5],device='cuda').repeat_interleave(20);noise=torch.full((n,),100.,device='cuda')
  # The supplied velocity is a constant eastward field. Operational inputs and
  # the flat-field reduction do not use the emission labels.
  field=torch.zeros((n,2,4,4),device='cuda');field[:,0]=5
  assert bool((field.mean((-2,-1))[:,0]==5).all())
  with p.open('xb') as stream:np.savez(stream,new=new.cpu().numpy(),old=old.cpu().numpy(),noise_hat=noise.cpu().numpy(),gsd=g.cpu().numpy(),truth=truth.cpu().numpy())
  config,report=_calibration_module(Path(root)).fit_source([{'name':'cal2','role':'cal','path':str(p)}],'v4_seed7',device='cuda',source_binding={'mock':True})
  out=_calibration_module(Path(root)).apply_rule(new,old,noise,g,config,return_diagnostics=True,source_name='v4_seed7')
  assert bool(torch.isfinite(out['predictions']).all())
  assert int(((out['predictions']-truth).abs()/truth<=.2).sum())==n
 result={'passed':True,'n':n,'constant_east_field_mps':5,'roles':['cal'],'actual_model_loaded':False,'test_arrays_opened':False}
 _write(Path(root)/'stage6d/NEW_MODEL_RUNTIME_SMOKE.json',result)
 return result
