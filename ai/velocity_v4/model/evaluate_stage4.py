"""Complete FP32 Stage4 evaluation, fixed mass paths and explicit diagnostics.

Model inference receives only noisy maps, spacings and pixel size. Clean column
and exact middle-frame velocity enter evaluation metrics and separately named
diagnostics only. New test arrays remain unopened until the complete checkpoint
list is bound to the parent's final seal and a single dataset attempt is claimed.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,math,os,sys,time
from pathlib import Path
import numpy as np
import torch

LEGACY=('les_val_rb',*[f'les_tval_rb_n{n:03d}'for n in(25,50,100,200)])
VALIDATION=('val2',*[f'tval2_n{n:03d}'for n in(25,50,100,200,400)],*LEGACY)
BASE_TEST=('test2',*[f'ttest2_n{n:03d}'for n in(25,50,100,200,400)])
TEST=BASE_TEST+('test2_i20',*[f'ttest2_i20_n{n:03d}'for n in(25,50,100,200,400)],*[f'ttest2_i30_n{n:03d}'for n in(25,50,100,200,400)])
COMPARISONS=('sealed_target','sealed_general','stageD','truth_velocity')
LEGACY_MASS_COMPARISONS=tuple(source+'_'+path for source in ('stageD','sealed_target','sealed_general') for path in ('mass_v1_recalibrated','mass_hybrid'))
ORIGINAL_PATHS=('blend_cal','ime_p95_cal','direct_flux')
STAGE6D_PATHS=('mass_v1','mass_v1_recalibrated','mass_hybrid')
PATHS=ORIGINAL_PATHS+STAGE6D_PATHS
TOLERANCES=(10,15,20,25,30,40,50)

def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def need(ok,message):
 if not ok:raise RuntimeError(message)
def write(path,value):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
 with path.open('x',encoding='utf-8')as f:json.dump(value,f,indent=2,ensure_ascii=False,allow_nan=False);f.write('\n')
def inside(root,path):
 path=(Path(root)/path).resolve();need(path.is_relative_to(Path(root).resolve()),'Path escapes own v4 project');return path

def prepare_observed_mass(engine,noisy,rows,comparison=None):
 """Known geometry and observations only; independent of every truth array."""
 source=torch.tensor([[r['source_row'],r['source_col']]for r in rows],device=noisy.device,dtype=torch.float64)
 gsd=torch.tensor([r['gsd_m']for r in rows],device=noisy.device,dtype=torch.float64)
 if comparison is None:
  prob=engine.detector(noisy);gate,detected=engine.mass.build_gate(prob,source,engine.gate_params)
  area=(gate>0)[:,None].expand_as(noisy)
  gated=torch.where(detected[:,None,None,None],noisy*gate[:,None],0.)
  mass_general=engine.denoise(gated,'mass_general',gate>0).masked_fill(~area,0)
 else:
  selected=comparison['sealed_target'];general=comparison['sealed_general']
  gate=selected['flow_context']['gate'];area=selected['masks'];detected=selected['detected']
  gated=selected['massframes'];mass_general=general['massframes']
 return{'gate':gate,'detected':detected,'area':area,'gated':gated,'mass_general':mass_general,'source':source,'gsd':gsd}

def example_capture_index(dataset):
 """Output-only capture is restricted to one predeclared validation scene."""
 info=dataset.info
 if info.get('name')!='tval2_n200'or info.get('role')!='val'or info.get('source_origin')!='v4':return None
 index=next((i for i,row in enumerate(dataset.meta)if float(row['gsd_m'])==25.),None)
 need(index is not None,'Predeclared25m validation example absent');return index

def example_capture_observations(root,dataset,batch,prepared,engine,index,begin,stop):
 """Copy the selected as-run row; never alter any model input or calculation."""
 need(index==example_capture_index(dataset)and begin<=index<stop,'Wrong output-only example row')
 offset=index-begin
 captured={key:value[offset].detach().cpu().numpy().copy()for key,value in batch.items()}
 # Dataset.batch intentionally omits clean/additional truths from model input.
 # Copy only this selected validation row for the complete returned example.
 for key,relative in dataset.info['arrays'].items():
  if key not in captured:captured[key]=np.array(np.load(inside(root,relative),mmap_mode='r',allow_pickle=False)[index],copy=True)
 captured.update({'prepared_'+key:value[offset].detach().cpu().numpy().copy()for key,value in prepared.items()})
 captured['mass_emission_config_json']=np.asarray(json.dumps(engine.ecfg,sort_keys=True))
 captured['mass_scalar_factors_json']=np.asarray(json.dumps({path:float(engine.caps[method][1]['scalar_factor'])
  for path,method in [('blend_cal','sealed_target'),('ime_p95_cal','sealed_general')]},sort_keys=True))
 return captured

def new_emission_predictions(engine,field,prepared):
 """Three requested paths; truth is absent from this function's interface."""
 from emission_paths import observed_bulk_velocity,direct_flux
 p=prepared;area=p['area'][:,1];middle=p['gated'][:,1]
 bulk=observed_bulk_velocity(field,middle,area)
 blend=engine.mass.emissions(p['gated'],p['area'],p['source'],bulk,p['gsd'],engine.ecfg,'blend')
 ime=engine.mass.emissions(p['mass_general'],p['area'],p['source'],bulk,p['gsd'],engine.ecfg,'ime_p95')
 flux=direct_flux(field,middle,area,p['source'],p['gsd'],band_start_px=engine.ecfg['band_start_px'])
 outputs={'blend_cal':blend*engine.caps['sealed_target'][1]['scalar_factor'],
  'ime_p95_cal':ime*engine.caps['sealed_general'][1]['scalar_factor'],'direct_flux':flux}
 return{key:torch.where(p['detected'],value,torch.full_like(value,torch.nan))for key,value in outputs.items()}

