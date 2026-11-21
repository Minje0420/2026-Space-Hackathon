from pathlib import Path
import json,base64,subprocess,hashlib
root=Path(__file__).resolve().parents[1];receipt=json.loads((root/'stage6d/FUTURE_HOOKS_DEPLOYED.json').read_text());expected=receipt['source_after_sha256']['stage6d/runtime.py'];data=(root/'stage6d/runtime.py').read_bytes()
code=f'''import pathlib,json,hashlib,base64,time
r=pathlib.Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4');p=r/'stage6d/runtime.py';assert hashlib.sha256(p.read_bytes()).hexdigest()=={expected!r};assert not(r/'control/SEALED_FINAL.json').exists();data=base64.b64decode({base64.b64encode(data).decode()!r});compile(data,str(p),'exec');q=p.with_suffix('.smoke.pending');q.write_bytes(data);q.replace(p)
f=r/'stage6d/FUTURE_HOOKS_DEPLOYED.json';receipt=json.loads(f.read_text());receipt['source_after_sha256']['stage6d/runtime.py']=hashlib.sha256(data).hexdigest();receipt['software_fixture_correction']={{'time_unix':time.time(),'reason':'mock cal fixture now covers all five approved pixel sizes; production arithmetic unchanged'}};f.write_text(json.dumps(receipt,indent=2)+'\\n');print(json.dumps(receipt['software_fixture_correction']))
'''
result=subprocess.run(['C:/Windows/System32/OpenSSH/ssh.exe','-o','BatchMode=yes','-o','ClearAllForwardings=yes','7970X','python3 -'],input=code.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE);print(result.stdout.decode(),end='');print(result.stderr.decode(),end='');raise SystemExit(result.returncode)
