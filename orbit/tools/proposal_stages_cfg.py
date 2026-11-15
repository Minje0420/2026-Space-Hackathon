"""Stare distributions, independently coded access, and assumed clouds."""
import os
for n in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS']:os.environ[n]='1'
from pathlib import Path
from datetime import datetime,timezone
from concurrent.futures import ProcessPoolExecutor,as_completed
import argparse
import json
import sys
import numpy as np

ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT));sys.path.insert(0,str(ORBIT/'tools'))
from proposal_engine import sha,write_json,write_csv,read_windows,cached_trajectory,frame_interpolators
from proposal_check import definitions,progress,EPOCH,DAY
from proposal_quality import quality_rows,overhead_pass_derivation
from proposal_metrics import simulate_clouds
from proposal_independent_access import independent_windows,compare_window_sets,observer_sun_altitude
from _interface.validation import load_json


def quality_job(job):
    trajectory=cached_trajectory(job['trajectory_folder']);rotation,_=frame_interpolators(job['frame_folder'])
    rows=quality_rows(job['windows'],job['request'],trajectory.state,rotation,sample_step_s=.5,safety_factor=1.15)
    columns=list(rows[0]) if rows else ['window_id','satellite_id','facility_id','start_s','end_s','dwell_s']
    write_csv(job['output'],rows,columns)
    return {'path':job['output'],'rows':len(rows),'sha256':sha(job['output'])}


def fraction(n,d):return {'count':int(n),'denominator':int(d),'percent':100*n/d if d else None}


def quality_summary(rows):
    total=len(rows);summary={'access_count':total}
    for key in ['dwell_s','min_off_nadir_deg','angular_span_deg','peak_los_rate_deg_s','peak_fixed_north_body_rate_deg_s','peak_min_rotation_body_rate_deg_s']:
        values=np.array([r[key] for r in rows],dtype=float)
        summary[key]={'minimum':float(values.min()),'median':float(np.median(values)),'mean':float(values.mean()),
                      'maximum':float(values.max()),'p05':float(np.percentile(values,5)),'p95':float(np.percentile(values,95))} if len(values) else None
    summary['dwell_tiers']={str(int(d)):fraction(sum(r['dwell_s']>=d for r in rows),total) for d in [40,60,70,80]}
    rates={};joint={}
    for roll in ['fixed_north','min_rotation']:
        for safety in [False,True]:
            name=roll+('_times_1_15' if safety else '_raw')
            key='peak_'+roll+'_body_rate'+('_safety' if safety else '')+'_deg_s'
            rates[name]={str(rate):fraction(sum(r[key]<=rate for r in rows),total) for rate in [1.,1.5,2.,3.]}
            joint[name]={str(int(d)):{str(rate):fraction(sum(r['dwell_s']>=d and r[key]<=rate for r in rows),total)
                                     for rate in [1.,1.5,2.,3.]} for d in [40,60,70,80]}
    summary.update(rate_tiers=rates,joint_dwell_rate=joint)
    return summary


def stage_c(root,plan,workers):
    base=next(c for c in plan['cases'] if c['id']=='baseline__inc40')
    request=load_json(base['request_path']);rows=read_windows(root/'runs'/base['id']/'windows.csv')
    ids=list(plan['sites'])
    # Preserve quality for EVERY baseline access, including shifted-grid
    # views and the winter block extending into2026. Annual summaries remain
    # explicitly separated from that larger raw coverage.
    selected=[w for w in rows if w['facility_id'] in ids and 0<=w['start_s']<444*DAY]
    folder=root/'stageC';folder.mkdir(exist_ok=True);jobs=[]
    for fid in ids:
        windows=[w for w in selected if w['facility_id']==fid]
        jobs.append({'windows':windows,'request':request,'trajectory_folder':str(root/'cache/trajectories'/base['physical_key']),
                     'frame_folder':str(root/'cache/frames_2025_extended'),'output':str(folder/'parts'/(fid+'.csv'))})
    with ProcessPoolExecutor(max_workers=workers) as pool:
        completed=list(pool.map(quality_job,jobs))
    quality=[]
    import csv
    for part in completed:
        with Path(part['path']).open(newline='',encoding='utf-8') as f:
            quality.extend([{k:v if k in ['window_id','satellite_id','facility_id'] else float(v) for k,v in r.items()} for r in csv.DictReader(f)])
    quality.sort(key=lambda r:(r['start_s'],r['satellite_id'],r['facility_id']))
    write_csv(folder/'quality_all_accesses.csv',quality,list(quality[0]) if quality else [])
    annual_quality=[r for r in quality if 0<=r['start_s']<365*DAY]
    write_csv(folder/'quality.csv',annual_quality,list(quality[0]) if quality else [])
    sets={}
    for name,site_ids in plan['site_sets'].items():
        siteids=set(site_ids);sets[name]=quality_summary([r for r in annual_quality if r['facility_id'] in siteids])
    seasonal={};epoch=datetime.fromisoformat(EPOCH.replace('Z','+00:00'))
    for start in definitions(root)['seasonal_start_utc']:
        lo=(datetime.fromisoformat(start.replace('Z','+00:00'))-epoch).total_seconds()
        seasonal[start[:10]]={name:quality_summary([r for r in quality if r['facility_id'] in set(ids) and lo<=r['start_s']<lo+90*DAY])
                              for name,ids in plan['site_sets'].items()}
    summary={'status':'passed','run_id':base['id'],'epoch_utc':EPOCH,'days':365,'sites':sets,
             'seasonal':seasonal,'overhead_derivation':overhead_pass_derivation(),'quality_rows':len(annual_quality),
             'all_accesses_444day_quality_rows':len(quality),'quality_sha256':sha(folder/'quality.csv'),
             'quality_all_accesses_sha256':sha(folder/'quality_all_accesses.csv'),
             'scope':'Descriptive tiers only, not pointing stability, ADCS feasibility or exposure qualification.'}
    write_json(folder/'SUMMARY.json',summary);progress(root,'stageC_completed',annual_accesses=len(annual_quality),all_accesses=len(quality))


