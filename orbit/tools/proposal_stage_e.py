"""Gated Stage E: 22 actual seasonal GMAT runs and paired access statistics."""
import os
for _name in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS']:
    os.environ[_name]='1'
from pathlib import Path
from datetime import datetime,timezone
from concurrent.futures import ProcessPoolExecutor,as_completed
from copy import deepcopy
import argparse
import json
import math
import sys
import time
import traceback

import numpy as np
from scipy.interpolate import CubicHermiteSpline,CubicSpline
from scipy.optimize import minimize_scalar

ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT));sys.path.insert(0,str(ORBIT/'tools'))
from proposal_engine import (sha,write_json,write_csv,read_windows,HermiteTrajectory,
                             frame_interpolators,Geometry,fast_windows,WINDOW_COLUMNS)
from proposal_metrics import analyze_period
from proposal_quality import quality_rows
from proposal_gmat_forces import (generate_full_force_script,generate_matched_j2_script,
                                  run_generated,parse_generated,daily_orbit_diagnostics,
                                  plane_spacing_diagnostics,rough_lifetime_from_drag_controls)
from _interface.validation import canonical_hash,load_json

DAY=86400.
EPOCH='2025-01-01T00:00:00Z'
QUALITY_COLUMNS=['window_id','satellite_id','facility_id','start_s','end_s','dwell_s',
                 'min_off_nadir_deg','angular_span_deg','angular_span_target_itrs_deg','angular_span_gcrs_deg',
                 'peak_los_rate_deg_s','peak_los_rate_safety_deg_s','peak_fixed_north_body_rate_deg_s',
                 'peak_fixed_north_body_rate_safety_deg_s','peak_min_rotation_body_rate_deg_s',
                 'peak_min_rotation_body_rate_safety_deg_s']


class SampledTrajectory:
    def __init__(self,reports,duration):
        self.duration=float(duration)
        self.position={s:CubicHermiteSpline(t,y[:,:3],y[:,3:],axis=0) for s,(t,y) in reports.items()}
        self.velocity={s:CubicSpline(t,y[:,3:],axis=0) for s,(t,y) in reports.items()}
    def state(self,sid,times):
        sid=sid if isinstance(sid,str) else sid['satellite_id'];t=np.asarray(times,dtype=float)
        if np.any(t<0) or np.any(t>self.duration):raise ValueError('Stage E trajectory extrapolation prohibited')
        return np.concatenate((self.position[sid](t),self.velocity[sid](t)),axis=-1)


class OffsetTrajectory:
    def __init__(self,path,offset):self.base=HermiteTrajectory(path);self.offset=float(offset)
    def state(self,sid,times):return self.base.state(sid,np.asarray(times)+self.offset)


def _rotation_callbacks(folder,offset):
    rotation,sun=frame_interpolators(folder)
    def at(seconds,derivative_order=0):return rotation(np.asarray(seconds)+offset,derivative_order)
    def sun_at(seconds):return sun(np.asarray(seconds)+offset)
    return at,sun_at


def _extract_windows(request,trajectory,frame_folder,offset,prefix):
    mission=request['mission'];duration=float(mission['duration_s'])
    rotation,sun=_rotation_callbacks(frame_folder,offset)
    times=np.unique(np.r_[np.arange(0.,duration,60.),duration])
    matrices=rotation(times);suns=sun(times)
    geometry=Geometry(mission['constraints'],mission['facilities']);rows=[]
    for sat in mission['satellites']:
        sid=sat['satellite_id'];states=trajectory.state(sid,times)
        positions=np.einsum('nij,nj->ni',matrices,states[:,:3])
        can_screen=(np.max(np.linalg.norm(states[:,:3],axis=1))<=7200000
                    and np.max(np.linalg.norm(states[:,3:],axis=1))+600<=10000
                    and mission['constraints']['off_nadir_max_deg']<=35)
        for facility in mission['facilities']:
            fid=facility['facility_id'];ground,_=geometry._grounds[fid]
            margins=geometry.geometry(positions,suns,facility)[0]
            ranges=np.linalg.norm(positions-ground,axis=1)
            def at(t):return geometry.geometry(rotation(t)@trajectory.state(sid,t)[:3],sun(t),facility)
            intervals=fast_windows(times,margins,lambda t:float(at(t)[0]),.001,ranges,can_screen)
            for start,end in intervals:
                probes=np.linspace(start,end,9);values=[at(float(t)) for t in probes]
                mx=minimize_scalar(lambda t:-float(at(t)[1]),bounds=(start,end),method='bounded')
                mn=minimize_scalar(lambda t:float(at(t)[2]),bounds=(start,end),method='bounded')
                rows.append(dict(window_id=f'{prefix}:{sid}:{fid}:{start:.6f}',satellite_id=sid,facility_id=fid,
                                 start_s=start,end_s=end,off_nadir_max_deg=max([float(v[1]) for v in values]+[-float(mx.fun)]),
                                 sun_elevation_min_deg=min([float(v[2]) for v in values]+[float(mn.fun)]),cloud_fraction=0.))
    rows.sort(key=lambda w:(w['start_s'],w['satellite_id'],w['facility_id']))
    return rows


