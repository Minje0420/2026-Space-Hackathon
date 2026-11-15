"""One real two-method assembly proof; fixed CPU baseline then existing Gold CAL."""
import argparse,csv,hashlib,json,os,sys,traceback
from pathlib import Path
import numpy as np
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');C=R/'control';P=R/'plume_wind';sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
import les_pipeline as producer
import les_own8_cal_parity_v1 as gold_compare
import les_immutable_own8_verifier_entry_v2 as own_scope
import les_final_runtime_v3 as common
from readonly_input_verification_v1 import write
def need(x,m):
 if not x:raise RuntimeError(m)
def rd(p):return json.loads(Path(p).read_text())
def sha(p):
 with Path(p).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def ref(p):
 p=Path(p);return{'path':str(p),'sha256':sha(p),'bytes':p.stat().st_size}
def checked(v):
 p=Path(v['path']);need(ref(p)==v,'Bound qualification metadata changed');return p
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--plan',required=True);ap.add_argument('--sha256',required=True);a=ap.parse_args();pp=Path(a.plan);need(sha(pp)==a.sha256,'Actual assembly plan changed');plan=rd(pp);D=Path(plan['receipt']);need(not D.exists(),'Preserve any assembly attempt');D.mkdir(parents=True);job=os.environ.get('PLUME_WIND_LES_JOB_ID');need(job==plan['job_id'],'Exact registered assembly job required');info=rd(C/'gpu_jobs'/job/'job.json');authority=rd(info['pool_authority']['path'])['requests'][job];checked(authority);binding=rd(checked(plan['binding']));context=None
 try:
  write(D/'START.json',{'request':authority,'plan':ref(pp),'runtime_binding':plan['binding'],'baseline_original_CSV':plan['baseline_CSV'],'existing_Gold':plan['Gold'],'newcontrol_fit_selection_protected':False,'two_original_constructs_expected':True})
  whitelist=own_scope.scope(Path(__file__).resolve(),sha(Path(__file__)))
  with common.verified_runtime_context(P,whitelist,D/'original_input_audit',authority,binding,plan['commands'])as context:
   producer.main(plan['commands'][0][4:])
   out=Path(plan['baseline_output']);doc=rd(out/'results.json');row=doc['records'][0]
   need(row['key']=='e06_dn_prior1_fine|wmedian|strict|none|-|fb0|learned:rg'and doc['input_binding']['samples']==600 and not row['calibration_applied'],'Original full600 raw fixed key differs')
   with checked(plan['baseline_CSV']).open(newline='')as f:left=list(csv.DictReader(f))
   with(out/row['prediction_csv']).open(newline='')as f:right=list(csv.DictReader(f))
   need(len(left)==len(right)==600 and left==right,'Original CPU baseline all600 CSV values/order must remain exact')
   need(sha(out/row['prediction_csv'])==plan['baseline_CSV']['sha256'],'Original CPU baseline CSV bytes differ')
   write(D/'BASELINE600_EXACT.json',{'status':'all600_exact_original_CPU_reference','samples':600,'CSV_bytes_identical':True,'new_manifest':ref(out/'run_manifest.json'),'reference':plan['baseline_CSV'],'new_CSV':ref(out/row['prediction_csv'])})
   # The common legacy factory MUST close/verify CPU routing before this next
   # original strict modern constructor; six actual DN/RG graphs then run.
   producer.main(plan['commands'][1][4:])
  runtime=context['runtime_END'];legacy=runtime['legacy_CPU_contexts'];need(runtime['status']=='verified'and runtime['aliases_restored']and len(legacy['pipeline_contexts'])==1,'Common runtime closure differs')
  cpu=legacy['pipeline_contexts'][0];need(cpu['copies']==1 and cpu['actual_forward_calls']==588 and cpu['weights_unchanged']and cpu['aliases_restored'],'Legacy CPU scope did not close before modern strict construction')
  graph=runtime['graph_context'];need(graph['status']=='verified'and graph['aliases_restored']and graph['instance_forwards_restored']and len(graph['models'])==6,'Modern graph context failed')
  for role in('denoise','regress'):
   models=[m for m in graph['models']if m['role']==role];need(len(models)==3 and all(m['graph_captures']==1 and m['actual_copy_replays']>0 and m['dummy_zero_warmup_forwards']==3 and m['dummy_zero_capture_forwards']==1 and m['actual_warmup_or_capture_inputs']==0 and m['eager_fallback_calls']==0 for m in models),'Actual modern DN3/RG3 graph exercise differs')
  result=gold_compare.compare(Path(plan['Gold']['directory']),Path(plan['modern_output']))
  need(result['samples']==300 and result['methods']==1280 and result['observed_arrays']==2700 and result['CSV_byte_identical']==1280 and result['maximum_CSV_absolute_difference']==0,'Original existing fullCAL Gold allCSV/fields/counts/NaNs differ')
  bank=checked(plan['Gold']['bank']);profile=checked(plan['Gold']['profile']);need(rd(profile)['profile_sha256']=='0d4fa27c73c954a91239c5a6120d6e93dbe70b018c78fd182e65c4e3f3ca6ad3','Original Gold profile changed')
  write(D/'END_VERIFIED.json',{'schema':'plume_wind_final_runtime_assembly_qualification_v1','status':'complete_CPU_baseline600_then_modern_Gold_CAL300_exact','baseline600':ref(D/'BASELINE600_EXACT.json'),'modern_CAL_result':result,'runtime_binding':plan['binding'],'runtime_context':runtime,'byte_session':context['byte_session'].report(),'semantic_END':ref(context['semantic_END']['path']),'bank':ref(bank),'profile':ref(profile),'original_profile_key_bank_unchanged':True,'fit_calls':0,'new_control_forward':False,'winner_protected_activation':False,'selected_CAL_VAL_TVAL_bridges_still_required':True})
 except BaseException as exc:
  write(D/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),'runtime_context':None if context is None else context.get('runtime_END'),'byte_session':None if context is None else context['byte_session'].report(),'automatic_retry':False});raise
if __name__=='__main__':main()
