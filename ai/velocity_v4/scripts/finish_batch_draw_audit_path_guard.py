from pathlib import Path
import ast,hashlib,json,subprocess,time
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
target=R/'scripts/audit_v4_completion.py';candidate=target.with_name(target.name+'.batch_draws_candidate')
before=target.read_bytes();after=candidate.read_bytes()
if hashlib.sha256(before).hexdigest()!='02e9b4aaacf1ac64c1578084ec533ac11bfb75a23a3fcf776cbf157d68812015':raise RuntimeError('Auditor changed; do not overwrite')
expected=before.replace(b"path==(Path(folder)/'BATCH_DRAWS.jsonl').resolve()and path.is_file()",b"path==Path(folder).resolve()/'BATCH_DRAWS.jsonl'and path.suffix.lower()=='.jsonl'and path.is_file()")
if expected!=after:raise RuntimeError('Candidate differs beyond the JSONL path/suffix guard')
ast.parse(after)
run=subprocess.run(['python3','-B',str(candidate),'--self-test'],cwd=R,capture_output=True,text=True)
if run.returncode:raise RuntimeError(run.stdout+run.stderr)
print(run.stdout.strip())
stamp=int(time.time());backup=R/'scripts/provenance'/('audit_v4_completion_before_draw_path_guard_'+str(stamp)+'.py')
with backup.open('xb')as stream:stream.write(before)
candidate.replace(target)
output='report/AUDIT_V4_batch_draws_partial_'+str(stamp)+'.json'
run=subprocess.run(['python3','-B',str(target),'--root',str(R),'--partial','--output',output],cwd=R,capture_output=True,text=True)
if run.returncode:raise RuntimeError(run.stdout+run.stderr)
print(run.stdout.strip());result=json.loads((R/output).read_text())
assert result['facts']['model']['final_batch_draws']=={}and not result['scientific_complete']and not result['goal_complete_verified']
receipt=R/'model/qualification/FINAL_BATCH_DRAWS_AUDIT_DEPLOYED.json';record=json.loads(receipt.read_text())
preserved=R/'scripts/provenance'/('FINAL_BATCH_DRAWS_AUDIT_DEPLOYED_before_path_guard_'+str(stamp)+'.json')
preserved.write_bytes(receipt.read_bytes())
record.update(source_after_sha256=hashlib.sha256(after).hexdigest(),required_regular_own_JSONL_path_and_suffix=True,
              intermediate_source_preserved=str(backup.relative_to(R)),prior_partial_audit=record['partial_audit'],partial_audit=output)
pending=receipt.with_name(receipt.name+'.pending');pending.write_text(json.dumps(record,indent=2)+'\n');pending.replace(receipt)
print(json.dumps({'deployment_receipt':str(receipt.relative_to(R)),'partial_audit':output,'CPU_tests_passed':True,'current_completed_final_runs':0,'scientific_complete':False,'goal_complete_verified':False,'live_controllers_unchanged':True}))
