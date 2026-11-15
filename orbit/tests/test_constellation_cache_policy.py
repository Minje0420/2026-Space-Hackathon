"""Real tiny-file eviction tests; never allocate GiB or touch production caches."""
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch
import hashlib,json,shutil,sys,unittest,uuid,os

ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT))
from tools import constellation_cache_policy as policy


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@contextmanager
def workspace():
    parent=(ORBIT/'tests/cache_policy_test_runs').resolve();parent.mkdir(exist_ok=True)
    scratch=parent/uuid.uuid4().hex;scratch.mkdir();root=scratch/policy.NEW_ROOT_NAME;root.mkdir()
    try:yield root
    finally:
        resolved=scratch.resolve()
        if not resolved.is_relative_to(parent):raise RuntimeError('Unsafe test cleanup')
        shutil.rmtree(resolved)


def cache(root,key,used=1,owner='constellation_search'):
    folder=root/'cache/trajectories'/key;folder.mkdir(parents=True)
    state=folder/'sat.npy';state.write_bytes((key.encode()*2048)[:2048])
    metadata={'satellites':['sat'],'parts':[{'satellite_id':'sat','state_sha256':digest(state)}]}
    (folder/'metadata.json').write_bytes((json.dumps(metadata,indent=2)+'\r\n').encode())
    (folder/'sat.json').write_bytes(b'{"source":"keep raw formatting"}\r\n')
    (folder/'notes.meta').write_bytes(b'opaque provenance\r\n')
    request=root/'requests'/(key+'.json');request.parent.mkdir(exist_ok=True)
    request.write_bytes(b'{"run_id":"synthetic test"}\r\n')
    record={'completed':True,'owner':owner,'cache_metadata_sha256':digest(folder/'metadata.json'),
            'request_paths':[request.relative_to(root).as_posix()],
            'regenerate_command':['python','frozen_producer.py','--input',request.relative_to(root).as_posix()],
            'last_used_unix':used}
    return folder,record


