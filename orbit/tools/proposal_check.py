"""Reproducible full-scope proposal experiment in an isolated server work tree."""
import os
for name in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS']:
    os.environ[name]='1'
from pathlib import Path
from datetime import datetime,timezone,timedelta
from concurrent.futures import ProcessPoolExecutor,as_completed
from copy import deepcopy
from functools import lru_cache
import argparse
import json
import math
import sys
import time

import erfa
import numpy as np

ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT));sys.path.insert(0,str(ORBIT/'tools'))
from proposal_engine import (sha,write_json,write_csv,read_windows,physical_key,propagate_cache_job,
                             finish_physical_metadata,build_frame_cache,frame_interpolators,HermiteTrajectory,
                             access_job,assemble_case,Geometry,fast_windows,StudyPropagator)
from proposal_metrics import analyze_period,simulate_clouds
from proposal_quality import quality_rows,overhead_pass_derivation
from src.dynamics import sso_inclination_deg
from src.frames import FrameContext
from src.model import AccessAnalysis
from _interface.validation import load_json,canonical_hash,contract_hash
from _interface.runtime import load_inputs

DAY=86400.
UTC=timezone.utc
EPOCH='2025-01-01T00:00:00Z'


def definitions(root):
    path=root/'control/DEFINITIONS.json'
    expected=(root/'control/DEFINITIONS.sha256').read_text().split()[0]
    if sha(path)!=expected:raise RuntimeError('Frozen definitions changed')
    return load_json(path)


def progress(root,stage,**details):
    write_json(root/'control/PROGRESS.json',dict(stage=stage,pid=os.getpid(),utc=datetime.now(UTC).isoformat(),**details))
    print(json.dumps(dict(stage=stage,**details),ensure_ascii=False),flush=True)


def get_sites(root):
    paths=sorted((root/'research_sites').glob('K68_origin_*.json'))+[root/'research_sites/N8_sites.json']
    sets={};byid={}
    for path in paths:
        data=load_json(path);sites=data['sites']
        sets[path.stem]=sites
        for site in sites:byid[site['facility_id']]=site
    return sets,byid


@lru_cache(maxsize=64)
def sso_planes(epoch,altitude,ltan,same):
    context=FrameContext(epoch);tt=context.epoch.tt
    matrix=erfa.pmat06(tt.jd1,tt.jd2)
    sun=matrix@context.sun_gcrs(0.)
    sun_ra=float(np.rad2deg(np.arctan2(sun[1],sun[0]))%360)
    inc=sso_inclination_deg(altitude);answer=[]
    for i in range(3):
        node=(sun_ra+15*(ltan-12)+(0 if same else 120*i))%360
        ii,rr=np.deg2rad([inc,node]);normal=matrix.T@np.array([np.sin(ii)*np.sin(rr),-np.sin(ii)*np.cos(rr),np.cos(ii)])
        answer.append((float(np.rad2deg(np.arccos(normal[2]))),float(np.rad2deg(np.arctan2(normal[0],-normal[1]))%360)))
    return answer