@torch.no_grad()
def evaluate_batch(model,engine,batch,rows,prepared=None):
 """Reusable FP32 inference/mass API for Stage4 and sealed-model Stage5B."""
 from velocity_net import velocity_case_metrics
 with torch.autocast(device_type=batch['noisy'].device.type,enabled=False):
  field=model(batch['noisy'].float(),batch['dt_s'].float(),batch['gsd_m'].float()).float()
 prepared=prepared or prepare_observed_mass(engine,batch['noisy'].float(),rows)
 emissions=new_emission_predictions(engine,field,prepared)
 # Final Stage4/Stage5B models receive this tag only after a cal-role-only
 # mass adaptation bundle is frozen. Existing isolated API qualifications
 # without a final model retain the original three-path software surface.
 if getattr(model,'_stage6d_source_name',None) is not None:
  sys.path.insert(0,str(Path(engine.root).resolve()/'stage6d'))
  from runtime import new_model_outputs
  emissions.update(new_model_outputs(model,engine,field,batch['noisy'],rows,prepared,emissions))
 metrics=velocity_case_metrics(field,batch)
 bulk=torch.stack([metrics['global_east_estimate_mps'],metrics['global_north_estimate_mps']],1)
 metrics['global_vector_epe_mps']=(bulk-batch['global_velocity'].float()).norm(dim=1)
 metrics['global_speed_absolute_error_mps']=(metrics['global_speed_estimate_mps']-metrics['global_speed_true_mps']).abs()
 return{'field':field,'velocity_metrics':metrics,'emissions':emissions,'prepared':prepared}

def descriptor(root,relative):
 path=inside(root,relative);path=path/'DATASET.json'if path.is_dir()else path
 info=read(path);name=info['name'];role=info['role']
 need(info.get('frozen',info.get('schema')=='plume_wind_velocity_v4_frozen_dataset_v1')is True,'Frozen dataset descriptor required')
 origin=info.get('source_origin')
 if name in LEGACY:
  need(role=='val','Old material is validation reporting only');origin='main_validation_reporting_only'
 else:
  need(origin=='v4'and name in set(VALIDATION)|set(TEST)|{'cal2'},'Only declared v4 evaluations')
  expected='test'if name in TEST else'cal'if name=='cal2'else'val'
  need(role==expected,'Dataset name and expected evaluation role differ')
 need(role in('cal','val','test')and not(name in LEGACY and role!='val'),'Invalid evaluation role')
 return path,{**info,'source_origin':origin,'samples':int(info.get('samples',info.get('count',0)))}

