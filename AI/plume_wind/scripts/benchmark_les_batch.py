"""Random-only FP32 microbatch capacity probe; never trains or reads scientific inputs.

Production entrypoint is CUDA-only under the shared GPU evaluation controller.
No optimizer is created, no parameter update/checkpoint is permitted, and all
scientific arrays/targets are freshly generated random tensors.
"""
from __future__ import annotations
import argparse,gc,hashlib,json,math,os,re,sys,time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BATCHES=(32,64,128,256,512,1024)
TASKS=('seg','denoise','vel','regress')
WARMUP=5
TIMED=20
CASE_SECONDS=10.0
SOURCE_FILES=('scripts/benchmark_les_batch.py','src/plume_wind/nets.py','src/plume_wind/synth.py','src/plume_wind/geometry.py',
 'scripts/verify_v3_inputs.py','scripts/train_les_detector.py','scripts/train_les_pipeline_aux.py','scripts/train_les_aux.py')


def parser():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--name',required=True)
 p.add_argument('--device',default='cuda')
 p.add_argument('--seed',type=int,default=20261114)
 return p


def validate(a,*,environ=None):
 env=os.environ if environ is None else environ
 if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}',a.name):raise ValueError('A unique safe probe name is required')
 if a.device not in ('cuda','cuda:0') or a.seed<0:raise ValueError('Production capacity probes are CUDA-only with nonnegative seed')
 if not env.get('PLUME_WIND_LES_JOB_ID') or not env.get('CUDA_VISIBLE_DEVICES'):raise ValueError('Use the shared GPU evaluation controller; direct GPU admission is forbidden')
 return a


def sources(project=ROOT):
 result={}
 for rel in SOURCE_FILES:
  p=Path(project)/rel
  if not p.is_file() or p.is_symlink():raise ValueError('Ordinary frozen source required: '+rel)
  with p.open('rb') as f:h=hashlib.file_digest(f,'sha256').hexdigest()
  result[rel]={'sha256':h,'bytes':p.stat().st_size}
 return result


def atomic_json(path,value):
 pending=path.with_name('.'+path.name+'.pending')
 with pending.open('x') as f:json.dump(value,f,sort_keys=True,indent=2,allow_nan=False);f.write('\n');f.flush();os.fsync(f.fileno())
 pending.replace(path)


def random_batch(torch,task,batch,device):
 if task not in TASKS or batch<1:raise ValueError('Invalid synthetic capacity case')
 channels=2 if task=='vel' else 6 if task=='regress' else 3
 x=torch.randn((batch,channels,128,128),device=device,dtype=torch.float32)
 if task=='seg':y=(torch.rand((batch,3,128,128),device=device)>0.8).float()
 elif task=='denoise':y=torch.randn_like(x)*0.1
 else:y=torch.randn((batch,2) if task=='vel' else (batch,),device=device,dtype=torch.float32)
 support=(torch.rand((batch,1,128,128),device=device)>0.2).float() if task=='denoise' else None
 return x,y,support


def loss_for(torch,task,prediction,x,y,support):
 if task=='seg':return torch.nn.functional.binary_cross_entropy_with_logits(prediction,y)
 if task=='denoise':return torch.nn.functional.l1_loss((x-prediction)*support,y)
 return torch.nn.functional.smooth_l1_loss(prediction.reshape(y.shape),y)


class CudaTimer:
 def __init__(self,torch):self.torch=torch
 def start(self):
  self.begin=self.torch.cuda.Event(enable_timing=True);self.end=self.torch.cuda.Event(enable_timing=True);self.begin.record()
 def finish(self):
  self.end.record();self.torch.cuda.synchronize();return self.begin.elapsed_time(self.end)/1000.


def one_step(torch,model,task,x,y,support,timer):
 model.zero_grad(set_to_none=True)
 timer.start();prediction=model(x);loss=loss_for(torch,task,prediction,x,y,support);loss.backward()
 norm=torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True)
 seconds=timer.finish()
 finite=bool(torch.isfinite(prediction).all() and torch.isfinite(loss) and torch.isfinite(norm))
 grads=[p.grad for p in model.parameters() if p.requires_grad]
 finite=finite and bool(grads) and all(g is not None and bool(torch.isfinite(g).all()) for g in grads)
 if not finite:raise RuntimeError('Nonfinite synthetic probe output/loss/gradient')
 return seconds,float(loss.detach()),finite


def is_oom(exc,torch):
 return isinstance(exc,torch.cuda.OutOfMemoryError) or isinstance(exc,RuntimeError) and 'out of memory' in str(exc).lower()


def memory(torch):
 return {'allocated_bytes':int(torch.cuda.memory_allocated()),'reserved_bytes':int(torch.cuda.memory_reserved())}