def make_request(root,architecture,label,days,facilities,perturb=None,epoch=EPOCH):
    perturb=perturb or {};mission=deepcopy(load_json(root/'mission_original_readonly.json'))
    # Site provenance remains in the frozen source files and run plan; the
    # unmodified common mission schema permits only these facility fields.
    contract_facilities=[{k:f[k] for k in ['facility_id','name','latitude_deg','longitude_deg','altitude_m']} for f in facilities]
    mission.update(mission_id='proposal-'+label,epoch_utc=epoch,duration_s=days*DAY,facilities=contract_facilities)
    altitude=float(perturb.get('altitude_m',architecture.get('altitude_m',500000.)))
    if 'sso' in architecture:
        planes=sso_planes(epoch,altitude,architecture['ltan_hours'],architecture['sso']=='same_plane')
    else:
        inc=float(perturb.get('inclination_deg',architecture['inclination_deg']))
        planes=[(inc,float(r)) for r in architecture['raan_deg']]
    offsets=perturb.get('phase_offsets_deg',[0.,0.,0.]);node_errors=perturb.get('node_errors_deg',[0.,0.,0.])
    for i,sat in enumerate(mission['satellites']):
        sat.update(altitude_m=altitude,inclination_deg=planes[i][0],raan_deg=(planes[i][1]+perturb.get('raan_offset_deg',0)+node_errors[i])%360,
                   argument_of_latitude_deg=(architecture['u_deg'][i]+offsets[i])%360)
    mission['constraints']['off_nadir_max_deg']=float(perturb.get('off_nadir_max_deg',30.))
    mission['constraints']['min_sun_elevation_deg']=float(perturb.get('min_sun_elevation_deg',30.))
    mission['assumptions'].update({'proposal_check':'Original .8deg/s and80s are descriptive, never access filters; tiers reported side by side.',
                                   'facilities':'K68 reconstructed synthetic land-grid; N8 approximate public locations, not a facility inventory.',
                                   'clear_sky':'Assumption, not weather observations.'})
    request={'schema_version':'1.1.0','run_id':'proposal-'+label,'module':'orbit','operation':'analyze','mission':mission,
             'parameters':{'force_model':'j2','rtol':1e-10,'atol':1e-5,'max_step_s':120.,'event_step_s':60.,
                           'event_tolerance_s':.001,'frame_interpolation_step_s':60.,'ephemeris_step_s':5.,'cloud_fraction':0.},'inputs':{}}
    load_inputs(request,root/'requests'/(label+'.json'))
    return request


def build_plan(root):
    defs=definitions(root);sets,byid=get_sites(root);all_sites=list(byid.values())
    base=sets['K68_origin_lat0.0_lon0.0'];n8=sets['N8_sites'];primary=base+n8
    cases=[];architectures=defs['architectures']
    for architecture in architectures:
        label='baseline__'+architecture['id']
        request=make_request(root,architecture,label,444,all_sites)
        cases.append({'id':label,'stage':'AB','architecture':architecture['id'],'group':'baseline','request':request,'sites':list(byid),'days':444})
    variations=[]
    for i,phases in enumerate(defs['sensitivity']['phase_offsets_deg']):variations.append((f'phase_{i+1:02d}','phase',{'phase_offsets_deg':phases}))
    for value in defs['sensitivity']['raan_common_offsets_deg']:variations.append((f'node_{value:g}','node',{'raan_offset_deg':value}))
    for value in defs['sensitivity']['altitudes_m']:variations.append((f'alt_{value/1000:g}','altitude',{'altitude_m':value}))
    for value in defs['sensitivity']['inclinations_deg']:variations.append((f'inc_{value:g}','inclination',{'inclination_deg':value}))
    for nodes in defs['sensitivity']['unequal_raan_deg']:
        variations.append(('spacing_'+'_'.join(f'{v:g}' for v in nodes),'spacing',{'node_errors_deg':[nodes[i]-[0,120,240][i] for i in range(3)]}))
    for off,sun in defs['sensitivity']['angle_pairs_deg']:variations.append((f'angles_{off:g}_{sun:g}','angles',{'off_nadir_max_deg':off,'min_sun_elevation_deg':sun}))
    paired=[a for a in architectures if a['id']=='inc40' or a['id'].startswith('sso_')]
    for variation,group,perturb in variations:
        for architecture in paired:
            label=variation+'__'+architecture['id'];request=make_request(root,architecture,label,365,primary,perturb)
            cases.append({'id':label,'stage':'D','architecture':architecture['id'],'group':group,'variation':variation,'perturbation':perturb,
                          'request':request,'sites':[s['facility_id'] for s in primary],'days':365})
    # Choose the longest required cache for identical initial physics. This is
    # an upfront deterministic reuse rule, not an alteration after results.
    physical={}
    for case in cases:
        request=case['request'];key=canonical_hash({'epoch':request['mission']['epoch_utc'],'satellites':request['mission']['satellites'],
                                                 'force':'j2','numerics':[1e-10,1e-5,120.]})[:24]
        if key not in physical or physical[key]['mission']['duration_s']<request['mission']['duration_s']:physical[key]=deepcopy(request)
        case['physical_key']=key
    reqdir=root/'requests';reqdir.mkdir(exist_ok=True)
    saved=[]
    for case in cases:
        request=case.pop('request');path=reqdir/(case['id']+'.json');write_json(path,request)
        case['request_path']=str(path);case['request_sha256']=sha(path);case['mission_sha256']=canonical_hash(request['mission']);case['contract_sha256']=contract_hash()
        saved.append(case)
    phy=[]
    for key,request in physical.items():
        folder=root/'cache/trajectories'/key
        phy.append({'key':key,'folder':str(folder),'request':request})
    plan={'created_at_utc':datetime.now(UTC).isoformat(),'definitions_sha256':sha(root/'control/DEFINITIONS.json'),
          'cases':saved,'physical_cases':phy,'site_sets':{k:[s['facility_id'] for s in v] for k,v in sets.items()},
          'sites':byid,'case_count':len(saved),'physical_case_count':len(phy),'workers':os.cpu_count() or 1,
          'reuse':'One longest continuous physical cache per identical initial state; each access case keeps its own constraints and declared output interval.'}
    write_json(root/'control/RUN_PLAN.json',plan);return plan


