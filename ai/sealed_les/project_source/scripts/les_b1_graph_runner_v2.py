"""Explicit future graph policy, original producer/BEGIN/scorer unchanged."""
import argparse,hashlib,json,time
from pathlib import Path
import torch
import les_pipeline as producer
import les_runtime as runtime
from les_b1_graph_ops_v2 import attach,need,flags
ROOT=Path(__file__).resolve().parents[1]
class FirstObserve:
 def __init__(self,pipeline,timing):self._pipeline=pipeline;self._timing=timing
 def __getattr__(self,name):return getattr(self._pipeline,name)
 def observe(self,*a,**kw):
  if self._timing['first']is None:self._timing['first']=time.monotonic()
  return self._pipeline.observe(*a,**kw)
def main():
 ap=argparse.ArgumentParser(description=__doc__)
 for key in('spec','split','output-dir'):ap.add_argument('--'+key,required=True)
 ap.add_argument('--device',default='cuda');ap.add_argument('--stage',default='C');ap.add_argument('--mask-stage',default='M3');ap.add_argument('--fit',action='store_true');ap.add_argument('--only');ap.add_argument('--final',action='store_true');ap.add_argument('--operation-id');a=ap.parse_args()
 need(a.device.startswith('cuda')and bool(a.operation_id)==a.final,'Graph path requires CUDA and original protected-operation semantics')
 policy=runtime.read_json(a.spec).get('execution_policy',{});need(policy.get('schema')=='original_B1_aux_cuda_graph_v2'and policy.get('dummy_capture')=='fixed ZERO only','Exact declared B1 graph policy required')
 paths=[Path(__file__).resolve(),Path(__file__).with_name('les_b1_graph_ops_v2.py')]
 for p in paths:need(policy['source_files'][p.name]['sha256']==hashlib.sha256(p.read_bytes()).hexdigest(),'Declared graph source changed')
 split=runtime.FrozenSplit(a.split) # Same input-loading boundary as the B1 control; no NN.
 original_construct=producer.construct;original_assert=runtime.assert_scoring_unchanged;states=[];identities=[];managers=[];timing={'first':None};original_flags=flags()
 def construct(spec_path,device='cpu',project=ROOT,**kw):
  state=original_construct(spec_path,device,project,**kw)
  for p in paths:
   relative=p.relative_to(ROOT).as_posix();value=producer.record(p);state['profile']['source_files'][relative]=value;state['profile']['dependency_files'][relative]=value;state['held'][str(p)]=value
  state,new=attach(state,producer.digest_json(policy));managers.extend(new);state['pipeline']=FirstObserve(state['pipeline'],timing)
  state['profile_sha256']=producer.digest_json(state['profile']);producer._issue_state(state,state['_reuse_models']);states.append(state);identities.append(producer._state_identity(state));return state
 def verify_before_commit():
  original_assert();need(flags()==original_flags,'Original precision flags changed')
  for state,identity in zip(states,identities):
   need(state['profile_sha256']==producer.digest_json(state['profile'])and producer._state_identity(state)==identity,'Sealed graph model/provider/profile identity changed')
 producer.construct=construct;runtime.assert_scoring_unchanged=verify_before_commit;torch.cuda.reset_peak_memory_stats();started=time.monotonic()
 try:producer.execute(a)
 finally:producer.construct=original_construct;runtime.assert_scoring_unchanged=original_assert
 elapsed=time.monotonic()-started;case_work=time.monotonic()-timing['first'];manifest=runtime.read_json(Path(a.output_dir)/'run_manifest.json');n=manifest['samples'];need(n==len(split),'Full original split required')
 stats={'schema':'original_B1_cuda_graph_execution_v1','status':'complete','samples':n,'case_batch_size':1,'execute_seconds_including_construct_and_original_scoring':elapsed,'aggregate_cases_per_minute':60*n/elapsed,'case_work_seconds_including_original_physics_and_scoring_excluding_construct':case_work,'case_work_cases_per_minute':60*n/case_work,'peak_torch_allocated_MiB':torch.cuda.max_memory_allocated()/2**20,'peak_torch_reserved_MiB':torch.cuda.max_memory_reserved()/2**20,'execution_policy':policy,'models':[m.stats for m in managers],'M1_original_B1_uncaptured':True,'RAFT_original_B1_uncaptured':True,'original_precision_flags':list(original_flags),'protected_graph_capture_and_actual_replay_after_original_BEGIN':True,'actual_observation_used_for_dummy_warmup_or_capture':False,'no_tensor_batch_dimension_change':True,'no_scoring_or_physics_change':True}
 producer.new_json(Path(a.output_dir)/'graph_execution.json',stats);print(json.dumps({'graph_B1_complete':True,'samples':n,'warm_cases_per_minute':stats['case_work_cases_per_minute'],'peak_MiB':stats['peak_torch_allocated_MiB']}),flush=True)
if __name__=='__main__':main()
