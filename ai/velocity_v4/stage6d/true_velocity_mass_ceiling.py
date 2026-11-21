"""Supplemental frozen-mass/true-field diagnostic on NEW VALIDATION ONLY.

Never generates data, fits a rule, loads a velocity checkpoint, opens test-role
payloads or changes the preregistered31-method/17-test experiment. With no
--execute flag, inspect metadata readiness only; numpy/torch are not imported.
"""
from __future__ import annotations
import argparse,csv,hashlib,importlib.util,json,math,os,shutil,sys,time
from pathlib import Path

PACKAGE_SHA='2abd86fe1000cfaaad9f909a8e6c300bcef98d7ed4e2c8a4141b06b60ac005ab'
PACKAGE_MANIFEST_SHA='ee2808fa5b5a70ff70d28cac43e81d90f9164f7d146f6f2ebe0ce4f3656d23a5'
METHOD='true_field_frozen_mass_v1'
TOL=(10,15,20,25,30,40,50)
VALIDATION_NAMES=('val2',*[f'tval2_n{n:03d}'for n in(25,50,100,200,400)])
INTERVALS=(2,4,6,8,12,16,20,24,30,40,50)
SCOPE='Supplemental validation-only frozen-mass diagnostic; no selection/refit; outside preregistered test method list'

def new_interval_names():
 return tuple(f'new_les_dt{arm}_{family}_{level}_i{interval:02d}'for interval in INTERVALS
  for arm,family,level in [('A','val2','base'),*[('A','tval2',f'n{n:03d}')for n in(25,50,100,200)],*[('B','tval2',f'r{n:03d}')for n in(50,200)]])

def expected_names(scope='all-new-reporting'):
 if scope=='validation':return tuple(VALIDATION_NAMES)
 if scope=='new-intervalB':return new_interval_names()
 if scope=='all-new-reporting':return tuple(VALIDATION_NAMES)+new_interval_names()
 raise ValueError('Unknown reporting scope')

def inside(root,relative):
 p=(Path(root)/relative).resolve()
 if not p.is_relative_to(root):raise ValueError('Diagnostic path escapes own v4 root')
 if any(part.startswith(('test2','ttest2'))for part in p.relative_to(root).parts):raise ValueError('Diagnostic cannot read test-role paths')
 return p