def model_constructor_config(config):
 allowed={'width','flow_updates','input_upsample','design'};extra=set(config)-allowed
 need(extra<={'output_units','input_channels'},'Unknown model architecture metadata')
 need(config.get('output_units','east,north m/s at middle frame')=='east,north m/s at middle frame','Wrong output units')
 need(config.get('input_channels',10)==10,'Wrong refinement channel count')
 return{k:v for k,v in config.items()if k in allowed}

def bind_final_seal(root,seal_relative,checkpoint_relatives,batch_size=None,verify_backend=False):
 need(seal_relative is not None,'Parent-created final seal required before new test arrays')
 seal_path=inside(root,seal_relative);seal=read(seal_path)
 need(seal.get('sealed')is True and seal.get('test_once')is True,'Final seal is not a test-once configuration')
 need(set(checkpoint_relatives)==set(seal.get('checkpoints',[]))and len(checkpoint_relatives)==3,
      'The complete three-seed checkpoint list must equal the final seal before any new test payload opens')
 sys.path.insert(0,str(Path(root)/'stage7'))
 from evaluation import validate_parent_test_extension
 validate_parent_test_extension(root,seal)
 backend=seal.get('backend',{});need(backend.get('FP32')is True,'FP32 backend must be frozen in the final seal')
 if batch_size is not None:need(backend.get('batch_size')==batch_size,'Batch configuration differs from final seal')
 sources=backend.get('source_sha256',{})
 required={'model/evaluate_stage4.py','model/velocity_net.py','model/emission_paths.py','interval/scripts/gpu_interval.py','interval/scripts/gpu_mass.py'}
 need(required<=set(sources),'Final numerical source closure is incomplete')
 if verify_backend:
  for relative,expected in sources.items():
   with inside(root,relative).open('rb')as f:actual=hashlib.file_digest(f,'sha256').hexdigest()
   need(actual==expected,'Sealed backend source changed: '+relative)
 factors=backend.get('mass_scalar_factors',{})
 need(factors=={'blend_cal':.7856113166809677,'ime_p95_cal':.8290084705838434,'stageD':.8349489843975278},'Frozen mass corrections differ')
 records=seal.get('checkpoint_records',{})
 need(set(checkpoint_relatives)<=set(records),'Final checkpoint hash bindings absent')
 for relative in checkpoint_relatives:
  path=inside(root,relative);completion=read(path.parent/'COMPLETE.json');expected=records[relative]
  need(expected['sha256']==completion['best_weight_sha256']and expected['bytes']==completion['best_weight_bytes']==path.stat().st_size,
       'Final weights differ from their single training-completion hash binding')
  need(expected['seed']==completion['seed']and expected['optimizer_steps']==completion['optimizer_steps'],
       'Final seed/training budget differs from its hash binding')
 # The original long-running final parent keeps its own immutable seal.
 # Its newly spawned children add a mass/config sidecar before any test claim.
 sys.path.insert(0,str(Path(root)/'stage6d'))
 from runtime import bind_composite_seal
 bind_composite_seal(root,seal_path,seal)
 return seal

def claim_test(root,info,checkpoints,seal_relative):
 """One attempt covers3seeds*6paths,4comparisons,and3original diagnostics."""
 seal=bind_final_seal(root,seal_relative,checkpoints)
 need(info['name']in TEST,'Test dataset absent from the pre-registered composite operation list')
 relative='control/stage4_test_once/'+info['name']+'.json'
 path=inside(root,relative)
 write(path,{'dataset':info['name'],'role':'test','checkpoints':checkpoints,'sealed_final':seal_relative,
  'methods':['seed'+str(seed)+'_'+p for seed in(7,17,27)for p in PATHS]+list(COMPARISONS)+list(LEGACY_MASS_COMPARISONS)+['true_field_'+p for p in ORIGINAL_PATHS],
  'started_unix':time.time(),'status':'started','automatic_retry':False})
 return path

