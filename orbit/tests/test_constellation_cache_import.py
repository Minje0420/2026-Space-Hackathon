"""Synthetic ownership/hash import checks; no model or oldroot is executed."""
from pathlib import Path
from contextlib import contextmanager
import shutil,sys,unittest,uuid
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT/'tools'))
from constellation_search import atomic,sha,load,ROOT_NAME
import constellation_cache_import as importer

@contextmanager
def workspace():
    base=ORBIT/('cache_import_unit_temp_'+uuid.uuid4().hex);root=base/ROOT_NAME;root.mkdir(parents=True)
    try:yield root
    finally:
        if not base.resolve().is_relative_to(ORBIT.resolve()):raise RuntimeError('Unsafe unit cleanup')
        shutil.rmtree(base)

def setup(root):
    mission={'epoch_utc':'2025-01-01T00:00:00Z','duration_s':444*86400.,'satellites':[{'satellite_id':'sat-A','mass_kg':50.}],
             'constraints':{'off_nadir_max_deg':30.,'min_sun_elevation_deg':30.}}
    request={'run_id':'constellation-synthetic','mission':mission,'parameters':{'force_model':'j2'}}
    key=importer.canonical_hash({'epoch':mission['epoch_utc'],'satellites':mission['satellites'],'force':'j2','numerics':[1e-10,1e-5,120.]})[:24]
    cache=root/'cache/trajectories'/key;request_path=root/'requests/synthetic.json';atomic(root,request_path,request)
    atomic(root,cache/'sat-A.npy','synthetic state bytes only',text=True);state_sha=sha(cache/'sat-A.npy')
    atomic(root,cache/'sat-A.json',{'state_sha256':state_sha})
    meta={'epoch_utc':mission['epoch_utc'],'duration_s':mission['duration_s'],'satellites':['sat-A'],'parts':[{'satellite_id':'sat-A','state_sha256':state_sha}]}
    atomic(root,cache/'metadata.json',meta);meta_sha=sha(cache/'metadata.json')
    atomic(root,root/'cases/synthetic/GEOMETRY_COMPLETED.json',{'request_sha256':sha(request_path),'state_array_sha256':{'sat-A':state_sha},'physics_cache':str(cache)})
    record={'completed':True,'owner':'constellation_search','cache_metadata_sha256':meta_sha,'request_paths':['requests/synthetic.json'],'regenerate_command':['synthetic-unit-no-execution']}
    source=root/'control/SEARCH_CACHE_REGISTRY.json';atomic(root,source,{key:record})
    return key,cache,source,record

class CacheImportTests(unittest.TestCase):
    def test_current_arrays_owner_and_requests_are_verified(self):
        with workspace() as root:
            key,cache,source,_=setup(root);before=sha(source)
            records,receipt=importer.import_completed_registry(root,source,before,require2025=True)
            self.assertEqual(receipt['status'],'passed');self.assertEqual(len(records),1)
            self.assertTrue(receipt['proofs'][0]['proof']['current_array_bytes_verified'])
            self.assertFalse(receipt['ownership_relabelled']);self.assertEqual(sha(source),before)
    def test_source_hash_and_ownership_changes_rejected(self):
        with workspace() as root:
            key,_,source,record=setup(root)
            with self.assertRaisesRegex(ValueError,'source registry SHA'):importer.import_completed_registry(root,source,'wrong')
            record['owner']='other-task';atomic(root,source,{key:record})
            with self.assertRaisesRegex(ValueError,'ownership relabel'):importer.import_completed_registry(root,source,sha(source))
    def test_corrupt_current_state_array_rejected(self):
        with workspace() as root:
            _,cache,source,_=setup(root);atomic(root,cache/'sat-A.npy','corrupt',text=True)
            with self.assertRaisesRegex(ValueError,'state array'):importer.import_completed_registry(root,source,sha(source))
    def test_evicted_generation_uses_verified_archive_without_inventing_live_arrays(self):
        with workspace() as root:
            key,cache,source,record=setup(root);directory=root/'cache_metadata_archive'/key/record['cache_metadata_sha256'];directory.mkdir(parents=True)
            metadata_files=[]
            for name in ['metadata.json','sat-A.json']:
                shutil.copyfile(cache/name,directory/name);metadata_files.append({'path':name,'sha256':sha(directory/name)})
            request=root/'requests/synthetic.json';copy=directory/'reference_requests/requests/synthetic.json';copy.parent.mkdir(parents=True);shutil.copyfile(request,copy)
            complete={'owner':'constellation_search','key':key,'cache_metadata_sha256':record['cache_metadata_sha256'],'metadata_files':metadata_files,
                'cache_files':{'sat-A.npy':{'sha256':sha(cache/'sat-A.npy')}},
                'requests':[{'original_path':'requests/synthetic.json','sha256':sha(request),'archived_path':str(copy.relative_to(root))}]}
            atomic(root,directory/'ARCHIVE_COMPLETE.json',complete)
            for name in ['metadata.json','sat-A.json','sat-A.npy']:(cache/name).unlink()
            records,receipt=importer.import_completed_registry(root,source,sha(source),require2025=True)
            self.assertEqual(receipt['proofs'][0]['proof']['origin'],'verified_eviction_archive')
            self.assertFalse(receipt['proofs'][0]['proof']['current_array_bytes_verified'])
            self.assertEqual(records[key]['owner'],'constellation_search')

if __name__=='__main__':unittest.main()
