"""Deploy only the metadata auditor after CPU fixtures, then write a partial audit."""
from pathlib import Path
import ast,hashlib,json,subprocess,time
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
target=R/'scripts/audit_v4_completion.py';candidate=R/'scripts/audit_v4_completion.py.batch_draws_candidate'
baseline='4a1ba932e8030abd03b15f1c075f487cf7d31089c088787ff5166d531417b7e8'
before=target.read_bytes();after=candidate.read_bytes()
if hashlib.sha256(before).hexdigest()!=baseline:raise RuntimeError('Remote auditor changed since local baseline; preserve it and rebase')
ast.parse(after,filename=str(target))
check=subprocess.run(['python3','-B',str(candidate),'--self-test'],cwd=R,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
if check.returncode:raise RuntimeError(check.stdout+check.stderr)
print(check.stdout.strip())
stamp=int(time.time());backup=R/'scripts/provenance'/('audit_v4_completion_before_batch_draws_'+str(stamp)+'.py')
backup.parent.mkdir(exist_ok=True)
with backup.open('xb')as stream:stream.write(before)
candidate.replace(target)
output='report/AUDIT_V4_batch_draws_partial_'+str(stamp)+'.json'
run=subprocess.run(['python3','-B',str(target),'--root',str(R),'--partial','--output',output],cwd=R,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
if run.returncode:raise RuntimeError(run.stdout+run.stderr)
print(run.stdout.strip())
result=json.loads((R/output).read_text())
draws=result.get('facts',{}).get('model',{}).get('final_batch_draws')
checks=[x for x in result['checks']if x['name'].startswith('observed_batch_draws_')]
if draws!={}or checks or result['scientific_complete']or result['goal_complete_verified']:
    raise RuntimeError('Current partial audit did not preserve pending/no-final-draw gating')
record={'schema':'plume_wind_final_batch_draw_audit_deployment_v1','deployed_unix':time.time(),
        'source':'scripts/audit_v4_completion.py','preserved_source':str(backup.relative_to(R)),
        'source_before_sha256':baseline,'source_after_sha256':hashlib.sha256(after).hexdigest(),
        'CPU_metadata_property_tests_passed':True,'streaming_JSONL_only':True,
        'exact_resume_duplicates_checked_by_metadata_file_offsets_without_hashes':True,
        'required_only_when_final_COMPLETE_exists':True,'current_completed_final_runs':0,
        'partial_audit':output,'partial_scientific_complete':False,'goal_complete_verified':False,
        'payloads_opened_or_hashed_neural_calls_or_GPU_work':False,'controllers_or_scientific_files_changed':False,
        'processes_signalled':[]}
receipt=R/'model/qualification/FINAL_BATCH_DRAWS_AUDIT_DEPLOYED.json'
with receipt.open('x')as stream:json.dump(record,stream,indent=2);stream.write('\n')
print(json.dumps(record))
