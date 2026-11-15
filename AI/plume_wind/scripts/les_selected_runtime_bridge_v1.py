"""Fixed nonprotected original-pipeline numerical bridges for common runtime v3."""
import argparse,csv,gc,hashlib,json,math,os,sys,traceback
from pathlib import Path
from types import SimpleNamespace
import numpy as np
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');P=R/'plume_wind';C=R/'control'
sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
import les_pipeline as producer
import plume_wind.les_nets,plume_wind.les_raft
import les_final_runtime_v3 as common
import les_final_guarded_user_v2 as shared
import les_immutable_own8_verifier_entry_v2 as own_scope
from readonly_input_verification_v1 import write

def need(value,message):
 if not value:raise RuntimeError(message)
def rd(path):return json.loads(Path(path).read_text())
def sha(path):
 with Path(path).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def ref(path):
 path=Path(path);return{'path':str(path),'sha256':sha(path),'bytes':path.stat().st_size}
def checked(value):
 path=Path(value['path']);need(ref(path)==value,'Bound bridge evidence changed');return path
def arguments(argv):
 need(argv[:4]==[str(R/'.venv/bin/python'),'-B','-u',str(P/'scripts/les_pipeline.py')],'Unchanged original pipeline entry required')
 parser=argparse.ArgumentParser();parser.add_argument('--spec',required=True);parser.add_argument('--split',required=True);parser.add_argument('--output-dir',required=True);parser.add_argument('--device',required=True);parser.add_argument('--stage',required=True);parser.add_argument('--mask-stage',required=True);parser.add_argument('--only',required=True)
 args=parser.parse_args(argv[4:]);need(args.device=='cuda'and args.split in('les_cal_rb','les_val_rb',*[f'les_tval_rb_n{n:03d}'for n in(25,50,100,200)]),'Only declared complete nonprotected bridge populations')
 args.fit=False;args.final=False;args.operation_id=None;return args
def equal(a,b,label):
 if isinstance(a,dict):
  need(isinstance(b,dict)and a.keys()==b.keys(),'Record fields differ: '+label)
  for k in a:equal(a[k],b[k],label+'.'+k)
 elif isinstance(a,list):
  need(isinstance(b,list)and len(a)==len(b),'Record list differs: '+label)
  for i,(x,y)in enumerate(zip(a,b)):equal(x,y,label+'.'+str(i))
 elif isinstance(a,float):need(isinstance(b,(float,int))and((math.isnan(a)and math.isnan(b))or math.isclose(a,b,rel_tol=1e-6,abs_tol=1e-6)),'Record float differs: '+label)
 else:need(type(a)is type(b)and a==b,'Exact count/identity differs: '+label)
