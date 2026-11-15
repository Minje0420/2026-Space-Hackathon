"""New-study case execution over exact frozen dynamics and access helpers."""
import os
for _name in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS']:os.environ[_name]='1'
from pathlib import Path
from datetime import datetime,timezone
from calendar import monthrange
from copy import deepcopy
import json,sys,re
import numpy as np

ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT));sys.path.insert(0,str(ORBIT/'tools'))
from proposal_engine import (sha,write_json,write_csv,read_windows,propagate_cache_job,finish_physical_metadata,
    build_frame_cache,access_job,assemble_case,HermiteTrajectory,frame_interpolators)
from proposal_check import make_request,run_pool
from proposal_metrics import analyze_period
from constellation_metrics import analyze_constellation
from _interface.validation import canonical_hash,contract_hash,load_json
from _interface.runtime import load_inputs

DAY=86400.

def frozen(root):
    path=root/'control/CONSTELLATION_DEFINITIONS.json'
    if sha(path)!=(path.with_suffix('.sha256')).read_text().split()[0]:raise RuntimeError('New definitions changed')
    old=root/'control/DEFINITIONS.json'
    if sha(old)!=(old.with_suffix('.sha256')).read_text().split()[0]:raise RuntimeError('Previous physics definitions changed')
    initial=load_json(root/'control/INITIAL_COPY_MANIFEST.json')['source_files']
    required={'research_sites/N8_sites.json','research_sites/SITES_FROZEN.json'}
    for item in initial:
        name=item['path']
        if name in required or name.startswith('research_sites/K68_origin_'):
            if sha(root/name)!=item['sha256']:raise RuntimeError('Frozen sites changed: '+name)
        if name.startswith('work/orbit/') and ('/src/' in name or '/_interface/' in name or name.endswith('/proposal_engine.py') or name.endswith('/proposal_quality.py')):
            relative=name.removeprefix('work/orbit/')
            if sha(ORBIT/relative)!=item['sha256']:raise RuntimeError('Frozen model/interface changed: '+relative)
    return load_json(path)

def source_sites(root):
    sets={p.stem:load_json(p)['sites'] for p in sorted((root/'research_sites').glob('K68_origin_*.json'))}
    sets['N8_sites']=load_json(root/'research_sites/N8_sites.json')['sites']
    sites={s['facility_id']:s for rows in sets.values() for s in rows}
    return sets,sites

def make_case(root,spec,year=2025):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+',spec['case_id']) or '..' in spec['case_id']:raise ValueError('Unsafe case identity')
    frozen(root);sets,sites=source_sites(root)
    primary=list(sites.values()) if spec.get('all_site_views') else sets['K68_origin_lat0.0_lon0.0']+sets['N8_sites']
    days=366 if year==2024 else 365;duration=days+79
    architecture=deepcopy(spec['architecture'])
    request=make_request(root,architecture,spec['case_id'],duration,primary,
        perturb=deepcopy(spec.get('perturbation',{})),epoch=f'{year}-01-01T00:00:00Z')
    request['run_id']='constellation-'+spec['case_id']
    request['mission']['mission_id']='constellation-'+spec['case_id']
    overrides=spec.get('per_satellite_overrides',[])
    for index,values in enumerate(overrides):
        if index>=len(request['mission']['satellites']):
            sat=deepcopy(request['mission']['satellites'][0]);sat['satellite_id']=f'sat-{chr(65+index)}';request['mission']['satellites'].append(sat)
        request['mission']['satellites'][index].update(values)
    mission=request['mission'];satellites=mission['satellites'];kind=spec['candidate_class']
    allowed={'A','B','C_future','A_original','SSO_reference','historical_reference_outside_search','650_reference','B_reference'}
    if kind not in allowed:raise ValueError('Explicit candidate/reference class required')
    if mission['constraints']['off_nadir_max_deg']!=30. or mission['constraints']['min_sun_elevation_deg']!=30.:raise ValueError('Headline access conditions cannot be relaxed')
    if any(s['mass_kg']!=50 for s in satellites):raise ValueError('Satellite mass must remain50kg')
    if kind in {'A','A_original','B'}:
        if len(satellites)!=3 or len({s['inclination_deg'] for s in satellites})!=1:raise ValueError('A/B must retain3satellites withcommoninclination')
        if kind in {'A','A_original'} and any(s['altitude_m']!=500000. or s['inclination_deg']!=40. for s in satellites):raise ValueError('ClassA must retain500km/40deg')
        if kind=='B' and any(not 450000.<=s['altitude_m']<=550000. or not 37.<=s['inclination_deg']<=42. for s in satellites):raise ValueError('ClassB outside allowed envelope')
    load_inputs(request,root/'requests'/(spec['case_id']+'.json'))
    key=canonical_hash({'epoch':request['mission']['epoch_utc'],'satellites':request['mission']['satellites'],
        'force':'j2','numerics':[1e-10,1e-5,120.]})[:24]
    folder=root/'cases'/spec['case_id']
    return dict(spec,year=year,annual_days=days,duration_days=duration,request=request,
        physical_key=key,folder=str(folder),request_path=str(root/'requests'/(spec['case_id']+'.json')))

