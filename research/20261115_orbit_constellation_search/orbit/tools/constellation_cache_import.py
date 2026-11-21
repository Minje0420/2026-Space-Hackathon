"""Verify completed NEW-run cache provenance before copying ownership records.

This is lineage/byte verification, not a new numerical orbit validation. An
immutable search-registry SHA must be supplied by the2025 finalist freeze.
"""
from pathlib import Path
import json,re
from constellation_search import safe,sha,load,now
from constellation_finalists import new_root
from _interface.validation import canonical_hash

OWNER='constellation_search'

def _file(root,value):
    path=Path(value);path=path if path.is_absolute() else root/path
    return safe(root,path)

def _metadata(root,key,record):
    current=_file(root,root/'cache/trajectories'/key);expected=record['cache_metadata_sha256']
    live=current/'metadata.json'
    if live.is_file() and sha(live)==expected:
        meta=load(live);origin='current_owned_cache';proof_path=live;archive=None
    else:
        directory=_file(root,root/'cache_metadata_archive'/key/expected);proof_path=directory/'metadata.json';archive_path=directory/'ARCHIVE_COMPLETE.json'
        if not proof_path.is_file() or sha(proof_path)!=expected or not archive_path.is_file():
            raise ValueError('Neither current nor verified archived metadata proves cache generation: '+key)
        archive=load(archive_path)
        if archive['owner']!=OWNER or archive['key']!=key or archive['cache_metadata_sha256']!=expected:raise ValueError('Archive cache generation/owner mismatch')
        for item in archive['metadata_files']:
            path=_file(root,directory/item['path'])
            if not path.resolve().is_relative_to(directory.resolve()):raise ValueError('Archived metadata path escapes generation')
            if sha(path)!=item['sha256']:raise ValueError('Archived metadata bytes changed')
        meta=load(proof_path);origin='verified_eviction_archive'
    parts={p['satellite_id']:p for p in meta['parts']}
    if len(parts)!=len(meta['satellites']) or set(parts)!=set(meta['satellites']):raise ValueError('Incomplete metadata satellite identity')
    state_sha={sid:part['state_sha256'] for sid,part in parts.items()}
    if origin=='current_owned_cache':
        for sid,digest in state_sha.items():
            if sha(_file(root,current/(sid+'.npy')))!=digest:raise ValueError('Current completed state array changed')
    else:
        for sid,digest in state_sha.items():
            if archive['cache_files'][sid+'.npy']['sha256']!=digest:raise ValueError('Archived stateSHA differs from archived raw metadata')
    return meta,state_sha,{'origin':origin,'metadata_path':str(proof_path.relative_to(root)),
        'metadata_sha256':expected,'state_sha256':state_sha,'current_array_bytes_verified':origin=='current_owned_cache'},archive

def import_completed_registry(root,source,expected_sha,*,require2025=False):
    root=new_root(root);source=_file(root,source)
    if sha(source)!=expected_sha:raise ValueError('Immutable source registry SHA mismatch')
    records=load(source);proofs=[]
    for key,record in sorted(records.items()):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',key):raise ValueError('Unsafe imported cache key')
        if record.get('owner')!=OWNER or record.get('completed') is not True:raise ValueError('No ownership relabel: only same completed owner may be imported')
        folder=_file(root,root/'cache/trajectories'/key)
        if folder.parent!=root/'cache/trajectories' or folder.name!=key:raise ValueError('Unsafe imported cache key')
        if not record.get('request_paths') or not record.get('regenerate_command'):raise ValueError('Incomplete request/regeneration provenance')
        metadata,states,proof,archive=_metadata(root,key,record);requests=[]
        archived_requests={r['original_path']:r for r in archive['requests']} if archive else {}
        for relative in record['request_paths']:
            request_path=_file(root,root/relative);request=load(request_path);mission=request['mission']
            if request_path.parent!=root/'requests':raise ValueError('Imported request is not a preserved request file')
            if require2025 and not mission['epoch_utc'].startswith('2025-'):raise ValueError('Training registry contains non2025 mission')
            if request['parameters']['force_model']!='j2' or mission['constraints']['off_nadir_max_deg']!=30 or mission['constraints']['min_sun_elevation_deg']!=30:
                raise ValueError('Imported cache changes frozen force/access conditions')
            physical=canonical_hash({'epoch':mission['epoch_utc'],'satellites':mission['satellites'],'force':'j2','numerics':[1e-10,1e-5,120.]})[:24]
            if physical!=key:raise ValueError('Imported request physical key mismatch')
            if metadata['epoch_utc']!=mission['epoch_utc'] or metadata['duration_s']<mission['duration_s'] or metadata['satellites']!=[s['satellite_id'] for s in mission['satellites']]:
                raise ValueError('Imported cache epoch/horizon/satellite identity mismatch')
            if not request['run_id'].startswith('constellation-'):raise ValueError('Unknown request identity namespace')
            case_id=request['run_id'].removeprefix('constellation-');marker_path=_file(root,root/'cases'/case_id/'GEOMETRY_COMPLETED.json');marker=load(marker_path)
            request_sha=sha(request_path)
            if marker['request_sha256']!=request_sha or marker['state_array_sha256']!=states or Path(marker['physics_cache']).resolve()!=folder:
                raise ValueError('Imported completed geometry/request/state provenance mismatch')
            if archive:
                item=archived_requests[relative]
                if item['sha256']!=request_sha or sha(_file(root,root/item['archived_path']))!=request_sha:raise ValueError('Archived request proof mismatch')
            requests.append({'path':str(request_path.relative_to(root)),'sha256':request_sha,'geometry_marker_path':str(marker_path.relative_to(root)),
                             'geometry_marker_sha256':sha(marker_path),'epoch_utc':mission['epoch_utc']})
        proofs.append({'key':key,'owner':OWNER,'proof':proof,'requests':requests,'ownership_relabelled':False})
    return records,{'status':'passed','scope':'Completed NEW-run cache ownership/provenance import; not orbit numerical validation',
        'verified_at_utc':now(),'source_registry_path':str(source.relative_to(root)),'source_registry_sha256':expected_sha,
        'record_count':len(records),'proofs':proofs,'source_registry_modified':False,'ownership_relabelled':False,'source_sha256':sha(Path(__file__))}