def _fraction(count,total):return dict(count=int(count),denominator=int(total),percent=100*count/total if total else None)


def _quality_summary(rows):
    n=len(rows);result={'satellite_accesses':n,'dwell_tiers':{},'rate_tiers':{},'joint_dwell_rate':{},'distributions':{}}
    for value in [40,60,70,80]:result['dwell_tiers'][str(value)]=_fraction(sum(r['dwell_s']>=value for r in rows),n)
    fields=['peak_fixed_north_body_rate_deg_s','peak_fixed_north_body_rate_safety_deg_s',
            'peak_min_rotation_body_rate_deg_s','peak_min_rotation_body_rate_safety_deg_s']
    for field in fields:
        result['rate_tiers'][field]={str(rate):_fraction(sum(r[field]<=rate for r in rows),n) for rate in [1.,1.5,2.,3.]}
        result['joint_dwell_rate'][field]={str(dwell):{str(rate):_fraction(sum(r['dwell_s']>=dwell and r[field]<=rate for r in rows),n)
                                                         for rate in [1.,1.5,2.,3.]} for dwell in [40,60,70,80]}
    for field in ['dwell_s','angular_span_deg','min_off_nadir_deg','peak_los_rate_deg_s',*fields]:
        values=[r[field] for r in rows]
        result['distributions'][field]={'count':n,'min':min(values) if n else None,'median':float(np.median(values)) if n else None,
                                       'mean':float(np.mean(values)) if n else None,'max':max(values) if n else None}
    return result


def _summarize_output(folder,request,windows,trajectory,frame_folder,offset,site_sets):
    write_csv(folder/'windows.csv',windows)
    rotation,_=_rotation_callbacks(frame_folder,offset)
    quality=quality_rows(windows,request,trajectory.state,rotation,sample_step_s=.5,safety_factor=1.15)
    write_csv(folder/'stare_quality.csv',quality,list(quality[0]) if quality else QUALITY_COLUMNS)
    stats={};quality_summary={}
    facilities={f['facility_id']:f for f in request['mission']['facilities']};duration=float(request['mission']['duration_s'])
    for name,ids in site_sets.items():
        selected=[facilities[fid] for fid in ids]
        analysis=analyze_period(windows,selected,request['mission']['epoch_utc'],0.,duration,
                                denominator_days=duration/DAY,available_start_s=0.,available_end_s=duration)
        daily=analysis.pop('daily_rows')
        write_csv(folder/('daily_counts_'+name+'.csv'),daily,list(daily[0]) if daily else [])
        stats[name]=analysis;quality_summary[name]=_quality_summary([r for r in quality if r['facility_id'] in set(ids)])
    write_json(folder/'statistics.json',stats);write_json(folder/'stare_summary.json',quality_summary)
    censoring=[dict(window_id=w['window_id'],start_clipped_at_horizon=w['start_s']<1e-7,
                    end_clipped_at_horizon=w['end_s']>duration-1e-7) for w in windows if w['start_s']<1e-7 or w['end_s']>duration-1e-7]
    write_json(folder/'horizon_censoring.json',{'windows':censoring,'policy':'Both paired trajectories are clipped to the same90-day simulation horizon. Edge dwell is a lower bound; day histograms identify partial KST dates.'})
    return stats,quality_summary,quality


