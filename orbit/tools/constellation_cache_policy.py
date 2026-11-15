"""Bound only completed, owned new-run trajectory caches; preserve provenance.

No case results, requests, previous-run files or original project are removed.
Caller must serialize cache claims while this policy runs and pass current
active/pinned sets (or callables). Active/pinned keys are rechecked at removal.
"""
from __future__ import annotations

from pathlib import Path
from datetime import datetime,timezone
import hashlib
import json
import os
import re
import shutil
import stat
import time
import uuid
from collections.abc import Mapping

GiB=1024**3
NEW_ROOT_NAME='20261115_orbit_constellation_search'
PROTECTED_PREFIXES=('20261114_orbit_proposal_check','methane_project')


class UnsafeCachePath(ValueError):pass


def _sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def _is_link(path):
    path=Path(path)
    if path.is_symlink() or getattr(path,'is_junction',lambda:False)():return True
    try:return bool(getattr(path.lstat(),'st_file_attributes',0)&0x400)
    except FileNotFoundError:return False


def _root(value):
    lexical=Path(value).absolute()
    if _is_link(lexical):raise UnsafeCachePath('New root may not be a symlink/junction')
    root=lexical.resolve(strict=True)
    if any(part.casefold().startswith(PROTECTED_PREFIXES) for part in root.parts):raise UnsafeCachePath('Protected previous/original root')
    if root.name!=NEW_ROOT_NAME:raise UnsafeCachePath('Unexpected new-run root name')
    return root


def _safe(root,path):
    path=Path(path).absolute()
    if not path.is_relative_to(root):raise UnsafeCachePath('Lexical path escapes the new root')
    for parent in [path,*path.parents]:
        if parent==root:break
        if _is_link(parent):raise UnsafeCachePath('Symlink/junction in controlled path')
    resolved=path.resolve(strict=False)
    if not resolved.is_relative_to(root):raise UnsafeCachePath('Resolved path escapes the new root')
    if any(part.casefold().startswith(PROTECTED_PREFIXES) for part in resolved.parts):raise UnsafeCachePath('Protected root prefix')
    return resolved


def _key(value):
    value=str(value)
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',value):raise UnsafeCachePath('Unsafe cache key')
    return value


