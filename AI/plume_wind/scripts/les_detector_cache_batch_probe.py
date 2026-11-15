"""DRAFT random-only CUDA probe; no actual checkpoint, dataset or optimizer.

Execution requires a separate Root evaluation admission and shared GPU lease.
The producer's public cache CLI still admits batch1/32 only; other dimensions
below are random-only direct-forward throughput probes.
"""
from __future__ import annotations
import argparse,hashlib,importlib.util,json,os,sys,time
from pathlib import Path
import numpy as np
import torch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
from plume_wind import nets,detector,gating


def sha(path):
 with Path(path).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()


def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--producer',required=True);p.add_argument('--producer-sha256',required=True)
 p.add_argument('--protocol',required=True);p.add_argument('--protocol-sha256',required=True);p.add_argument('--output',required=True)
 a=p.parse_args()
 if not os.environ.get('PLUME_WIND_LES_JOB_ID')or not torch.cuda.is_available():raise ValueError('Root shared GPU evaluation admission required')
 if sha(a.producer)!=a.producer_sha256 or sha(a.protocol)!=a.protocol_sha256:raise ValueError('Reviewed existing source/protocol changed')
 protocol=json.loads(Path(a.protocol).read_text())
 if protocol!={'schema':'plume_wind_random_detector_cache_cuda_probe_v1','batches':[1,8,16,32,64],'sequences':64,'height':128,'width':128,'seed':731,'warmup':2,'repeats':3,'max_seconds':180,'dtype':'float32','optimizer_updates':0,'actual_data_or_weights':False}:raise ValueError('Exact random-only prospective protocol required')
 out=Path(a.output).resolve()
 if not out.is_relative_to(ROOT.parent/'control')or out.exists():raise ValueError('Fresh run CONTROL output only')
 out.mkdir();start=time.monotonic()
 spec=importlib.util.spec_from_file_location('reviewed_batched_producer',a.producer);producer=importlib.util.module_from_spec(spec);spec.loader.exec_module(producer)
 torch.manual_seed(protocol['seed']);model=nets.build('seg','unet',32).to('cuda').eval()
 rng=np.random.default_rng(protocol['seed']);frames=rng.normal(size=(64,3,128,128)).astype(np.float32)
 frames*=np.geomspace(.1,1000,64).astype(np.float32)[:,None,None,None]
 normalized=np.stack([item/nets.frame_scale(item)for item in frames]);x=torch.from_numpy(normalized).to('cuda')
 state_before={k:v.detach().cpu().clone()for k,v in model.state_dict().items()}
 # Reference calls the unchanged per-case official project inference API.
 reference=np.stack([detector.probability_maps(model,v,context='three',device='cuda')for v in frames])
 params=gating.parameters();source=(64.,64.)
 reference_gates=[gating.build_gate(v,source,params)for v in reference]
 results=[]
 for b in protocol['batches']:
  if time.monotonic()-start>=protocol['max_seconds']:raise RuntimeError('Probe exceeded declared wall time; no extra work')
  row={'batch_size':b,'production_cache_allowed':b in(1,32)}
  try:
   for _ in range(protocol['warmup']):producer.forward_triplet_batch(model,frames[:b],device='cuda')
   torch.cuda.synchronize();torch.cuda.reset_peak_memory_stats()
   t=time.monotonic()
   for _ in range(protocol['repeats']):
    api=np.concatenate([producer.forward_triplet_batch(model,frames[i:i+b],device='cuda')for i in range(0,64,b)])
   torch.cuda.synchronize();row['API_wall_seconds_per64']=(time.monotonic()-t)/protocol['repeats']
   s,e=torch.cuda.Event(enable_timing=True),torch.cuda.Event(enable_timing=True)
   with torch.no_grad():
    for _ in range(protocol['warmup']):torch.sigmoid(nets._padded(model,x[:b]))
    torch.cuda.synchronize();s.record()
    for _ in range(protocol['repeats']):
     for i in range(0,64,b):torch.sigmoid(nets._padded(model,x[i:i+b]))
    e.record();torch.cuda.synchronize()
   row.update(status='complete',CUDA_NN_only_ms_per64=s.elapsed_time(e)/protocol['repeats'],
    peak_allocated_bytes=torch.cuda.max_memory_allocated(),peak_reserved_bytes=torch.cuda.max_memory_reserved(),
    probability_max_abs_diff=float(np.max(np.abs(api-reference))),probability_mean_abs_diff=float(np.mean(np.abs(api-reference))))
   gates=[gating.build_gate(v,source,params)for v in api]
   row.update(default_gate_presence_different_cases=sum(x0['detected']!=y['detected']for x0,y in zip(reference_gates,gates)),
    default_common_gate_nonidentical_cases=sum(not np.array_equal(x0['gate'],y['gate'])for x0,y in zip(reference_gates,gates)),
    default_common_gate_max_abs_diff=float(max(np.max(np.abs(x0['gate']-y['gate']))for x0,y in zip(reference_gates,gates))))
  except torch.cuda.OutOfMemoryError as exc:
   row.update(status='OOM_preserved_no_fallback',error=str(exc));torch.cuda.empty_cache()
  results.append(row)
 if any(not torch.equal(v.detach().cpu(),state_before[k])for k,v in model.state_dict().items()):raise RuntimeError('Random model state changed')
 if sha(a.producer)!=a.producer_sha256 or sha(a.protocol)!=a.protocol_sha256:raise RuntimeError('Source/protocol changed during probe')
 result={'schema':'plume_wind_random_detector_cache_cuda_probe_result_v1','test_only':True,'actual_data_or_checkpoint_reads':0,
  'optimizer_updates':0,'independent_performance_validation':False,'fullCAL_probe_still_required':True,
  'protocol':protocol,'producer_sha256':a.producer_sha256,'script_sha256':sha(__file__),'protocol_sha256':a.protocol_sha256,
  'device':torch.cuda.get_device_name(0),'torch':str(torch.__version__),'dtype':'float32','AMP':False,
  'timing':'API wall includes independent numpy percentile, H2D, actual forward and float32 D2H. CUDA events time only pre-normalized original NN/padding/sigmoid.',
  'gate_policy':'Original default parameters with artificial centre source; not an actual frozen detector or CAL.',
  'model_state_unchanged':True,'elapsed_seconds':time.monotonic()-start,'results':results}
 with(out/'result.json').open('x')as f:json.dump(result,f,indent=2,sort_keys=True,allow_nan=False);f.write('\n')
 print(json.dumps(result),flush=True)


if __name__=='__main__':main()

