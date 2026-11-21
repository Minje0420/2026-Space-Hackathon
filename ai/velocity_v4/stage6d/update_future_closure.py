"""Deploy reviewed source-closure verification and an identical portable mass copy."""
from pathlib import Path
import subprocess,json,base64
V=Path(__file__).resolve().parents[1]
FILES=['stage6d/runtime.py','stage6d/qualify_future_hooks.py','model/report_interval_partB.py']
payload={relative:base64.b64encode((V/relative).read_bytes()).decode() for relative in FILES}
code=f'''import pathlib,json,hashlib,base64,time,shutil
r=pathlib.Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4');receipt_path=r/'stage6d/FUTURE_HOOKS_DEPLOYED.json';receipt=json.loads(receipt_path.read_text());payload={payload!r}
assert not(r/'control/SEALED_FINAL.json').exists(),'Final sealing already started'
for relative in payload:assert hashlib.sha256((r/relative).read_bytes()).hexdigest()==receipt['source_after_sha256'][relative],relative
source=r.parent/'20261116_plume_wind_mass_v1/package';target=r/'stage6d/mass_package';target.mkdir(parents=True,exist_ok=True);manifest=json.loads((source/'FROZEN_HASHES.json').read_text());assert manifest['aggregate_sha256']=='2abd86fe1000cfaaad9f909a8e6c300bcef98d7ed4e2c8a4141b06b60ac005ab';records={{}}
for relative,binding in manifest['files'].items():
 p=(source/relative).resolve();q=(target/relative).resolve();assert p.is_relative_to(source.resolve()) and q.is_relative_to(target.resolve());q.parent.mkdir(parents=True,exist_ok=True)
 if not q.exists():shutil.copyfile(p,q)
 assert q.stat().st_size==binding['bytes'] and hashlib.sha256(q.read_bytes()).hexdigest()==binding['sha256'],relative
 records[relative]=binding
shutil.copyfile(source/'FROZEN_HASHES.json',target/'FROZEN_HASHES.json')
proof={{'copied_unix':time.time(),'source_read_only':str(source),'target':str(target),'aggregate_sha256':manifest['aggregate_sha256'],'all_files_identical':True,'copy_verified_once':True,'files':records,'LES_arrays_copied':False}}
(r/'stage6d/MASS_PACKAGE_COPY_VERIFIED.json').write_text(json.dumps(proof,indent=2)+'\\n')
for relative,data in payload.items():
 p=r/relative;data=base64.b64decode(data);compile(data,str(p),'exec');q=p.with_name(p.name+'.closure.pending');q.write_bytes(data);q.replace(p);receipt['source_after_sha256'][relative]=hashlib.sha256(data).hexdigest()
receipt['closure_review_update']={{'time_unix':time.time(),'parent_and_code_verified_once_per_process_before_test':True,'frozen_config_bindings_verified':True,'portable_mass_copy_identical':True,'intervalB_expected_method_sets':1386}};receipt_path.write_text(json.dumps(receipt,indent=2)+'\\n');print(json.dumps(receipt['closure_review_update']))
'''
result=subprocess.run(['C:/Windows/System32/OpenSSH/ssh.exe','-o','BatchMode=yes','-o','ClearAllForwardings=yes','7970X','python3 -'],input=code.encode(),stdout=subprocess.PIPE,stderr=subprocess.PIPE);print(result.stdout.decode(),end='');print(result.stderr.decode(),end='');raise SystemExit(result.returncode)
