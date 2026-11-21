"""Batched FP32 frozen-network interval inference; GPU numerical paths only.

Uses copied immutable weights, no fitting, no method search and no shared main
controller. The parent owns card admission, physical-card accounting and skips
the original seven inherited CPU operations until they finish.
"""
from __future__ import annotations
import argparse, csv, hashlib, json, math, os, sys, time
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode=True
for _k in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS'):
    os.environ[_k]='1'

METHODS=('sealed_target','sealed_general','stageD','e05','lk','truth_velocity')
KEYS={
 'sealed_target':'m3_s7_gated_reference_DN_scratch|median|strict|none|detected|fb0|blend_cal',
 'sealed_general':'m3_s7_gated_reference_DN_scratch|wmedian|strict|DN_finetune|detected|fb0|ime_p95_cal',
 'stageD':'d_stageD_s7_ungated_e06_stat001_3000_v1|median|always|DN_mixed|detected|fb0|ime_p95_cal',
 'e05':'e05|median|strict|none|thresh|fb0|ime',
 'lk':'lk|median|strict|none|thresh|fb0|ime',
 'truth_velocity':'oracle|truth|truth|none|thresh|fb0|ime'}

def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(p,v):
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
 with p.open('x',encoding='utf-8')as f:json.dump(v,f,indent=2,allow_nan=False);f.write('\n')
def need(ok,msg):
 if not ok:raise RuntimeError(msg)

def success_record_gpu(values,truth,masks,device='cuda'):
 import torch as t
 est=t.as_tensor(values,device=device,dtype=t.float64);truth=t.as_tensor(truth,device=device,dtype=t.float64)
 signed=(est-truth)/truth;relative=signed.abs();result={}
 for name,chosen in masks.items():
  chosen=t.as_tensor(chosen,device=device,dtype=t.bool);errors=relative[chosen];finite=t.isfinite(errors);reported=errors[finite]
  n=int(chosen.sum());got=int(finite.sum());sign=signed[chosen][finite]
  result[name]={'n':n,'reported':got,'no_output':n-got,
   'success':{str(percent):int((reported<=percent/100).sum())for percent in(10,15,20,25,30,40,50)},
   'median_abs_rel_error_reported':float(t.quantile(reported,.5))if got else None,
   'p90_abs_rel_error_reported':float(t.quantile(reported,.9))if got else None,
   'median_signed_rel_error_reported':float(t.quantile(sign,.5))if got else None,
   'wrong_over_50pct':int((reported>.5).sum())}
 return result

def job_event(root,event,job_id,stage='interval',device=None):
 import subprocess
 ordinal=int(str(device).split(':')[1])if device is not None and ':'in str(device)else 0
 visible_list=os.environ.get('CUDA_VISIBLE_DEVICES')
 physical=visible_list.split(',')[ordinal]if visible_list else str(ordinal)
 physical_uuid=os.environ.get('PLUME_GPU_UUID')if device is None else None
 if not physical_uuid:
  physical_uuid=subprocess.check_output(['nvidia-smi','--id='+physical,'--query-gpu=uuid','--format=csv,noheader'],text=True).strip()
 path=Path(root)/'control/gpu_jobs.jsonl';path.parent.mkdir(parents=True,exist_ok=True)
 with path.open('a',encoding='utf-8')as f:
  f.write(json.dumps({'event':event,'time_unix':time.time(),'pid':os.getpid(),'stage':stage,'device':physical_uuid,'job_id':job_id})+'\n');f.flush()

def initialize(device):
 import torch
 torch.set_num_threads(1);torch.set_num_interop_threads(1)
 torch.backends.cuda.matmul.allow_tf32=False
 torch.backends.cudnn.allow_tf32=False
 torch.backends.cudnn.benchmark=False
 torch.set_float32_matmul_precision('highest')
 return torch