def pretest_validation_complete(root):
 validation=read(inside(root,'stage4/VALIDATION_COMPLETE.json'))
 need(validation.get('N_sets')==11 and validation.get('CSV_recount_verified')is True,'All11 validation reports must finish before new test payloads')
 partb=read(inside(root,'interval/partB/COMPLETE.json'))
 need(partb.get('status')=='complete','Sealed-model validation intervalPartB must finish before new tests')

class Dataset:
 def __init__(self,root,path,info):
  self.root,self.info=Path(root),info
  self.meta=[json.loads(x)for x in inside(root,info['metadata']).read_text().splitlines()if x.strip()]
  need(len(self.meta)==info['samples']and[r['index']for r in self.meta]==list(range(len(self.meta))),'Full dense evaluation order required')
  if info['source_origin']=='main_validation_reporting_only':
   need(all(r.get('les_role',r.get('role'))=='val'for r in self.meta),'No main-run test rows')
  else:need(all(r.get('evaluation_role',r.get('role'))==info['role']for r in self.meta),'Dataset role differs from metadata')
  required=('noisy','velocity','column','valid','global_velocity','gsd_m','dt_s')
  self.arrays={key:np.load(inside(root,info['arrays'][key]),mmap_mode='r',allow_pickle=False)for key in required}
  need(all(len(x)==len(self.meta)for x in self.arrays.values()),'Array population differs')
 def __len__(self):return len(self.meta)
 def batch(self,start,stop,device):
  return{key:torch.from_numpy(np.array(value[start:stop],copy=True)).to(device)for key,value in self.arrays.items()}

def velocity_record(metrics,rows,start):
 columns={key:value.detach().cpu().tolist()for key,value in metrics.items()};output=[]
 for i,row in enumerate(rows):
  rec={'index':start+i,'gsd_m':float(row['gsd_m']),'snr':float(row['snr']),
   'noise_sigma_ppm_m':float(row['noise_sigma_ppm_m']),'stability':row.get('stability',row.get('les_stability','unknown')),
   'run_id':row.get('run_id',row.get('les_run_id'))}
  for key,values in columns.items():
   value=values[i];rec[key]=value if isinstance(value,bool)or math.isfinite(value)else None
  output.append(rec)
 return output

def velocity_subsets(cases,device):
 n=len(cases);gsd=np.asarray([x['gsd_m']for x in cases]);speed=np.asarray([x['global_speed_true_mps']for x in cases]);noise=np.asarray([x['noise_sigma_ppm_m']for x in cases])
 groups={'all':np.ones(n,bool)}
 groups.update({f'gsd_{g:g}m':gsd==g for g in sorted(set(gsd))})
 for label,lo,hi in(('below2',0,2),('2to4',2,4),('4to7',4,7),('above7',7,math.inf)):groups['transport_'+label]=(speed>=lo)&(speed<hi)
 for label,lo,hi in(('below50',0,50),('50to100',50,100),('100to200',100,200),('200to400',200,400),('400plus',400,math.inf)):groups['noise_'+label]=(noise>=lo)&(noise<hi)
 groups.update({'stability_'+str(s):np.asarray([x['stability']==s for x in cases])for s in sorted(set(x['stability']for x in cases))})
 result={}
 for name,mask in groups.items():
  selected=[x for x,m in zip(cases,mask)if m];rec={'n':len(selected)}
  for key in('mass_weighted_vector_epe_mps','mass_weighted_speed_error_mps','global_vector_epe_mps','global_speed_absolute_error_mps','direction_error_deg'):
   values=torch.tensor([x[key]for x in selected if x[key]is not None],device=device,dtype=torch.float64)
   rec[key+'_mean']=float(values.mean())if len(values)else None;rec[key+'_median']=float(torch.quantile(values,.5))if len(values)else None
  rec['reported']=sum(x['global_vector_epe_mps']is not None for x in selected);rec['no_output']=rec['n']-rec['reported']
  rec.update({f'global_speed_within_{k}_pct':sum(bool(x.get(f'within_{k}_pct',False))for x in selected)for k in(10,20,30)})
  result[name]=rec
 return result

