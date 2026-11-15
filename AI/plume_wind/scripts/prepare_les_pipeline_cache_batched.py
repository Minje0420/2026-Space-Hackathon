"""Batched detector-only base observation caches; original producer/decoder unchanged.

The original three-frame UNet32, per-case frame_scale, _padded, sigmoid and
individual source-connected G are reused. Batch1 is the original reference.
Batch32 may have floating-point differences; it is not a bitwise-equivalence claim.
"""
from __future__ import annotations
import argparse,copy,json,os,sys
from pathlib import Path
for key in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS'):os.environ[key]='1'
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
import numpy as np
import torch
from plume_wind import detector,nets
from plume_wind.input_pipeline import PlumeInputPipeline,transform_probabilities
from plume_wind.pipeline_nets import CACHE_SCHEMA,CORE,source_binding
from plume_wind.detector import ADDENDUM_SHA,canonical_sha,record
from plume_wind.v2 import noise_v2
from plume_wind.data import load_config
from verify_les_inputs import atomic_json
from prepare_les_rb import training_noise_sigma
from v3_velocity import safe_tag,file_lock
import prepare_les_pipeline_cache as original
SELF='scripts/prepare_les_pipeline_cache_batched.py'
POLICY={'schema':'plume_wind_detector_base_batch_policy_v1','context':'three','model':'original_task_seg_unet_width32',
 'per_case_normalization':'original nets.frame_scale on this observed triplet only','padding':'original nets._padded',
 'output':'original torch.sigmoid full float32 probabilities','gate':'original transform_probabilities individually per unchanged probability triplet',
 'batch_sizes':[1,32],'AMP':False,'automatic_OOM_fallback':False,'bitwise_batch32_equivalence_claimed':False}


def parser():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--name',required=True);p.add_argument('--cohort',required=True)
 p.add_argument('--source',choices=('les','old'),default='les');p.add_argument('--mode',choices=('detector',),default='detector')
 p.add_argument('--detector-seal',required=True);p.add_argument('--batch-size',type=int,choices=(1,32),default=32)
 p.add_argument('--config',default=str(ROOT/'configs/v2.json'));p.add_argument('--seed',type=int,default=31807)
 p.add_argument('--device',default='cpu');return p


def validate_model(model):
 if (type(model)is not nets.UNet or model.d1[0].in_channels!=3 or model.d1[0].out_channels!=32
     or model.head.out_channels!=3 or any(isinstance(m,torch.nn.modules.batchnorm._BatchNorm)for m in model.modules())):
  raise ValueError('Only unchanged task-seg UNet32 with sample-independent GroupNorm is admitted')


@torch.no_grad()
def forward_triplet_batch(model,observed,*,device='cpu'):
 """One actual forward; random-only probes may measure other batch dimensions."""
 frames=np.asarray(observed,dtype=np.float32)
 if frames.ndim!=4 or not len(frames) or frames.shape[1]!=3 or min(frames.shape[2:])<1 or not np.isfinite(frames).all():raise ValueError('Complete finite observed triplet batch required')
 validate_model(model);model.eval()
 array=np.ascontiguousarray(np.stack([item/nets.frame_scale(item)for item in frames]),dtype=np.float32)
 logits=nets._padded(model,torch.from_numpy(array).to(device))
 if tuple(logits.shape)!=tuple(frames.shape):raise ValueError('Task-seg must return every three-map spatial logit')
 probability=torch.sigmoid(logits).float().cpu().numpy()
 if probability.shape!=frames.shape or probability.dtype!=np.float32 or not np.isfinite(probability).all() or (probability<0).any() or (probability>1).any():raise ValueError('Invalid or incomplete sigmoid probability batch')
 return np.asarray(probability,dtype=np.float32)


@torch.no_grad()
def probability_batch(model,observed,*,batch_size=32,context='three',device='cpu'):
 if type(batch_size)is not int or batch_size not in (1,32) or context!='three':raise ValueError('Reviewed batch1/32 and contextthree only')
 frames=np.asarray(observed,dtype=np.float32)
 if frames.ndim!=4 or not len(frames) or frames.shape[1]!=3 or min(frames.shape[2:])<1 or not np.isfinite(frames).all():raise ValueError('Complete finite observed triplet batch required')
 validate_model(model);model.eval();outputs=[]
 for start in range(0,len(frames),batch_size):
  values=frames[start:start+batch_size]
  if batch_size==1:
   probability=detector.probability_maps(model,values[0],context='three',device=device)[None]
  else:
   probability=forward_triplet_batch(model,values,device=device)
  if probability.shape!=values.shape or probability.dtype!=np.float32 or not np.isfinite(probability).all() or (probability<0).any() or (probability>1).any():raise ValueError('Invalid or incomplete sigmoid probability batch')
  outputs.append(np.asarray(probability,dtype=np.float32))
 return np.concatenate(outputs)


