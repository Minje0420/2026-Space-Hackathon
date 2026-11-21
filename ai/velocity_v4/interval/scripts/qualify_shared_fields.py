"""Literal CPU/GPU numerical-port check on identical batched FP32 network outputs.

This does not claim bitwise/end-to-end equivalence of differently batched neural
inference. Separate artifacts retain that observed comparison, including errors.
"""
import argparse,json,os,sys,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--root',type=Path,required=True);ap.add_argument('--batch-size',type=int,default=8);ap.add_argument('--tag',default='shared_fields_v1');a=ap.parse_args()
 root=a.root;base=root/'interval';sys.path.insert(0,str(base/'scripts'))
 from gpu_interval import BatchEngine,initialize,job_event
 import torch
 initialize('cuda');job_event(root,'start','shared_fields_'+str(os.getpid()))
 try:
  engine=BatchEngine(root)
  from plume_wind import v3,gated_confidence
  rows=[json.loads(x)for x in(base/'sets/les_dtA_val_rb_base_i02/metadata.jsonl').read_text().splitlines()][:300]
  arrays=np.load(base/'sets/les_dtA_val_rb_base_i02/noisy.npy',mmap_mode='r');need=len(rows)==300
  if not need:raise RuntimeError('Exactly300 general cases required')
  candidate={m:[]for m in engine.methods};reference={m:[]for m in engine.methods};vel_errors={m:[]for m in engine.methods}
  def original_batch(method,data,meta):
   prediction=[];velocity_difference=[]
   for i,row in enumerate(meta):
    if not data['detected'][i]:prediction.append(np.nan);velocity_difference.append(0.);continue
    if 'flow_context'not in data:
     velocity=np.asarray(row['plume_velocity_east_north_mps'],np.float64).mean(0)
    else:
     c=data['flow_context'];fields={'frames':c['flowframes'][i]}
     for index,name in enumerate(('forward_0','backward_0','forward_1','backward_1')):fields[name]=c['fields'][i,index]
     if c['textures']is not None:
      fields['texture_forward_0']=c['textures'][i,0];fields['texture_forward_1']=c['textures'][i,2]
     if c['mode']=='legacy':
      counter=iter(range(4))
      def flow(a,b):
       k=next(counter);return c['fields'][i,k],None if c['textures']is None else c['textures'][i,k]
      velocities=v3.velocity_variants(c['flowframes'][i],row['frame_times_s'],row['gsd_m'],flow)
     else:
      alpha=engine.alpha_receipt if c['mode']=='denoised'else None
      context=gated_confidence.signal_context(c['raw'][i],c['flowframes'][i],c['gate'][i],mode=c['mode'],
       alpha_receipt=alpha,calibration_fingerprint=None if alpha is None else alpha['calibration_fingerprint'],gate_enabled=c['mode']=='denoised')
      velocities=gated_confidence.velocity_variants(context,fields,row['frame_times_s'],row['gsd_m'])
     velocity=velocities[c['agg']+'|'+c['level']]
    if velocity is None:prediction.append(np.nan);velocity_difference.append(0.);continue
    velocity_difference.append(float(np.max(np.abs(np.asarray(velocity)-data['velocity'][i]))))
    values=v3.sequence_emissions_both(data['massframes'][i],data['masks'][i],(row['source_row'],row['source_col']),float(velocity[0]),float(velocity[1]),row['gsd_m'],engine.ecfg)
    prediction.append(values[0][data['estimator']]*data['scalar'])
   return method,prediction,velocity_difference
  def cpu_copy(data):
   out={}
   for k,v in data.items():
    if isinstance(v,torch.Tensor):out[k]=v.detach().cpu().numpy()
    elif isinstance(v,dict):out[k]=cpu_copy(v)
    else:out[k]=v
   return out
  futures=[];start=time.monotonic()
  with ThreadPoolExecutor(max_workers=4)as pool,torch.inference_mode():
   for index in range(0,300,a.batch_size):
    selected=rows[index:index+a.batch_size];frames=torch.tensor(np.array(arrays[index:index+len(selected)],copy=True),device='cuda')
    out=engine.predict(frames,selected,intermediates=True)
    for method,data in out.items():
     candidate[method].extend(data['predictions'].cpu().numpy().tolist())
     futures.append(pool.submit(original_batch,method,cpu_copy(data),selected))
    print(json.dumps({'shared_fields':index+len(selected),'N':300}),flush=True)
   for future in futures:
    method,prediction,errors=future.result();reference[method].extend(prediction);vel_errors[method].extend(errors)
  truth=np.asarray([r['emission_mean_kgph']for r in rows]);result={}
  for method in candidate:
   x=np.asarray(candidate[method]);y=np.asarray(reference[method]);finite=np.isfinite(x)&np.isfinite(y)
   error=np.abs(x[finite]-y[finite])/np.maximum(np.abs(y[finite]),1e-12)
   countsx={str(k):int((np.abs(x-truth)/truth<=k/100).sum())for k in(10,15,20,25,30,40,50)}
   countsy={str(k):int((np.abs(y-truth)/truth<=k/100).sum())for k in(10,15,20,25,30,40,50)}
   result[method]={'N':300,'finite_pattern_equal':bool(np.array_equal(np.isfinite(x),np.isfinite(y))),
    'max_relative_emission_difference':float(error.max(initial=0)),'within_relative_1e4':bool((error<=1e-4).all()),
    'max_abs_velocity_difference_mps':max(vel_errors[method]),'all7_counts_identical':countsx==countsy,'CPU_counts':countsy,'GPU_counts':countsx}
   result[method]['passed']=result[method]['finite_pattern_equal']and result[method]['within_relative_1e4']and result[method]['all7_counts_identical']
  payload={'schema':'v4_interval_shared_network_output_CPU_GPU_numerical_parity_v1','N':300,'methods':result,
   'passed':all(x['passed']for x in result.values()),'elapsed_seconds':time.monotonic()-start,
   'scope':'Exactly300generalvalidation-rolecases; identical batchedFP32network outputs; originalCPUconfidence+mass+scoring versus float64GPUconfidence+mass+scoring; no claim of end-to-end neural batching equivalence'}
  path=base/'qualification300'/('SHARED_FIELDS_'+a.tag+'.json')
  with path.open('x')as f:json.dump(payload,f,indent=2,allow_nan=False)
  print(json.dumps(payload,indent=2))
 finally:job_event(root,'end','shared_fields_'+str(os.getpid()))
if __name__=='__main__':main()
