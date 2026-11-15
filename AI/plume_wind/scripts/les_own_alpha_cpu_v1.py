"""One original full CAL_RB300 confidence fit on CPU, with original66 byte audit."""
import argparse,hashlib,json,os,sys,traceback
from pathlib import Path
for name in('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS'):os.environ[name]='1'
os.environ['CUDA_VISIBLE_DEVICES']=''
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');P=R/'plume_wind';C=R/'control'
sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
# Establish all original imports before any byte accessor is replaced.
import fit_les_gated_confidence as original
import les_eval_byte_guard_v1 as byte_guard
from readonly_input_verification_v1 import ImmutableVerificationSession,write

def need(value,message):
 if not value:raise RuntimeError(message)
def read(path):return json.loads(Path(path).read_text())
def sha(path):
 with Path(path).open('rb')as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def ref(path):return {'path':str(path),'sha256':sha(path),'bytes':Path(path).stat().st_size}
def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--spec',required=True);parser.add_argument('--spec-sha256',required=True)
 parser.add_argument('--output',required=True);parser.add_argument('--receipt',required=True)
 parser.add_argument('--authority',required=True);parser.add_argument('--authority-sha256',required=True)
 parser.add_argument('--seed',required=True,type=int,choices=(17,27));parser.add_argument('--recipe',required=True,choices=('finetune','scratch','mixed'))
 a=parser.parse_args();spec=Path(a.spec);out=Path(a.output);receipt=Path(a.receipt);authority=Path(a.authority)
 need(not os.environ.get('PLUME_WIND_LES_JOB_ID'),'Independent CPU fit must not claim a GPU admission')
 need(sha(authority)==a.authority_sha256,'Actual CPU6 authority changed');go=read(authority)
 need(go['approved']is True and go['GPU_admissions']==0,'CPU-only original fitting scope required')
 for path,digest in go['source_files'].items():need(sha(path)==digest,'Original source changed')
 need(sha(P/'scripts/fit_les_gated_confidence.py')=='5887c87f97312c79557990b985a21ceb2d70ca0644aefc562b8b98f465c2f1fb','Original fitter source required')
 need(sha(spec)==a.spec_sha256 and spec.resolve()==spec,'Actual immutable fit specification required')
 declaration=go['fits'][str(a.seed)][a.recipe]
 need(ref(spec)==declaration['spec']and str(out)==declaration['output'],'Exact one declared coefficient required')
 mapping=read(C/'OWN_COMPLETED_REFERENCE_RAW_MAPPING_v1.json');own=mapping['seeds'][str(a.seed)]
 value=read(spec);model=own['all9_configured_and_recursive_model_refs']['denoise:'+a.recipe]
 need(value['mode']=='gated'and value['detector_seal']==own['specification']['detector_seal']and
  value['flow']['method']=='lk'and value['flow']['denoiser']==Path(model['checkpoint']['path']).relative_to(P).as_posix()and
  value['mass_denoisers']=={}and value['regressors']=={}and value['sectional']is False,
  'Original minimal LK/DN alpha fit and actual own M1 required')
 need(not out.exists()and not Path(str(out)+'.lock').exists()and not receipt.exists(),'No overwrite or refit')
 receipt.mkdir(parents=True)
 write(receipt/'START.json',{'spec':ref(spec),'output':str(out),'seed':a.seed,'recipe':a.recipe,
  'source':ref(P/'scripts/fit_les_gated_confidence.py'),'device':'cpu','CAL_cases':300,'CAL_frames':900,'GPU_admissions':0})
 session=None
 try:
  manifest=C/'M3_PRIMARY7_BYTE_CAL66_REPLAY_ROOT_GO_v1.json'
  need(sha(manifest)=='5c279dae778016a077eb5caded63f71f42b39eacea5eb7af9f35a5390955fb6b','Original66 authority changed')
  session=byte_guard.ByteSession(P,read(manifest)['whitelist'])
  with session:
   with ImmutableVerificationSession(P,receipt/'immutable_input_audit'):
    result=original.main(['--spec',str(spec),'--split','les_cal_rb','--output',str(out),'--device','cpu'])
  need(session.status=='verified'and session.restored,'Original66 first/END proof failed')
  need(result['samples']==300 and result['frames_total']==900 and result['binding']['flow_denoiser_sha256']==model['checkpoint']['sha256'],
   'Actual original full CAL/model binding changed')
  for path,digest in go['source_files'].items():need(sha(path)==digest,'Original source changed at END')
  write(receipt/'END_VERIFIED.json',{'status':'complete_original_CPU_alpha_CAL300_900frames','receipt':ref(out),
   'seed':a.seed,'recipe':a.recipe,'spec':ref(spec),'alpha':result['alpha'],'ratios_used':result['ratios_used'],
   'binding':result['binding'],'byte_session':session.report(),'original_fitter_calls':1,'GPU_admissions':0,
   'model_training_VAL_TEST_Q_fit_or_choice':False})
 except BaseException as exc:
  write(receipt/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),
   'byte_session':None if session is None else session.report(),'automatic_retry':False})
  raise

if __name__=='__main__':main()