def _artifacts(folder):
    return [dict(path=p.relative_to(folder).as_posix(),sha256=sha(p),size_bytes=p.stat().st_size)
            for p in sorted(folder.rglob('*')) if p.is_file() and p.name not in ['RUN_COMPLETED.json','REFERENCE_COMPLETED.json','RUN_STATUS.json']]


def _active_gmat(folder):
    root=Path('/proc');matches=[]
    if not root.exists():return matches
    for proc in root.iterdir():
        if not proc.name.isdigit():continue
        try:
            command=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
            if 'GmatConsole' in command and str(folder) in command:matches.append(int(proc.name))
        except OSError:pass
    return matches


def _case_job(job):
    folder=Path(job['folder']);folder.mkdir(parents=True,exist_ok=True)
    done=folder/'RUN_COMPLETED.json'
    if done.exists():
        saved=load_json(done)
        if saved['request_hash']!=canonical_hash(job['request']):raise ValueError('Changed Stage E request cannot reuse completion')
        if saved.get('source_hashes')!=job.get('source_hashes'):
            raise ValueError('Changed Stage E implementation cannot reuse historical completion')
        for item in saved['artifacts']:
            if sha(folder/item['path'])!=item['sha256']:raise ValueError('Corrupt Stage E artifact: '+item['path'])
        return saved
    active=_active_gmat(folder)
    if active:raise RuntimeError('Existing verified-live GMAT process; do not duplicate: '+str(active))
    existing=sorted(folder.glob('attempt_[0-9][0-9][0-9]'))
    attempt=folder/f'attempt_{len(existing)+1:03d}';attempt.mkdir()
    begin=time.monotonic();request=job['request'];write_json(attempt/'request.json',request)
    write_json(folder/'RUN_STATUS.json',{'state':'running','pid':os.getpid(),'attempt':attempt.name,'case_id':job['case_id']})
    try:
        if sha(Path(__file__))!=job['controller_sha256']:raise RuntimeError('Stage E controller changed after planning')
        kwargs=dict(mission=request['mission'],initial_states=request['initial_states'],output_dir=attempt,gmat_root=job['gmat_root'],max_step_s=job['max_step_s'])
        if job['kind']=='matched_j2':meta=generate_matched_j2_script(**kwargs,force_epoch_utc=EPOCH)
        else:meta=generate_full_force_script(**kwargs,drag_area_m2=job['area_m2'],solar_flux=job['flux_sfu'],drag_enabled=job['kind']!='nodrag')
        execution=run_generated(meta,job['executable'],timeout_s=job.get('timeout_s',7200))
        reports=parse_generated(meta)
        trajectory=SampledTrajectory(reports,request['mission']['duration_s'])
        windows=_extract_windows(request,trajectory,job['frame_folder'],job['offset_s'],job['case_id'])
        statistics,stare,_=_summarize_output(folder,request,windows,trajectory,job['frame_folder'],job['offset_s'],job['site_sets'])
        daily=daily_orbit_diagnostics(reports,duration_s=request['mission']['duration_s'])
        write_csv(folder/'daily_orbit_diagnostics.csv',daily,list(daily[0]) if daily else [])
        write_json(folder/'plane_spacing.json',plane_spacing_diagnostics(daily))
        per_sat=[]
        for sid in reports:
            rows=[r for r in daily if r['satellite_id']==sid]
            first=rows[:min(7,len(rows))];last=rows[-min(7,len(rows)):]
            per_sat.append(dict(satellite_id=sid,mean_first7_geocentric_altitude_m=float(np.mean([r['mean_geocentric_altitude_m'] for r in first])),
                                mean_last7_geocentric_altitude_m=float(np.mean([r['mean_geocentric_altitude_m'] for r in last])),
                                altitude_loss_first7_to_last7_m=float(np.mean([r['mean_geocentric_altitude_m'] for r in first])-np.mean([r['mean_geocentric_altitude_m'] for r in last])),
                                mean_a_first7_m=float(np.mean([r['mean_osculating_semimajor_axis_m'] for r in first])),
                                mean_a_last7_m=float(np.mean([r['mean_osculating_semimajor_axis_m'] for r in last]))))
        result=dict(status='passed',case_id=job['case_id'],season=job['season'],kind=job['kind'],area_m2=job['area_m2'],flux_sfu=job['flux_sfu'],
                    folder=str(folder),attempt=attempt.name,request_hash=canonical_hash(request),definitions_sha256=job['definitions_sha256'],
                    source_hashes=job.get('source_hashes'),
                    baseline_physical_key=job['physical_key'],initial_state_epoch_utc=request['mission']['epoch_utc'],
                    elapsed_s=time.monotonic()-begin,execution=execution,statistics=statistics,stare=stare,
                    diagnostics={'altitude':per_sat,'plane_spacing':plane_spacing_diagnostics(daily)},
                    numerical_scope='Statistics of full-force trajectories through the SAME local geometry; not independent geometry validation.',
                    artifacts=_artifacts(folder))
        if sha(Path(__file__))!=job['controller_sha256']:raise RuntimeError('Controller changed during run')
        write_json(done,result);write_json(folder/'RUN_STATUS.json',{'state':'passed','case_id':job['case_id'],'attempt':attempt.name})
        return result
    except Exception as exc:
        error=dict(status='failed',case_id=job['case_id'],attempt=attempt.name,error=str(exc),elapsed_s=time.monotonic()-begin)
        write_json(attempt/'FAILURE.json',dict(error,traceback=traceback.format_exc()))
        write_json(folder/'RUN_STATUS.json',error)
        return error