def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def put(path,value):
 path=Path(path);temporary=path.with_name(path.name+'.pending')
 temporary.write_text(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8');temporary.replace(path)

def descriptor_paths(root,scope):
 out={name:'data/evaluation/'+name for name in VALIDATION_NAMES if name in expected_names(scope)}
 if scope in('new-intervalB','all-new-reporting'):
  catalog=read(inside(root,'interval/partB/ALL_SETS.json'))
  rows=[r for r in catalog['sets']if r.get('source_variant')=='new']
  if len(rows)!=77 or{r['name']for r in rows}!=set(new_interval_names()):raise ValueError('Exact77 new validation-only interval descriptors required')
  out.update({r['name']:r['dataset']for r in rows})
 if set(out)!=set(expected_names(scope)):raise ValueError('Supplemental reporting population differs')
 return out

def prepare(root,scope):
 """Read JSON metadata and file stats only; never open array/model payloads."""
 roots=descriptor_paths(root,scope);catalog=read(inside(root,'data/LES_SOURCES.json'))
 sources={r['run_id']:r for r in catalog['sources']if r.get('origin')=='v4'and r.get('accepted')is True}
 prepared=[]
 for name in expected_names(scope):
  folder=inside(root,roots[name]);descriptor=folder/'DATASET.json';info=read(descriptor)
  if info['name']!=name or info['role']!='val' or info['source_origin']!='v4':raise ValueError('Only new validation-role descriptors allowed')
  if info.get('training_eligible')is not False or info.get('choice_eligible')is not False:raise ValueError('Reporting set has selection/training eligibility')
  frozen=read(folder/'FROZEN_HASHES.json')
  if frozen.get('frozen_before_scoring')is not True:raise ValueError('Dataset not frozen before scoring')
  metadata_path=inside(root,info['metadata']);rows=[json.loads(line)for line in metadata_path.read_text(encoding='utf-8-sig').splitlines()if line]
  if len(rows)!=info['samples']or[r['index']for r in rows]!=list(range(len(rows))):raise ValueError('Frozen full-population order differs')
  for row in rows:
   if any(row.get(key)not in(None,'val')for key in('role','evaluation_role','les_role')):raise ValueError('Non-validation metadata row')
   source=sources.get(row.get('les_run_id',row.get('run_id')))
   if source is None or source['role']!='val':raise ValueError('Reporting row is not bound to an accepted new val source')
   if not math.isfinite(float(row['emission_mean_kgph']))or row['emission_mean_kgph']<=0:raise ValueError('Invalid reporting truth')
  bindings={}
  for key in('noisy','velocity'):
   relative=info['arrays'][key];path=inside(root,relative);binding=info['files'][relative]
   if path.stat().st_size!=binding['bytes']or frozen['files'][relative]!=binding or len(binding['sha256'])!=64:raise ValueError('Frozen array stat/hash binding differs')
   bindings[key]={'path':relative,**binding}
  meta_binding=info['files'][info['metadata']]
  if metadata_path.stat().st_size!=meta_binding['bytes']or sha(metadata_path)!=meta_binding['sha256']:raise ValueError('Frozen metadata hash differs')
  prepared.append({'name':name,'dataset':roots[name],'info':info,'rows':rows,'descriptor_sha256':sha(descriptor),
   'metadata_binding':{'path':info['metadata'],**meta_binding},'array_bindings':bindings})
 return prepared

def frozen_package(root):
 folder=inside(root,'stage6d/mass_package');manifest_path=folder/'FROZEN_HASHES.json'
 if sha(manifest_path)!=PACKAGE_MANIFEST_SHA:raise ValueError('Frozen mass manifest identity changed')
 manifest=read(manifest_path)
 if manifest['aggregate_sha256']!=PACKAGE_SHA:raise ValueError('Frozen mass package differs')
 for relative,binding in manifest['files'].items():
  path=(folder/relative).resolve()
  if not path.is_relative_to(folder)or path.suffix not in('.py','.json','.md'):raise ValueError('Unexpected package dependency')
  if path.stat().st_size!=binding['bytes']or sha(path)!=binding['sha256']:raise ValueError('Frozen mass package file changed: '+relative)
 spec=importlib.util.spec_from_file_location('v4_true_velocity_mass_package',folder/'__init__.py',submodule_search_locations=[str(folder)])
 module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
 return module

def guard(root):
 if any((root/name).exists()for name in('STOP_GPU','control/STOP_GPU')):raise RuntimeError('Whole-project GPU stop; diagnostic not admitted')
 if shutil.disk_usage(root).free<30_000_000_000:raise RuntimeError('User30GB disk floor reached')

def render(root,output,names):
 summaries=[];text=['Stage6d 동결 질량 경로의 정답 속도장 진단','','기존31방법·17시험 목록과 별개인 validation 전용 보충 진단이다. 새 시험·보호 자료를 열지 않았고 모델·보정·경로·간격을 고르거나 다시 맞추지 않았다.',
  '관측 세 지도·촬영시각·픽셀 크기·source 위치와 정확한 중간 프레임 속도장만 동결 mass_v1 패키지에 넣었다. 참 질량·참영역·참 잡음·참 배출량은 질량 추론의 입력이 아니다. 참 배출량은 집계에만 썼다.',
  '무효 정답 픽셀 속도가0인 저장된 중간 속도장 진단이다. 관측 질량과 배경·잡음 때문에 절대적인 수학적 상한이 아니며, 옛 쌍별 평균 속도 ceiling과 정의를 구분한다.',
  '모든 숫자는 시뮬레이션이며 시차·정합 오차를 모형에 넣지 않았고 위성 성능이 아니다. 7수치는 ±10/15/20/25/30/40/50% 순서이고 미출력은 실패로 분모에 포함했다.','']
 for name in names:
  record=read(output/'per_set'/name/'results.json');all_cases=record['record']['subsets']['all'];p25=record['record']['per_pixel_size']['25']
  def counts(r):return '/'.join(str(r['success'][str(k)])for k in TOL)+f"건 / {r['n']}건, 미출력 {r['n']-r['reported']}건"
  text.extend([name+' 전체 '+counts(all_cases)+'; 25m '+counts(p25)+'.'])
  summaries.append({'name':name,'dataset':record['dataset'],'result':'stage6d/true_velocity_ceiling/per_set/'+name+'/results.json',
   'descriptor_sha256':record['descriptor_sha256'],'all':all_cases,'gsd_25m':p25})
 (output/'REPORT_KO.txt').write_text('\n'.join(text)+'\n',encoding='utf-8')
 return summaries

def run_once(root,scope='all-new-reporting',device='cuda:0',batch_size=16):
 """Parent-reviewed future child only; no watchdog, data generation or fitting."""
 root=Path(root).resolve()
 if root.name!='20261116_plume_wind_velocity_v4':raise ValueError('Dedicated v4 root required')
 output=inside(root,'stage6d/true_velocity_ceiling');output.mkdir(parents=True,exist_ok=True)
 import fcntl
 lock=(output/'.diagnostic.lock').open('a+b')
 try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError:raise RuntimeError('An existing supplemental diagnostic owns the lock; do not duplicate')
 prepared=prepare(root,scope);names=expected_names(scope);script_sha256=sha(Path(__file__))
 marker=output/('COMPLETE.json'if scope=='all-new-reporting'else'COMPLETE_'+scope+'.json')
 if scope!='all-new-reporting'and(output/'COMPLETE.json').exists():return read(output/'COMPLETE.json')
 if marker.exists():
  known=read(marker)
  if known.get('complete')is not True or known.get('datasets')!=list(names)or known.get('mass_package_aggregate_sha256')!=PACKAGE_SHA or known.get('script_sha256')!=script_sha256:raise ValueError('Completed diagnostic identity differs')
  for p in prepared:
   existing=read(output/'per_set'/p['name']/'results.json')
   if existing['descriptor_sha256']!=p['descriptor_sha256']or existing['array_bindings']!=p['array_bindings']:raise ValueError('Previously reported frozen dataset binding changed')
  return known
 claim=output/('CLAIM_'+scope+'.json')
 with claim.open('x',encoding='utf-8')as stream:json.dump({'pid':os.getpid(),'started_unix':time.time(),'scope':scope,'datasets':names,'selection_eligible':False,'automatic_retry':False},stream)
 guard(root)
 sys.path.insert(0,str(root/'interval/scripts'));from gpu_interval import initialize,job_event,success_record_gpu
 job='stage4_stage6d_true_velocity_ceiling_'+str(os.getpid());job_event(root,'start',job,stage='eval',device=device);started=time.time()
 try:
  torch=initialize(device);import numpy as np
  torch.cuda.set_per_process_memory_fraction(min(4*1024**3/torch.cuda.get_device_properties(device).total_memory,.25),device=device)
  package=frozen_package(root)
  sys.path.insert(0,str(root/'stage7'));from wait_policy import stage_start,stage_finished,update_from_progress
  wait_name='Stage6d true-velocity frozen-mass validation ceiling '+scope
  stage_start(wait_name,1800 if len(names)>6 else 300,'Frozen mass-only GPU diagnostic; no NN weights or fitting;83sets has6newvalidation+77newinterval reporting sets; conservative one-shot allowance',root=root)
  for position,p in enumerate(prepared):
   guard(root);name=p['name'];folder=output/'per_set'/name
   if (folder/'results.json').exists():
    old=read(folder/'results.json')
    if old['descriptor_sha256']!=p['descriptor_sha256']or old['array_bindings']!=p['array_bindings']or old['mass_package_aggregate_sha256']!=PACKAGE_SHA or old.get('script_sha256')!=script_sha256:raise ValueError('Existing per-set diagnostic binding differs')
    continue
   folder.mkdir(parents=True,exist_ok=False);rows=p['rows'];n=len(rows)
   arrays={key:np.load(inside(root,p['info']['arrays'][key]),mmap_mode='r',allow_pickle=False)for key in('noisy','velocity')}
   if arrays['noisy'].shape!=(n,3,128,128)or arrays['velocity'].shape!=(n,2,128,128):raise ValueError('Frozen observation/true-field shape differs')
   values=[]
   for begin in range(0,n,batch_size):
    guard(root);rr=rows[begin:begin+batch_size];end=begin+len(rr)
    x=torch.as_tensor(np.array(arrays['noisy'][begin:end],copy=True),device=device,dtype=torch.float32)
    v=torch.as_tensor(np.array(arrays['velocity'][begin:end],copy=True),device=device,dtype=torch.float32)
    times=torch.tensor([r['frame_times_s']for r in rr],device=device,dtype=torch.float32);gsd=torch.tensor([r['gsd_m']for r in rr],device=device,dtype=torch.float32)
    source=torch.tensor([[r['source_row'],r['source_col']]for r in rr],device=device,dtype=torch.float32)
    with torch.inference_mode(),torch.autocast(device_type='cuda',enabled=False):values.append(package.estimate_emission(x,times,gsd,source,v).detach().double())
   predictions=torch.cat(values);truth=torch.tensor([r['emission_mean_kgph']for r in rows],device=device,dtype=torch.float64)
   gsd=torch.tensor([r['gsd_m']for r in rows],device=device,dtype=torch.float64);snr=torch.tensor([r['snr']for r in rows],device=device,dtype=torch.float64)
   masks={'all':torch.ones(n,device=device,dtype=torch.bool),'gsd_ge10':gsd>=10,'snr_ge4':snr>=4,'gsd_ge10_snr_ge4':(gsd>=10)&(snr>=4)}
   record={'method':METHOD,'subsets':success_record_gpu(predictions,truth,masks,device),'per_pixel_size':{f'{g:g}':success_record_gpu(predictions,truth,{'all':gsd==g},device)['all']for g in(2.5,5.,10.,25.,32.5)},
    'prediction_csv':'predictions.csv','diagnostic_only':True,'selection_eligible':False,'calibration_refit':False}
   estimates=predictions.cpu().tolist()
   with (folder/'predictions.csv').open('x',encoding='utf-8',newline='')as stream:
    writer=csv.writer(stream);writer.writerow(['index','gsd_m','snr','emission_true_kgph','emission_estimate_kgph','relative_error'])
    for i,(r,e)in enumerate(zip(rows,estimates)):writer.writerow([i,r['gsd_m'],r['snr'],r['emission_mean_kgph'],e,(e-r['emission_mean_kgph'])/r['emission_mean_kgph']])
   put(folder/'results.json',{'schema':'v4_true_velocity_frozen_mass_reporting_result_v1','complete':True,'scope':SCOPE,'name':name,'dataset':p['dataset'],'role':'val','source_origin':'v4','n':n,
    'descriptor_sha256':p['descriptor_sha256'],'metadata_binding':p['metadata_binding'],'array_bindings':p['array_bindings'],'mass_package_aggregate_sha256':PACKAGE_SHA,'script_sha256':script_sha256,
    'velocity_source':'stored exact middleframe field; invalidtruthpixels zero','FP32_inputs':True,'FP64_emission_scoring':True,'no_arrays_rehashed':True,'no_NN_weights_loaded':True,
    'selection_eligible':False,'calibration_refit':False,'protected_test_data_read':False,'record':record})
   update_from_progress(wait_name,position+1,len(names),time.time()-started,root=root)
  summaries=render(root,output,names)
  result={'schema':'v4_true_velocity_frozen_mass_reporting_complete_v1','complete':True,'scope':SCOPE,'reporting_scope':scope,'datasets':list(names),'dataset_count':len(names),
   'mass_package_aggregate_sha256':PACKAGE_SHA,'package_manifest_sha256':PACKAGE_MANIFEST_SHA,'script_sha256':script_sha256,'method':METHOD,'records':summaries,'report':'stage6d/true_velocity_ceiling/REPORT_KO.txt',
   'all7_tolerances':list(TOL),'25m_separately':True,'no_output_counts_as_failure':True,'selection_eligible':False,'calibration_refit':False,'protected_test_data_read':False,
   'preregistered_methods_or_seals_changed':False,'elapsed_seconds':time.time()-started,'completed_unix':time.time(),'no_arrays_rehashed':True}
  put(marker,result);stage_finished(wait_name,root=root,details={'reporting_sets':len(names),'no_test_reads':True,'completion':str(marker.relative_to(root))})
  return result
 finally:job_event(root,'end',job,stage='eval',device=device)

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--scope',choices=('validation','new-intervalB','all-new-reporting'),default='all-new-reporting')
 p.add_argument('--execute',action='store_true');p.add_argument('--device',default='cuda:0');p.add_argument('--batch-size',type=int,default=16);a=p.parse_args();root=a.root.resolve()
 if root.name!='20261116_plume_wind_velocity_v4' or a.batch_size<=0:p.error('Dedicated v4 root and positive batch size required')
 result=run_once(root,a.scope,a.device,a.batch_size)if a.execute else{'metadata_ready':True,'scope':a.scope,'datasets':[r['name']for r in prepare(root,a.scope)],'GPU_started':False,'arrays_opened':False}
 print(json.dumps(result))
if __name__=='__main__':main()
