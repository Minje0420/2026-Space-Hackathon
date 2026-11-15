"""Full own17 CAL: original strict state, first CAL fit, then own8 byte parity.

This is a declared evaluation entry, not a target substitution. Original M1,
RAFT, DN/RG, physics, full populations and scoring execute eagerly unchanged.
"""
import argparse,csv,hashlib,importlib,json,math,os,sys,traceback
from pathlib import Path
from types import SimpleNamespace
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');P=R/'plume_wind';C=R/'control'
sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
import numpy as np
import les_pipeline as producer
import les_byte_guard_cal_parity_v1 as original_parity
import les_eval_byte_guard_v1 as original_byte
import les_immutable_own8_verifier_entry_v2 as own_policy
from readonly_input_verification_v1 import ImmutableVerificationSession,write

def need(value,message):
 if not value:raise RuntimeError(message)
def read(path):return json.loads(Path(path).read_text())
def sha(path):
 with Path(path).open('rb')as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def ref(path):return {'path':str(path),'sha256':sha(path),'bytes':Path(path).stat().st_size}
def equivalent(a,b,label):
 if isinstance(a,dict):
  need(isinstance(b,dict)and set(a)==set(b),'Dictionary keys differ: '+label)
  for key in a:equivalent(a[key],b[key],label+'.'+str(key))
 elif isinstance(a,list):
  need(isinstance(b,list)and len(a)==len(b),'List population differs: '+label)
  for index,(x,y)in enumerate(zip(a,b)):equivalent(x,y,label+'.'+str(index))
 elif type(a)is float:
  need(type(b)is float and math.isclose(a,b,rel_tol=1e-6,abs_tol=1e-6),'Numeric value differs: '+label)
 else:need(type(a)is type(b)and a==b,'Exact discrete/identity field differs: '+label)
def compare(left,right):
 a,b=read(left/'results.json'),read(right/'results.json')
 for key in ('profile','pipeline_profile_sha256','input_binding','final','only','calibration_bank'):
  need(a[key]==b[key],'Actual profile/population/bank differs: '+key)
 need(a['final']is False and a['only']is None,'Full nonprotected methods only')
 need(len(a['records'])==len(b['records'])==1280,'All1280 original raw/cal methods required')
 equivalent(a['records'],b['records'],'all_records_seven_tolerances')
 need(read(left/'processing.json')==read(right/'processing.json'),'Detection/G/area processing differs')
 def array(x,y,label):
  need(x.dtype==y.dtype and x.shape==y.shape,'Array dtype/shape differs: '+label)
  same=np.allclose(x,y,atol=1e-6,rtol=1e-6,equal_nan=True)if x.dtype.kind in'fc'else np.array_equal(x,y)
  need(bool(same),'Observed array values differ: '+label)
 array(np.load(left/'detections.npy',allow_pickle=False),np.load(right/'detections.npy',allow_pickle=False),'detections')
 names={f'{i:04d}.npz'for i in range(300)}
 need({p.name for p in(left/'observed_fields').glob('*.npz')}==names==
  {p.name for p in(right/'observed_fields').glob('*.npz')},'Full ordered300 observed fields required')
 arrays=0
 for name in sorted(names):
  with np.load(left/'observed_fields'/name,allow_pickle=False)as x,np.load(right/'observed_fields'/name,allow_pickle=False)as y:
   need(set(x.files)==set(y.files),'Observed field inventory differs')
   for key in x.files:array(x[key],y[key],name+':'+key);arrays+=1
 confidence={p.name for p in(left/'confidence').glob('*.json')}
 need(confidence=={p.name for p in(right/'confidence').glob('*.json')},'Full confidence inventory differs')
 for name in confidence:equivalent(read(left/'confidence'/name),read(right/'confidence'/name),'confidence:'+name)
 byte_equal=0;max_difference=0.
 for row,other in zip(a['records'],b['records']):
  need(row['key']==other['key']and row['prediction_csv']==other['prediction_csv'],'Method/order differs')
  x,y=left/row['prediction_csv'],right/other['prediction_csv']
  if sha(x)==sha(y):byte_equal+=1
  with x.open(newline='')as stream:xs=list(csv.DictReader(stream))
  with y.open(newline='')as stream:ys=list(csv.DictReader(stream))
  need(len(xs)==len(ys)==300 and [int(v['index'])for v in xs]==list(range(300)),'Full CSV300/order required')
  for index,(xr,yr)in enumerate(zip(xs,ys)):
   need(xr.keys()==yr.keys(),'CSV columns differ')
   for key in xr:
    try:xf,yf=float(xr[key]),float(yr[key])
    except ValueError:need(xr[key]==yr[key],'CSV identity differs');continue
    need((math.isnan(xf)and math.isnan(yf))or math.isclose(xf,yf,rel_tol=1e-6,abs_tol=1e-6),
     'CSV numeric parity differs: '+str((row['key'],index,key)))
    if math.isfinite(xf)and math.isfinite(yf):max_difference=max(max_difference,abs(xf-yf))
 return {'samples':300,'methods':1280,'observed_arrays':arrays,'CSV_byte_identical':byte_equal,
  'maximum_CSV_absolute_difference':max_difference,'numeric_atol':1e-6,'numeric_rtol':1e-6,
  'all_method_counts_no_output_subsets_GSD_and_seven_tolerances_equal':True,
  'profile_sha256':a['pipeline_profile_sha256'],'input_binding':a['input_binding']}