def _reference_job(job):
    folder=Path(job['folder']);folder.mkdir(parents=True,exist_ok=True)
    if (folder/'REFERENCE_COMPLETED.json').exists():
        saved=load_json(folder/'REFERENCE_COMPLETED.json')
        if saved['request_hash']!=canonical_hash(job['request']):raise ValueError('Changed paired J2 reference')
        if saved.get('source_hashes')!=job.get('source_hashes'):raise ValueError('Changed paired J2 implementation')
        for item in saved['artifacts']:
            if sha(folder/item['path'])!=item['sha256']:raise ValueError('Corrupt paired J2 artifact')
        return saved
    request=job['request'];write_json(folder/'request.json',request)
    trajectory=OffsetTrajectory(job['trajectory_folder'],job['offset_s'])
    windows=_extract_windows(request,trajectory,job['frame_folder'],job['offset_s'],job['case_id'])
    statistics,stare,_=_summarize_output(folder,request,windows,trajectory,job['frame_folder'],job['offset_s'],job['site_sets'])
    record=dict(status='passed',kind='local_continuous_Jan1_J2',season=job['season'],statistics=statistics,stare=stare,
                physical_key=job['physical_key'],request_hash=canonical_hash(request),folder=str(folder),
                source_hashes=job.get('source_hashes'),
                source_parent=str(Path(job['trajectory_folder'])/'metadata.json'),source_parent_sha256=sha(Path(job['trajectory_folder'])/'metadata.json'),
                derivation='Seasonal local-time windows derived from unchanged continuous Jan1 state cache; epoch/initial state not reset.',
                artifacts=_artifacts(folder))
    write_json(folder/'REFERENCE_COMPLETED.json',record);return record


