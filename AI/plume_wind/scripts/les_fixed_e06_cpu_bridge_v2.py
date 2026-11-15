"""Exact original fixed-baseline CPU RG, unchanged CUDA flow and EMPTY timing."""
import argparse,csv,hashlib,json,os,sys,traceback
from pathlib import Path
from types import SimpleNamespace
import numpy as np
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');C=R/'control';P=R/'plume_wind';sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
import les_pipeline as producer
import les_eval_byte_guard_v1 as byte_guard
from readonly_input_verification_v1 import ImmutableVerificationSession,write
from les_empty_timing_adapter_v1 import empty_observation_times
from les_legacy_baseline_rg_cpu_v1 import legacy_baseline_rg_cpu
def need(x,m):
 if not x:raise RuntimeError(m)
def rd(p):return json.loads(Path(p).read_text())
def sha(p):
 with Path(p).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def ref(p):
 p=Path(p);return{'path':str(p),'sha256':sha(p),'bytes':p.stat().st_size}
def checked(v):
 p=Path(v['path']);need(ref(p)==v,'Bound original baseline evidence changed');return p
def equal(a,b):
 if isinstance(a,dict):return isinstance(b,dict)and a.keys()==b.keys()and all(equal(v,b[k])for k,v in a.items())
 if isinstance(a,list):return isinstance(b,list)and len(a)==len(b)and all(equal(x,y)for x,y in zip(a,b))
 if isinstance(a,float)or isinstance(b,float):return bool(np.isclose(a,b,rtol=1e-6,atol=1e-6,equal_nan=True))
 return a==b