def bulk_comparison_metrics(velocity,truth):
 """Evaluate the actual bulk vector as a clearly labelled uniform extension."""
 estimated=velocity.float();actual=truth['global_velocity'].float();ps=estimated.norm(dim=1);ts=actual.norm(dim=1)
 rel=(ps-ts).abs()/ts.clamp_min(1e-8);cos=(estimated*actual).sum(1)/(ps*ts).clamp_min(1e-8)
 weight=truth['column'].float()*truth['valid'].bool();mass=weight.sum((-2,-1)).clamp_min(1e-20)
 pixel_epe=(estimated[:,:,None,None]-truth['velocity'].float()).norm(dim=1)
 pixel_speed=(ps[:,None,None]-truth['velocity'].float().norm(dim=1)).abs()
 return{'mass_weighted_vector_epe_mps':(pixel_epe*weight).sum((-2,-1))/mass,
  'mass_weighted_speed_error_mps':(pixel_speed*weight).sum((-2,-1))/mass,
  'global_vector_epe_mps':(estimated-actual).norm(dim=1),'global_speed_absolute_error_mps':(ps-ts).abs(),
  'global_speed_true_mps':ts,'global_speed_estimate_mps':ps,'global_speed_relative_error':rel,
  'direction_error_deg':torch.rad2deg(cos.clamp(-1,1).acos()),
  'within_10_pct':rel<=.1,'within_20_pct':rel<=.2,'within_30_pct':rel<=.3,
  'global_east_estimate_mps':estimated[:,0],'global_north_estimate_mps':estimated[:,1]}

def write_csv(path,rows,fields):
 path.parent.mkdir(parents=True,exist_ok=True)
 with path.open('x',encoding='utf-8',newline='')as f:
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)

def emission_records(output,info,meta,predictions,device,method_context):
 sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'interval/scripts'))
 from gpu_interval import success_record_gpu
 truth=np.asarray([r['emission_mean_kgph']for r in meta],np.float64);gsd=np.asarray([r['gsd_m']for r in meta]);snr=np.asarray([r['snr']for r in meta])
 masks={'all':np.ones(len(meta),bool),'gsd_ge10':gsd>=10,'snr_ge4':snr>=4,'gsd_ge10_snr_ge4':(gsd>=10)&(snr>=4)}
 records={}
 for method,values in predictions.items():
  values=np.asarray(values,np.float64);csv_rel='predictions/'+method+'.csv'
  rows=[{'index':i,'gsd_m':r['gsd_m'],'snr':r['snr'],'emission_true_kgph':truth[i],
   'emission_estimate_kgph':values[i],'relative_error':(values[i]-truth[i])/truth[i],
   'base_scene_index':r.get('base_scene_index',r.get('base_index',i))}for i,r in enumerate(meta)]
  write_csv(output/csv_rel,rows,list(rows[0]))
  per={}
  for size in sorted(set(gsd)):
   selected=gsd==size;per[f'{size:g}']=success_record_gpu(values[selected],truth[selected],{'all':np.ones(selected.sum(),bool)},device)['all']
  records[method]={'method':method,'subsets':success_record_gpu(values,truth,masks,device),'per_pixel_size':per,'prediction_csv':csv_rel,**method_context[method]}
 return records