def independent_job(job):
    trajectory=cached_trajectory(job['trajectory_folder']);lo=job['start_s'];hi=lo+30*DAY
    times=np.arange(lo,hi+1,20.)
    states={sid:trajectory.state(sid,times) for sid in trajectory.meta['satellites']}
    facility=job['facility']
    rows,metadata=independent_windows(EPOCH,times,states,[facility],job['constraints'],trajectory.state,
                                      event_step_s=60,frame_step_s=30,root_tolerance_s=.001)
    ref=[]
    for w in job['reference']:
        if w['end_s']<=lo or w['start_s']>=hi:continue
        child=dict(w)
        if w['start_s']<lo or w['end_s']>hi:
            child.update(parent_window_id=w['window_id'],parent_input_sha256=job['reference_sha256'],
                         window_id=w['window_id']+':stageF_clip',start_s=max(lo,w['start_s']),end_s=min(hi,w['end_s']))
        ref.append(child)
    comparison=compare_window_sets(ref,rows,tolerance_s=1.)
    folder=Path(job['output']);folder.mkdir(parents=True,exist_ok=True)
    write_json(folder/'reference_windows.json',ref);write_json(folder/'independent_windows.json',rows)
    write_json(folder/'comparison.json',comparison);write_json(folder/'metadata.json',metadata)
    # Keep every mismatch, including all unpaired grazing windows. No result is
    # removed to manufacture the required count equality.
    return {'season':job['season'],'facility_id':facility['facility_id'],'status':comparison['status'],
            'reference_count':comparison['reference_count'],'independent_count':comparison['independent_count'],
            'maximum_boundary_difference_s':comparison['maximum_boundary_difference_s'],
            'mismatches':comparison['mismatches'],'path':str(folder)}


def stage_f(root,plan,workers):
    base=next(c for c in plan['cases'] if c['id']=='baseline__inc40');request=load_json(base['request_path'])
    raw=root/'runs'/base['id']/'windows.csv';windows=read_windows(raw)
    epoch=datetime.fromisoformat(EPOCH.replace('Z','+00:00'));folder=root/'stageF';folder.mkdir(exist_ok=True);jobs=[]
    for season in ['2025-06-21','2025-12-21']:
        start=(datetime.fromisoformat(season+'T00:00:00+00:00')-epoch).total_seconds()
        for fid in plan['site_sets']['N8_sites']:
            jobs.append({'season':season,'start_s':start,'facility':plan['sites'][fid],
                         'constraints':request['mission']['constraints'],'trajectory_folder':str(root/'cache/trajectories'/base['physical_key']),
                         'reference':[w for w in windows if w['facility_id']==fid],'reference_sha256':sha(raw),
                         'output':str(folder/(season+'__'+fid))})
    with ProcessPoolExecutor(max_workers=min(workers,len(jobs))) as pool:results=list(pool.map(independent_job,jobs))
    summary={'status':'passed' if all(r['status']=='passed' for r in results) else 'failed','results':results,
             'reference_windows':sum(r['reference_count'] for r in results),'independent_windows':sum(r['independent_count'] for r in results),
             'maximum_boundary_difference_s':max(r['maximum_boundary_difference_s'] for r in results),'tolerance_s':1.,
             'limitations':['Different coordinate/Sun/off-nadir/occultation implementation paths; common supplied trajectories.',
                            'Astropy/ERFA and bundled IERS backend shared; not independent fundamental EOP/ephemeris truth.']}
    write_json(folder/'SUMMARY.json',summary)
    if summary['status']!='passed':
        write_json(folder/'INVESTIGATE_MISMATCHES.json',[r for r in results if r['mismatches']])
    progress(root,'stageF_completed',status=summary['status'],reference_windows=summary['reference_windows'],independent_windows=summary['independent_windows'])


