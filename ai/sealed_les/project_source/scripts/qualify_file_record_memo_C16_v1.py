"""Actual original C16 chooser qualification; file records only, no NN/rescore."""
import argparse,hashlib,json,os,sys,time,traceback
from pathlib import Path
R=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les');C=R/'control';P=R/'plume_wind';sys.path[:0]=[str(C),str(P/'scripts'),str(P/'src')]
import les_report as report
import les_pipeline,les_pipeline_validation
import plume_wind.les_nets,plume_wind.les_raft
import les_eval_byte_guard_v1 as guard
from les_file_record_memo_v1 import FileRecordMemo
import les_gpu_ledger as ledger
def need(x,m):
 if not x:raise RuntimeError(m)
def rd(p):return json.loads(Path(p).read_text())
def record(p):
 with Path(p).open('rb')as f:return{'sha256':hashlib.file_digest(f,'sha256').hexdigest(),'bytes':os.fstat(f.fileno()).st_size}
def ref(p):
 p=Path(p);return{'path':str(p),**record(p)}
def checked(v):
 p=Path(v['path']);need(record(p)=={k:v[k]for k in('sha256','bytes')},'Actual completed report artifact changed');return p
def save(p,v):ledger.atomic_json(p,v,exclusive=True)
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--request',required=True);ap.add_argument('--sha256',required=True);a=ap.parse_args();qp=Path(a.request);need(record(qp)['sha256']==a.sha256,'Actual CPU qualifier request changed');q=rd(qp);D=Path(q['output']);need(not D.exists(),'Preserve any CPU qualification attempt');D.mkdir();byte=None;memo=None;started=time.monotonic()
 try:
  need(q['approved']is True and q['model_or_protected_inference']is False,'Only actual approved metadata scope')
  for p,h in q['source_files'].items():need(record(p)['sha256']==h,'Original source changed before qualification')
  complete=rd(checked(q['completed_report']));plan=rd(checked(q['completed_plan']));gold=rd(checked(q['gold_summary']));need(complete['status']=='complete_C16_family_original_report'and complete['methods']==184800 and complete['waves']==176,'Actual original full C16 report required')
  save(D/'START.json',{'utc':ledger.utc(),'owner':ledger.process_info(os.getpid()),'request':ref(qp),'source':ref(Path(__file__)),'original_chooser_calls':['choose_general(fullitems,les_val_rb,primary=True)','choose_target(fullitems,RB_TARGETS,primary=True)'],'model_inference_or_rescoring':False})
  # No raw-array accessor is needed for chooser-only metadata. The unchanged
  # original byte context still guards/restores its eight actual aliases.
  byte=guard.ByteSession(P,{})
  with byte:
   with FileRecordMemo(P,ref(qp),byte)as memo:
    outputs={}
    for value in complete['worker_receipts']:
     worker=rd(checked(value));need(worker['status']=='all_assigned_original_load_wave_verified','Original worker did not finish full wave validation')
     for row in worker['outputs']:need(row['directory']not in outputs,'Duplicate validated wave');outputs[row['directory']]=row
    need(set(outputs)=={w['directory']for w in plan['waves']}and len(outputs)==176,'Exact original validated176 wave set required')
    items=[]
    for wave in plan['waves']:
     row=outputs[wave['directory']];payload=rd(checked(row['payload']));need(payload['source']==row['source']and payload['binding']==row['input_binding'],'Saved original validated source/order binding differs');items.extend(payload['items'])
    need(len(items)==184800,'Original complete method payload count differs');items,duplicates=report.deduplicate(items);need(len(items)==184800 and duplicates==0,'Original deduplication differs')
    print(json.dumps({'status':'loaded_actual_original_validated_items','methods':len(items),'seconds':time.monotonic()-started}),flush=True)
    gstart=time.monotonic();general=report.choose_general(items,'les_val_rb',primary=True,project=P);g=report.public_item(general);need(g==gold['general_best'],'Original general choice differs from original stored Gold')
    save(D/'GENERAL_EXACT.json',{'status':'exact_original_general_Gold','result':g,'seconds':time.monotonic()-gstart,'record_memo_progress':memo.report()});print(json.dumps({'status':'general_exact','seconds':time.monotonic()-gstart,'hits':memo.hits}),flush=True)
    tstart=time.monotonic();target,incomplete=report.choose_target(items,report.RB_TARGETS,primary=True,project=P);need(target==gold['target_best']and incomplete==gold['target_incomplete_candidates'],'Original target choice/completeness differs from stored Gold')
    save(D/'TARGET_EXACT.json',{'status':'exact_original_target_Gold','result':target,'incomplete':incomplete,'seconds':time.monotonic()-tstart,'record_memo_progress':memo.report()});print(json.dumps({'status':'target_exact','seconds':time.monotonic()-tstart,'hits':memo.hits}),flush=True)
   m=memo.report();need(m['status']=='verified'and m['aliases_restored']and m['original_FIRST_checks']==m['forced_original_END_checks']and m['hits']>0,'Actual exact file-record FIRST/END/restoration proof failed')
  need(byte.status=='verified'and byte.restored and not byte.escapes,'Original byte END/restoration failed')
  for p,h in q['source_files'].items():need(record(p)['sha256']==h,'Original source changed after chooser qualification')
  need(ref(qp)['sha256']==a.sha256,'Actual request changed after qualification')
  save(D/'END_VERIFIED.json',{'schema':'plume_wind_file_record_memo_actual_C16_qualification_v1','status':'complete_original_full184800_chooser_exact_Gold','methods':184800,'validated_wave_payloads':176,'duplicates':duplicates,'general':g,'target':target,'incomplete':incomplete,'general_and_target_exact_original_Gold':True,'record_memo':m,'byte_session':byte.report(),'source_and_request_unchanged':True,'model_tensor_role_prediction_score_cache':False,'model_or_protected_inference':False,'original_wave_validation_or_scorer_repeated':False,'wall_seconds':time.monotonic()-started,'gold_summary':q['gold_summary'],'request':ref(qp),'source':ref(Path(__file__))})
 except BaseException as exc:
  save(D/'FAILED_PRESERVED.json',{'error':repr(exc),'traceback':traceback.format_exc(),'record_memo':None if memo is None else memo.report(),'byte_session':None if byte is None else byte.report(),'automatic_retry':False});raise
if __name__=='__main__':main()