def evaluate_dataset(root,dataset,models,engine,output,batch_size,checkpoint_relatives,seal_relative,test_claim=None,checkpoint_sources=None):
 from velocity_net import velocity_case_metrics
 output.mkdir(parents=True,exist_ok=False)
 write(output/'START.json',{'dataset':dataset.info['name'],'role':dataset.info['role'],'N':len(dataset),'checkpoints':checkpoint_relatives,
  'FP32':True,'model_selection':False,'calibration_refit':False,'test_claim':str(test_claim)if test_claim else None})
 predictions={};velocity_cases={};contexts={};start=time.monotonic()
 capture_index=example_capture_index(dataset);capture=None;capture_block=None
 for begin in range(0,len(dataset),batch_size):
  stop=min(begin+batch_size,len(dataset));rows=dataset.meta[begin:stop];batch=dataset.batch(begin,stop,engine.device)
  with torch.inference_mode(),torch.autocast(device_type=torch.device(engine.device).type,enabled=False):
   old=engine.predict(batch['noisy'].float(),rows,COMPARISONS,intermediates=True)
   prepared=prepare_observed_mass(engine,batch['noisy'].float(),rows,old)
   capture_here=capture_index is not None and begin<=capture_index<stop
   if capture_here:
    need(batch_size==8 and set(models)=={7,17,27},'Predeclared example uses original8case three-seed block')
    capture=example_capture_observations(root,dataset,batch,prepared,engine,capture_index,begin,stop);capture_block=[begin,stop]
   for method,data in old.items():
    predictions.setdefault(method,[]).extend(data['predictions'].cpu().tolist())
    contexts[method]={'key':__import__('gpu_interval').KEYS[method],'diagnostic_only':method=='truth_velocity','experimental':method=='stageD',
     'velocity_truth_definition':'original pairmean transport,thresholdIME'if method=='truth_velocity'else'original sealed observed flow'}
    metric=bulk_comparison_metrics(data['velocity'],batch)
    velocity_cases.setdefault(method,[]).extend(velocity_record(metric,rows,begin))
   sys.path.insert(0,str(root/'stage7'))
   from evaluation import legacy_predictions
   for method,value in legacy_predictions(engine,batch['noisy'],rows,old).items():
    predictions.setdefault(method,[]).extend(value.cpu().tolist())
    contexts[method]={'key':method+'|cal_only_source_noise_gsd','diagnostic_only':False,'calibration_refit':False,
     'velocity_specific_calibration':True,'calibration_fitted_roles':['cal'],'pre_registered_comparison':True}
   for seed,model in models.items():
    result=evaluate_batch(model,engine,batch,rows,prepared)
    if capture_here:capture[f'predicted_velocity_seed{seed}']=result['field'][capture_index-begin].detach().cpu().numpy().copy()
    velocity_cases.setdefault('seed'+str(seed),[]).extend(velocity_record(result['velocity_metrics'],rows,begin))
    for path,value in result['emissions'].items():
     method='seed'+str(seed)+'_'+path;predictions.setdefault(method,[]).extend(value.cpu().tolist())
     contexts[method]={'key':f'v4_s{seed}|observed_mass_bulk|none|'+('DN_finetune'if path=='ime_p95_cal'else'none')+'|detected|fb0|'+path,
      'diagnostic_only':False,'calibration_refit':False,'velocity_source':'newFP32middlefield,positiveobservedgatedmassweightedbulk'}
     if path in STAGE6D_PATHS:
      contexts[method].update(key=f'v4_s{seed}|frozen_mass_v1|cal_only_source_noise_gsd|'+path,
       velocity_source='newFP32middlefield; mass_v1 field-to-bulk usespositiveobservedrawmass; oldreference usesoriginalgatedmass',
       calibration_fitted_roles=['cal'],velocity_specific_calibration=path!='mass_v1',
       calibration_bundle=f'stage6d/new_models/v4_seed{seed}/FROZEN.json')
   diagnostic=new_emission_predictions(engine,batch['velocity'].float(),prepared)
   for path,value in diagnostic.items():
    method='true_field_'+path;predictions.setdefault(method,[]).extend(value.cpu().tolist())
    contexts[method]={'key':'true_middle_field|observed_mass_bulk|none|'+('DN_finetune'if path=='ime_p95_cal'else'none')+'|detected|fb0|'+path,
     'diagnostic_only':True,'velocity_source':'exactstoredmiddlefield;invalidtruthpixelsarezero;observedmasspathunchanged;nochoiceeligibility'}
  print(json.dumps({'stage4':dataset.info['name'],'done':stop,'N':len(dataset)}),flush=True)
 records=emission_records(output,dataset.info,dataset.meta,predictions,engine.device,contexts)
 velocity={}
 for model,cases in velocity_cases.items():
  write_csv(output/'velocity'/(model+'.csv'),cases,list(cases[0]));velocity[model]=velocity_subsets(cases,engine.device)
 result={'schema':'plume_wind_velocity_v4_stage4_complete_FP32_v1','dataset':dataset.info,'checkpoints':checkpoint_relatives,
  'N':len(dataset),'FP32':True,'primary_seed':7,'replication_seeds':[17,27],
  'source_role':dataset.info['role'],'selection_eligible':False,'calibration_refit':False,
  'records':records,'velocity_metrics':velocity,'checkpoint_sources':checkpoint_sources,'elapsed_seconds':time.monotonic()-start,
  'velocity_output_kind':{**{'seed'+str(s):'dense predicted middleframe field'for s in models},
   **{m:'uniform extension of plume-wide estimate for pixel metrics; not an original dense prediction'for m in COMPARISONS}},
  'truth_separation':'Truecolumn andmiddlefield enter evaluation metrics andexplicittrue_field diagnostics only; ordinarynewmassbulk usespositiveobservedgatedmiddlemass',
  'simulation_only':True,'parallax_modelled':False,'registration_error_modelled':False,'satellite_performance':False,
  'original_diagnostic':'StageA pairmeantransport+rawthresholddetectedarea IME scalar1;distinctfromnewmiddletruthmetrics',
  'numerical_parity':'interval/qualification300/SHARED_FIELDS_shared_fields_v1.json; identical batchednetworkoutputs,notend2endneuralbitidentity'}
 write(output/'RESULTS.json',result)
 if capture is not None:
  folder=inside(root,'example_preparation');folder.mkdir(exist_ok=True)
  target=folder/'tval2_n200_first25m.npz'
  with target.open('xb')as stream:np.savez_compressed(stream,**capture)
  write(folder/'CAPTURE.json',{'complete':True,'dataset':dataset.info['name'],'role':'val','index':capture_index,'gsd_m':25,
   'selection_rule':'first25m case in frozen tval2_n200 by index; independent of predictions and success',
   'batch_begin':capture_block[0],'batch_stop':capture_block[1],'batch_size':8,
   'capture':'example_preparation/tval2_n200_first25m.npz','checkpoint_sources':checkpoint_sources,
   'origin':'Output-only copy of original Stage4 observations, prepared mass inputs and result[field]; no extra neural inference',
   'prepared_from':'original prepare_observed_mass with original comparison outputs',
   'server_cache_only':True,'returned_array_path':'example/complete_25m_example.npz','test_data':False})
 if test_claim:write(output/'TEST_ONCE_COMPLETE.json',{'claim':str(test_claim),'dataset':dataset.info['name'],'all_methods':list(records),'N':len(dataset),'status':'complete'})
 return result

