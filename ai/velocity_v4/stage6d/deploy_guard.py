"""Install only owned v4 admission guard; preserve running controllers."""
from pathlib import Path
import subprocess,base64,hashlib
V=Path(__file__).resolve().parents[1]
REMOTE='/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4'
run=(V/'les/run_case.py').read_bytes()
addition=b" # Fresh child processes enforce the additional3GB absolute floor even when\n # the long-running campaign imported its own code before this update.\n sys.path.insert(0,str(root/'stage6d/storage'))\n from admission_guard import require_before_new_les\n require_before_new_les(root)\n"
assert run.count(addition)==1
original=run.replace(addition,b'')
expected=hashlib.sha256(original).hexdigest()
guard=(V/'stage6d/storage/admission_guard.py').read_bytes()
code=f'''import pathlib,base64,hashlib,json,time
r=pathlib.Path({REMOTE!r}); assert r.name=='20261116_plume_wind_velocity_v4'
p=r/'les/run_case.py';before=p.read_bytes();expected={expected!r}; assert hashlib.sha256(before).hexdigest()==expected,'Live run_case changed; do not overwrite'
folder=r/'stage6d/storage';folder.mkdir(parents=True,exist_ok=True)
backup=r/'stage6d/backups/run_case.before_disk_floor.py';backup.parent.mkdir(parents=True,exist_ok=True)
if not backup.exists():backup.write_bytes(before)
guard=folder/'admission_guard.py';temp=guard.with_suffix('.install.pending');temp.write_bytes(base64.b64decode({base64.b64encode(guard).decode()!r}));temp.replace(guard)
after=base64.b64decode({base64.b64encode(run).decode()!r});compile(after,str(p),'exec');temp=p.with_suffix('.stage6d.pending');temp.write_bytes(after);temp.replace(p)
receipt={{'installed_unix':time.time(),'before_sha256':expected,'after_sha256':hashlib.sha256(after).hexdigest(),'running_processes_restarted':False,'stricter80GiB_guards_unchanged':True,'only_new_children_preflight_changed':True}}
(folder/'ADMISSION_GUARD_DEPLOYED.json').write_text(json.dumps(receipt,indent=2)+'\\n');print(json.dumps(receipt))
'''
result=subprocess.run(['C:/Windows/System32/OpenSSH/ssh.exe','-o','BatchMode=yes','-o','ClearAllForwardings=yes','7970X','python3 -'],input=code.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE)
print(result.stdout.decode(),end='');print(result.stderr.decode(),end='');raise SystemExit(result.returncode)
