"""Three predeclared bypass baselines, original pipeline and old-grid parity."""
import argparse,csv,hashlib,json,os,sys,tempfile,traceback
from pathlib import Path
from types import SimpleNamespace
import numpy as np
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');P=R/'plume_wind';C=R/'control'
sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
import les_pipeline as producer
import les_eval_byte_guard_v1 as byte_guard
from readonly_input_verification_v1 import ImmutableVerificationSession,write

def need(ok,msg):
 if not ok:raise RuntimeError(msg)
def rd(p):return json.loads(Path(p).read_text())
def sha(p):
 with Path(p).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def ref(p):
 p=Path(p);return {'path':str(p),'sha256':sha(p),'bytes':p.stat().st_size}
def checked(v):
 p=Path(v['path']);need(ref(p)==v,'Bound bridge metadata changed');return p
def csv_rows(p):
 with Path(p).open(newline='')as f:return list(csv.DictReader(f))
def equal(a,b):
 if isinstance(a,dict):return isinstance(b,dict)and a.keys()==b.keys()and all(equal(v,b[k])for k,v in a.items())
 if isinstance(a,list):return isinstance(b,list)and len(a)==len(b)and all(equal(x,y)for x,y in zip(a,b))
 if isinstance(a,float)or isinstance(b,float):return bool(np.isclose(a,b,rtol=1e-6,atol=1e-6,equal_nan=True))
 return a==b