def stage_g(root,plan):
    prefix='K68_origin_lat0.0_lon0.0__year';candidates=[]
    for case in plan['cases']:
        if case['stage']=='AB' and case['architecture'].startswith('sso_'):
            stats=load_json(root/'runs'/case['id']/'statistics.json')
            candidates.append((stats[prefix]['aggregate']['p_mean_per_day'],case['id']))
    best=sorted(candidates,key=lambda p:(-p[0],p[1]))[0][1]
    architectures=list(dict.fromkeys(['baseline__inc40',best,'baseline__sso_three_1030']))
    folder=root/'stageG';folder.mkdir(exist_ok=True);results={}
    epoch=datetime.fromisoformat(EPOCH.replace('Z','+00:00'))
    periods=[('year',0.,365*DAY,2025,365)]
    for start in definitions(root)['seasonal_start_utc']:
        lo=(datetime.fromisoformat(start.replace('Z','+00:00'))-epoch).total_seconds()
        periods.append((start[:10],lo,lo+90*DAY,None,90))
    for architecture in architectures:
        windows=read_windows(root/'runs'/architecture/'windows.csv');results[architecture]={}
        for site_set in ['K68_origin_lat0.0_lon0.0','N8_sites']:
            facilities=[plan['sites'][fid] for fid in plan['site_sets'][site_set]]
            for label,start,end,calendar_year,days in periods:
                value=simulate_clouds(windows,facilities,EPOCH,start,end,local_calendar_year=calendar_year,
                                      probabilities=(.3,.5),repetitions=20,seed=20261114,cloudy_run_lengths=(3,5),
                                      denominator_days=days,available_start_s=0.,available_end_s=444*DAY)
                rows=value.pop('repetition_rows');key=site_set+'__'+label
                write_csv(folder/'raw'/(architecture+'__'+key+'.csv'),rows,list(rows[0]) if rows else [])
                results[architecture][key]=value
        progress(root,'stageG_architecture',architecture=architecture)
    write_json(folder/'SUMMARY.json',{'status':'passed','best_sso_by_annual_base_grid':best,'all_candidates':candidates,
                                     'architectures':results,'assumption':'All clouds are assumed probabilities, not weather observations.'})


def solar_boundary_job(job):
    seconds=np.arange(0.,9*3600+1,300.)
    values=observer_sun_altitude('2024-12-31T15:00:00Z',seconds,job)
    return {'facility_id':job['facility_id'],'maximum_sun_elevation_deg':float(np.max(values))}


def boundary_audit(root,plan,workers):
    facilities=list(plan['sites'].values())
    with ProcessPoolExecutor(max_workers=workers) as pool:rows=list(pool.map(solar_boundary_job,facilities))
    largest=max(r['maximum_sun_elevation_deg'] for r in rows)
    upper=largest+1.3
    write_json(root/'control/initial_kst_day_solar_check.json',{'max_sun_elevation_deg':largest,'threshold_deg':30.,'sites':rows,
                 'sampling_s':300.,'conservative_unsampled_allowance_deg':1.3,'continuous_upper_bound_deg':upper,
                 'bound_reason':'Full300-second sky rotation allowance exceeds Earth rotation plus annual solar angular motion (<0.0043 deg/s); endpoints included. No monotonicity assertion is needed.',
                 'scope':'No orbit is propagated in2024; observer Sun audit of the unpropagated Jan1 KST00..09 segment.',
                 'no_access_possible_by_illumination':upper<30.})
    if upper>=30:raise RuntimeError('Unpropagated first KST morning cannot be certified night/ineligible')


def main():
    p=argparse.ArgumentParser();p.add_argument('--root',required=True);p.add_argument('--workers',type=int,default=os.cpu_count() or 1)
    p.add_argument('--stages',default='CFG');args=p.parse_args();root=Path(args.root).resolve();definitions(root)
    if not (root/'control/STAGES_BASELINE_COMPLETED.json').exists():raise RuntimeError('Baseline not complete')
    plan=load_json(root/'control/RUN_PLAN.json')
    if 'C' in args.stages:stage_c(root,plan,args.workers)
    if 'F' in args.stages:stage_f(root,plan,args.workers)
    if 'G' in args.stages:stage_g(root,plan)
    boundary_audit(root,plan,args.workers)
    write_json(root/'control/STAGES_CFG_COMPLETED.json',{'stages':args.stages,'definitions_sha256':sha(root/'control/DEFINITIONS.json')})


if __name__=='__main__':main()
