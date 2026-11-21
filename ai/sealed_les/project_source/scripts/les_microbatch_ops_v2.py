"""Explicit observed-only block scratch for future DN/RAFT execution.

Per-case preprocessing, original M1 B1, masks, velocity conversion, abstention,
physics and scoring remain in the original producer. Only NN forwards batch.
"""
import copy,hashlib,math,time
import numpy as np
import torch
import torch.nn.functional as F
from plume_wind import nets
from plume_wind.input_pipeline import denoise_after_detection
from plume_wind.raft_model import normalize_pair,to_input

def need(ok,message):
 if not ok:raise RuntimeError(message)
def frame_key(a,b):
 return hashlib.sha256(np.ascontiguousarray(a,dtype=np.float32).tobytes()+np.ascontiguousarray(b,dtype=np.float32).tobytes()).hexdigest()
def closure_value(fn,name):
 return next((c.cell_contents for n,c in zip(fn.__code__.co_freevars,fn.__closure__ or ())if n==name),None)
def raft_settings(fn):
 value=closure_value(fn,'raft')
 if isinstance(value,dict):return copy.deepcopy(value)
 cfg=closure_value(fn,'cfg') or closure_value(fn,'base')
 if isinstance(cfg,dict)and'raft'in cfg:return copy.deepcopy(cfg['raft'])
 raise ValueError('Actual pinned RAFT preprocessing settings are not exposed by this provider')

class NoiseForward(torch.nn.Module):
 def __init__(self,model,manager,policy_sha):
  super().__init__();self._base=model;self._manager=manager;self.execution_policy_sha256=policy_sha;self.eval()
 def forward(self,x):
  index=self._manager._current;entry=self._manager._noise[id(self)][index]
  h,w=entry['shape'];need(x.shape[0]==1 and tuple(x.shape[1:])==(3,*entry['padded_shape']),'Original DN invocation shape changed')
  need(torch.equal(x[...,:h,:w],entry['input']),'DN input differs from the sealed observed block')
  return entry['noise']

class FlowForward:
 def __init__(self,manager,policy_sha):self._manager=manager;self.execution_policy_sha256=policy_sha
 def __call__(self,a,b):
  key=frame_key(a,b);entry=self._manager._flows[self._manager._current]
  need(key in entry,'Original flow inputs differ from the observed-only prefetch block')
  return entry[key].copy(),None

class ObservedPipeline:
 def __init__(self,original,manager):self._original=original;self._manager=manager
 def __getattr__(self,name):return getattr(self._original,name)
 def observe(self,raw,source,**kw):
  need(not kw,'Oracle/clean inputs cannot enter this ordinary microbatch adapter')
  i=self._manager._next;self._manager.prepare(i);record=self._manager._observed[i]
  need(tuple(source)==self._manager._sources[i]and np.array_equal(np.asarray(raw,dtype=np.float32),self._manager._raw[i]),'Original observation order or noisy bytes changed')
  self._manager._current=i;self._manager._next+=1
  return record