def snapshot(project,stage,config):
 result=original.snapshot(project,stage,config)
 source=project/SELF
 if source.resolve()!=Path(__file__).resolve():raise ValueError('Production new producer must be deployed inside its own project')
 value=record(source);target=stage/'source_snapshot'/SELF;target.parent.mkdir(parents=True,exist_ok=True)
 with target.open('xb')as f:f.write(source.read_bytes())
 if record(source)!=value or record(target)!=value:raise RuntimeError('Batched producer source changed')
 target.chmod(0o444);result[SELF]=value;return result


def build(a,project=ROOT,*,fixture=None):
 project=Path(project).resolve();safe_tag(a.name);toy=fixture is not None
 if type(a.batch_size)is not int or a.batch_size not in (1,32) or a.mode!='detector' or type(a.seed)is not int or a.seed<0:raise ValueError('Explicit detector base cache/batch1 or32 and nonnegative seed required')
 if toy and(a.device!='cpu' or Path(fixture['project']).resolve()!=project or project==ROOT or project.is_relative_to(ROOT)):raise ValueError('Artificial cache fixture requires isolated CPU temporary project')
 if not toy and a.device.startswith('cuda') and not os.environ.get('PLUME_WIND_LES_JOB_ID'):raise ValueError('CUDA cache inference requires root evaluation job')
 cfg=load_config(a.config)
 if toy:
  clean=np.asarray(fixture['clean'],dtype=np.float32);raw0=fixture.get('raw')
  meta=copy.deepcopy(fixture['meta']);binding=copy.deepcopy(fixture['input']);profiles=copy.deepcopy(fixture['profiles'])
  model=fixture['model'];context=fixture['context'];gate_parameters=fixture['parameters'];pipelines={};uid='artificial_ineligible_fixture';size=clean.shape[-1]
 else:
  binding=source_binding(project,a.cohort,a.source);folder=project/binding['folder'];stem=binding['stem']
  meta=[json.loads(s)for s in(folder/(stem+'.meta.jsonl')).read_text().splitlines()]
  with np.load(folder/(stem+'.npz'),allow_pickle=False)as z:
   clean=np.asarray(z['clean'],dtype=np.float32);raw0=np.asarray(z['noisy'],dtype=np.float32)if'noisy'in z.files else None
  size=128
  pipelines={b:PlumeInputPipeline(mode=b,project=project,detector_seal=a.detector_seal,device=a.device if b=='gated'else'cpu')for b in('gated','ungated')}
  profiles={b:p.profile for b,p in pipelines.items()};pipeline=pipelines['gated']
  model,context,gate_parameters=pipeline.model,pipeline.checkpoint['context'],pipeline.parameters
  sys.path.insert(0,str(project/'scripts'));from verify_les_inputs import PROTOCOL_UID
  uid=PROTOCOL_UID
 n=len(meta)
 if not n or clean.shape!=(n,3,size,size) or [m.get('index')for m in meta]!=list(range(n)):raise ValueError('Full original source population/order required')
 if raw0 is not None and(np.asarray(raw0).shape!=clean.shape or not np.isfinite(raw0).all()):raise ValueError('Original observed source triplets incomplete/nonfinite')
 if binding['role']not in('train','cal') or binding['role']=='cal'and binding['name']not in('les_cal_rb','les_cal_empty'):raise ValueError('Only explicit TRAIN and fixed RB/empty CAL base caches')
 if context!='three':raise ValueError('Only actual frozen three-frame context supports batched cache')
 validate_model(model)
 out=project/'outputs/les/input_cache'/a.name;control=project/'outputs/les/cache_generation';control.mkdir(parents=True,exist_ok=True)
 claim=control/(a.name+'.claim.json');stage=control/(a.name+'.pending')
 if out.exists()or stage.exists()or claim.exists():raise FileExistsError('Cache exists/partial; preserve evidence and never regenerate')
 with claim.open('x')as f:json.dump({'name':a.name,'pid':os.getpid(),'source':binding,'test_only':toy,'batch_size':a.batch_size,'policy':POLICY},f)
 stage.mkdir();status=control/(a.name+'.status.json')
 with file_lock(control/(a.name+'.lock'),nonblocking=True):
  try:
   sources={}if toy else snapshot(project,stage,a.config)
   raw=original.new_memmap(stage,'raw.npy',(n,3,size,size))
   prob=original.new_memmap(stage,'probabilities.npy',(n,3,size,size))
   gate=original.new_memmap(stage,'gate.npy',(n,size,size))
   detected=original.new_memmap(stage,'detected.npy',(n,),np.bool_)
   stream=int(canonical_sha({'source':binding['source'],'name':binding['name'],'policy':'pipeline_stat_hybrid_v1'})[:8],16)
   batches=0
   for start in range(0,n,a.batch_size):
    end=min(start+a.batch_size,n);observations=[]
    for i in range(start,end):
     m=meta[i]
     if raw0 is not None:observed=raw0[i]
     else:
      sigma_seed,noise_seed=np.random.SeedSequence([a.seed,stream,i]).spawn(2)
      sigma,policy=training_noise_sigma(clean[i],i,sigma_seed);peak=float(np.percentile(clean[i],99.9))
      observed,_=noise_v2(clean[i],cfg,np.random.default_rng(noise_seed),snr=peak/sigma)
      m.update(noise_sigma_ppm_m=sigma,snr=peak/sigma,noise_mode='fixed_pipeline_stat_hybrid',cache_noise_policy=policy)
     observations.append(observed)
    observations=np.asarray(observations,dtype=np.float32);raw[start:end]=observations
    p=probability_batch(model,observations,batch_size=a.batch_size,context=context,device=a.device);prob[start:end]=p
    for offset,i in enumerate(range(start,end)):
     transformed=transform_probabilities(observations[offset],(meta[i]['source_row'],meta[i]['source_col']),p[offset],mode='gated',gate_parameters=gate_parameters)
     gate[i]=transformed['gate'];detected[i]=transformed['detected']
    batches+=1
    atomic_json(status,{'status':'running','samples':n,'completed_sequences':end,'completed_batches':batches,'batch_size':a.batch_size,'input':binding,'test_only':toy})
   for array in(raw,prob,gate,detected):array.flush()
   del raw,prob,gate,detected
   with(stage/'meta.jsonl').open('x')as f:
    for m in meta:f.write(json.dumps(m,sort_keys=True,allow_nan=False)+'\n')
   if not toy:
    if source_binding(project,binding['name'],binding['source'])!=binding:raise RuntimeError('Source cohort changed during cache')
    for p0 in pipelines.values():p0.verify()
    for rel,value in sources.items():
     if record(project/rel)!=value:raise RuntimeError('Original/new cache source changed')
   files={p.name:record(p)for p in stage.iterdir()if p.is_file()}
   manifest={'schema':CACHE_SCHEMA,'status':'complete','test_only':toy,'addendum_sha256':ADDENDUM_SHA,'input':binding,'samples':n,'size':size,'protocol_uid':uid,
    'pipeline_profiles':profiles,'sample_order_sha256':canonical_sha(meta),'files':files,'source_files':sources,'diagnostic_only':False,
    'metadata_are_labels_not_neural_inputs':True,'dependencies':{},'fixed_statistical_noise':raw0 is None,'statistical_noise_seed':a.seed if raw0 is None else None,
    'neural_detector_calls':batches,'neural_detector_sequences':n,'inference_batch_size':a.batch_size,'inference_policy':POLICY,
    'numeric_provenance':{'torch':str(torch.__version__),'device':a.device,'dtype':'float32','AMP':False,'batch1_reference':'original detector.probability_maps',
      'batch32_bitwise_equivalence_claimed':False,'cudnn_allow_tf32':torch.backends.cudnn.allow_tf32,'matmul_allow_tf32':torch.backends.cuda.matmul.allow_tf32}}
   atomic_json(stage/'manifest.json',manifest);out.parent.mkdir(parents=True,exist_ok=True);os.rename(stage,out)
   atomic_json(status,{'status':'complete','cache':str(out),'samples':n,'batch_size':a.batch_size,'neural_forward_batches':batches,'manifest_sha256':record(out/'manifest.json')['sha256'],'test_only':toy})
   return out
  except BaseException as e:atomic_json(status,{'status':'failed','error':repr(e),'preserve_partial':True});raise


if __name__=='__main__':build(parser().parse_args())