class CachePolicyTests(unittest.TestCase):
    def test_default_watermarks_and_below_high_water_do_not_delete(self):
        with workspace() as root:
            folder,record=cache(root,'aaa')
            result=policy.prune_trajectory_cache(root,{'aaa':record})
            self.assertEqual(35*1024**3,result['high_water_bytes']);self.assertEqual(25*1024**3,result['target_bytes'])
            self.assertEqual('below_high_water',result['status']);self.assertTrue(folder.exists())

    def test_lru_archives_raw_metadata_requests_and_removes_whole_cache_only(self):
        with workspace() as root:
            items={};original={}
            for index,key in enumerate(['aaa','bbb','ccc'],1):
                folder,record=cache(root,key,index);items[key]=record
                original[key]={p.name:p.read_bytes() for p in folder.iterdir() if p.suffix!='.npy'}
            final=root/'runs/case/windows.csv';final.parent.mkdir(parents=True);final.write_bytes(b'final science data')
            total=policy._usage(root,root/'cache/trajectories')[0];one=total//3
            result=policy.prune_trajectory_cache(root,items,pinned_keys={'ccc'},high_water_bytes=total-1,target_bytes=one)
            self.assertEqual('pruned',result['status']);self.assertEqual(['aaa','bbb'],result['deleted_keys'])
            self.assertEqual(b'final science data',final.read_bytes());self.assertTrue((root/'cache/trajectories/ccc').exists())
            for key in ['aaa','bbb']:
                self.assertFalse((root/'cache/trajectories'/key).exists())
                archive=root/'cache_metadata_archive'/key/items[key]['cache_metadata_sha256']
                for name,data in original[key].items():self.assertEqual(data,(archive/name).read_bytes())
                self.assertFalse((archive/'sat.npy').exists())
                manifest=json.loads((archive/'ARCHIVE_COMPLETE.json').read_text())
                self.assertEqual(items[key]['regenerate_command'],manifest['regenerate_command'])
                self.assertTrue((root/manifest['requests'][0]['original_path']).exists())
            events=[json.loads(line) for line in (root/'cache_policy/evictions.jsonl').read_text().splitlines()]
            completed=[e for e in events if e['event']=='eviction_completed']
            self.assertEqual(2,len(completed));self.assertIn('sat.npy',completed[0]['state_sha256'])
            # A cold producer sees an absent directory, not stale JSON without states.
            (root/'cache/trajectories/aaa').mkdir()
            self.assertEqual([],list((root/'cache/trajectories/aaa').iterdir()))

    def test_active_pinned_and_wrong_owner_are_retained_with_resource_block(self):
        with workspace() as root:
            items={key:cache(root,key,i)[1] for i,key in enumerate(['aaa','bbb','ccc'],1)}
            items['ccc']['owner']='another_controller'
            result=policy.prune_trajectory_cache(root,items,active_keys={'aaa'},pinned_keys={'bbb'},high_water_bytes=1,target_bytes=0)
            self.assertEqual('resource_blocked',result['status']);self.assertEqual([],result['deleted_keys'])
            self.assertTrue(all((root/'cache/trajectories'/key/'sat.npy').exists() for key in items))

    def test_metadata_digest_mismatch_never_removes_states(self):
        with workspace() as root:
            folder,record=cache(root,'aaa');record['cache_metadata_sha256']='0'*64
            result=policy.prune_trajectory_cache(root,{'aaa':record},high_water_bytes=1,target_bytes=0)
            self.assertEqual('resource_blocked',result['status']);self.assertTrue((folder/'sat.npy').exists())

    def test_archive_failure_precedes_any_move_or_delete(self):
        with workspace() as root:
            folder,record=cache(root,'aaa')
            with patch.object(policy,'_archive_cache',side_effect=OSError('archive unavailable')):
                result=policy.prune_trajectory_cache(root,{'aaa':record},high_water_bytes=1,target_bytes=0)
            self.assertEqual('resource_blocked',result['status']);self.assertTrue((folder/'metadata.json').exists())
            self.assertTrue((folder/'sat.npy').exists())

    def test_cache_or_active_state_change_during_archive_prevents_deletion(self):
        with workspace() as root:
            folder,record=cache(root,'aaa');original=policy._archive_cache;active=set()
            def activate(*args,**kwargs):
                result=original(*args,**kwargs);active.add('aaa');return result
            with patch.object(policy,'_archive_cache',side_effect=activate):
                result=policy.prune_trajectory_cache(root,{'aaa':record},active_keys=active,high_water_bytes=1,target_bytes=0)
            self.assertTrue((folder/'sat.npy').exists());self.assertEqual([],result['deleted_keys'])

    def test_partial_delete_is_quarantined_then_safely_recovered(self):
        with workspace() as root:
            folder,record=cache(root,'aaa')
            with patch.object(policy.shutil,'rmtree',side_effect=OSError('temporary filesystem error')):
                first=policy.prune_trajectory_cache(root,{'aaa':record},high_water_bytes=1,target_bytes=0)
            self.assertEqual('pending',first['status']);self.assertFalse(folder.exists())
            self.assertEqual(1,len(first['pending_evictions']))
            second=policy.prune_trajectory_cache(root,{},high_water_bytes=1,target_bytes=0)
            self.assertEqual(0,second['usage_after_bytes']);self.assertEqual(['aaa'],second['recovered_pending_keys'])
            self.assertEqual([],second['pending_evictions'])

    def test_missing_raw_archive_blocks_pending_recovery(self):
        with workspace() as root:
            folder,record=cache(root,'aaa')
            with patch.object(policy.shutil,'rmtree',side_effect=OSError('temporary error')):
                first=policy.prune_trajectory_cache(root,{'aaa':record},high_water_bytes=1,target_bytes=0)
            archive=root/'cache_metadata_archive/aaa'/record['cache_metadata_sha256'];(archive/'metadata.json').unlink()
            second=policy.prune_trajectory_cache(root,{},high_water_bytes=1,target_bytes=0)
            self.assertEqual('pending',second['status']);self.assertTrue(list((root/'cache/trajectories').glob('.evicting-*')))

    def test_unsafe_keys_and_protected_root_are_rejected_without_outside_effects(self):
        with workspace() as root:
            folder,record=cache(root,'aaa');sentinel=root/'outside.txt';sentinel.write_bytes(b'untouched')
            result=policy.prune_trajectory_cache(root,{'../outside':record},high_water_bytes=1,target_bytes=0)
            self.assertEqual('resource_blocked',result['status']);self.assertEqual(b'untouched',sentinel.read_bytes())
            protected=root.parent/'20261114_orbit_proposal_check';protected.mkdir()
            with self.assertRaises(policy.UnsafeCachePath):policy.prune_trajectory_cache(protected,{})

    def test_symlink_inside_cache_is_not_followed_or_deleted(self):
        with workspace() as root:
            folder,record=cache(root,'aaa');outside=root/'outside';outside.mkdir();sentinel=outside/'keep.json';sentinel.write_bytes(b'keep')
            try:os.symlink(sentinel,folder/'linked.json')
            except (OSError,NotImplementedError):self.skipTest('Host does not permit test symlinks')
            result=policy.prune_trajectory_cache(root,{'aaa':record},high_water_bytes=1,target_bytes=0)
            self.assertEqual('resource_blocked',result['status']);self.assertTrue(folder.exists());self.assertEqual(b'keep',sentinel.read_bytes())

    def test_existing_cleanup_lock_returns_pending(self):
        with workspace() as root:
            folder,record=cache(root,'aaa');directory=root/'cache_policy';directory.mkdir();lock=directory/'cleanup.lock';lock.write_text('{}')
            result=policy.prune_trajectory_cache(root,{'aaa':record},high_water_bytes=1,target_bytes=0)
            self.assertEqual('pending',result['status']);self.assertTrue(lock.exists());self.assertTrue(folder.exists())


if __name__=='__main__':unittest.main()