def checked_write_root(root,path):
    path=Path(path).resolve()
    if not path.is_relative_to(root.resolve()):raise RuntimeError('Refusing write outside new study root: '+str(path))
    return path

def readonly_previous_cache(previous,case):
    if not previous or case['year']!=2025:return None
    folder=Path(previous)/'cache/trajectories'/case['physical_key']
    if not (folder/'metadata.json').is_file():return None
    meta=load_json(folder/'metadata.json')
    if meta['epoch_utc']!=case['request']['mission']['epoch_utc'] or meta['duration_s']<case['duration_days']*DAY:return None
    if meta['satellites']!=[s['satellite_id'] for s in case['request']['mission']['satellites']]:return None
    # Actual array hashes are checked once by the batch planner before reuse.
    for part in meta['parts']:
        if sha(folder/(part['satellite_id']+'.npy'))!=part['state_sha256']:raise RuntimeError('Corrupt predecessor cache')
    return folder

def write_study_csv(path,rows):
    rows=list(rows)
    keys=list(dict.fromkeys(k for row in rows for k in row)) if rows else ['source_run_id','candidate_class']
    converted=[{k:(json.dumps(v,ensure_ascii=False,sort_keys=True) if isinstance(v,(list,dict)) else v) for k,v in row.items()} for row in rows]
    write_csv(path,converted,keys)

