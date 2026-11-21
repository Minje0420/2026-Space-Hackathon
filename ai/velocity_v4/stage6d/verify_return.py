"""One return hash check; no numerical replay or mass_v1 mutation."""
from pathlib import Path
import json,hashlib,time
R=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def sha(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def main():
 marker=R/'RETURN_VERIFIED.json';assert not marker.exists(),'Already verified; no repeated frozen hashing'
 d=read(R/'calibration/FROZEN_CONFIG_HASHES.json')
 for name,record in d['files'].items():
  p=(R/'calibration'/name).resolve();assert p.is_relative_to(R/'calibration');assert sha(p)==record['sha256'],name;assert p.stat().st_size==record['bytes']
 assert hashlib.sha256(json.dumps(d['files'],sort_keys=True,separators=(',',':')).encode()).hexdigest()==d['aggregate_sha256']
 assert read(R/'EXISTING_SOURCES_COMPLETE.json')['status']=='complete'
 results=list((R/'results').glob('*/results.json'));assert len(results)==82 and all(read(p)['role']=='val' for p in results)
 out={'time_unix':time.time(),'calibration_aggregate_sha256':d['aggregate_sha256'],'hashes_passed':True,'reporting_sets':82,'source_configs':3,'mass_v1_not_modified':True,'test_or_protected_data_used':False,'new_velocity_models_pending':True}
 marker.write_text(json.dumps(out,indent=2)+'\n',encoding='utf-8');print(json.dumps(out))
if __name__=='__main__':main()
