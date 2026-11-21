"""Future explicit microbatch profile; original producer loop commits results."""
import argparse,copy,hashlib,json,time
from pathlib import Path
import torch
import les_pipeline as producer
import les_runtime as runtime
from les_microbatch_ops_v1 import attach,need

ROOT=Path(__file__).resolve().parents[1]
class OriginalB1Timer:
 def __init__(self,pipeline,timing):self._pipeline=pipeline;self._timing=timing
 def __getattr__(self,name):return getattr(self._pipeline,name)
 def observe(self,*a,**kw):
  if self._timing['first_observe']is None:self._timing['first_observe']=time.monotonic()
  return self._pipeline.observe(*a,**kw)
def main():
 ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--spec',required=True);ap.add_argument('--split',required=True);ap.add_argument('--output-dir',required=True);ap.add_argument('--device',default='cuda');ap.add_argument('--stage',default='C');ap.add_argument('--mask-stage',default='M3');ap.add_argument('--fit',action='store_true');ap.add_argument('--only');ap.add_argument('--final',action='store_true');ap.add_argument('--operation-id');ap.add_argument('--batch-size',type=int,choices=(1,8,16,32),required=True);a=ap.parse_args()
 need(bool(a.operation_id)==a.final,'Protected execution keeps its original BEGIN/END operation requirement')
 spec=runtime.read_json(a.spec);policy=spec.get('execution_policy',{});need(policy.get('case_batch_size')==a.batch_size and policy.get('schema')=='observed_DN_RAFT_microbatch_v1','Exact declared microbatch profile required')
 paths=[Path(__file__).resolve(),Path(__file__).with_name('les_microbatch_ops_v1.py')]
 for p in paths:need(policy['source_files'][p.name]['sha256']==hashlib.sha256(p.read_bytes()).hexdigest(),'Declared execution-policy source changed')
 # Only the original observed accessor and three known geometry fields enter
 # the adapter. No direct clean, Q, true wind, SNR or class-label access.
 split=runtime.FrozenSplit(a.split);sources=[(m['source_row'],m['source_col'])for m in split.meta]
 original_construct=producer.construct;original_assert=runtime.assert_scoring_unchanged;states=[];managers=[];identities=[];timing={'first_observe':None}
 def construct(spec_path,device='cpu',project=ROOT,**kw):
  state=original_construct(spec_path,device,project,**kw)
  for p in paths:
   relative=p.relative_to(ROOT).as_posix();value=producer.record(p);state['profile']['source_files'][relative]=value;state['held'][str(p)]=value;state['profile']['dependency_files'][relative]=value
  policy_sha=producer.digest_json(policy)
  if a.batch_size>1:
   state,manager=attach(state,split.noisy_frames,sources,len(split),a.batch_size,policy_sha,only=a.only);managers.append(manager)
  else:state['pipeline']=OriginalB1Timer(state['pipeline'],timing)
  state['profile_sha256']=producer.digest_json(state['profile']);producer._issue_state(state,state['_reuse_models']);states.append(state);identities.append(producer._state_identity(state));return state
 def verify_before_commit():
  original_assert()
  for state,identity in zip(states,identities):
   need(state['profile_sha256']==producer.digest_json(state['profile']),'Sealed microbatch profile/configuration changed')
   need(producer._state_identity(state)==identity,'Sealed model/provider/configuration identity changed')
 producer.construct=construct;runtime.assert_scoring_unchanged=verify_before_commit
 started=time.monotonic();torch.cuda.reset_peak_memory_stats()if a.device.startswith('cuda')else None
 try:producer.execute(a)
 finally:producer.construct=original_construct;runtime.assert_scoring_unchanged=original_assert
 elapsed=time.monotonic()-started
 first=timing['first_observe']if not managers else managers[0].stats['first_prefetch_monotonic'];case_work=time.monotonic()-first
 stats={'schema':'observed_DN_RAFT_microbatch_execution_v1','status':'complete','case_batch_size':a.batch_size,'samples':len(split),'execute_seconds_including_construct_and_original_scoring':elapsed,'aggregate_cases_per_minute':60*len(split)/elapsed,'case_work_seconds_including_original_physics_and_scoring_excluding_construct':case_work,'case_work_cases_per_minute':60*len(split)/case_work,'peak_torch_allocated_MiB':torch.cuda.max_memory_allocated()/2**20 if a.device.startswith('cuda')else 0,'peak_torch_reserved_MiB':torch.cuda.max_memory_reserved()/2**20 if a.device.startswith('cuda')else 0,'execution_policy':policy,'scratch':[m.stats for m in managers],'M1_original_B1':True,'original_estimator_physics_scoring_unchanged':True,'protected_prefetch_is_lazy_after_original_BEGIN':True,'clean_Q_truewind_prefetch':False}
 producer.new_json(Path(a.output_dir)/'microbatch_execution.json',stats)
 print(json.dumps({'microbatch_complete':True,'batch':a.batch_size,'cases_per_min':stats['aggregate_cases_per_minute'],'peak_MiB':stats['peak_torch_allocated_MiB']}),flush=True)
if __name__=='__main__':main()