def main():
 parser=argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--spec',required=True);parser.add_argument('--spec-sha256',required=True)
 parser.add_argument('--output-dir',required=True);parser.add_argument('--receipt',required=True)
 args=parser.parse_args();spec=Path(args.spec);out=Path(args.output_dir);receipt=Path(args.receipt)
 need(os.environ.get('PLUME_WIND_LES_JOB_ID'),'Registered shared pool evaluation is required')
 need(sha(spec)==args.spec_sha256 and spec.resolve()==spec and spec.is_relative_to(P/'configs'),'Exact published own spec required')
 mapping_path=C/'OWN_COMPLETED_REFERENCE_RAW_MAPPING_v1.json'
 need(sha(mapping_path)=='7017f2f9b543bd18923d5192e53d2c08828c84e3e0cebb3e90fb80f8fe5ad61d','Actual completed9 mapping changed')
 mapping=read(mapping_path);need(read(spec)==mapping['seeds']['17']['specification'],'Only fixed own17 raw reference is permitted')
 need(out.resolve()==out and out.is_relative_to(P/'outputs/les/results')and not out.exists(),
  'Fresh declared CAL output required')
 need(receipt.resolve()==receipt and receipt.is_relative_to(C)and not receipt.exists(),'Fresh receipt required')
 receipt.mkdir(parents=True);out.mkdir(parents=True)
 write(receipt/'START.json',{'spec':ref(spec),'mapping':ref(mapping_path),'full_N':300,'own_seed':17,
  'construct_calls':1,'original_CAL_fit_calls':1,'candidate_fit':False,'VAL_TEST_GF5_real_or_graph':False})
 old_session=new_session=None
 try:
  roster=own_policy.scope(Path(__file__).resolve(),sha(Path(__file__)))
  primary=read(C/'M3_PRIMARY7_BYTE_CAL66_REPLAY_ROOT_GO_v1.json')['whitelist']
  old_session=original_byte.ByteSession(P,primary)
  with old_session:
   with ImmutableVerificationSession(P,receipt/'original_input_audit'):
    state=producer.construct(spec,'cuda');profile_sha=state['profile_sha256'];bank=producer.bank_path(profile_sha,P)
    need(not bank.exists()and not bank.with_name(bank.name+'.lock').exists(),'First original CAL fit must not overwrite a bank')
    initial_weights=original_parity.weights(state)
    producer.execute(SimpleNamespace(spec=str(spec),split='les_cal_rb',output_dir=str(out/'original'),
     device='cuda',stage='C',mask_stage='M3_own8_parity',fit=True,only=None,final=False,operation_id=None),
     preconstructed_state=state)
    need(original_parity.weights(state)==initial_weights,'Original execution changed loaded model values')
    bank_record=ref(bank);bank_value=read(bank)
  need(old_session.status=='verified'and old_session.restored,'Original66 first/END proof failed')
  write(receipt/'ORIGINAL_FULL_CAL_AND_BANK.json',{'manifest':ref(out/'original/run_manifest.json'),
   'bank':bank_record,'profile_sha256':profile_sha,'loaded_values':initial_weights,'full_N':300})
  new_session=own_policy.guard.ByteSession(P,roster)
  with new_session:
   with ImmutableVerificationSession(P,receipt/'candidate_input_audit'):
    producer.execute(SimpleNamespace(spec=str(spec),split='les_cal_rb',output_dir=str(out/'candidate'),
     device='cuda',stage='C',mask_stage='M3_own8_parity',fit=False,only=None,final=False,operation_id=None),
     preconstructed_state=state)
    need(original_parity.weights(state)==initial_weights,'Candidate execution changed loaded model values')
  need(new_session.status=='verified'and new_session.restored,'Own8 original/FD/END proof failed')
  need(ref(bank)==bank_record and read(bank)==bank_value,'First-fit bank must remain byte-identical')
  need(own_policy.scope(Path(__file__).resolve(),sha(Path(__file__)))==roster,'Original metadata scope changed')
  result=compare(out/'original',out/'candidate')
  write(receipt/'END_VERIFIED.json',{'status':'complete_own17_original_CAL300_fit_once_own8_nonfit_parity',
   'result':result,'original_manifest':ref(out/'original/run_manifest.json'),
   'candidate_manifest':ref(out/'candidate/run_manifest.json'),'bank':bank_record,
   'bank_fitted_once_then_unchanged':True,'one_original_strict_construct':True,
   'same_original_preconstructed_state_reused':True,'original66_byte_session':old_session.report(),
   'own8_byte_session':new_session.report(),'own8_novel_paths':'seed17 only; seed27 production parity still pending',
   'external_operations':{'training':False,'VAL':False,'protected':False,'real':False,'graph':False}})
 except BaseException as exc:
  write(receipt/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),
   'original66_byte_session':None if old_session is None else old_session.report(),
   'own8_byte_session':None if new_session is None else new_session.report(),'automatic_retry':False})
  raise

if __name__=='__main__':main()