def fake_geometry_smoke(root,device):
 """No data/model loading: constantfield observedbulk/flux andhidden-truth test."""
 sys.path[:0]=[str(root/'interval/scripts'),str(root/'model')]
 import gpu_mass
 from emission_paths import observed_bulk_velocity,direct_flux
 n,h,w=3,128,128;field=torch.zeros(n,2,h,w,device=device);field[:,0]=5
 column=torch.zeros(n,h,w,device=device);column[:,60:68,25:100]=100.
 area=column>0;source=torch.tensor([[64.,24.]]*n,device=device);gsd=torch.full((n,),25.,device=device)
 bulk=observed_bulk_velocity(field,column,area);flux=direct_flux(field,column,area,source,gsd)
 expected=5.*100.*8*25.*6.784e-7*3600
 need(torch.allclose(bulk,torch.tensor([[5.,0.]]*n,device=device,dtype=torch.float64)),'Observed aggregation changes constantfield')
 need(torch.allclose(flux,torch.full_like(flux,expected),rtol=1e-12,atol=1e-12),'Directflux units/geometry differ')
 path=root/'model/FAKE_GEOMETRY_STAGE4_SMOKE.json';write(path,{'passed':True,'cases':n,'constant_velocity_mps':5.,'direct_flux_expected_kgph':expected,
  'true_data_read':False,'trained_model_loaded':False,'scope':'synthetic geometry software check only'})
 print(json.dumps({'passed':True,'expected_kgph':expected}))

