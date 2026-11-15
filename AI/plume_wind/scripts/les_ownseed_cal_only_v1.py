"""One original fullCAL300 fit, own-byte context outer/input verifier inner."""
import argparse,hashlib,importlib.util,json,os,sys,traceback
from pathlib import Path
from types import SimpleNamespace
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');P=R/'plume_wind';C=R/'control';sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
import les_pipeline as producer
import les_immutable_own8_verifier_entry_v2 as own_policy
from readonly_input_verification_v1 import ImmutableVerificationSession,write
def need(ok,msg):
 if not ok:raise RuntimeError(msg)
def rd(p):return json.loads(Path(p).read_text())
def sha(p):
 with Path(p).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def ref(p):return {'path':str(p),'sha256':sha(p),'bytes':p.stat().st_size}
def main():
 ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--job-plan',required=True);ap.add_argument('--sha256',required=True);a=ap.parse_args();jp=Path(a.job_plan);need(sha(jp)==a.sha256,'Actual CAL-only plan changed');plan=rd(jp);job=os.environ.get('PLUME_WIND_LES_JOB_ID');need(job,'Registered evaluation required')
 info=rd(C/'gpu_jobs'/job/'job.json');auth=rd(info['pool_authority']['path']);qref=auth['requests'][job];need(sha(Path(qref['path']))==qref['sha256'],'Actual request changed');q=rd(qref['path']);need(q['input_files'].get(str(jp))==a.sha256 and q['source_files'].get(str(Path(__file__).resolve()))==sha(Path(__file__).resolve()),'Actual request omitted driver/plan')
 factory=Path(plan['factory_source']['path']);need(sha(factory)==plan['factory_source']['sha256'],'Factory source changed');s=importlib.util.spec_from_file_location('_actual_own_CAL_factory',factory);module=importlib.util.module_from_spec(s);s.loader.exec_module(module);module.validate_job_plan(plan,q)
 out=Path(plan['output']);receipt=Path(plan['receipt']);need(out.is_relative_to(P/'outputs/les/results')and receipt.is_relative_to(C)and not out.exists()and not receipt.exists(),'Fresh CAL output/receipt required');receipt.mkdir(parents=True)
 write(receipt/'START.json',{'plan':ref(jp),'own_seed':plan['seed'],'logical_id':plan['logical_id'],'full_CAL300':True,'strict_constructs':1,'CAL_fit_calls':1,'VAL_TVAL_protected_training_selection':False})
 byte=None
 try:
  roster=own_policy.scope(Path(__file__).resolve(),sha(Path(__file__)));byte=own_policy.guard.ByteSession(P,roster)
  with byte:
   with ImmutableVerificationSession(P,receipt/'immutable_input_audit'):
    state=producer.construct(plan['spec']['path'],'cuda');bank=producer.bank_path(state['profile_sha256'],P);need(not bank.exists()and not bank.with_name(bank.name+'.lock').exists(),'Never overwrite/refit an existing CAL bank')
    producer.execute(SimpleNamespace(spec=plan['spec']['path'],split='les_cal_rb',output_dir=str(out),device='cuda',stage='C',mask_stage='M3_own_CAL_only',fit=True,only=None,final=False,operation_id=None),preconstructed_state=state)
    manifest=rd(out/'run_manifest.json');need(manifest['status']=='complete'and manifest['samples']==300 and manifest['combinations']==plan['expected_methods'],'Original full method/CAL population differs');bank_ref=ref(bank)
  need(byte.status=='verified'and byte.restored and own_policy.scope(Path(__file__).resolve(),sha(Path(__file__)))==roster,'Own98 byte scope/END changed');module.validate_job_plan(plan,q);need(ref(bank)==bank_ref,'New CAL bank changed after fit')
  write(receipt/'END_VERIFIED.json',{'schema':'own_C16_CAL_only_END_v1','status':'complete_original_fullCAL300_fit_once','own_seed':plan['seed'],'logical_id':plan['logical_id'],'manifest':ref(out/'run_manifest.json'),'bank':bank_ref,'profile_sha256':manifest['pipeline_profile_sha256'],'samples':300,'methods':manifest['combinations'],'own8_byte_session':byte.report(),'fit_once':True,'no_VAL_TVAL_protected_training_or_selection':True,'source':ref(Path(__file__))})
 except BaseException as exc:
  write(receipt/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),'byte_session':None if byte is None else byte.report(),'automatic_retry':False});raise
if __name__=='__main__':main()