class BatchEngine:
 def __init__(self,root,device='cuda',methods=METHODS):
  self.root=Path(root);self.base=self.root/'interval';self.project=self.base/'project';self.device=device
  sys.path[:0]=[str(self.project/'src'),str(self.project/'scripts'),str(self.base/'scripts')]
  import torch
  import gpu_mass
  from plume_wind import nets,raft_model
  self.torch,self.mass=torch,gpu_mass
  self.cfg=read(self.project/'configs/v2.json');self.ecfg=self.cfg['emission']
  self.models={};self.raft_configs={};self.methods=set(methods);self.loaded={};self.caps={}
  for name,directory in [('sealed_target','selected_cc501528b6bb9755'),('sealed_general','selected_845bc1fe2e8f55d7')]:
   folder=self.base/'capsules'/directory
   manifest=read(folder/'capsule.json');need(manifest['method_key']==KEYS[name],'Wrong frozen capsule key')
   self.caps[name]=(folder,manifest)
  def load(path,family,role,arch='unet',width=32,task=None):
   path=Path(path)
   if str(path)in self.loaded:
    self.models[role]=self.loaded[str(path)];return
   ck=torch.load(path,map_location='cpu',weights_only=True)
   if family=='raft':
    cfg=ck['config']['raft'];model=raft_model.build_raft(cfg['variant'],pretrained=False)
    self.raft_configs[role]=cfg
   else:model=nets.build(task,arch,width)
   model.load_state_dict(ck['model'],strict=True);model.to(device).eval()
   self.models[role]=model;self.loaded[str(path)]=model
  if self.methods&{'sealed_target','sealed_general','stageD'}:
   folder,manifest=self.caps['sealed_target'];self.gate_params=manifest['pipeline']['gate_parameters']
   for role in ('detector',):
    m=manifest['models'][role];load(folder/m['path'],m['family'],role,m.get('arch','unet'),m.get('width',32),m.get('task'))
   if self.methods&{'sealed_target','sealed_general'}:
    for role in ('flow','flow_denoiser'):
     m=manifest['models'][role];load(folder/m['path'],m['family'],role,m.get('arch','unet'),m.get('width',32),m.get('task'))
    alpha=read(folder/manifest['flow']['confidence']['alpha_receipt']);self.alpha=float(alpha['alpha']);self.alpha_receipt=alpha
   if 'sealed_general'in self.methods:
    folder,manifest=self.caps['sealed_general'];m=manifest['models']['mass:DN_finetune']
    load(folder/m['path'],m['family'],'mass_general',m['arch'],m['width'],m['task'])
  if 'stageD'in self.methods:
   self.profile=read(self.project/'outputs/les/pipeline/profiles/d_stageD_s7_ungated_e06_stat001_3000_v1.json')['profile']
   need(self.profile['tag']=='d_stageD_s7_ungated_e06_stat001_3000_v1','Wrong D profile')
   for role,out,family,task in [('flow','flow_stageD','raft',None),('mass:DN_mixed','mass_stageD','nets','denoise')]:
    m=self.profile['models'][role];load(self.project/m['path'],family,out,task=task)
   detector=self.profile['input_pipeline']['detector']['checkpoint']
   selected=self.caps['sealed_target'][1]['models']['detector']['origin_checkpoint']
   need(detector['sha256']==selected['sha256'],'D and sealed detector differ; add separate detector batch')
   self.stageD_factor=read(self.project/'outputs/les/pipeline/calibration/53e3a9227844801e7c698c1ec5fa46204cf63d43b2eabd5710eca458bc9c9c5f.json')['entries'][KEYS['stageD'][:-4]]['factor']
  if'e05'in self.methods:load(self.project/'outputs/v2/e05_large_plume09_30k/best.pt','raft','flow_e05')

 def quantile(self,x,q,mask=None):
  """NumPy linear quantile, including the even-count median convention."""
  t=self.torch;x=x.double().flatten(1)
  if mask is None:return t.quantile(x,q,dim=1)
  mask=mask.expand_as(x)if mask.shape==x.shape else mask.reshape(x.shape)
  n=mask.sum(1);a=t.sort(t.where(mask,x,t.inf),dim=1).values
  loc=(n-1).clamp(min=0).double()*q;lo=loc.floor().long();hi=loc.ceil().long()
  y=a.gather(1,lo[:,None])[:,0]*(1-(loc-lo))+a.gather(1,hi[:,None])[:,0]*(loc-lo)
  return t.where(n>0,y,t.nan)

 def scale(self,frames):
  # NumPy percentile preserves float32 coordinate/interpolation arithmetic
  # for these float32 observations. Promoting to double changes tail scales.
  return self.torch.quantile(frames.abs().flatten(1),.999,dim=1).clamp(min=1e-6)

 def detector(self,frames):
  s=self.scale(frames)[:,None,None,None]
  return self.torch.sigmoid(self.models['detector'](frames/s)).float()

 def denoise(self,frames,role,support=None):
  s=self.scale(frames)[:,None,None,None];x=frames/s
  output=(x-self.models[role](x)).float()*s
  if support is not None:output=output.masked_fill(~support[:,None],0)
  return output

 def raft(self,frames,role):
  t=self.torch;F=t.nn.functional;cfg=self.raft_configs[role];b,_,h,w=frames.shape
  a=t.stack([frames[:,0],frames[:,1],frames[:,1],frames[:,2]],1).reshape(-1,1,h,w)
  z=t.stack([frames[:,1],frames[:,0],frames[:,2],frames[:,1]],1).reshape(-1,1,h,w)
  pair=t.cat([a,z],1);scale=t.quantile(pair.abs().flatten(1),float(cfg['scale_percentile'])/100,dim=1).clamp(min=1e-6)[:,None,None,None]
  a=(a/scale).clamp(-1,1);z=(z/scale).clamp(-1,1);s=int(cfg['input_upsample'])
  if s>1:a=F.interpolate(a,scale_factor=s,mode='bilinear',align_corners=False);z=F.interpolate(z,scale_factor=s,mode='bilinear',align_corners=False)
  hh,ww=a.shape[-2:];ph=max(128,(hh+7)//8*8)-hh;pw=max(128,(ww+7)//8*8)-ww
  if ph or pw:a=F.pad(a,(0,pw,0,ph),mode='replicate');z=F.pad(z,(0,pw,0,ph),mode='replicate')
  y=self.models[role](a.repeat(1,3,1,1),z.repeat(1,3,1,1),num_flow_updates=int(cfg['iterations']))[-1][...,:hh,:ww]
  if s>1:y=F.avg_pool2d(y,s)/s
  return y.float().reshape(b,4,2,h,w)

 def warp(self,image,flow):
  t=self.torch;F=t.nn.functional;b,_,h,w=image.shape
  yy,xx=t.meshgrid(t.arange(h,device=image.device,dtype=t.float64),t.arange(w,device=image.device,dtype=t.float64),indexing='ij')
  x=(xx[None]+flow[:,0]).clamp(0,w-1)*2/(w-1)-1;y=(yy[None]+flow[:,1]).clamp(0,h-1)*2/(h-1)-1
  return F.grid_sample(image.double(),t.stack([x,y],-1),mode='bilinear',padding_mode='border',align_corners=True)

 def diamond(self,mask,steps=6):
  t=self.torch;F=t.nn.functional;x=mask[:,None].float()
  kernel=t.tensor([[0,1,0],[1,1,1],[0,1,0]],device=x.device,dtype=x.dtype)[None,None]
  for _ in range(steps):x=(F.conv2d(x,kernel,padding=1)>0).float()
  return x[:,0].bool()

 def confidence(self,raw,flowframes,gate,mode):
  t=self.torch;mass=self.mass;gate=gate.double();b,c,h,w=raw.shape
  smooth=mass.gaussian(raw.double(),1.5,'nearest')
  if mode=='legacy':
   med=self.quantile(smooth.reshape(b*3,1,h,w),.5).reshape(b,3,1,1)
   sigma=(1.4826*self.quantile((smooth-med).abs().reshape(b*3,1,h,w),.5)).reshape(b,3,1,1).clamp(min=1e-12)
   return(smooth-med)/sigma,t.ones((b,h,w),device=raw.device,dtype=t.bool)
  bg=~self.diamond(gate>0);bg=t.where((bg.sum((1,2))<128)[:,None,None],t.ones_like(bg),bg)
  selected=bg[:,None].expand(-1,3,-1,-1).reshape(b*3,-1)
  med=self.quantile(smooth.reshape(b*3,1,h,w),.5,selected).reshape(b,3,1,1)
  sigma=1.4826*self.quantile((smooth-med).abs().reshape(b*3,1,h,w),.5,selected).reshape(b,3,1,1)
  flow_smooth=mass.gaussian(flowframes.double(),1.5,'nearest')
  if mode=='raw':z=(flow_smooth-med)/sigma
  else:z=flow_smooth/(self.alpha*sigma)
  return t.where(sigma>0,z,t.nan),gate>=.5

 def flow_velocity(self,raw,flowframes,gate,fields,gsd,times,mode,agg='median',level='strict',textures=None):
  t=self.torch;b=raw.shape[0];z,valid=self.confidence(raw,flowframes,gate,mode)
  vectors=[];counts=[]
  for pair,fw_index in enumerate((0,2)):
   fw=fields[:,fw_index].double();bw=fields[:,fw_index+1].double()
   mask=valid&t.isfinite(z[:,pair])&(z[:,pair]>(3 if level=='strict'else 2))
   if level=='strict':
    residual=fw+self.warp(bw,fw);error=t.linalg.vector_norm(residual,dim=1)
    mask&=error<.5+.1*t.linalg.vector_norm(fw,dim=1)
    if textures is not None:mask&=textures[:,fw_index]>.05
   if level=='always':
    q=self.quantile(z[:,pair],.98,valid)
    replacement=valid&(z[:,pair]>=q[:,None,None]);mask=t.where((mask.sum((1,2))<1)[:,None,None],replacement,mask)
   n=mask.sum((1,2));m=mask.flatten(1);uv=[]
   for axis in(0,1):
    values=fw[:,axis].flatten(1)
    if agg=='median':v=self.quantile(values,.5,m)
    else:
     values,order=t.sort(t.where(m,values,t.inf),dim=1)
     weights=t.where(m,z[:,pair].flatten(1).clamp(min=1e-6),0).gather(1,order)
     cumulative=weights.cumsum(1);idx=t.searchsorted(cumulative.contiguous(),(.5*cumulative[:,-1])[:,None],right=False).clamp(max=values.shape[1]-1)
     v=values.gather(1,idx)[:,0]
    uv.append(v)
   enough=n>=(12 if level=='strict'else 1);dt=times[:,pair+1]-times[:,pair]
   vector=t.stack([uv[0],-uv[1]],1)*gsd[:,None]/dt[:,None]
   vectors.append(t.where(enough[:,None],vector,0));counts.append(t.where(enough,n,0))
  counts=t.stack(counts,1).double();vectors=t.stack(vectors,1)
  vel=(vectors*counts[:,:,None]).sum(1)/counts.sum(1)[:,None]
  return t.where((counts.sum(1)>0)[:,None],vel,t.nan)

 def lk(self,frames):
  """Original dense pyramid LK, tensor batches and float64 arithmetic."""
  t=self.torch;F=t.nn.functional;cfg=self.cfg['lk'];b,_,h,w=frames.shape
  a=t.stack([frames[:,0],frames[:,1],frames[:,1],frames[:,2]],1).reshape(-1,1,h,w).double()
  z=t.stack([frames[:,1],frames[:,0],frames[:,2],frames[:,1]],1).reshape(-1,1,h,w).double()
  def sigma(x):
   d=x[...,1:]-x[...,:-1];med=self.quantile(d,.5)[:,None,None,None]
   return 1.4826*self.quantile((d-med).abs(),.5)/math.sqrt(2)
  noise=(.5*(sigma(a)+sigma(z))).clamp(min=1e-9)
  pyramid=[(self.mass.gaussian(a,float(cfg['presmooth_sigma']),'reflect'),self.mass.gaussian(z,float(cfg['presmooth_sigma']),'reflect'))]
  for _ in range(int(cfg['levels'])-1):
   aa,zz=pyramid[-1]
   if min(aa.shape[-2:])<32:break
   pyramid.append((self.mass.gaussian(aa,1.,'reflect')[...,::2,::2],self.mass.gaussian(zz,1.,'reflect')[...,::2,::2]))
  flow=None;texture=None
  for level in range(len(pyramid)-1,-1,-1):
   aa,zz=pyramid[level];hh,ww=aa.shape[-2:]
   if flow is None:flow=t.zeros((len(aa),2,hh,ww),device=aa.device,dtype=t.float64)
   else:
    oldh,oldw=flow.shape[-2:];flow=F.interpolate(flow,size=(hh,ww),mode='bilinear',align_corners=True)
    flow[:,0]*=ww/oldw;flow[:,1]*=hh/oldh
   reg=(float(cfg['reg_scale'])*.05*noise.square()/4.**level)[:,None,None,None]
   for _ in range(int(cfg['iterations'])):
    warped=self.warp(zz,flow)
    gy1,gx1=t.gradient(aa,dim=(-2,-1));gy2,gx2=t.gradient(warped,dim=(-2,-1))
    ix=.5*(gx1+gx2);iy=.5*(gy1+gy2);it=warped-aa
    moments=self.mass.gaussian(t.cat([ix*ix,ix*iy,iy*iy,-ix*it,-iy*it],1),float(cfg['window_sigma']),'nearest')
    a11,a12,a22,b1,b2=[moments[:,i:i+1]for i in range(5)]
    det=(a11+reg)*(a22+reg)-a12.square()
    du=((a22+reg)*b1-a12*b2)/det;dv=((a11+reg)*b2-a12*b1)/det
    flow+=t.cat([du,dv],1).clamp(-1.5,1.5)
    if int(cfg['median_size'])>1:
     k=int(cfg['median_size']);padded=F.pad(flow,(k//2,)*4,mode='replicate')
     flow=padded.unfold(2,k,1).unfold(3,k,1).flatten(-2).median(-1).values
   if level==0:
    tr=a11+a22;texture=.5*(tr-(tr.square()-4*(a11*a22-a12.square())).clamp(min=0).sqrt())/noise[:,None,None,None].square()
  return flow.float().reshape(b,4,2,h,w),texture[:,0].float().reshape(b,4,h,w)

 def predict(self,frames,rows,methods=None,intermediates=False):
  t=self.torch;methods=set(methods or self.methods);frames=frames.to(self.device,dtype=t.float32)
  source=t.tensor([[r['source_row'],r['source_col']]for r in rows],device=self.device,dtype=t.float64)
  gsd=t.tensor([r['gsd_m']for r in rows],device=self.device,dtype=t.float64)
  times=t.tensor([r['frame_times_s']for r in rows],device=self.device,dtype=t.float64)
  b=frames.shape[0];all_detected=t.ones(b,device=self.device,dtype=t.bool);ones=t.ones((b,*frames.shape[-2:]),device=self.device,dtype=t.float32)
  output={};shared={}
  if methods&{'sealed_target','sealed_general','stageD'}:
   probabilities=self.detector(frames);gate,detected=self.mass.build_gate(probabilities,source,self.gate_params)
   area=(gate>0)[:,None].expand_as(frames);gated=frames*gate[:,None];gated=t.where(detected[:,None,None,None],gated,0)
   shared.update(gate=gate,area=area,detected=detected)
  def finish(name,massframes,masks,vel,detected,estimator,scalar=1.):
   estimate=self.mass.emissions(massframes,masks,source,vel,gsd,self.ecfg,estimator)*scalar
   estimate=t.where(detected,estimate,t.nan)
   output[name]={'predictions':estimate,'detected':detected,'velocity':vel}
   if intermediates:output[name].update(massframes=massframes,masks=masks,source=source,gsd=gsd,estimator=estimator,scalar=scalar)
  def context(name,flowframes,fields,mode,agg,level,texture=None):
   if intermediates:output[name]['flow_context']={'raw':frames,'flowframes':flowframes,'gate':gate if mode!='legacy'else ones,
    'fields':fields,'mode':mode,'agg':agg,'level':level,'textures':texture}
  if methods&{'sealed_target','sealed_general'}:
   flowframes=self.denoise(gated,'flow_denoiser',gate>0);fields=self.raft(flowframes,'flow')
   if'sealed_target'in methods:
    vel=self.flow_velocity(frames,flowframes,gate,fields,gsd,times,'denoised','median','strict')
    finish('sealed_target',gated.masked_fill(~area,0),area,vel,detected,'blend',self.caps['sealed_target'][1]['scalar_factor'])
    context('sealed_target',flowframes,fields,'denoised','median','strict')
   if'sealed_general'in methods:
    vel=self.flow_velocity(frames,flowframes,gate,fields,gsd,times,'denoised','wmedian','strict')
    massframes=self.denoise(gated,'mass_general',gate>0).masked_fill(~area,0)
    finish('sealed_general',massframes,area,vel,detected,'ime_p95',self.caps['sealed_general'][1]['scalar_factor'])
    context('sealed_general',flowframes,fields,'denoised','wmedian','strict')
  if'stageD'in methods:
   raw=t.where(detected[:,None,None,None],frames,0);fields=self.raft(raw,'flow_stageD')
   vel=self.flow_velocity(frames,raw,gate,fields,gsd,times,'raw','median','always')
   massframes=self.denoise(raw,'mass_stageD').masked_fill(~area,0)
   finish('stageD',massframes,area,vel,detected,'ime_p95',self.stageD_factor)
   context('stageD',raw,fields,'raw','median','always')
  if methods&{'e05','lk','truth_velocity'}:threshold=self.mass.threshold_masks(frames,source,self.ecfg)
  if'e05'in methods:
   fields=self.raft(frames,'flow_e05');vel=self.flow_velocity(frames,frames,ones,fields,gsd,times,'legacy','median','strict')
   finish('e05',frames,threshold,vel,all_detected,'ime')
   context('e05',frames,fields,'legacy','median','strict')
  if'lk'in methods:
   fields,texture=self.lk(frames);vel=self.flow_velocity(frames,frames,ones,fields,gsd,times,'legacy','median','strict',texture)
   finish('lk',frames,threshold,vel,all_detected,'ime')
   context('lk',frames,fields,'legacy','median','strict',texture)
  if'truth_velocity'in methods:
   vel=t.tensor([r['plume_velocity_east_north_mps']for r in rows],device=self.device,dtype=t.float64).mean(1)
   finish('truth_velocity',frames,threshold,vel,all_detected,'ime')
  return output


def cpu_reference(args):
 """One plain original CPU reference on 300 general cases; no scoring grid."""
 import numpy as np
 initialize(args.reference_device);base=args.root/'interval';sys.path[:0]=[str(base),str(base/'scripts')]
 import score_interval as original
 cases=read_rows(base/'sets'/args.set_name/'metadata.jsonl')[:args.count]
 need(len(cases)==args.count,'Exact qualification population required')
 arrays=np.load(base/'sets'/args.set_name/'noisy.npy',mmap_mode='r')
 values={};torch=__import__('torch');start=time.monotonic()
 name=args.method
 capsule='capsules/'+('selected_cc501528b6bb9755'if name=='sealed_target'else'selected_845bc1fe2e8f55d7')
 anchor='4c79525de2c0110a60dae7317c8f1d670bc305c3087499a08d0729baa33c774b'if name=='sealed_target'else'98afc867e1dd5233b1a1368dc59cb7604211b454303430bb07edef2e9029d87e'
 config=SimpleNamespace(root=base,method=name,capsule=capsule,anchor=anchor,device=args.reference_device,project='project',profile='outputs/les/pipeline/profiles/d_stageD_s7_ungated_e06_stat001_3000_v1.json',bank=None,checkpoint='outputs/v2/e05_large_plume09_30k/best.pt')
 predict,_,_=original.prepare_predictor(config,np,torch)
 predictions=[]
 with torch.inference_mode():
  for i,row in enumerate(cases):
   value,detected=predict(np.asarray(arrays[i],np.float32),row)
   predictions.append(None if not np.isfinite(value)else float(value))
   if(i+1)%25==0:print(json.dumps({'CPU_reference':name,'done':i+1,'n':len(cases)}),flush=True)
 write(base/'qualification300'/('CPU_'+name+'.json'),{'method':name,'set':args.set_name,'count':args.count,'predictions':predictions,'elapsed_seconds':time.monotonic()-start,'network_device':args.reference_device,'numerical_mass_velocity_device':'cpu','scope':'Unmodified numerical CPU path reference; frozen networks on explicit device; not report population'})

def read_rows(path):return[json.loads(x)for x in Path(path).read_text().splitlines()if x.strip()]

def main():
 ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--root',type=Path,required=True)
 ap.add_argument('--methods',default=','.join(METHODS));ap.add_argument('--sets',default='')
 ap.add_argument('--batch-size',type=int,default=8);ap.add_argument('--probe',type=int,default=0)
 ap.add_argument('--qualify300',action='store_true');ap.add_argument('--tag',default='v1')
 ap.add_argument('--cpu-reference',action='store_true');ap.add_argument('--method',choices=METHODS)
 ap.add_argument('--reference-device',choices=('cuda','cpu'),default='cuda')
 ap.add_argument('--set-name',default='les_dtA_val_rb_base_i02');ap.add_argument('--count',type=int,default=300)
 args=ap.parse_args();args.root=args.root.resolve();base=args.root/'interval'
 if args.cpu_reference:cpu_reference(args);return
 parity_path=base/'qualification300/SHARED_FIELDS_shared_fields_v1.json'
 if not(args.probe or args.qualify300):
  parity=read(parity_path)
  need(parity['passed']and parity['N']==300 and set(parity['methods'])==set(METHODS),
       'The one complete300-case originalCPU/GPU numerical-port check must pass before production')
  neural_parity=read(base/'qualification300/COMPARISON_qualify300_v2.json')
 t=initialize('cuda');import numpy as np
 sys.path.insert(0,str(base/'scripts'));methods=args.methods.split(',');need(set(methods)<=set(METHODS),'Only six required methods')
 engine=BatchEngine(args.root,methods=methods)
 sets=args.sets.split(',')if args.sets else sorted(p.name for p in(base/'sets').glob('les_dt*')if(p/'FROZEN_HASHES.json').exists())
 if args.probe or args.qualify300:sets=[args.set_name]
 handoff=args.root/'control/INTERVAL_HANDOFF.json'
 reserved=set()
 if handoff.exists():reserved={(x['method'],x['set'])for x in read(handoff)['last_progress']['active']}
 start=time.monotonic();t.cuda.synchronize()
 for name in sets:
  rows=read_rows(base/'sets'/name/'metadata.jsonl');arrays=np.load(base/'sets'/name/'noisy.npy',mmap_mode='r')
  requested=methods if args.probe or args.qualify300 else[m for m in methods if not(base/'results'/m/name).exists()and(m,name)not in reserved]
  if not requested:continue
  limit=args.probe or(300 if args.qualify300 else len(rows));need(limit<=len(rows),'Exact case population unavailable')
  predictions={m:[]for m in requested};detected={m:[]for m in requested};setstart=time.monotonic()
  with t.inference_mode():
   for index in range(0,limit,args.batch_size):
    batchrows=rows[index:min(index+args.batch_size,limit)]
    frames=t.from_numpy(np.array(arrays[index:index+len(batchrows)],copy=True)).to('cuda')
    output=engine.predict(frames,batchrows,requested)
    for method,data in output.items():
     predictions[method].extend(data['predictions'].cpu().numpy().tolist());detected[method].extend(data['detected'].cpu().numpy().tolist())
    print(json.dumps({'set':name,'completed':index+len(batchrows),'n':limit,'methods':requested}),flush=True)
  t.cuda.synchronize();elapsed=time.monotonic()-setstart
  if args.probe or args.qualify300:
   kind='qualification300'if args.qualify300 else'probes'
   payload={'set':name,'count':limit,'methods':requested,'batch_size':args.batch_size,'elapsed_seconds':elapsed,
    'predictions':{m:[v if math.isfinite(v)else None for v in a]for m,a in predictions.items()},
    'peak_memory_allocated_bytes':t.cuda.max_memory_allocated(),'scope':'qualification/throughput only, no selection'}
   write(base/kind/('GPU_'+args.tag+'.json'),payload)
  else:
   truth=np.asarray([r['emission_mean_kgph']for r in rows]);gsd=np.asarray([r['gsd_m']for r in rows]);snr=np.asarray([r['snr']for r in rows])
   masks={'all':np.ones(len(rows),bool),'gsd_ge10':gsd>=10,'snr_ge4':snr>=4,'gsd_ge10_snr_ge4':(gsd>=10)&(snr>=4)}
   for method,values in predictions.items():
    out=base/'results'/method/name;need(not out.exists(),'Preserve incomplete original attempt: '+str(out));out.mkdir(parents=True)
    with(out/'predictions.csv').open('x',newline='')as f:
     writer=csv.writer(f);writer.writerow(['index','gsd_m','snr','emission_true_kgph','emission_estimate_kgph','relative_error'])
     for i,(r,value)in enumerate(zip(rows,values)):writer.writerow([i,r['gsd_m'],r['snr'],truth[i],value,(value-truth[i])/truth[i]])
    per={}
    for size in sorted(set(r['gsd_m']for r in rows)):
     mask=np.asarray([r['gsd_m']==size for r in rows]);parts=success_record_gpu(np.asarray(values)[mask],truth[mask],{'all':np.ones(mask.sum(),bool)})['all'];per[f'{size:g}']=parts
    record={'key':KEYS[method],'subsets':success_record_gpu(values,truth,masks),'per_pixel_size':per,'prediction_csv':'predictions.csv'}
    for r in record['subsets'].values():r['no_output']=r['n']-r['reported']
    write(out/'results.json',{'schema':'plume_wind_dt_interval_sensitivity_result_v1','split':name,'samples':len(rows),'method':method,
     'records':[record],'device':'cuda','elapsed_seconds':elapsed,'batch_size':args.batch_size,'experimental':method=='stageD','diagnostic_only':method=='truth_velocity',
     'training':False,'calibration_refit':False,'primary_selection_eligible':False,'purpose':'validation-role simulation sensitivity experiment',
     'numerical_backend':'FP32 batched frozen networks; float64 torch GPU mass/velocity/scoring',
     'numerical_port_parity':str(parity_path.relative_to(args.root)),
     'parity_scope':'OriginalCPUconfidence+mass+scoring on identical batchedFP32network outputs:300cases,1e-4relative,identicalall7',
     'neural_batching_end_to_end_all7_counts_identical_on300':neural_parity['methods'][method]['identical_all7_counts'],
     'neural_batching_end_to_end_relative_1e4_passed':neural_parity['methods'][method]['within_relative_1e4'],
     'neural_batching_roundoff_evidence':'interval/qualification300/COMPARISON_qualify300_v2.json'})
 print(json.dumps({'complete':True,'elapsed_seconds':time.monotonic()-start}),flush=True)

if __name__=='__main__':
 # One simple append-only physical-card lifetime ledger, including failures.
 cpu_only='--cpu-reference'in sys.argv and '--reference-device'in sys.argv and sys.argv[sys.argv.index('--reference-device')+1]=='cpu'
 if cpu_only:main()
 else:
  runroot=Path(sys.argv[sys.argv.index('--root')+1]);job_id='interval_'+str(os.getpid())
  job_event(runroot,'start',job_id)
  try:main()
  finally:job_event(runroot,'end',job_id)