class ObservedMicrobatch:
 def __init__(self,state,observed_getter,sources,count,batch_size,policy_sha,*,only=None):
  self._pipeline=state['pipeline'];self._getter=observed_getter;self._sources=tuple(tuple(v)for v in sources);self._count=count;self._batch=batch_size;self._device=state['providers']['device'];self._next=0;self._current=None;self._raw={};self._observed={};self._noise={};self._flows={};self._end=0;self._dn=[];self._bundle=None;self._raft=None
  self.stats={'schema':'observed_microbatch_scratch_v1','case_batch_size':batch_size,'M1_original_B1_cases':0,'detected_cases':0,'DN_forward_batches':0,'DN_sequence_inputs':0,'RAFT_forward_batches':0,'RAFT_pair_inputs':0,'rejected_downstream_inputs':0,'clean_Q_truewind_inputs':0,'first_prefetch_monotonic':None}
  providers=state['providers'];selected=None if only is None else only.split('|')[3]
  models=[]
  if providers['flow_denoiser']is not None:models.append(providers['flow_denoiser'])
  models += [m for name,m in providers['mass_denoisers'].items()if m is not None and(selected is None or name==selected)]
  replacement={}
  for model in dict.fromkeys(models):
   proxy=NoiseForward(model,self,policy_sha);replacement[id(model)]=proxy;self._dn.append(proxy)
  if providers['flow_denoiser']is not None:providers['flow_denoiser']=replacement[id(providers['flow_denoiser'])]
  providers['mass_denoisers']={name:replacement.get(id(model),model)for name,model in providers['mass_denoisers'].items()}
  if state['profile']['specification']['flow']['method']=='raft':
   self._bundle=closure_value(providers['velocity'],'bundle');need(self._bundle and self._bundle['model']is not None,'Strict original RAFT bundle required')
   self._raft=raft_settings(self._bundle['flow_fn']);self._resize=state['profile']['specification']['flow'].get('raft_resize','checkpoint');self._bundle['flow_fn']=FlowForward(self,policy_sha)
  state['pipeline']=ObservedPipeline(self._pipeline,self)
  state['_reuse_models']=tuple(replacement.get(id(m),m)for m in state['_reuse_models'])
 def prepare(self,start):
  if start<self._end:return
  need(start==self._end and start<self._count,'Sequential full-population prefetch required')
  if self.stats['first_prefetch_monotonic']is None:self.stats['first_prefetch_monotonic']=time.monotonic()
  self._raw={};self._observed={};self._noise={id(p):{}for p in self._dn};self._flows={};end=min(self._count,start+self._batch);valid=[]
  for i in range(start,end):
   raw=np.asarray(self._getter(i),dtype=np.float32);need(raw.shape[0]==3 and np.isfinite(raw).all(),'Only actual observed finite triplets may enter prefetch');self._raw[i]=raw
   obs=self._pipeline.observe(raw,self._sources[i]);self._observed[i]=obs;self.stats['M1_original_B1_cases']+=1
   if not obs['later_models_must_skip']:valid.append(i)
  self.stats['detected_cases']+=len(valid)
  with torch.no_grad():
   for proxy in self._dn:
    groups={}
    for i in valid:
     f=nets._triplet(self._observed[i]['frames']);scale=nets.frame_scale(f);x=torch.from_numpy(f/scale)[None].to(self._device);groups.setdefault(tuple(x.shape[-2:]),[]).append((i,x))
    for shape,rows in groups.items():
     x=torch.cat([v for i,v in rows],dim=0);pred=nets._padded(proxy._base,x);self.stats['DN_forward_batches']+=1;self.stats['DN_sequence_inputs']+=len(rows)
     for offset,(i,one)in enumerate(rows):
      h,w=shape;ph,pw=(-h)%8,(-w)%8
      self._noise[id(proxy)][i]={'shape':shape,'padded_shape':(h+ph,w+pw),'input':one,'noise':pred[offset:offset+1]}
   if self._bundle is not None:
    pairs=[]
    for i in valid:
     self._current=i;obs=self._observed[i];flow=obs['frames']if self._flow_dn()is None else denoise_after_detection(self._flow_dn(),obs,device=self._device)
     self._flows[i]={}
     for a,b in((0,1),(1,0),(1,2),(2,1)):pairs.append((i,np.asarray(flow[a],dtype=np.float32),np.asarray(flow[b],dtype=np.float32)))
    self.raft_pairs(pairs)
  self._end=end
 def _flow_dn(self):return getattr(self,'_flow_denoiser',None)
 def raft_pairs(self,pairs):
  groups={}
  for i,a,b in pairs:
   scale=int(self._raft['input_upsample'])
   if self._resize=='min128':scale=max(scale,int(math.ceil(128/min(a.shape))))
   aa,bb=normalize_pair(a,b,self._raft['scale_percentile']);ta,tb=to_input(aa,bb,scale);h,w=ta.shape[-2:];ph,pw=max(128,((h+7)//8)*8)-h,max(128,((w+7)//8)*8)-w
   if ph or pw:ta=F.pad(ta,(0,pw,0,ph),mode='replicate');tb=F.pad(tb,(0,pw,0,ph),mode='replicate')
   groups.setdefault((h,w,scale,ta.shape[-2],ta.shape[-1]),[]).append((i,frame_key(a,b),ta,tb))
  for(h,w,scale,_,_),rows in groups.items():
   ta=torch.cat([r[2]for r in rows]).to(self._device);tb=torch.cat([r[3]for r in rows]).to(self._device)
   pred=self._bundle['model'](ta,tb,num_flow_updates=int(self._raft['iterations']))[-1][...,:h,:w]
   if scale>1:pred=F.avg_pool2d(pred,scale)/scale
   values=pred.float().cpu().numpy();self.stats['RAFT_forward_batches']+=1;self.stats['RAFT_pair_inputs']+=len(rows)
   for j,(i,key,a,b)in enumerate(rows):self._flows[i][key]=values[j].copy()

def attach(state,observed_getter,sources,count,batch_size,policy_sha,*,only=None):
 manager=ObservedMicrobatch(state,observed_getter,sources,count,batch_size,policy_sha,only=only)
 manager._flow_denoiser=state['providers']['flow_denoiser']
 return state,manager