def _atomic_bytes(root,path,data):
    path=_safe(root,path);path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        if path.read_bytes()!=data:raise ValueError('Existing archive bytes differ: '+str(path))
        return
    temporary=_safe(root,path.with_name(path.name+'.tmp-'+uuid.uuid4().hex))
    with temporary.open('xb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
    _safe(root,temporary);_safe(root,path)
    os.replace(temporary,path)


def _json_bytes(value):return (json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf-8')
def _now():return datetime.now(timezone.utc).isoformat()
def _keys(value):return set(value() if callable(value) else value)
def _protected(key,active,pinned):return key in _keys(active) or key in _keys(pinned)


def _append(root,event):
    path=_safe(root,root/'cache_policy/evictions.jsonl');path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a',encoding='utf-8') as stream:
        stream.write(json.dumps(event,ensure_ascii=False,allow_nan=False)+'\n');stream.flush();os.fsync(stream.fileno())


def _snapshot(root,folder,hash_files=False):
    folder=_safe(root,folder)
    if not folder.is_dir():raise ValueError('Cache folder absent')
    result={}
    for current,dirs,files in os.walk(folder,followlinks=False):
        current=Path(current)
        for name in dirs:
            if _is_link(current/name):raise UnsafeCachePath('Linked directory inside cache')
        for name in files:
            path=_safe(root,current/name);information=path.lstat()
            if not stat.S_ISREG(information.st_mode):raise UnsafeCachePath('Nonregular cache entry')
            item={'size_bytes':information.st_size,'mtime_ns':information.st_mtime_ns}
            if hash_files:item['sha256']=_sha(path)
            result[path.relative_to(folder).as_posix()]=item
    return result


def _usage(root,cache):
    total=0;unsafe=[]
    def onerror(error):raise error
    for current,dirs,files in os.walk(cache,followlinks=False,onerror=onerror):
        current=Path(current);accepted=[]
        for name in dirs:
            path=current/name
            if _is_link(path):unsafe.append(str(path.relative_to(cache)))
            else:accepted.append(name)
        dirs[:]=accepted
        for name in files:
            path=current/name
            if _is_link(path):unsafe.append(str(path.relative_to(cache)));continue
            info=path.lstat()
            if stat.S_ISREG(info.st_mode):total+=info.st_size
            else:unsafe.append(str(path.relative_to(cache)))
    return total,unsafe


def _archive_cache(root,cache,key,record,owner,snapshot):
    metadata=cache/'metadata.json';metadata_sha=_sha(metadata)
    expected=record.get('cache_metadata_sha256',record.get('metadata_sha256'))
    if metadata_sha!=expected:raise ValueError('Completed-cache metadata SHA256 changed')
    parsed=json.loads(metadata.read_text(encoding='utf-8-sig'))
    parts={part['satellite_id']:part for part in parsed.get('parts',[])}
    state_names={sid+'.npy' for sid in parsed.get('satellites',[])}
    if not state_names or {name for name in snapshot if name.endswith('.npy')}!=state_names:raise ValueError('Unexpected/incomplete state file set')
    archive=_safe(root,root/'cache_metadata_archive'/key/metadata_sha)
    cache_files={};metadata_files=[]
    for name,information in snapshot.items():
        source=_safe(root,cache/name);digest=_sha(source)
        cache_files[name]={'size_bytes':information['size_bytes'],'sha256':digest}
        if name in state_names:
            sid=name[:-4]
            if sid not in parts or digest!=parts[sid].get('state_sha256'):raise ValueError('State bytes differ from completed metadata')
        else:
            if information['size_bytes']>64*1024*1024:raise ValueError('Nonstate metadata unexpectedly large')
            _atomic_bytes(root,archive/name,source.read_bytes())
            metadata_files.append({'path':name,'sha256':digest,'size_bytes':information['size_bytes']})
    requests=[]
    paths=record.get('request_paths',record.get('requests'))
    if not paths or not record.get('regenerate_command'):raise ValueError('Request paths and regeneration command required')
    for value in paths:
        source=_safe(root,root/str(value));relative=source.relative_to(root).as_posix()
        if source.is_relative_to(root/'cache') or not source.is_file():raise ValueError('Request is not a preserved new-root file')
        target=archive/'reference_requests'/relative
        _atomic_bytes(root,target,source.read_bytes())
        requests.append({'original_path':relative,'sha256':_sha(source),'archived_path':target.relative_to(root).as_posix()})
    provenance={'owner':owner,'key':key,'cache_metadata_sha256':metadata_sha,'metadata_files':metadata_files,
                'cache_files':cache_files,'requests':requests,'regenerate_command':record['regenerate_command'],
                'regeneration_rule':'Re-run preserved requests with frozen physics from an ABSENT cache directory; never reuse leftover JSON with missing states.'}
    complete=archive/'ARCHIVE_COMPLETE.json';_atomic_bytes(root,complete,_json_bytes(provenance))
    # Verify the raw metadata/request copies before any move or recursive delete.
    for item in metadata_files:
        if _sha(archive/item['path'])!=item['sha256']:raise ValueError('Archived metadata verification failed')
    for item in requests:
        if _sha(root/item['archived_path'])!=item['sha256']:raise ValueError('Archived request verification failed')
    return archive,complete,provenance


def _remove_quarantine(root,cache,pending_path,pending,active,pinned,owner):
    key=_key(pending['key'])
    if pending.get('owner')!=owner:raise ValueError('Pending eviction ownership differs')
    if pending_path.name!=pending['event_id']+'.json':raise UnsafeCachePath('Unexpected pending event name')
    folder=_safe(root,root/pending['quarantine_path'])
    if folder.parent!=cache or folder.name!='.evicting-'+key+'-'+pending['event_id']:raise UnsafeCachePath('Unexpected quarantine path')
    complete=_safe(root,root/pending['archive_manifest_path'])
    if _sha(complete)!=pending['archive_manifest_sha256']:raise ValueError('Metadata archive manifest changed')
    if not folder.exists():
        _append(root,dict(pending,event='quarantine_absent_no_delete_action',time_utc=_now()))
        pending_path.unlink();return True,'already_absent'
    archived=json.loads(complete.read_text(encoding='utf-8'))
    expected_archive=_safe(root,root/'cache_metadata_archive'/key/archived['cache_metadata_sha256'])
    if complete.parent!=expected_archive or archived['owner']!=owner or archived['key']!=key:raise ValueError('Archive ownership/location differs')
    for item in archived['metadata_files']:
        if _sha(_safe(root,complete.parent/item['path']))!=item['sha256']:raise ValueError('Archived raw metadata changed')
    for item in archived['requests']:
        if _sha(_safe(root,root/item['archived_path']))!=item['sha256']:raise ValueError('Archived raw request changed')
    if _protected(key,active,pinned):return False,'active_or_pinned'
    current=_snapshot(root,folder,hash_files=True)
    for name,information in current.items():
        original=archived['cache_files'].get(name)
        if not original or information['sha256']!=original['sha256']:raise ValueError('Quarantined bytes changed; retain for inspection')
    if _protected(key,active,pinned):return False,'active_or_pinned'
    # Required final absolute-path check immediately before recursive deletion.
    final=_safe(root,folder)
    if final.parent!=cache:raise UnsafeCachePath('Quarantine moved outside the cache root')
    shutil.rmtree(final)
    _append(root,dict(pending,event='eviction_completed',time_utc=_now()))
    pending_path.unlink();return True,'deleted'


def prune_trajectory_cache(new_root,completed_records,*,active_keys=(),pinned_keys=(),owner='constellation_search',
                           high_water_bytes=35*GiB,target_bytes=25*GiB):
    """Return below_high_water/pruned/pending/resource_blocked; never touch old data.

    records[key] requires completed=True, matching owner, cache_metadata_sha256,
    request_paths, regenerate_command; optional last_used_unix gives true LRU.
    Without it, metadata mtime is an explicitly reported fallback, not atime.
    """
    root=_root(new_root)
    if not isinstance(completed_records,Mapping):raise ValueError('Completion records must be a mapping')
    if not 0<=target_bytes<high_water_bytes:raise ValueError('Need0<=target<high water')
    cache=_safe(root,root/'cache/trajectories')
    result={'status':'below_high_water','high_water_bytes':int(high_water_bytes),'target_bytes':int(target_bytes),
            'deleted_keys':[],'recovered_pending_keys':[],'skipped':[],'owner':owner,'old_roots_never_deleted':True,
            'disk_free_before_bytes':shutil.disk_usage(root).free,
            'usage_scope':'Named regular files under new-root cache/trajectories, including quarantine. Deleted open mmap blocks may be released later; concurrent jobs also affect filesystem free bytes.'}
    if not cache.exists():return dict(result,usage_before_bytes=0,usage_after_bytes=0,disk_free_after_bytes=shutil.disk_usage(root).free)
    if not cache.is_dir():raise UnsafeCachePath('Trajectory cache root is not a directory')
    policy=_safe(root,root/'cache_policy');policy.mkdir(parents=True,exist_ok=True)
    lock=_safe(root,policy/'cleanup.lock');token=uuid.uuid4().hex
    try:
        with lock.open('x',encoding='utf-8') as stream:json.dump({'owner':owner,'pid':os.getpid(),'token':token,'created_utc':_now()},stream)
    except FileExistsError:return dict(result,status='pending',reason='cleanup_lock_exists',lock_path=lock.relative_to(root).as_posix())
    try:
        before,unsafe=_usage(root,cache);result.update(usage_before_bytes=before,unsafe_paths=unsafe)
        pending_directory=_safe(root,policy/'pending');pending_directory.mkdir(exist_ok=True)
        for path in sorted(pending_directory.glob('*.json')):
            try:
                path=_safe(root,path)
                pending=json.loads(path.read_text(encoding='utf-8'))
                finished,reason=_remove_quarantine(root,cache,path,pending,active_keys,pinned_keys,owner)
                if finished:result['recovered_pending_keys'].append(pending['key'])
                else:result['skipped'].append({'key':pending['key'],'reason':reason})
            except (OSError,ValueError,KeyError) as exc:result['skipped'].append({'pending':path.name,'reason':str(exc)})
        usage,_=_usage(root,cache)
        if usage>high_water_bytes:
            candidates=[]
            for value,record in completed_records.items():
                try:
                    if not isinstance(record,Mapping):raise ValueError('Invalid completion proof record')
                    key=_key(value);folder=_safe(root,cache/key)
                    if folder.parent!=cache:raise UnsafeCachePath('Cache key is not a direct child')
                    if not folder.exists():continue
                    if _protected(key,active_keys,pinned_keys):
                        result['skipped'].append({'key':key,'reason':'active_or_pinned'});continue
                    if record.get('completed') is not True or record.get('owner')!=owner:raise ValueError('No matching completion/ownership proof')
                    expected=record.get('cache_metadata_sha256',record.get('metadata_sha256'))
                    metadata=_safe(root,folder/'metadata.json')
                    if not expected or _sha(metadata)!=expected:raise ValueError('Completed metadata SHA256 mismatch')
                    used=float(record.get('last_used_unix',metadata.stat().st_mtime))
                    if not 0<=used<float('inf'):raise ValueError('Invalid LRU time')
                    candidates.append((used,key,folder,record))
                except (OSError,ValueError,KeyError) as exc:result['skipped'].append({'key':str(value),'reason':str(exc)})
            for _,key,folder,record in sorted(candidates):
                if usage<=target_bytes:break
                try:
                    if _protected(key,active_keys,pinned_keys):continue
                    snapshot=_snapshot(root,folder)
                    archive,complete,provenance=_archive_cache(root,folder,key,record,owner,snapshot)
                    if _snapshot(root,folder)!=snapshot:raise ValueError('Cache changed while archiving; no removal')
                    if _sha(folder/'metadata.json')!=provenance['cache_metadata_sha256']:raise ValueError('Metadata changed before removal')
                    if _protected(key,active_keys,pinned_keys):continue
                    event_id=uuid.uuid4().hex
                    quarantine=_safe(root,cache/('.evicting-'+key+'-'+event_id))
                    pending={'event_id':event_id,'key':key,'owner':owner,'original_cache_path':folder.relative_to(root).as_posix(),
                             'quarantine_path':quarantine.relative_to(root).as_posix(),'archive_manifest_path':complete.relative_to(root).as_posix(),
                             'archive_manifest_sha256':_sha(complete),'metadata_archive_path':archive.relative_to(root).as_posix(),
                             'state_sha256':{name:item['sha256'] for name,item in provenance['cache_files'].items() if name.endswith('.npy')},
                             'requests':provenance['requests'],'regenerate_command':provenance['regenerate_command'],
                             'bytes_before':sum(item['size_bytes'] for item in snapshot.values())}
                    pending_path=_safe(root,pending_directory/(event_id+'.json'))
                    _atomic_bytes(root,pending_path,_json_bytes(pending));_append(root,dict(pending,event='eviction_intent',time_utc=_now()))
                    # Both absolute source and destination checked before directory move.
                    source=_safe(root,folder);destination=_safe(root,quarantine)
                    if source.parent!=cache or destination.parent!=cache:raise UnsafeCachePath('Move escapes the owned cache root')
                    if _protected(key,active_keys,pinned_keys):continue
                    os.replace(source,destination)
                    finished,reason=_remove_quarantine(root,cache,pending_path,pending,active_keys,pinned_keys,owner)
                    if finished and reason=='deleted':result['deleted_keys'].append(key)
                    else:result['skipped'].append({'key':key,'reason':reason})
                except (OSError,ValueError,KeyError) as exc:
                    result['skipped'].append({'key':key,'reason':str(exc)})
                usage,_=_usage(root,cache)
        after,unsafe=_usage(root,cache);result.update(usage_after_bytes=after,unsafe_paths=unsafe,
                disk_free_after_bytes=shutil.disk_usage(root).free,pending_bytes_above_target=max(0,after-target_bytes),
                pending_evictions=[p.name for p in pending_directory.glob('*.json')])
        if result['pending_evictions']:result.update(status='pending',reason='quarantine_cleanup_pending')
        elif before<=high_water_bytes:result['status']='below_high_water'
        elif after<=target_bytes:result['status']='pruned'
        elif result['deleted_keys'] or result['recovered_pending_keys']:result.update(status='pending',reason='safe_candidates_exhausted_before_target')
        else:result.update(status='resource_blocked',reason='no_safe_completed_unpinned_cache_to_remove')
        _append(root,{'event':'policy_result','time_utc':_now(),**result})
        return result
    except (OSError,ValueError,KeyError) as exc:
        result.update(status='pending' if result['deleted_keys'] or result['recovered_pending_keys'] else 'resource_blocked',
                      reason='cache_policy_io_or_provenance_error',error=str(exc),usage_after_bytes=None)
        try:result['disk_free_after_bytes']=shutil.disk_usage(root).free
        except OSError:result['disk_free_after_bytes']=None
        return result
    finally:
        if lock.exists() and json.loads(lock.read_text(encoding='utf-8')).get('token')==token:lock.unlink()