def run_pool(root,stage,function,jobs,workers):
    if not jobs:return []
    completed=[];begin=time.monotonic()
    with ProcessPoolExecutor(max_workers=workers) as executor:
        futures=[executor.submit(function,job) for job in jobs]
        for i,future in enumerate(as_completed(futures),1):
            completed.append(future.result())
            if i==1 or i%100==0 or i==len(jobs):progress(root,stage,completed=i,total=len(jobs),elapsed_s=time.monotonic()-begin,workers=workers)
    return completed


def anchors(root,workers):
    definitions(root);folder=root/'regression';folder.mkdir(exist_ok=True)
    receipts=[]
    for days,facilities in [(90,[{'facility_id':f'syn{lat}','name':'Synthetic anchor','latitude_deg':float(lat),'longitude_deg':127.,'altitude_m':0.} for lat in [20,36,40,50,70]]),
                            (1,[{'facility_id':'anchor36','name':'Synthetic anchor','latitude_deg':36.,'longitude_deg':127.,'altitude_m':0.},
                                {'facility_id':'anchor365','name':'Synthetic anchor','latitude_deg':36.5,'longitude_deg':128.,'altitude_m':0.}])]:
        arch={'id':'anchor','altitude_m':500000.,'inclination_deg':40.,'raan_deg':[0.,120.,240.],'u_deg':[0.,0.,0.]}
        request=make_request(root,arch,f'anchor_{days}d',days,facilities,epoch='2025-06-21T00:00:00Z')
        write_json(folder/f'anchor_{days}d_request.json',request)
        progress(root,'anchor_original',days=days)
        original=AccessAnalysis(request).windows();write_csv(folder/f'anchor_{days}d_original_windows.csv',original)
        physical=folder/f'trajectory_{days}d';jobs=[{'folder':str(physical),'satellite_id':s['satellite_id'],'request':request} for s in request['mission']['satellites']]
        run_pool(root,'anchor_propagation',propagate_cache_job,jobs,min(workers,3));finish_physical_metadata(physical,request)
        frames=folder/f'frames_{days}d';build_frame_cache(frames,request['mission']['epoch_utc'],days*DAY)
        parts=[];jobs=[]
        for sat in request['mission']['satellites']:
            for start in np.arange(0.,days*DAY,30*DAY):
                path=folder/f'parts_{days}d'/(sat['satellite_id']+f'_{int(start):09d}.csv');parts.append(path)
                jobs.append({'output':str(path),'request':request,'start_s':float(start),'end_s':min(days*DAY,float(start)+30*DAY),
                             'facilities':facilities,'satellite_id':sat['satellite_id'],'trajectory_folder':str(physical),'frame_folder':str(frames)})
        run_pool(root,'anchor_access',access_job,jobs,min(workers,len(jobs)))
        fast=assemble_case(folder/f'fast_{days}d',parts)
        def grouped(rows):
            answer={}
            for w in rows:answer.setdefault((w['satellite_id'],w['facility_id']),[]).append(w)
            for key in answer:answer[key].sort(key=lambda x:x['start_s'])
            return answer
        a,b=grouped(original),grouped(fast)
        exact=set(a)==set(b) and all(len(a[k])==len(b[k]) for k in a)
        difference=max([abs(x[f]-y[f]) for k in a for x,y in zip(a[k],b.get(k,[])) for f in ['start_s','end_s']],default=0.)
        if not exact or difference>.01:raise RuntimeError(f'Anchor {days}d failed: counts={exact}, edge={difference}')
        result={'days':days,'satellite_windows':len(fast),'counts_match':exact,'boundary_max_s':difference}
        if days==90:
            stats=analyze_period(fast,facilities,request['mission']['epoch_utc'],0.,days*DAY)
            counts={r['facility_id']:r for r in stats['per_site']}
            for site,expected in [('syn20',66),('syn36',168),('syn40',198)]:
                if counts[site]['u_count']!=expected:raise RuntimeError('Anchor count mismatch '+site)
            eighty={f['facility_id']:sum(w['end_s']-w['start_s']>=80 for w in fast if w['facility_id']==f['facility_id']) for f in facilities}
            lengths=[w['end_s']-w['start_s'] for w in fast]
            if len(fast)!=432 or eighty['syn36']!=58 or eighty['syn40']!=122:raise RuntimeError('Anchor total/dwell mismatch')
            result.update(counts={k:v['u_count'] for k,v in counts.items()},same_satellite_80s=eighty,
                          mean_dwell_s=float(np.mean(lengths)),max_dwell_s=max(lengths))
        else:
            trajectory=HermiteTrajectory(physical);rotation,_=frame_interpolators(frames)
            quality=quality_rows(fast,request,trajectory.state,rotation)
            write_csv(folder/'anchor_quality.csv',quality,list(quality[0]))
            actual_dwell=sorted(x['dwell_s'] for x in quality);expected_dwell=sorted([75.504,79.855,77.575,85.402])
            actual_los=sorted(x['peak_los_rate_safety_deg_s'] for x in quality);expected_los=sorted([.9100,.9239,.9287,.9574])
            actual_body=sorted(x['peak_fixed_north_body_rate_deg_s'] for x in quality)
            passed=(len(quality)==4 and max(abs(a-b) for a,b in zip(actual_dwell,expected_dwell))<.01
                    and max(abs(a-b)/b for a,b in zip(actual_los,expected_los))<.01
                    and abs(actual_body[0]-1.134)/1.134<.01 and abs(actual_body[-1]-1.346)/1.346<.01)
            if not passed:raise RuntimeError('One-day rate/dwell anchor failed')
            result.update(dwell_s=actual_dwell,los_rate_times_1_15=actual_los,fixed_north_body_rate_raw=actual_body)
        receipts.append(result);write_json(folder/'anchors_progress.json',receipts)
    write_json(folder/'ANCHORS_PASSED.json',{'passed':True,'definitions_sha256':sha(root/'control/DEFINITIONS.json'),'anchors':receipts,
                                           'overhead_geometry':overhead_pass_derivation()})
    progress(root,'anchors_passed',anchors=receipts)


