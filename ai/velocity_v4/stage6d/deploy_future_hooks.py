"""Atomic SHA-checked installation of future child-process Stage6d hooks."""
from pathlib import Path
import subprocess,base64,hashlib,json,time
V=Path(__file__).resolve().parents[1]
REMOTE='/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4'
FILES=['stage6d/runtime.py','stage6d/qualify_future_hooks.py','model/evaluate_stage4.py','model/evaluate_interval_partB.py','model/report_stage4.py','model/report_interval_partB.py','scripts/audit_v4_completion.py','scripts/write_report_v4.py','control/FINAL_PLAN.json','package_final_return.py']
def execute(code):
 result=subprocess.run(['C:/Windows/System32/OpenSSH/ssh.exe','-o','BatchMode=yes','-o','ClearAllForwardings=yes','7970X','python3 -'],input=code.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
 if result.returncode:raise RuntimeError(result.stderr.decode(errors='replace'))
 return result.stdout
def main():
 capture=f'''import pathlib,json,hashlib,base64
r=pathlib.Path({REMOTE!r})
assert not(r/'control/SEALED_FINAL.json').exists(),'Final seal already exists'
assert not any((r/'control/stage4_test_once').glob('*.json')),'Test claims already exist'
assert not any((r/'stage4/results').glob('*/START.json')),'Stage4 already started'
paths={FILES!r};files={{}}
for relative in paths:
 p=r/relative
 files[relative]={{'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'data':base64.b64encode(p.read_bytes()).decode()}} if p.exists() else None
owner=json.loads((r/'control/final_continuation/OWNER.json').read_text())
pid=owner['pid'];s=(pathlib.Path('/proc')/str(pid)/'stat').read_text();identity={{'pid':pid,'start_ticks':s[s.rfind(')')+2:].split()[19]}}
print(json.dumps({{'files':files,'parent_controller_identity':identity}}))
'''
 base=json.loads(execute(capture))
 backup=V/'stage6d/backups/future_hooks_v1';backup.mkdir(parents=True,exist_ok=True)
 for relative,item in base['files'].items():
  if item:
   p=backup/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(base64.b64decode(item['data']))
 proposed={relative:base64.b64encode((V/relative).read_bytes()).decode() for relative in FILES}
 expected={relative:item['sha256'] if item else None for relative,item in base['files'].items()}
 code=f'''import pathlib,json,hashlib,base64,time
r=pathlib.Path({REMOTE!r});proposed={proposed!r};expected={expected!r}
assert not(r/'control/SEALED_FINAL.json').exists(),'Final seal already exists'
assert not any((r/'control/stage4_test_once').glob('*.json')),'Test claims already exist'
assert not any((r/'stage4/results').glob('*/START.json')),'Stage4 already started'
before={base['parent_controller_identity']!r};p=pathlib.Path('/proc')/str(before['pid']);stat=(p/'stat').read_text();assert stat[stat.rfind(')')+2:].split()[19]==before['start_ticks'],'Parent controller identity changed'
for relative,wanted in expected.items():
 p=r/relative;actual=hashlib.sha256(p.read_bytes()).hexdigest()if p.exists()else None
 assert actual==wanted,'Concurrent source changed before deploy: '+relative
 payload=base64.b64decode(proposed[relative]);compile(payload,str(p),'exec')if p.suffix=='.py'else json.loads(payload)if p.suffix=='.json'else None
for relative,payload in proposed.items():
 p=r/relative;p.parent.mkdir(parents=True,exist_ok=True)
 if p.exists():
  b=r/'stage6d/backups/future_hooks_v1'/relative;b.parent.mkdir(parents=True,exist_ok=True);b.write_bytes(p.read_bytes())
 temporary=p.with_name(p.name+'.stage6d_future.pending');temporary.write_bytes(base64.b64decode(payload));temporary.replace(p)
after={{relative:hashlib.sha256((r/relative).read_bytes()).hexdigest()for relative in proposed}}
receipt={{'installed_unix':time.time(),'source_before_sha256':expected,'source_after_sha256':after,'parent_controller_identity':before,'parent_restarted':False,'scientific_velocity_training_choices_changed':False,'test_or_reporting_payloads_read':False,'frozen_mass_v1_modified':False,'stage4_methods':25,'intervalB_methods':9,'status':'future hooks installed; final velocity checkpoints pending'}}
(r/'stage6d/FUTURE_HOOKS_DEPLOYED.json').write_text(json.dumps(receipt,indent=2)+'\\n')
print(json.dumps(receipt))
'''
 receipt=json.loads(execute(code));(V/'stage6d/FUTURE_HOOKS_DEPLOYED.json').write_text(json.dumps(receipt,indent=2)+'\n');print(json.dumps(receipt))
if __name__=='__main__':main()
