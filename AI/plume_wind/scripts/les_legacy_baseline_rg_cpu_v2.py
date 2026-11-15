"""Preserve the historical fixed-baseline RG CPU execution, with CUDA flow.

This process-local operational adapter delegates the unchanged original
apply_regress function to an exact CPU copy of the strictly loaded legacy RG.
It does not change model classes, weights, preprocessing or emission formulas.
"""
from contextlib import contextmanager
import copy,hashlib,inspect,threading
from pathlib import Path
import torch
from plume_wind import nets
_LOCK=threading.Lock()
EXPECTED_WEIGHT='b9b7c6d133542db12a70ca418a2c3661b561548b4a56ab0cbff31f8971e3325a'
def need(ok,msg):
 if not ok:raise RuntimeError(msg)
def tensors(model):
 return{n:hashlib.sha256(t.detach().contiguous().reshape(-1).view(torch.uint8).cpu().numpy().tobytes()).hexdigest()for n,t in model.state_dict().items()}
@contextmanager
def legacy_baseline_rg_cpu(state):
 need(_LOCK.acquire(blocking=False),'Nested legacy CPU RG adapter forbidden')
 original=nets.apply_regress;previous_threads=torch.get_num_threads();cache={};report={'policy':'historical_fixed_baseline_regressor_CPU_original_apply_regress_v1','CUDA_flow_and_DN_unchanged':True,'copies':0,'actual_forward_calls':0,'dummy_or_comparison_forwards':0,'model_class_unchanged':True,'weights_unchanged':False,'aliases_restored':False}
 try:
  spec=state['profile']['specification'];need(spec['mode']=='bypass'and spec['tag']=='e06_dn_prior1_fine','CPU routing is only the fixed historical bypass baseline')
  record=state['profile']['models']['regress:rg'];need(record['sha256']==EXPECTED_WEIGHT and record.get('training_domain')=='frozen_v3_transfer','Wrong historical RG weight/proof')
  expected=state['providers']['regressors'];need(set(expected)=={'rg'},'Only the exact legacy RG alias is allowed');model=expected['rg'];need(Path(inspect.getsourcefile(inspect.unwrap(original))).resolve()==Path(nets.__file__).resolve(),'Original RG function identity differs')
  weight_snapshot=tensors(model);torch.set_num_threads(1)
  def routed(model_arg,noisy,source_rc,east_mps,north_mps,gsd_m,device='cpu'):
   if model_arg is not model:return original(model_arg,noisy,source_rc,east_mps,north_mps,gsd_m,device)
   if 'model'not in cache:
    cpu=copy.deepcopy(model).to('cpu').eval();need(tensors(cpu)==weight_snapshot,'CPU copy differs from strictly loaded model bytes');cache['model']=cpu;report['copies']+=1
   report['actual_forward_calls']+=1
   return original(cache['model'],noisy,source_rc,east_mps,north_mps,gsd_m,'cpu')
  nets.apply_regress=routed
  yield report
  need(nets.apply_regress is routed,'Legacy CPU routing alias changed')
  need(tensors(model)==weight_snapshot and('model'not in cache or tensors(cache['model'])==weight_snapshot),'Legacy RG weights mutated')
  report['weights_unchanged']=True
 finally:
  nets.apply_regress=original;torch.set_num_threads(previous_threads);report['aliases_restored']=True;_LOCK.release()
