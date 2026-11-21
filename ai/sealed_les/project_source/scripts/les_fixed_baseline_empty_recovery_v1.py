"""EMPTY-only recovery after an accepted unchanged plain600 baseline bridge."""
import argparse,hashlib,json,os,sys,traceback
from pathlib import Path
from types import SimpleNamespace
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');P=R/'plume_wind';C=R/'control';sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
import les_pipeline as producer
import les_eval_byte_guard_v1 as byte_guard
from readonly_input_verification_v1 import ImmutableVerificationSession,write
from les_empty_timing_adapter_v1 import empty_observation_times
def need(ok,msg):
 if not ok:raise RuntimeError(msg)
def rd(p):return json.loads(Path(p).read_text())
def sha(p):
 with Path(p).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def ref(p):
 p=Path(p);return {'path':str(p),'sha256':sha(p),'bytes':p.stat().st_size}
def checked(v):
 p=Path(v['path']);need(ref(p)==v,'Bound accepted baseline evidence changed');return p
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--plan',required=True);ap.add_argument('--sha256',required=True);a=ap.parse_args();jp=Path(a.plan);need(sha(jp)==a.sha256,'EMPTY recovery plan changed');plan=rd(jp);need(os.environ.get('PLUME_WIND_LES_JOB_ID')==plan['job_id'],'Registered exact recovery required');receipt=Path(plan['receipt']);need(not receipt.exists(),'Preserve recovery attempt');receipt.mkdir(parents=True);byte=None
 try:
  parity=rd(checked(plan['plain_parity']));need(parity['status']=='all600_Q_NaN_order_full_metrics_pass'and parity['key']==plan['key']and parity['samples']==600 and parity['exact_integer_counts'],'Actual full600 parity prerequisite failed')
  for name in('pipeline_manifest','pipeline_results','pipeline_prediction_CSV'):checked(parity[name])
  checked(plan['spec']);checked(plan['byte_GO']);write(receipt/'START.json',{'plan':ref(jp),'accepted_plain_parity':plan['plain_parity'],'positive_VAL_repeated':False,'EMPTY_samples':300,'fit_calls':0,'timing_adapter':ref(P/'scripts/les_empty_timing_adapter_v1.py')})
  byte=byte_guard.ByteSession(P,rd(plan['byte_GO']['path'])['whitelist'])
  with byte:
   with ImmutableVerificationSession(P,receipt/'immutable_input_audit'):
    with empty_observation_times()as views:
     state=producer.construct(plan['spec']['path'],'cuda');need(state['profile_sha256']==rd(parity['pipeline_manifest']['path'])['pipeline_profile_sha256'],'Accepted baseline model/profile changed')
     output=Path(plan['output']);producer.execute(SimpleNamespace(spec=plan['spec']['path'],split='les_val_empty',output_dir=str(output),device='cuda',stage='A',mask_stage='fixed_baseline_bridge',fit=False,only=plan['key'],final=False,operation_id=None),preconstructed_state=state)
     facts=producer.runtime.EmptySplit('les_val_empty');items=producer.validate_wave(output,facts,P);need(len(items)==1 and items[0]['record']['key']==plan['key']and items[0]['record']['positive_q_success_applicable']is False,'Original full EMPTY validator failed')
     need(len(views)==2 and all(x['samples']==300 for x in views),'Producer and validator must each cover complete300 original EMPTY rows')
     write(receipt/'EMPTY300_ORIGINAL_VALIDATION.json',{'status':'original_execute_and_full300_validate_wave_complete','method':items[0]['method'],'record':items[0]['record'],'input_binding':facts.binding,'immutable_timing_views':views,'manifest':ref(output/'run_manifest.json'),'result':ref(output/'results.json'),'protected_real_inference':False})
  need(byte.status=='verified'and byte.restored,'Original byte END failed');checked(plan['plain_parity']);write(receipt/'END_VERIFIED.json',{'schema':'fixed_baseline_EMPTY_recovery_END_v1','status':'accepted_plain600_plus_original_EMPTY300_complete','key':plan['key'],'plain_parity':plan['plain_parity'],'empty_validation':ref(receipt/'EMPTY300_ORIGINAL_VALIDATION.json'),'manifest':ref(output/'run_manifest.json'),'profile':rd(output/'results.json')['profile'],'samples':300,'fit_calls':0,'positive_VAL_repeated':False,'byte_session':byte.report(),'source':ref(Path(__file__)),'timing_adapter':ref(P/'scripts/les_empty_timing_adapter_v1.py')})
 except BaseException as exc:
  write(receipt/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),'byte_session':None if byte is None else byte.report(),'automatic_retry':False});raise
if __name__=='__main__':main()