def replay_old(plan,split,receipt):
 """Unchanged original worker on frozen cached vectors; no flow NN rerun."""
 table=producer.velocity.validate_table(rd(checked(plan['old_velocity'])),split.binding,plan['tag'],P)
 variant='|'.join(plan['key'].split('|')[1:3]);vel=producer.grid.variant_columns(table)[variant]
 filters={}if plan['tag']=='e06_dn_prior1_fine'else{'none':'none'}
 masks={}if not filters else{'thresh':'thresh'}
 regressors=[]
 if not filters:
  path=P/'outputs/v3/aux/rg_w32_s7/best.pt';regressors=[('learned:rg',str(path),plan['old_record']['method_signature']['auxiliary']['learned:rg']['sha256'])]
 with tempfile.TemporaryDirectory(prefix='fixed_baseline_old_grid_')as tmp:
  producer.grid._prepare_arrays(tmp,split,producer.load_config(P/'configs/v2.json')['emission'],filters,masks,{},'cpu')
  core=producer.grid.core;core._init(tmp,split.meta,producer.load_config(P/'configs/v2.json')['emission'],list(filters),list(masks),regressors,str(Path(tmp)/'noisy.npy'),producer.runtime.load_any_aux)
  tag,got_variant,columns=core._work((plan['tag'],variant,vel))
  need(tag==plan['tag']and got_variant==variant,'Old worker variant changed');values=np.asarray(columns['|'.join(plan['key'].split('|')[3:])],dtype=np.float64)
 original=producer.runtime.make_record(plan['key'],values,split);original['per_pixel_size']=producer.runtime.per_pixel_size(values,split)
 need(all(equal(original[k],plan['old_record'][k])for k in ('subsets','per_pixel_size')),'Reconstructed old worker does not reproduce its unchanged historical aggregate')
 path=receipt/'RECONSTRUCTED_OLD_REFERENCE.csv';producer.runtime.write_predictions(path,values,split)
 write(receipt/'OLD_REFERENCE_PROVENANCE.json',{'historically_stored_csv':False,'reference_origin':'unchanged original les_grid._prepare_arrays and v3_grid._work on original frozen cached velocity; original CPU RG where selected','old_velocity':plan['old_velocity'],'old_record':plan['old_result'],'samples':600,'historical_aggregate_reproduced':True,'CSV':ref(path),'no_flow_inference':True})
 return path
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--plan',required=True);ap.add_argument('--sha256',required=True);a=ap.parse_args();jp=Path(a.plan);need(sha(jp)==a.sha256,'Bridge plan changed');plan=rd(jp);receipt=Path(plan['receipt']);need(not receipt.exists(),'Preserve bridge attempt');receipt.mkdir(parents=True)
 byte=None
 try:
  job=os.environ.get('PLUME_WIND_LES_JOB_ID');need(job==plan['job_id'],'Registered exact bridge job required')
  checked(plan['old_result']);checked(plan['old_manifest']);checked(plan['spec']);checked(plan['byte_GO']);need(sha(Path(__file__))==plan['driver_sha256'],'Bridge driver changed')
  old=rd(plan['old_result']['path']);rows=[x for x in old['records']if x['key']==plan['key']];need(len(rows)==1 and rows[0]==plan['old_record'],'Exact historical method changed')
  need(old['samples']==600 and old['split']=='les_val'and not rows[0]['calibration_applied'],'Only unchanged raw plain600 baselines')
  write(receipt/'START.json',{'plan':ref(jp),'source':ref(Path(__file__)),'method':plan['key'],'FP_tolerance':{'rtol':1e-6,'atol':1e-6},'counts_and_nan_pattern':'exact','construct_calls':1,'fit_calls':0,'protected_real_selection':False})
  byte=byte_guard.ByteSession(P,rd(plan['byte_GO']['path'])['whitelist'])
  with byte:
   with ImmutableVerificationSession(P,receipt/'immutable_input_audit'):
    state=producer.construct(plan['spec']['path'],'cuda');need(state['profile']['specification']['mode']=='bypass'and plan['key']in producer.method_keys(state['profile']),'Exact bypass key unavailable')
    need(not producer.bank_path(state['profile_sha256']).exists(),'Raw baseline must not inherit a calibration bank')
    val=Path(plan['val_output']);producer.execute(SimpleNamespace(spec=plan['spec']['path'],split='les_val',output_dir=str(val),device='cuda',stage='A',mask_stage='fixed_baseline_bridge',fit=False,only=plan['key'],final=False,operation_id=None),preconstructed_state=state)
    manifest=rd(val/'run_manifest.json');new=rd(val/'results.json');need(manifest['status']=='complete'and manifest['samples']==600 and manifest['combinations']==1 and new['input_binding']==old['input_binding'],'Pipeline full600/order/role differs')
    nr=new['records'][0];need(nr['key']==plan['key']and not nr['calibration_applied'],'Pipeline raw method differs')
    # No historical CSV exists for two original broad grid waves; replay their
    # exact original worker and retain that distinction in the public evidence.
    if plan.get('old_csv'):
     oldcsv=checked(plan['old_csv']);origin='historically_stored_exact_key_CSV'
    else:
     facts=producer.runtime.FrozenSplit('les_val');oldcsv=replay_old(plan,facts,receipt);facts.verify_held();origin='original_worker_reconstructed_reference_with_historical_aggregate_check'
    before=csv_rows(oldcsv);after=csv_rows(val/nr['prediction_csv']);need(len(before)==len(after)==600 and [int(x['index'])for x in before]==[int(x['index'])for x in after]==list(range(600)),'Per-case full600 order differs')
    need(before[0].keys()==after[0].keys(),'Per-case CSV fields differ')
    for name in before[0]:
     if name=='emission_estimate_kgph':continue
     need(all(equal(float(x[name]),float(y[name]))for x,y in zip(before,after)),'Case metadata/truth/order differs: '+name)
    qa=np.asarray([float(x['emission_estimate_kgph'])for x in before]);qb=np.asarray([float(x['emission_estimate_kgph'])for x in after]);need(np.array_equal(np.isnan(qa),np.isnan(qb))and np.array_equal(np.isfinite(qa),np.isfinite(qb))and np.allclose(qa,qb,rtol=1e-6,atol=1e-6,equal_nan=True),'Per-case Q/NaN bridge parity failed')
    need(all(equal(nr[k],plan['old_record'][k])for k in ('subsets','per_pixel_size')),'Full-N metrics/7 tolerances/subsets/GSD bridge parity failed')
    # Counts are exact regardless of the declared floating point tolerance.
    def counts(v):
     if isinstance(v,dict):return{k:counts(x)for k,x in v.items()if not k.startswith(('median_','p90_'))}
     return v
    need(all(counts(nr[k])==counts(plan['old_record'][k])for k in ('subsets','per_pixel_size')),'Baseline integer counts changed')
    diff=np.abs(qa[np.isfinite(qa)]-qb[np.isfinite(qb)]);write(receipt/'PLAIN600_PARITY_VERIFIED.json',{'status':'all600_Q_NaN_order_full_metrics_pass','key':plan['key'],'reference_origin':origin,'old_result':plan['old_result'],'old_prediction_CSV':ref(oldcsv),'pipeline_manifest':ref(val/'run_manifest.json'),'pipeline_results':ref(val/'results.json'),'pipeline_prediction_CSV':ref(val/nr['prediction_csv']),'samples':600,'max_abs_Q_difference':float(diff.max(initial=0)),'exact_Q_arrays':bool(np.array_equal(qa,qb,equal_nan=True)),'exact_integer_counts':True,'FP_tolerance':{'rtol':1e-6,'atol':1e-6},'profile':new['profile']})
    empty=Path(plan['empty_output']);producer.execute(SimpleNamespace(spec=plan['spec']['path'],split='les_val_empty',output_dir=str(empty),device='cuda',stage='A',mask_stage='fixed_baseline_bridge',fit=False,only=plan['key'],final=False,operation_id=None),preconstructed_state=state)
    em=rd(empty/'run_manifest.json');er=rd(empty/'results.json');need(em['status']=='complete'and em['samples']==300 and em['combinations']==1 and er['records'][0]['key']==plan['key']and er['records'][0]['positive_q_success_applicable']is False,'Original EMPTY300 adapter incomplete')
  need(byte.status=='verified'and byte.restored,'Original byte START-END proof failed')
  write(receipt/'END_VERIFIED.json',{'schema':'fixed_baseline_pipeline_bridge_END_v1','status':'plain600_parity_and_empty300_complete','key':plan['key'],'profile':new['profile'],'profile_sha256':manifest['pipeline_profile_sha256'],'plain_parity':ref(receipt/'PLAIN600_PARITY_VERIFIED.json'),'plain_manifest':ref(val/'run_manifest.json'),'empty_manifest':ref(empty/'run_manifest.json'),'empty_results':ref(empty/'results.json'),'samples':{'plain':600,'empty':300},'fit_calls':0,'construct_calls':1,'byte_session':byte.report(),'source':ref(Path(__file__)),'protected_real_inference':False})
 except BaseException as exc:
  write(receipt/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),'byte_session':None if byte is None else byte.report(),'automatic_retry':False});raise
if __name__=='__main__':main()