def summarize_case(root,case,windows,trajectory_folder,frame_folder):
    sets,byid=source_sites(root);request=case['request'];folder=Path(case['folder']);year=case['year'];days=case['annual_days']
    certificate=root/'control'/f'FIRST_KST_9H_{year}.json'
    if not certificate.is_file():raise RuntimeError('Missing independently verified first9h certificate')
    proof=load_json(certificate)
    valid=proof.get('no_access_possible_by_illumination')
    if proof.get('year')==year and proof.get('status')=='passed':
        valid=(proof.get('continuous_upper_bound_max_deg',90.)<30. and all(s.get('no_sun_ge_30') for s in proof.get('sites',[])))
    if not valid:raise RuntimeError('First9h illumination proof failed')
    summary={'case_id':case['case_id'],'candidate_class':case['candidate_class'],'year':year,
        'satellite_count':len(request['mission']['satellites']),'sites':{}}
    for name in (list(sets) if case.get('all_site_views') else ['K68_origin_lat0.0_lon0.0','N8_sites']):
        facilities=sets[name];view=folder/name
        result=analyze_constellation(windows,facilities,request['mission']['epoch_utc'],0.,days*DAY,
            calendar_year=year,available_end_s=case['duration_days']*DAY,run_id=request['run_id'],site_set=name,
            candidate_class=case['candidate_class'],known_no_access_intervals=[(-32400.,0.)])
        for kind,key in [('passes','pass_rows'),('visits','visit_rows'),('daily','daily_rows'),('latency','latency_rows')]:
            write_study_csv(view/(kind+'.csv'),result[key])
        write_json(view/'constellation_statistics.json',result['statistics'])
        write_json(view/'output_scopes.json',{'case_id':case['case_id'],'candidate_class':case['candidate_class'],
            'windows_source_duration_days':case['duration_days'],'passes_visits_CSV':'Only passes/visits STARTING in the annual period and selectedKST year; not a full lookahead pass catalog.',
            'daily_CSV':'Separateyear/month andtier/kind fields; never sum duplicateyear+monthly views.',
            'latency_arrivals':'FullKST calendar year/month; source windows extend beyondyear. Rebuildfull-horizonpass/P groups from windows for futurecloudlatency.',
            'source_request':str(Path(case['request_path']).relative_to(root)),'source_request_sha256':sha(case['request_path']),
            'known_no_access_certificate_sha256':sha(certificate)})
        point={};periods=[('year',0.,days*DAY,year,days)]
        epoch=datetime(year,1,1,tzinfo=timezone.utc)
        for month,day,label in [(3,21,'spring'),(6,21,'summer')]:
            start=(datetime(year,month,day,tzinfo=timezone.utc)-epoch).total_seconds();periods.append((label,start,start+90*DAY,None,90))
        from datetime import timedelta
        kst=timezone(timedelta(hours=9))
        for month in range(1,13):
            start=(datetime(year,month,1,tzinfo=kst).astimezone(timezone.utc)-epoch).total_seconds()
            stop=(datetime(year+1,1,1,tzinfo=kst) if month==12 else datetime(year,month+1,1,tzinfo=kst))
            end=(stop.astimezone(timezone.utc)-epoch).total_seconds()
            periods.append((f'm_{month:02d}',start,end,None,monthrange(year,month)[1]))
        for label,start,end,calendar,denom in periods:
            value=analyze_period(windows,facilities,request['mission']['epoch_utc'],start,end,
                local_calendar_year=calendar,denominator_days=denom,available_end_s=case['duration_days']*DAY)
            daily=value.pop('daily_rows');write_study_csv(view/('point_daily_'+label+'.csv'),[
                dict(row,candidate_class=case['candidate_class'],case_id=case['case_id']) for row in daily])
            point[label]=value
        write_json(view/'point_statistics.json',point)
        summary['sites'][name]={'constellation':result['statistics'],'point':point}
    write_json(folder/'summary.json',summary)
    cache_metadata=load_json(Path(trajectory_folder)/'metadata.json')
    write_json(folder/'GEOMETRY_COMPLETED.json',{'case_id':case['case_id'],'run_id':request['run_id'],'candidate_class':case['candidate_class'],
        'request_sha256':sha(case['request_path']),'mission_sha256':canonical_hash(request['mission']),
        'contract_sha256':contract_hash(),'windows_sha256':sha(folder/'windows.csv'),'summary_sha256':sha(folder/'summary.json'),
        'definitions_sha256':sha(root/'control/CONSTELLATION_DEFINITIONS.json'),'physics_cache':str(trajectory_folder),
        'cache_metadata_sha256':sha(Path(trajectory_folder)/'metadata.json'),
        'state_array_sha256':{p['satellite_id']:p['state_sha256'] for p in cache_metadata['parts']},
        'cache_origin':'new_study' if Path(trajectory_folder).resolve().is_relative_to(root.resolve()) else 'read_only_predecessor',
        'source_hashes':{name:sha(ORBIT/'tools'/name) for name in ['constellation_case_engine.py','constellation_metrics.py','proposal_engine.py','proposal_metrics.py']},
        'window_computation':'New access calculation; reused states are explicitly identified, never relabelled as fresh propagation.',
        'frame_cache':str(frame_folder),'status':'geometry_completed_quality_and_physical_guards_pending'})
    return summary