def run_case(torch,build,task,batch,device,seed,*,timer_factory=CudaTimer,cuda=True,max_seconds=CASE_SECONDS):
 """No optimizer exists here. CPU is a private artificial-fixture API only."""
 model=x=y=support=None;before=None;warm=0;times=[];wall_times=[];loss=None;status='complete';error=None;started=time.monotonic()
 baseline=memory(torch) if cuda else None
 peak=None;weights_equal=False;finite=False;recovery=None;parameter_count=None
 if cuda:torch.cuda.reset_peak_memory_stats()
 try:
  torch.manual_seed(seed);model=build(task,'unet',32).to(device).float().train()
  parameter_count=sum(p.numel() for p in model.parameters())
  before={k:v.detach().cpu().clone() for k,v in model.state_dict().items()}
  x,y,support=random_batch(torch,task,batch,device)
  if cuda:torch.cuda.synchronize();torch.cuda.reset_peak_memory_stats()
  timer=timer_factory(torch)
  for i in range(WARMUP+TIMED):
   if i and time.monotonic()-started>=max_seconds:status='time_limited';break
   wall_start=time.monotonic();seconds,loss,finite=one_step(torch,model,task,x,y,support,timer);wall_duration=time.monotonic()-wall_start
   if i<WARMUP:warm+=1
   else:times.append(seconds);wall_times.append(wall_duration)
  weights_equal=all(torch.equal(before[k],v.detach().cpu()) for k,v in model.state_dict().items())
  if not weights_equal:raise RuntimeError('Parameter or buffer changed although optimizer updates are forbidden')
 except BaseException as exc:
  if not is_oom(exc,torch):raise
  status='oom';error=type(exc).__name__+': '+str(exc)[:400]
 finally:
  if cuda:
   peak={'allocated_bytes':int(torch.cuda.max_memory_allocated()),'reserved_bytes':int(torch.cuda.max_memory_reserved())}
  if model is not None:model.zero_grad(set_to_none=True)
  model=x=y=support=before=None;gc.collect()
  if cuda:torch.cuda.empty_cache();torch.cuda.synchronize()
 if status=='oom' and batch>1:
  # The graph/exception traceback is gone before this explicit tiny recovery.
  recovery=run_case(torch,build,task,1,device,seed,timer_factory=timer_factory,cuda=cuda,max_seconds=2.)
  if recovery['status']=='oom' or not recovery['finite_output_loss_grad'] or not recovery['parameters_and_buffers_unchanged']:
   raise RuntimeError('CUDA context failed its random-only B1 OOM recovery')
 elapsed=time.monotonic()-started;gpu_seconds=sum(times)
 return {'task':task,'arch':'unet','width':32,'input_hw':[128,128],'batch_size':batch,'precision':'float32','amp':False,
  'status':status,'warmup_completed':warm,'timed_steps_completed':len(times),'requested_warmup':WARMUP,'requested_timed_steps':TIMED,
  'optimizer_created':False,'optimizer_steps':0,'gradient_accumulation_steps':1,'includes_gradient_clip_norm':1.,
  'wall_seconds_per_timed_step_including_finite_checks':wall_times,'wall_samples_per_second':batch*len(wall_times)/sum(wall_times) if sum(wall_times)>0 else None,
  'parameter_count':parameter_count,'estimated_adamw_two_fp32_moment_bytes':8*parameter_count if parameter_count is not None else None,
  'gpu_seconds_per_step':times,'gpu_timed_seconds':gpu_seconds,'gpu_samples_per_second':batch*len(times)/gpu_seconds if gpu_seconds>0 else None,
  'wall_seconds_including_allocation_checks_cleanup_and_recovery':elapsed,'final_loss':loss,'finite_output_loss_grad':finite,
  'parameters_and_buffers_unchanged':weights_equal,'memory_before_case':baseline,'peak_memory':peak,
  'memory_after_cleanup':memory(torch) if cuda else None,'oom':error,'oom_recovery':recovery,
  'launch_time_limit_seconds':max_seconds,'time_limit_semantics':'Stop launching iterations at deadline; a running CUDA iteration cannot be preempted'}


def run(a):
 validate(a);sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
 import torch
 from plume_wind import nets
 if not torch.cuda.is_available() or torch.cuda.device_count()!=1:raise ValueError('Exactly one controller-assigned CUDA device is required')
 held=sources();out=ROOT/'outputs/les/resource_probe'/a.name;out.mkdir(parents=True,exist_ok=False)
 props=torch.cuda.get_device_properties(0);torch.cuda.set_device(0)
 report={'schema':'plume_wind_les_random_batch_probe_v1','status':'running','job_id':os.environ['PLUME_WIND_LES_JOB_ID'],
  'kind':'evaluation','experiment_family':'resource_probe','scientific_inputs_read':0,'checkpoint_reads':0,'checkpoint_writes':0,
  'optimizer_created':False,'optimizer_steps':0,'synthetic_only':True,'eligible_training':False,'model_performance_claim':False,
  'tasks':list(TASKS),'batches':list(BATCHES),'seed':a.seed,'precision':'float32','amp':False,'source_files':held,
  'torch_version':str(torch.__version__),'cuda_runtime':str(torch.version.cuda),'device_name':props.name,'total_vram_bytes':props.total_memory,
  'baseline_memory':memory(torch),'rows':[],'limitations':['Random-tensor network-kernel capacity only; excludes real input preparation, frozen dependency inference, data-loader throughput, AdamW optimizer state/update costs, and CAL checkpoint selection.','Changing batch size changes optimization/sample exposure; use these results to plan a future controlled experiment, not to alter an admitted training job.']}
 try:
  for task in TASKS:
   for batch in BATCHES:
    row=run_case(torch,nets.build,task,batch,a.device,a.seed+TASKS.index(task));report['rows'].append(row)
    atomic_json(out/'report.json',report)
  if sources()!=held:raise ValueError('Held source changed; never refresh provenance')
  report['status']='complete';report['final_memory']=memory(torch)
 except BaseException as exc:
  report['status']='failed';report['error']=type(exc).__name__+': '+str(exc)[:800];raise
 finally:
  gc.collect();torch.cuda.empty_cache();torch.cuda.synchronize();report['memory_after_entire_probe_cleanup']=memory(torch)
  atomic_json(out/'report.json',report)
 return report


def main():
 a=parser().parse_args();value=run(a);print(json.dumps({'status':value['status'],'rows':len(value['rows']),'optimizer_steps':0}))


if __name__=='__main__':main()
