from pathlib import Path
import json,shutil,hashlib,time
root=Path(__file__).resolve().parents[1]
source=root.parent/'20261116_plume_wind_mass_v1/package'
target=root/'stage6d/mass_package'
manifest=json.loads((target/'FROZEN_HASHES.json').read_text(encoding='utf-8'))
assert manifest['aggregate_sha256']=='2abd86fe1000cfaaad9f909a8e6c300bcef98d7ed4e2c8a4141b06b60ac005ab'
proof=root/'stage6d/LOCAL_MASS_COPY_VERIFIED.json'
assert not proof.exists(),'Copy verification is once-only'
for relative,record in manifest['files'].items():
    p=(source/relative).resolve();q=(target/relative).resolve()
    assert p.is_relative_to(source.resolve()) and q.is_relative_to(target.resolve())
    if not q.exists():
        q.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,q)
    assert q.stat().st_size==record['bytes']
    assert hashlib.sha256(q.read_bytes()).hexdigest()==record['sha256'],relative
proof.write_text(json.dumps({'verified_unix':time.time(),'aggregate_sha256':manifest['aggregate_sha256'],'files':list(manifest['files']),'copied_original_read_only':True,'all_hashes_match':True,'raw_arrays_copied':False},indent=2)+'\n',encoding='utf-8')
print('PC portable mass package copy verified once')