def execute_batch(root,specifications,*,workers=64,previous_root=None,year=2025):
    root=Path(root).resolve();frozen(root);cases=[make_case(root,s,year) for s in specifications]
    if not cases:raise ValueError('At least one case required')
    for case in cases:
        checked_write_root(root,case['folder']);checked_write_root(root,case['request_path'])
        request_path=Path(case['request_path'])
        if request_path.exists() and load_json(request_path)!=case['request']:raise RuntimeError('Existing request differs')
        if not request_path.exists():write_json(request_path,case['request'])
        metadata={k:v for k,v in case.items() if k!='request'};sidecar=Path(case['folder'])/'case.json'
        if sidecar.exists() and load_json(sidecar)!=metadata:raise RuntimeError('Existing case metadata differs')
        if not sidecar.exists():write_json(sidecar,metadata)
    frame=root/'cache'/f'frames_{year}_extended'
    build_frame_cache(checked_write_root(root,frame),f'{year}-01-01T00:00:00Z',cases[0]['duration_days']*DAY)
    physical={};jobs=[]
    for case in cases:
        key=case['physical_key']
        if key in physical:continue
        inherited=readonly_previous_cache(previous_root,case)
        folder=inherited or checked_write_root(root,root/'cache/trajectories'/key)
        physical[key]={'folder':folder,'request':case['request'],'read_only_predecessor':inherited is not None}
        if inherited is None:
            jobs.extend({'folder':str(folder),'satellite_id':sat['satellite_id'],'request':case['request']} for sat in case['request']['mission']['satellites'])
    run_pool(root,'constellation_propagation',propagate_cache_job,jobs,workers)
    for item in physical.values():
        if not item['read_only_predecessor'] and not (item['folder']/'metadata.json').exists():finish_physical_metadata(item['folder'],item['request'])
    access_jobs=[];paths={}
    for case in cases:
        folder=Path(case['folder']);paths[case['case_id']]=[]
        if (folder/'GEOMETRY_COMPLETED.json').exists():continue
        facilities=case['request']['mission']['facilities']
        for sat in case['request']['mission']['satellites']:
            for block,start in enumerate(np.arange(0.,case['duration_days']*DAY,30*DAY)):
                for batch,offset in enumerate(range(0,len(facilities),8)):
                    target=folder/'parts'/f"{sat['satellite_id']}_{block:02d}_{batch:02d}.csv";paths[case['case_id']].append(target)
                    access_jobs.append({'output':str(target),'request':case['request'],'start_s':float(start),
                        'end_s':min(case['duration_days']*DAY,float(start)+30*DAY),'facilities':facilities[offset:offset+8],
                        'satellite_id':sat['satellite_id'],'trajectory_folder':str(physical[case['physical_key']]['folder']),'frame_folder':str(frame)})
    run_pool(root,'constellation_access',access_job,access_jobs,workers)
    results=[]
    for case in cases:
        folder=Path(case['folder'])
        if (folder/'GEOMETRY_COMPLETED.json').exists():
            saved=load_json(folder/'GEOMETRY_COMPLETED.json')
            if saved['request_sha256']!=sha(case['request_path']) or saved['windows_sha256']!=sha(folder/'windows.csv') or saved['summary_sha256']!=sha(folder/'summary.json'):raise RuntimeError('Corrupt completed geometry')
            for name,digest in saved.get('source_hashes',{}).items():
                if sha(ORBIT/'tools'/name)!=digest:raise RuntimeError('Geometry implementation changed; use a fresh case')
            summary=load_json(folder/'summary.json')
        else:
            windows=assemble_case(folder,paths[case['case_id']])
            summary=summarize_case(root,case,windows,physical[case['physical_key']]['folder'],frame)
        results.append({'case':{k:v for k,v in case.items() if k!='request'},'summary':summary,
            'trajectory_folder':str(physical[case['physical_key']]['folder']),'frame_folder':str(frame)})
    return results