def summarize_case(root,case,windows,plan):
    request=load_json(case['request_path']);folder=root/'runs'/case['id'];sets=plan['site_sets'];byid=plan['sites']
    analyses={}
    required_sets=list(sets) if case['stage']=='AB' else ['K68_origin_lat0.0_lon0.0','N8_sites']
    periods=[('year',0.,365*DAY,2025,365)]
    if case['stage']=='AB':
        epoch=datetime.fromisoformat(EPOCH.replace('Z','+00:00'))
        for start in definitions(root)['seasonal_start_utc']:
            offset=(datetime.fromisoformat(start.replace('Z','+00:00'))-epoch).total_seconds()
            periods.append(('q_'+start[:10],offset,offset+90*DAY,None,90))
        for month in range(1,13):
            a=datetime(2025,month,1,tzinfo=timezone(timedelta(hours=9)))
            b=datetime(2026,1,1,tzinfo=a.tzinfo) if month==12 else datetime(2025,month+1,1,tzinfo=a.tzinfo)
            periods.append((f'm_{month:02d}',(a.astimezone(UTC)-epoch).total_seconds(),(b.astimezone(UTC)-epoch).total_seconds(),None,(b-a).days))
    for set_name in required_sets:
        facilities=[byid[sid] for sid in sets[set_name]]
        for name,start,end,calendar_year,days in periods:
            stats=analyze_period(windows,facilities,EPOCH,start,end,local_calendar_year=calendar_year,denominator_days=days,
                                 available_start_s=0.,available_end_s=request['mission']['duration_s'])
            prefix=set_name+'__'+name
            daily=stats.pop('daily_rows');write_csv(folder/'daily_counts'/(prefix+'.csv'),daily,list(daily[0]) if daily else [])
            analyses[prefix]=stats
    write_json(folder/'statistics.json',analyses)
    write_json(folder/'RUN_COMPLETED.json',{'case_id':case['id'],'request_sha256':case['request_sha256'],'definitions_sha256':sha(root/'control/DEFINITIONS.json'),
                                           'windows_sha256':sha(folder/'windows.csv'),'windows':len(windows),'statistics_sha256':sha(folder/'statistics.json'),
                                           'physics_cache':case['physical_key'],'stage':case['stage']})
    return analyses


