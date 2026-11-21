"""Wait for own three inherited workers, then publish the complete Stage5A report."""
import json,subprocess,time
from pathlib import Path
r=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4');b=r/'interval'
py='/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python'
launch=json.loads((b/'logs/PRODUCTION_LAUNCH_v1.json').read_text())
pids={x['pid']for x in launch['jobs']};started=time.time()
while True:
 complete=list((b/'results').glob('*/*/results.json'))
 ledger=[json.loads(x)for x in(r/'control/gpu_jobs.jsonl').read_text().splitlines()if x.strip()]
 ended={x['pid']for x in ledger if x.get('stage')=='interval'and x['event']=='end'}
 progress={'scope':'v4Stage5A validation simulation only','method_sets_complete':len(complete),'required':462,
  'own_gpu_workers_ended':sorted(pids&ended),'own_gpu_workers':sorted(pids),'observed_unix':time.time()}
 (b/'logs/FINALIZER_PROGRESS.json').write_text(json.dumps(progress,indent=2))
 if len(complete)==462 and pids<=ended:break
 if pids<=ended and len(complete)<462:
  raise RuntimeError('Own GPU workers ended before all462 pairs; preserve failures and missing results')
 time.sleep(10)
output=b/'report_A'
if output.exists():
 assert json.loads((output/'REPORT_MANIFEST.json').read_text())['complete'],'Preserve prior incomplete report attempt'
else:
 result=subprocess.run([py,'-B',str(b/'scripts/report_interval.py'),'--root',str(r),'--output','report_A'],cwd=r)
 assert result.returncode==0,'Stage5A report failed; preserve evidence'
recount=json.loads((output/'CSV_RECOUNT_VERIFIED.json').read_text());resource=json.loads((output/'RESOURCE_ACCOUNTING.json').read_text())
assert recount['all_complete']and recount['available_method_sets']==462 and resource['verified']
with(b/'COMPLETE_A.json').open('x')as f:json.dump({'stage':'5A','sets':77,'methods':6,'method_set_pairs':462,
 'CSV_recount_all7_subsets_GSD':True,'report':'interval/report_A/REPORT_KO.txt','appendix':'interval/report_A/APPENDIX_ALL7_KO.txt',
 'card_hours':resource['card_hours'],'physical_card_union':True,'inference_scope':'validation-role simulation sensitivity; no selection or protected main test',
 'numerical_port_300case_proof':'interval/qualification300/SHARED_FIELDS_shared_fields_v1.json',
 'end_to_end_neural_batch_roundoff_disclosed':True,'completed_unix':time.time(),'finalizer_elapsed_seconds':time.time()-started},f,indent=2)
print(json.dumps({'Stage5A':'complete','pairs':462,'card_hours':resource['card_hours']}),flush=True)