def counts(v):
 return{k:counts(x)for k,x in v.items()if not k.startswith(('median_','p90_'))}if isinstance(v,dict)else v
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--plan',required=True);ap.add_argument('--sha256',required=True);a=ap.parse_args();jp=Path(a.plan);need(sha(jp)==a.sha256,'Actual CPU bridge plan changed');plan=rd(jp);need(os.environ.get('PLUME_WIND_LES_JOB_ID')==plan['job_id'],'Exact registered CPU repair job required');D=Path(plan['receipt']);need(not D.exists(),'Preserve existing CPU repair attempt');D.mkdir(parents=True);byte=None
 try:
  for n in('spec','old_reference_CSV','old_reference_provenance','old_result','byte_GO','previous_failed_attempt'):checked(plan[n])
  prior=rd(plan['old_reference_provenance']['path']);need(prior['historical_aggregate_reproduced']and prior['samples']==600,'Original CPU reference must match its historical aggregate');old=rd(plan['old_result']['path']);expected=next(x for x in old['records']if x['key']==plan['key']);need(plan['key']=='e06_dn_prior1_fine|wmedian|strict|none|-|fb0|learned:rg','Only original fixed baseline admitted')
  write(D/'START.json',{'plan':ref(jp),'CPU_regressor_route':ref(P/'scripts/les_legacy_baseline_rg_cpu_v1.py'),'metadata_timing_adapter':ref(P/'scripts/les_empty_timing_adapter_v1.py'),'fixed_key':plan['key'],'tolerance':{'rtol':1e-6,'atol':1e-6},'integer_counts_and_NaNs':'exact','profile_policy':'original profile has no execution device; operational repair uses historical CPU RG, no scientific profile/key/weights change','fit_calls':0})
  byte=byte_guard.ByteSession(P,rd(plan['byte_GO']['path'])['whitelist'])
  with byte:
   with ImmutableVerificationSession(P,D/'immutable_input_audit'):
    state=producer.construct(plan['spec']['path'],'cuda')
    with legacy_baseline_rg_cpu(state)as cpu:
     val=Path(plan['val_output']);producer.execute(SimpleNamespace(spec=plan['spec']['path'],split='les_val',output_dir=str(val),device='cuda',stage='A',mask_stage='fixed_baseline_CPU_route_repair',fit=False,only=plan['key'],final=False,operation_id=None),preconstructed_state=state)
     manifest=rd(val/'run_manifest.json');new=rd(val/'results.json');row=new['records'][0];need(manifest['status']=='complete'and manifest['samples']==600 and manifest['combinations']==1 and new['input_binding']==old['input_binding']and row['key']==plan['key']and not row['calibration_applied'],'Full raw original baseline population differs')
     with Path(plan['old_reference_CSV']['path']).open(newline='')as f:before=list(csv.DictReader(f))
     with(val/row['prediction_csv']).open(newline='')as f:after=list(csv.DictReader(f))
     need(len(before)==len(after)==600 and [int(x['index'])for x in before]==[int(x['index'])for x in after]==list(range(600)),'Full600 ordering changed')
     qa=np.asarray([float(x['emission_estimate_kgph'])for x in before]);qb=np.asarray([float(x['emission_estimate_kgph'])for x in after]);need(np.array_equal(np.isnan(qa),np.isnan(qb))and np.array_equal(np.isfinite(qa),np.isfinite(qb))and np.allclose(qa,qb,rtol=1e-6,atol=1e-6,equal_nan=True),'Historical CPU RG full600 Q/NaN parity failed')
     for k in before[0]:need(all(equal(float(x[k]),float(y[k]))for x,y in zip(before,after)),'Full600 CSV values changed: '+k)
     need(all(equal(row[k],expected[k])and counts(row[k])==counts(expected[k])for k in('subsets','per_pixel_size')),'Original metrics/7 tolerances/counts/GSD changed')
     finite=np.isfinite(qa);write(D/'PLAIN600_PARITY_VERIFIED.json',{'status':'all600_Q_NaN_order_full_metrics_pass','key':plan['key'],'samples':600,'exact_Q_arrays':bool(np.array_equal(qa,qb,equal_nan=True)),'max_abs_Q_difference':float(np.abs(qa[finite]-qb[finite]).max(initial=0)),'exact_integer_counts':True,'old_reference_CSV':plan['old_reference_CSV'],'old_reference_origin':'original CPU worker reconstructed and matched to historical aggregate; not historically stored CSV','pipeline_manifest':ref(val/'run_manifest.json'),'pipeline_results':ref(val/'results.json'),'pipeline_prediction_CSV':ref(val/row['prediction_csv']),'profile':new['profile'],'original_CPU_route':dict(cpu)})
     with empty_observation_times()as views:
      output=Path(plan['empty_output']);producer.execute(SimpleNamespace(spec=plan['spec']['path'],split='les_val_empty',output_dir=str(output),device='cuda',stage='A',mask_stage='fixed_baseline_CPU_route_repair',fit=False,only=plan['key'],final=False,operation_id=None),preconstructed_state=state)
      facts=producer.runtime.EmptySplit('les_val_empty');items=producer.validate_wave(output,facts,P);need(len(items)==1 and items[0]['record']['positive_q_success_applicable']is False and len(views)==2 and all(v['samples']==300 for v in views),'Original full EMPTY300 adapter/validator failed')
      write(D/'EMPTY300_ORIGINAL_VALIDATION.json',{'status':'original_execute_and_full300_validate_wave_complete','record':items[0]['record'],'method':items[0]['method'],'input_binding':facts.binding,'immutable_timing_views':views,'manifest':ref(output/'run_manifest.json'),'result':ref(output/'results.json')})
  need(byte.status=='verified'and byte.restored and cpu['weights_unchanged']and cpu['aliases_restored'],'Runtime source/weights/aliases END failed')
  write(D/'END_VERIFIED.json',{'schema':'fixed_e06_CPU_bridge_END_v2','status':'original_CPU_plain600_parity_and_EMPTY300_complete','key':plan['key'],'plain_parity':ref(D/'PLAIN600_PARITY_VERIFIED.json'),'empty_validation':ref(D/'EMPTY300_ORIGINAL_VALIDATION.json'),'CPU_regressor_runtime':cpu,'CPU_runtime_source':ref(P/'scripts/les_legacy_baseline_rg_cpu_v1.py'),'empty_timing_source':ref(P/'scripts/les_empty_timing_adapter_v1.py'),'profile':new['profile'],'fit_calls':0,'byte_session':byte.report(),'source':ref(Path(__file__)),'protected_real_inference':False})
 except BaseException as exc:
  write(D/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),'byte_session':None if byte is None else byte.report(),'automatic_retry':False});raise
if __name__=='__main__':main()