def main():
 ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,required=True)
 ap.add_argument('--datasets',help='Comma-separated own descriptor folders')
 ap.add_argument('--checkpoints',help='Complete three-seed comma-separated checkpoint list')
 ap.add_argument('--output',default='stage4/results');ap.add_argument('--batch-size',type=int,default=8)
 ap.add_argument('--device',default='cuda');ap.add_argument('--sealed-final');ap.add_argument('--self-test',action='store_true')
 a=ap.parse_args();root=a.root.resolve();need(root.name=='20261116_plume_wind_velocity_v4','Own v4 root required')
 sys.path[:0]=[str(root/'model'),str(root/'interval/scripts')]
 from gpu_interval import initialize,BatchEngine,job_event
 initialize(a.device)
 if a.self_test:fake_geometry_smoke(root,a.device);return
 need(torch.device(a.device).type=='cuda','Stage4 trained neural inference must be batched on GPU')
 need(a.datasets and a.checkpoints,'Explicit datasets and complete checkpoint list required')
 checkpoint_relatives=a.checkpoints.split(',');need(len(checkpoint_relatives)==3 and len(set(checkpoint_relatives))==3,'Three distinct finalseed checkpoints required')
 sys.path.insert(0,str(root/'stage7'))
 from evaluation import expand_test_arguments
 requested=expand_test_arguments(root,a.datasets.split(','))
 specs=[descriptor(root,x)for x in requested]
 if any(info['role']=='test'for _,info in specs):
  bind_final_seal(root,a.sealed_final,checkpoint_relatives,a.batch_size,verify_backend=True)
  pretest_validation_complete(root)
 models={};checkpoint_sources=[]
 from velocity_net import VelocityFieldNet
 for relative in checkpoint_relatives:
  ck=torch.load(inside(root,relative),map_location='cpu',weights_only=True)
  need(ck.get('schedule')=='final'and int(ck['optimizer_steps'])>=20000,'Final20,000-step checkpoints required')
  seed=int(ck['seed']);need(seed in(7,17,27)and seed not in models,'Threefixedreplicationseeds7/17/27 required')
  completion=read(inside(root,relative).parent/'COMPLETE.json')
  need(completion.get('status')=='complete'and completion.get('optimizer_steps',0)>=20000 and completion.get('selection_set')=='cal2'
       and completion.get('selection_uses_emission')is False,'Completed CAL2-velocity-only final training required')
  need(ck.get('calibration_set')=='cal2'and ck.get('training_roles')==['train']and ck.get('evaluation_choice_roles')==['cal'],
       'Final checkpoint training/choice role provenance differs')
  need(completion['seed']==seed and completion['selected_checkpoint_step']==ck['optimizer_steps'],
       'Selected checkpoint differs from completed training metadata')
  config=model_constructor_config(ck['model_config'])
  model=VelocityFieldNet(**config).to(a.device);model.load_state_dict(ck['model'],strict=True);models[seed]=model.eval()
  checkpoint_sources.append({'seed':seed,'checkpoint':relative,'model_config':config,'optimizer_steps':ck['optimizer_steps'],
   'sha256':completion['best_weight_sha256'],'bytes':completion['best_weight_bytes'],'hash_source':'single final hash in trainingCOMPLETE'})
 need(set(models)=={7,17,27},'Allthree finalseeds required')
 need(len({json.dumps(x['model_config'],sort_keys=True)for x in checkpoint_sources})==1,'Allthree seeds must reproduce the same final configuration')
 checkpoint_sources.sort(key=lambda x:x['seed'])
 # Parent-created seal is checked before model inference on new test payload.
 if any(info['role']=='test'for _,info in specs):bind_final_seal(root,a.sealed_final,checkpoint_relatives)
 job_id='stage4_'+str(os.getpid());job_event(root,'start',job_id,stage='eval',device=a.device)
 try:
  engine=BatchEngine(root,a.device,COMPARISONS)
  sys.path.insert(0,str(root/'stage6d'))
  from runtime import ensure_new_models
  ensure_new_models(models,engine,checkpoint_sources)
  for path,info in specs:
   output=inside(root,a.output)/info['name'];need(not output.exists(),'Preserve any prior dataset attempt')
   claim=claim_test(root,info,checkpoint_relatives,a.sealed_final)if info['role']=='test'else None
   dataset=Dataset(root,path,info)
   evaluate_dataset(root,dataset,models,engine,output,a.batch_size,checkpoint_relatives,a.sealed_final,claim,checkpoint_sources)
 finally:job_event(root,'end',job_id,stage='eval',device=a.device)

if __name__=='__main__':main()