def compare(left,right,key,n):
 a=rd(left/'results.json');b=rd(right/'results.json');need(a['pipeline_profile_sha256']==b['pipeline_profile_sha256']and a['input_binding']==b['input_binding']and b['input_binding']['samples']==n,'Original profile/population/order differs')
 old=[r for r in a['records']if r['key']==key];new=[r for r in b['records']if r['key']==key];need(len(old)==len(new)==1,'Exact fixed key absent or duplicated');equal(old[0],new[0],'original_full_record')
 with(left/old[0]['prediction_csv']).open(newline='')as f:xs=list(csv.DictReader(f))
 with(right/new[0]['prediction_csv']).open(newline='')as f:ys=list(csv.DictReader(f))
 need(len(xs)==len(ys)==n,'Full CSV population required');maximum=0.
 for index,(x,y)in enumerate(zip(xs,ys)):
  need(x.keys()==y.keys()and int(x['index'])==int(y['index'])==index,'Original CSV order/columns differ')
  for k in x:
   try:xf,yf=float(x[k]),float(y[k])
   except ValueError:need(x[k]==y[k],'CSV identity differs');continue
   need(math.isnan(xf)==math.isnan(yf),'CSV NaN pattern differs')
   need((math.isnan(xf)and math.isnan(yf))or math.isclose(xf,yf,rel_tol=1e-6,abs_tol=1e-6),'Original fixed-method CSV numerical difference')
   if math.isfinite(xf)and math.isfinite(yf):maximum=max(maximum,abs(xf-yf))
 x=np.load(left/'detections.npy',allow_pickle=False);y=np.load(right/'detections.npy',allow_pickle=False);need(x.shape==y.shape==(n,)and x.dtype==y.dtype and np.array_equal(x,y),'Detection pattern differs')
 return{'samples':n,'key':key,'profile_sha256':b['pipeline_profile_sha256'],'original_CSV':ref(left/old[0]['prediction_csv']),'candidate_CSV':ref(right/new[0]['prediction_csv']),'candidate_manifest':ref(right/'run_manifest.json'),'original_manifest':ref(left/'run_manifest.json'),'maximum_CSV_absolute_difference':maximum,'CSV_bytes_identical':sha(left/old[0]['prediction_csv'])==sha(right/new[0]['prediction_csv']),'within_tolerance':True,'exact_counts':True,'exact_NaN_pattern':True,'exact_detection_pattern':True,'entire_original_record_counts_subsets_GSD_and_seven_tolerances_compared':True,'rtol':1e-6,'atol':1e-6}
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--plan',required=True);ap.add_argument('--sha256',required=True);args=ap.parse_args();pp=Path(args.plan);need(sha(pp)==args.sha256,'Actual fixed bridge plan changed');plan=rd(pp);D=Path(plan['receipt']);need(not D.exists(),'Preserve any bridge attempt');D.mkdir(parents=True)
 job=os.environ.get('PLUME_WIND_LES_JOB_ID');need(job==plan['job_id'],'Exact registered fixed bridge job required');jobinfo=rd(C/'gpu_jobs'/job/'job.json');authority=rd(checked(jobinfo['pool_authority']))['requests'][job];q=rd(checked(authority));lock=checked(plan['options_lock']);need(q['input_files'].get(str(lock))==plan['options_lock']['sha256'],'Actual primary options lock must be bound before ADMIT')
 binding=rd(checked(plan['runtime_binding']));need(q['runtime_commands']==plan['commands'],'Exact candidate scientific commands required');commands=[arguments(a)for a in plan['commands']];need(len(commands)==len(plan['Gold'])and len({a.spec for a in commands})==1,'One exact original profile per job');context=None;runtime=None;comparisons=[]
 try:
  write(D/'START.json',{'plan':ref(pp),'request':authority,'actual_options_lock':plan['options_lock'],'runtime_binding':plan['runtime_binding'],'candidate_commands':plan['commands'],'reference_commands':plan.get('reference_commands',[]),'no_fit_selection_protected_or_model_updates':True})
  whitelist=own_scope.scope(Path(__file__).resolve(),sha(__file__))
  with shared.verified_input_byte_context(P,whitelist,D/'original_input_audit',authority)as context:
   references=[];reference_commands=plan.get('reference_commands',[])
   if reference_commands:
    need(len(reference_commands)==len(commands)and all(g is None for g in plan['Gold']),'Fresh original eager references only when no prior own Gold exists');refs=[arguments(a)for a in reference_commands];state=producer.construct(refs[0].spec,'cuda')
    for eager,candidate in zip(refs,commands):
     need((eager.spec,eager.split,eager.only,eager.device)==(candidate.spec,candidate.split,candidate.only,candidate.device),'Reference algorithm/population differs');producer.execute(eager,preconstructed_state=state);references.append(Path(eager.output_dir))
    del state;gc.collect()
   else:
    for gold in plan['Gold']:checked(gold['manifest']);checked(gold['CSV']);references.append(Path(gold['directory']))
   with common.inference_runtime_context(P,binding,authority,plan['commands'])as runtime:
    state=producer.construct(commands[0].spec,'cuda')
    for candidate,left in zip(commands,references):
     producer.execute(candidate,preconstructed_state=state);n=300 if candidate.split!='les_val_rb'else 600;result=compare(left,Path(candidate.output_dir),candidate.only,n);result['split']=candidate.split;comparisons.append(result);write(D/(candidate.split+'_EXACT.json'),result)
   need(runtime['status']=='verified'and runtime['aliases_restored'],'Common runtime END failed')
  need(context['byte_session'].status=='verified'and context['byte_session'].restored and not context['byte_session'].escapes,'Original byte END failed');checked(plan['options_lock']);checked(plan['runtime_binding']);need(sha(pp)==args.sha256,'Actual bridge plan changed after execution')
  write(D/'END_VERIFIED.json',{'schema':'plume_wind_selected_runtime_numeric_END_v1','status':'complete_fixed_nonprotected_original_reference_bridges','runtime_policy_sha256':binding['runtime_policy_sha256'],'comparisons':comparisons,'request':authority,'runtime_binding':plan['runtime_binding'],'runtime_context':runtime,'byte_session':context['byte_session'].report(),'semantic_END':ref(context['semantic_END']['path']),'original_model_profile_key_bank_unchanged':True,'fit_selection_protected_calls':0,'source_and_input_pool_normal_END_still_required':True})
 except BaseException as exc:
  write(D/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),'runtime_context':runtime,'byte_session':None if context is None else context['byte_session'].report(),'automatic_retry':False});raise
if __name__=='__main__':main()