def production(root,workers,subset='all'):
    definitions(root)
    if not (root/'regression/ANCHORS_PASSED.json').exists():raise RuntimeError('Production forbidden before all anchors pass')
    plan=load_json(root/'control/RUN_PLAN.json') if (root/'control/RUN_PLAN.json').exists() else build_plan(root)
    selected=[c for c in plan['cases'] if subset=='all' or (c['stage']=='AB')==(subset=='baseline')]
    needed={c['physical_key'] for c in selected}
    frames=root/'cache/frames_2025_extended';build_frame_cache(frames,EPOCH,444*DAY)
    jobs=[]
    for phy in plan['physical_cases']:
        if phy['key'] not in needed:continue
        for sat in phy['request']['mission']['satellites']:jobs.append({'folder':phy['folder'],'satellite_id':sat['satellite_id'],'request':phy['request']})
    run_pool(root,'production_propagation',propagate_cache_job,jobs,workers)
    for phy in plan['physical_cases']:
        if phy['key'] in needed:finish_physical_metadata(phy['folder'],phy['request'])
    byid=plan['sites'];job_list=[];paths={}
    for case in selected:
        folder=root/'runs'/case['id'];folder.mkdir(parents=True,exist_ok=True)
        if (folder/'RUN_COMPLETED.json').exists():continue
        request=load_json(case['request_path']);facilities=[byid[s] for s in case['sites']];paths[case['id']]=[]
        for sat in request['mission']['satellites']:
            for block,start in enumerate(np.arange(0.,case['days']*DAY,30*DAY)):
                for batch,offset in enumerate(range(0,len(facilities),8)):
                    output=folder/'parts'/f"{sat['satellite_id']}_{block:02d}_{batch:02d}.csv";paths[case['id']].append(str(output))
                    job_list.append({'output':str(output),'request':request,'start_s':float(start),'end_s':min(case['days']*DAY,float(start)+30*DAY),
                                     'facilities':facilities[offset:offset+8],'satellite_id':sat['satellite_id'],
                                     'trajectory_folder':str(root/'cache/trajectories'/case['physical_key']),'frame_folder':str(frames)})
    run_pool(root,'production_access',access_job,job_list,workers)
    for index,case in enumerate(selected,1):
        folder=root/'runs'/case['id']
        if not (folder/'RUN_COMPLETED.json').exists():
            rows=assemble_case(folder,paths[case['id']]);summarize_case(root,case,rows,plan)
        progress(root,'production_statistics',completed=index,total=len(selected),subset=subset)
    write_json(root/('control/STAGES_'+subset.upper()+'_COMPLETED.json'),{'cases':len(selected),'definitions_sha256':sha(root/'control/DEFINITIONS.json')})


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True)
    parser.add_argument('--action',choices=['plan','anchors','production'],required=True);parser.add_argument('--workers',type=int,default=os.cpu_count() or 1)
    parser.add_argument('--subset',choices=['all','baseline','sensitivity'],default='all')
    args=parser.parse_args();root=Path(args.root).resolve();root.mkdir(parents=True,exist_ok=True)
    if args.action=='plan':plan=build_plan(root);progress(root,'plan_ready',cases=plan['case_count'],physics=plan['physical_case_count'])
    elif args.action=='anchors':anchors(root,args.workers)
    else:production(root,args.workers,args.subset)


if __name__=='__main__':main()
