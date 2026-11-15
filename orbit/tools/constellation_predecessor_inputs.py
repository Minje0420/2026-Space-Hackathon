"""Exact-byte predecessor baseline input snapshot; never a science execution.

No predecessor Python is imported. Historical configs remain byte-identical.
The optional alias resolver accepts only copied files with matching realSHA.
"""
from pathlib import Path
from datetime import datetime,timezone
import argparse,csv,hashlib,json,math,ntpath,os,re,shutil,sys,uuid

NEW_NAME='20261115_orbit_constellation_search'
OLD_NAME='20261114_orbit_proposal_check'
OLD_SERVER='/home/kimminje/SPACE_AI/runs/'+OLD_NAME
OLD_PC=ntpath.join(r'C:\SPACE\AI_server_runs',OLD_NAME)
BASELINES=('baseline__inc38','baseline__inc40','baseline__inc45','baseline__sso_three_1030',
           'baseline__sso_one_1030','baseline__sso_one_1200','baseline__sso_one_1330','baseline__redesign650_comparison_only')
PREFIX='inputs/predecessor_baselines'

def now():return datetime.now(timezone.utc).isoformat()
def load(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):digest.update(block)
    return digest.hexdigest()
def canonical(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def root_path(value):
    lexical=Path(value).absolute()
    if lexical.is_symlink() or getattr(lexical,'is_junction',lambda:False)():raise ValueError('Linked root forbidden')
    root=lexical.resolve()
    if root.name!=NEW_NAME or any(part.casefold().startswith(('methane_project',OLD_NAME)) for part in root.parts):raise ValueError('Writes only inside NEW study root')
    return root
def safe(root,value):
    path=Path(value).absolute()
    if not path.is_relative_to(root):raise ValueError('Snapshot write escapes NEW root')
    for p in [path,*path.parents]:
        if p==root:break
        if p.is_symlink() or getattr(p,'is_junction',lambda:False)():raise ValueError('Linked snapshot output forbidden')
    if not path.resolve(strict=False).is_relative_to(root):raise ValueError('Resolved snapshot escape')
    return path
def save_new(root,path,value):
    path=safe(root,path);data=(json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+'\n').encode()
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        if path.read_bytes()!=data:raise ValueError('Immutable output differs: '+str(path))
        return
    with path.open('xb') as stream:stream.write(data)

def copy_exact(root,source,target):
    target=safe(root,target);source=Path(source)
    if not source.is_file():raise FileNotFoundError(source)
    before=sha(source);target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():
        if sha(target)!=before:raise ValueError('Existing portable bytes differ')
    else:
        temp=safe(root,target.with_name(target.name+'.copy-'+uuid.uuid4().hex))
        with source.open('rb') as src,temp.open('xb') as dst:shutil.copyfileobj(src,dst,4*1024*1024)
        if sha(temp)!=before:raise ValueError('Copy byte verification failed')
        os.replace(temp,target)
    after=sha(source)
    if before!=after or sha(target)!=before:raise ValueError('Source changed during copy')
    return before,target.stat().st_size

def sdk_path(previous):
    candidates=[previous/'orbit/_interface',previous/'work/orbit/_interface']
    found=[path for path in candidates if (path/'contract.json').is_file()]
    if not found:raise ValueError('Historical contract bundle absent')
    if len(found)>1 and sha(found[0]/'contract.json')!=sha(found[1]/'contract.json'):raise ValueError('Historical SDK locations differ')
    return found[0]

def source_files(previous):
    plan=load(previous/'control/RUN_PLAN.json');cases=[c for c in plan['cases'] if c.get('group')=='baseline']
    if {c['id'] for c in cases}!=set(BASELINES) or len(cases)!=8 or any(c['days']!=444 for c in cases):raise ValueError('Expected exactly8 historical444day baselines')
    files={}
    def add(relative,role,destination=None):
        files[relative]={'source_relative':relative,'destination_relative':destination or relative,'roles':[role]}
    for name in ['RUN_PLAN.json','DEFINITIONS.json','DEFINITIONS.sha256','STAGES_BASELINE_COMPLETED.json','BASELINE_RUNS_RETURN_MANIFEST.json','BASELINE_CACHE_RETURN_MANIFEST.json','baseline.log']:
        add('control/'+name,'historical_control_and_execution_provenance')
    add('mission_original_readonly.json','historical_mission_seed')
    for name in ['DELIVERY_MANIFEST.json','DELIVERY_MANIFEST.sha256']:
        if (previous/name).is_file():add(name,'optional_historical_delivery_anchor')
    add('cache/frames_2025_extended/metadata.json','historical_frame_metadata_no_arrays')
    for path in sorted((previous/'research_sites').glob('*.json')):add(str(path.relative_to(previous)).replace('\\','/'),'historical_frozen_sites')
    sdk=sdk_path(previous);paths=[sdk/'contract.json',*sorted((sdk/'schemas').glob('*.json'))]
    if len(paths)<2:raise ValueError('Historical contract/schema bundle absent')
    for path in paths:add(path.relative_to(previous).as_posix(),'historical_contract_fingerprint_input','reference_contract/'+path.relative_to(sdk).as_posix())
    for case in cases:
        cid=case['id'];add('requests/'+cid+'.json','original_request_unchanged_run_id')
        for name in ['windows.csv','RUN_COMPLETED.json','windows_manifest.json','statistics.json']:add('runs/'+cid+'/'+name,'historical_'+name.replace('.','_'))
        folder='cache/trajectories/'+case['physical_key']
        add(folder+'/metadata.json','historical_propagation_metadata_no_arrays')
        request=load(previous/'requests'/(cid+'.json'))
        for satellite in request['mission']['satellites']:add(folder+'/'+satellite['satellite_id']+'.json','historical_satellite_metadata_no_arrays')
    return plan,cases,list(files.values())

def validate_cases(previous,plan,cases,verify_parts):
    definitions_sha=sha(previous/'control/DEFINITIONS.json')
    if plan['definitions_sha256']!=definitions_sha or (previous/'control/DEFINITIONS.sha256').read_text().split()[0]!=definitions_sha:raise ValueError('Historical definitions fingerprint mismatch')
    if (previous/'DELIVERY_MANIFEST.json').is_file() or (previous/'DELIVERY_MANIFEST.sha256').is_file():
        if sha(previous/'DELIVERY_MANIFEST.json')!=(previous/'DELIVERY_MANIFEST.sha256').read_text().split()[0]:raise ValueError('Historical delivery manifest fingerprint mismatch')
    stage=load(previous/'control/STAGES_BASELINE_COMPLETED.json')
    if stage['cases']!=8 or stage['definitions_sha256']!=definitions_sha:raise ValueError('Historical baseline completion gate mismatch')
    sdk=sdk_path(previous);contract_paths=[sdk/'contract.json',*sorted((sdk/'schemas').glob('*.json'))]
    contract_hash=canonical({p.relative_to(sdk).as_posix():sha(p) for p in contract_paths})
    results=[];source_parts=[]
    for case in cases:
        cid=case['id'];request_path=previous/'requests'/(cid+'.json');request=load(request_path);mission=request['mission'];folder=previous/'runs'/cid
        completed=load(folder/'RUN_COMPLETED.json');parts=load(folder/'windows_manifest.json');windows_sha=sha(folder/'windows.csv')
        if request['schema_version']!='1.1.0' or request['module']!='orbit' or request['operation']!='analyze':raise ValueError('Historical request interface mismatch')
        if request['run_id']!='proposal-'+cid or completed['case_id']!=cid:raise ValueError('Historical research case/actualrun_id mismatch')
        if not mission['epoch_utc'].startswith('2025-') or mission['duration_s']!=444*86400.:raise ValueError('Historical444day source horizon mismatch')
        if sha(request_path)!=case['request_sha256'] or completed['request_sha256']!=case['request_sha256'] or canonical(mission)!=case['mission_sha256']:
            raise ValueError('Historical request/mission hashes mismatch')
        if case['contract_sha256']!=contract_hash or completed['definitions_sha256']!=definitions_sha:raise ValueError('Historical contract/definitions mismatch')
        if completed['windows_sha256']!=windows_sha or parts['sha256']!=windows_sha or sha(folder/'statistics.json')!=completed['statistics_sha256']:
            raise ValueError('Historical window/summary fingerprint mismatch')
        if parts['parts']!=len(parts['part_hashes']):raise ValueError('Historical part manifest count mismatch')
        count=0;min_start=None;max_end=None;sids={s['satellite_id'] for s in mission['satellites']};fids={s['facility_id'] for s in mission['facilities']}
        with (folder/'windows.csv').open(encoding='utf-8',newline='') as stream:
            for row in csv.DictReader(stream):
                a,b=float(row['start_s']),float(row['end_s'])
                if not math.isfinite(a+b) or not 0<=a<b<=mission['duration_s'] or row['satellite_id'] not in sids or row['facility_id'] not in fids:raise ValueError('Historical windows outside actual request scope')
                count+=1;min_start=a if min_start is None else min(min_start,a);max_end=b if max_end is None else max(max_end,b)
        if count!=completed['windows'] or count!=parts['rows']:raise ValueError('Historical window row count mismatch')
        verified=0;part_bytes=0
        if verify_parts:
            for name,digest in parts['part_hashes'].items():
                if not re.fullmatch(r'[A-Za-z0-9_.-]+\.csv',name):raise ValueError('Unsafe source part name')
                path=folder/'parts'/name
                if sha(path)!=digest:raise ValueError('Original part changed: '+str(path))
                verified+=1;part_bytes+=path.stat().st_size
        source_parts.append({'case_id':cid,'source_parts_declared':parts['parts'],'source_part_files_verified':verified,'source_part_bytes_verified':part_bytes,
                             'status':'all_source_part_hashes_matched' if verify_parts else 'not_run_source_parts_not_requested',
                             'part_payloads_copied':False,'manifest_source_sha256':sha(folder/'windows_manifest.json')})
        results.append({'case_id':cid,'source_run_id':request['run_id'],'schema_version':'1.1.0','epoch_utc':mission['epoch_utc'],
            'duration_s':mission['duration_s'],'windows':count,'window_start_min_s':min_start,'window_end_max_s':max_end,
            'request_sha256':case['request_sha256'],'mission_sha256':case['mission_sha256'],'contract_sha256':contract_hash,'definitions_sha256':definitions_sha,
            'windows_sha256':windows_sha,'statistics_sha256':completed['statistics_sha256'],'physical_key':case['physical_key']})
    return results,source_parts

def snapshot(root,previous,verify_parts=False):
    root=root_path(root);previous=Path(previous).resolve();destination=root/PREFIX
    if previous.name!=OLD_NAME or previous==root or destination.resolve().is_relative_to(previous):raise ValueError('Explicit readonly predecessor root required')
    manifest_path=destination/'PORTABLE_PREDECESSOR_INPUTS.json'
    if manifest_path.exists():return verify_snapshot(root)
    plan,cases,inventory=source_files(previous);validated,part_proofs=validate_cases(previous,plan,cases,verify_parts)
    original_return={r['path']:r for r in load(previous/'control/BASELINE_RUNS_RETURN_MANIFEST.json')['files']}
    files=[];aliases={}
    for item in inventory:
        relative=item['source_relative'];target=root/PREFIX/item['destination_relative'];digest,size=copy_exact(root,previous/relative,target)
        if relative in original_return and (digest!=original_return[relative]['sha256'] or size!=original_return[relative]['size_bytes']):raise ValueError('Historical returned input anchor mismatch')
        newrelative=target.relative_to(root).as_posix();entry={'path':newrelative,'sha256':digest,'size_bytes':size,'roles':item['roles'],'source_relative':relative}
        sdk_relative=relative.split('_interface/',1)[1] if '_interface/' in relative else None
        server_relative='orbit/_interface/'+sdk_relative if sdk_relative is not None else relative
        pc_relative='work/orbit/_interface/'+sdk_relative if sdk_relative is not None else relative
        source_paths={str(previous/relative),OLD_SERVER+'/'+server_relative,ntpath.join(OLD_PC,*pc_relative.split('/'))}
        pc=ntpath.join(OLD_PC,*pc_relative.split('/'));source_paths.update({pc.replace('\\','/'),'/'+pc.replace('\\','/')})
        entry['historical_absolute_paths']=sorted(source_paths);files.append(entry)
        for historical in source_paths:
            if historical in aliases and aliases[historical]['sha256']!=digest:raise ValueError('Historical alias collision')
            aliases[historical]={'path':newrelative,'sha256':digest,'roles':item['roles']}
    part_path=destination/'SOURCE_PART_VERIFICATION.json'
    save_new(root,part_path,{'kind':'readonly_source_byte_verification_not_science','verified_at_utc':now(),'source_root':str(previous),'cases':part_proofs,
                             'no_source_parts_reassembled_or_model_executed':True})
    manifest={'portable_input_schema_version':'1.0','status':'verified_immutable_historical_input_copy','created_at_utc':now(),
        'historical_case_count':8,'historical_year':2025,'historical_duration_days':444,'source_roots':[OLD_SERVER,OLD_PC],
        'cases':validated,'files':sorted(files,key=lambda r:r['path']),'aliases':dict(sorted(aliases.items())),
        'derived_copy_checks':[{'path':part_path.relative_to(root).as_posix(),'sha256':sha(part_path),'role':'source_split_hash_verification_only'}],
        'copier_source_sha256':sha(Path(__file__)),'no_new_science_execution':True,'historical_configs_rewritten':False,
        'copied_original_bytes':sum(r['size_bytes'] for r in files),'original_file_count':len(files),
        'excluded':['All state/frame.npy arrays and runtimes/virtualenvs.','Duplicate splitCSVpayloads; their original part manifests andserver verification are retained.',
                    'DailyCSVpayloads can be regenerated from the fully copied raw windows; original statistics are copiedexactly.',
                    'PC-only final delivery metadata absent on the readonlyserver is not fabricated oruploaded into theoldroot.',
                    'The exact historicalRUN_PLAN includes273cases; only its8baseline inputs are portable here. Othercase aliases are not invented.']}
    save_new(root,manifest_path,manifest)
    companion=manifest_path.with_suffix('.sha256')
    with safe(root,companion).open('x',encoding='utf-8') as stream:stream.write(sha(manifest_path)+'  '+manifest_path.name+'\n')
    return verify_snapshot(root)

def verify_snapshot(root):
    root=root_path(root);path=root/PREFIX/'PORTABLE_PREDECESSOR_INPUTS.json'
    if sha(path)!=path.with_suffix('.sha256').read_text().split()[0]:raise ValueError('Immutable portable manifest SHA mismatch')
    manifest=load(path)
    for item in manifest['files']+manifest['derived_copy_checks']:
        target=safe(root,root/item['path'])
        if not target.is_relative_to(root/PREFIX) or sha(target)!=item['sha256']:raise ValueError('Portable input bytes mismatch')
    indexed={item['path']:item for item in manifest['files']}
    for alias,item in manifest['aliases'].items():
        if item['path'] not in indexed or item['sha256']!=indexed[item['path']]['sha256']:raise ValueError('Alias has no matching copied original artifact')
    return {'status':'passed_copy_verification_only','original_file_count':manifest['original_file_count'],'copied_original_bytes':manifest['copied_original_bytes'],
            'cases':len(manifest['cases']),'portable_manifest_sha256':sha(path),'no_new_science_execution':True}

def resolve_alias(root,historical_absolute_path,expected_sha256=None):
    root=root_path(root);path=root/PREFIX/'PORTABLE_PREDECESSOR_INPUTS.json'
    if sha(path)!=path.with_suffix('.sha256').read_text().split()[0]:raise ValueError('Immutable portable manifest SHA mismatch')
    manifest=load(path)
    item=manifest['aliases'].get(str(historical_absolute_path))
    if item is None:raise KeyError('Historical path not in portable8baseline snapshot')
    if expected_sha256 is not None and item['sha256']!=expected_sha256:raise ValueError('Alias expected source hash mismatch')
    target=safe(root,root/item['path'])
    indexed={entry['path']:entry['sha256'] for entry in manifest['files']}
    if not target.is_relative_to(root/PREFIX) or indexed.get(item['path'])!=item['sha256']:raise ValueError('Alias target not in immutable snapshot')
    if sha(target)!=item['sha256']:raise ValueError('Portable alias bytes changed')
    return target

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True);parser.add_argument('--previous-root')
    parser.add_argument('--verify-only',action='store_true');parser.add_argument('--verify-source-parts',action='store_true');args=parser.parse_args()
    if args.verify_only:result=verify_snapshot(args.root)
    elif args.previous_root:result=snapshot(args.root,args.previous_root,args.verify_source_parts)
    else:parser.error('--previous-root or--verify-only required')
    print(json.dumps(result))