def prepare(root):
    definitions_path=root/'control/DEFINITIONS.json'
    expected=(root/'control/DEFINITIONS.sha256').read_text().split()[0]
    if sha(definitions_path)!=expected:raise RuntimeError('Frozen definitions changed')
    anchors=load_json(root/'regression/ANCHORS_PASSED.json')
    if not anchors.get('passed') or anchors['definitions_sha256']!=expected:raise RuntimeError('Stage E requires matching passed regression anchors')
    defs=load_json(definitions_path);plan=load_json(root/'control/RUN_PLAN.json')
    base=next(c for c in plan['cases'] if c['id']=='baseline__inc40')
    base_request=load_json(base['request_path']);physical=root/'cache/trajectories'/base['physical_key']
    trajectory=HermiteTrajectory(physical)
    k20=load_json(root/'research_sites/K20_subset.json')['sites'];n8=load_json(root/'research_sites/N8_sites.json')['sites']
    if len(k20)!=20 or len(n8)!=8:raise ValueError('Fixed Stage E site counts changed')
    sites=k20+n8;site_sets={'K20':[s['facility_id'] for s in k20],'N8':[s['facility_id'] for s in n8]}
    request_sites=[{k:f[k] for k in ['facility_id','name','latitude_deg','longitude_deg','altitude_m']} for f in sites]
    gmat=root/'gmat_runtime/GMAT/R2026a';exe=gmat/'bin/GmatConsole';frames=root/'cache/frames_2025_extended'
    if not (frames/'metadata.json').exists():raise RuntimeError('Global fixed frame cache is not complete yet')
    jobs=[];refs=[];source_sha=sha(Path(__file__));config=defs['full_forces']
    sources={name:sha(ORBIT/'tools'/name) for name in ['proposal_stage_e.py','proposal_gmat_forces.py','proposal_engine.py','proposal_metrics.py','proposal_quality.py']}
    for epoch in config['season_start_utc']:
        season=epoch[:10];offset=(datetime.fromisoformat(epoch.replace('Z','+00:00'))-datetime.fromisoformat(EPOCH.replace('Z','+00:00'))).total_seconds()
        mission=deepcopy(base_request['mission']);mission.update(epoch_utc=epoch,duration_s=config['days']*DAY,facilities=request_sites)
        request=dict(experiment_schema_version='1.0',run_id='stageE-'+season,mission=mission,
                     initial_states={s['satellite_id']:trajectory.state(s['satellite_id'],offset).tolist() for s in mission['satellites']},
                     baseline_initial_state_source={'physical_key':base['physical_key'],'offset_s':offset,
                                                    'metadata_sha256':sha(physical/'metadata.json')},
                     assumptions='Original500km; constant prescribed space weather; no station keeping; no duration/rate feasibility cut')
        shared=dict(root=str(root),request=request,season=season,offset_s=offset,frame_folder=str(frames),
                    site_sets=site_sets,physical_key=base['physical_key'],trajectory_folder=str(physical),
                    source_hashes=sources,
                    definitions_sha256=expected,gmat_root=str(gmat),executable=str(exe),max_step_s=config['max_step_s'],controller_sha256=source_sha)
        refs.append(dict(shared,case_id='J2_reference_'+season,folder=str(root/'stageE'/('J2_reference_'+season))))
        for area in config['drag_areas_m2']:
            for flux in config['solar_flux_sfu']:
                label=f'{season}_full_A{area:g}_F{flux:g}'
                jobs.append(dict(shared,case_id=label,folder=str(root/'stageE'/label),kind='full',area_m2=area,flux_sfu=flux))
        for kind in ['nodrag','matched_j2']:
            label=season+'_'+kind
            jobs.append(dict(shared,case_id=label,folder=str(root/'stageE'/label),kind=kind,
                             area_m2=config['base_drag_area_m2'],flux_sfu=config['base_solar_flux_sfu']))
    if len(jobs)!=22:raise RuntimeError('Frozen Stage E plan must have22 actual GMAT cases')
    return jobs,refs


def _comparison(record,reference):
    comparison={}
    for name,statistics in record['statistics'].items():
        base=reference['statistics'][name];left=statistics['aggregate'];right=base['aggregate']
        comparison[name]={key:{'gmat':left[key],'J2':right[key],'difference':left[key]-right[key]}
                          for key in ['p_mean_per_day','u_mean_per_day','p_count_total','u_count_total']}
        comparison[name]['dwell_opportunities_per_day']={tier:{'gmat':left['p_dwell_mean_opportunities_per_day'][tier],
                          'J2':right['p_dwell_mean_opportunities_per_day'][tier],
                          'difference':left['p_dwell_mean_opportunities_per_day'][tier]-right['p_dwell_mean_opportunities_per_day'][tier]}
                          for tier in ['40','60','70','80']}
        comparison[name]['days_at_least_one']={'gmat':left['p_days_at_least_one'],'J2':right['p_days_at_least_one']}
        comparison[name]['days_at_least_two']={'gmat':left['p_days_at_least_two'],'J2':right['p_days_at_least_two']}
    return comparison


