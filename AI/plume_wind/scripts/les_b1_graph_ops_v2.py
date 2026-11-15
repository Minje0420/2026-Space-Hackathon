"""Lazy per-instance replay of original B1 forwards; fixed ZERO dummy capture.

All normalizers, original module classes, FP flags and original scalar physics
remain unchanged. No M1 capture and no tensor batch dimension change.
"""
import threading,types
import torch

def need(ok,message):
 if not ok:raise RuntimeError(message)
def flags():
 return (torch.backends.cuda.matmul.allow_tf32,torch.backends.cudnn.allow_tf32,torch.backends.cudnn.benchmark,torch.backends.cudnn.deterministic,torch.get_float32_matmul_precision())
class GraphForward:
 def __init__(self,original,model,role):
  self._original=original;self._model=model;self._role=role;self._graphs={};self._thread=threading.get_ident();self._flags=flags();self._stream=None
  self.stats={'role':role,'module_class':type(model).__module__+'.'+type(model).__qualname__,'graph_captures':0,'dummy_zero_warmup_forwards':0,'dummy_zero_capture_forwards':0,'actual_copy_replays':0,'actual_warmup_or_capture_inputs':0,'tensor_batch_dimension':1,'signatures':[]}
 def __call__(self,*args,**kwargs):
  need(threading.get_ident()==self._thread,'A graph model cannot be shared across Python threads')
  need(flags()==self._flags and not self._model.training,'Original eval/precision flags changed')
  need(args and all(isinstance(x,torch.Tensor)and x.is_cuda and x.dtype==torch.float32 and x.shape[0]==1 for x in args),'Only original B1 CUDA float32 tensor inputs are graphed')
  need(all(type(v)in(str,int,float,bool,type(None))for v in kwargs.values()),'Dynamic/non-scalar model configuration cannot be graphed')
  stream=torch.cuda.current_stream(args[0].device)
  if self._stream is None:self._stream=stream.cuda_stream
  need(stream.cuda_stream==self._stream,'A model instance cannot share mutable graph/CorrBlock scratch across streams')
  key=(tuple((tuple(x.shape),tuple(x.stride()),str(x.dtype),str(x.device))for x in args),tuple(sorted(kwargs.items())))
  if key not in self._graphs:
   # These buffers contain no actual observation during warmup/capture.
   buffers=tuple(torch.zeros_like(x,memory_format=torch.preserve_format)for x in args)
   side=torch.cuda.Stream(device=args[0].device);side.wait_stream(stream)
   with torch.cuda.stream(side),torch.no_grad():
    for _ in range(3):
     for buffer in buffers:buffer.zero_()
     unused=self._original(*buffers,**kwargs)
    for buffer in buffers:buffer.zero_()
   stream.wait_stream(side)
   graph=torch.cuda.CUDAGraph()
   with torch.no_grad(),torch.cuda.graph(graph,stream=side):output=self._original(*buffers,**kwargs)
   stream.wait_stream(side)
   self._graphs[key]=(buffers,output,graph)
   self.stats['graph_captures']+=1;self.stats['dummy_zero_warmup_forwards']+=3;self.stats['dummy_zero_capture_forwards']+=1
   self.stats['signatures'].append({'inputs':[{'shape':list(x.shape),'dtype':str(x.dtype),'device':str(x.device),'stride':list(x.stride())}for x in args],'kwargs':dict(kwargs),'warmup_and_capture':'fixed ZERO dummy only'})
  buffers,output,graph=self._graphs[key]
  for destination,value in zip(buffers,args):destination.copy_(value)
  graph.replay();self.stats['actual_copy_replays']+=1
  return output

def attach(state,policy_sha):
 managers=[];detector=state['pipeline'].model
 for index,model in enumerate(state['_reuse_models']):
  if model is detector or (type(model).__module__=='torchvision.models.optical_flow.raft' and type(model).__qualname__=='RAFT'):continue
  need(not model.training,'Only original eval models can receive graph replay')
  executor=GraphForward(model.forward,model,f'loaded_model_{index}')
  def replay(this,*args,_executor=executor,**kwargs):return _executor(*args,**kwargs)
  # Retain the exact original class. In particular, nets._padded's exact-class
  # Regressor dispatch must not change through an nn.Module proxy.
  model.forward=types.MethodType(replay,model)
  model._plume_graph_executor=executor
  model.plume_execution_policy_sha256=policy_sha
  managers.append(executor)
 return state,managers