def run(root,workers=22,timeout_s=7200):
    root=Path(root).resolve();jobs,reference_jobs=prepare(root);out=root/'stageE';out.mkdir(exist_ok=True)
    lock=out/'CONTROLLER.lock'
    def process_identity(pid):
        try:
            fields=(Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
            return {'state':fields[0],'start_tick':fields[19]}
        except OSError:return None
    if lock.exists():
        old=load_json(lock);pid=old.get('pid')
        if pid:
            current=process_identity(pid)
            if current and current['state']!='Z' and current['start_tick']==old.get('process_start_tick'):
                raise RuntimeError('Stage E controller PID and start identity are still live: '+str(pid))
        lock.rename(out/('CONTROLLER.stale.'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.json'))
    current=process_identity(os.getpid())
    with os.fdopen(os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o644),'w') as stream:
        json.dump({'pid':os.getpid(),'process_start_tick':current['start_tick'] if current else None,
                   'utc':datetime.now(timezone.utc).isoformat()},stream)
    try:
        write_json(out/'PLAN.json',{'definitions_sha256':jobs[0]['definitions_sha256'],'jobs':jobs,'references':reference_jobs,
                                  'actual_GMAT_case_count':len(jobs),'quality_tiers_are_not_pass_marks':True})
        with ProcessPoolExecutor(max_workers=min(2,workers)) as pool:references=list(pool.map(_reference_job,reference_jobs))
        ref={r['season']:r for r in references};completed=[]
        for job in jobs:job['timeout_s']=timeout_s
        with ProcessPoolExecutor(max_workers=min(workers,len(jobs))) as pool:
            futures={pool.submit(_case_job,job):job for job in jobs}
            for future in as_completed(futures):
                try:record=future.result()
                except Exception as exc:record={'status':'failed','case_id':futures[future]['case_id'],'error':str(exc)}
                completed.append(record)
                write_json(out/'PROGRESS.json',{'pid':os.getpid(),'completed':len(completed),'total':len(jobs),
                                               'passed':sum(r['status']=='passed' for r in completed),
                                               'failed':sum(r['status']!='passed' for r in completed),
                                               'case_statuses':[{k:r.get(k) for k in ['case_id','status','error']} for r in completed]})
                print(json.dumps({'stage':'E','completed':len(completed),'total':len(jobs),'case':record['case_id'],'status':record['status']}),flush=True)
        completed.sort(key=lambda r:r['case_id']);byid={r['case_id']:r for r in completed}
        for record in completed:
            if record['status']!='passed':continue
            record['comparison_to_continuous_J2']=_comparison(record,ref[record['season']])
            if record['kind']=='full':
                nodrag=byid.get(record['season']+'_nodrag',{})
                if nodrag.get('status')=='passed':
                    def daily(r):
                        import csv
                        with (Path(r['folder'])/'daily_orbit_diagnostics.csv').open() as stream:
                            return [{k:(v if k=='satellite_id' else float(v)) for k,v in row.items()} for row in csv.DictReader(stream)]
                    record['rough_lifetime']=rough_lifetime_from_drag_controls(daily(record),daily(nodrag))
        failures=[{k:r.get(k) for k in ['case_id','status','error']} for r in completed if r['status']!='passed']
        summary={'status':'passed' if not failures and len(completed)==22 else 'failed','actual_GMAT_cases':len(completed),
                 'definitions_sha256':jobs[0]['definitions_sha256'],'cases':completed,'paired_J2_references':references,'failures':failures,
                 'limitations':['Same local access geometry on both force models; independent geometry is Stage F.',
                                '90-day prescribed constant-weather sensitivities; no station keeping or future weather prediction.',
                                'Force model changes include measured EGM96 constants/coefficients/native pole as well as omitted forces.',
                                'Horizon-clipped accesses and partial KST dates are recorded; no tier is an operational pass mark.']}
        write_json(out/'SUMMARY.json',summary)
        if summary['status']=='passed':
            write_json(root/'control/STAGE_E_COMPLETED.json',{'passed':True,'cases':22,'summary_path':str(out/'SUMMARY.json'),'summary_sha256':sha(out/'SUMMARY.json'),
                                                            'definitions_sha256':jobs[0]['definitions_sha256']})
        return summary
    finally:
        if lock.exists() and load_json(lock).get('pid')==os.getpid():lock.unlink()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True)
    parser.add_argument('--workers',type=int,default=min(22,os.cpu_count() or 1));parser.add_argument('--timeout-s',type=float,default=7200)
    args=parser.parse_args();result=run(args.root,args.workers,args.timeout_s);raise SystemExit(0 if result['status']=='passed' else 1)
