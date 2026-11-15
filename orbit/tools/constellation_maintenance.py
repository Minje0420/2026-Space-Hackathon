"""Demonstrated nonoptimal constant50kg GMAT altitude/node maintenance budgets."""
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor, as_completed
import argparse
import json
import os
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import constellation_gmat as g
from constellation_coast import compress_native, _identity
from proposal_engine import frame_interpolators
import erfa
import numpy as np
from scipy.interpolate import CubicHermiteSpline
from scipy.optimize import minimize_scalar


def write_csv(path, rows):
    import csv
    if not rows:return
    with Path(path).open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


def atomic_json(path,value):
    path=Path(path);temp=path.with_name(path.name+'.tmp.'+str(os.getpid()))
    temp.write_text(json.dumps(value,allow_nan=False)+'\n');temp.replace(path)


def read_completed_segment(folder,mission,states,configuration):
    result=json.loads((folder/'CASE_COMPLETED.json').read_text());request=json.loads((folder/'request.json').read_text())
    proposed=json.loads(json.dumps(configuration,default=lambda x:x.tolist() if isinstance(x,np.ndarray) else x))
    if g.canonical(request['mission'])!=g.canonical(mission) or g.canonical(request['initial_states'])!=g.canonical(states) or g.canonical(request['configuration'])!=g.canonical(proposed):
        raise ValueError('Changed completed segment input; never relabel old results')
    if g.sha256(folder/'request.json')!=result['request_sha256'] or g.sha256(folder/'configuration.json')!=result['configuration_sha256']:
        raise ValueError('Completed segment hash mismatch')
    execution=json.loads((folder/'execution.json').read_text())
    if execution['exit_code']!=0 or execution['script_sha256']!=g.sha256(folder/'propagate.script'):
        raise ValueError('Invalid completed actual execution')
    meta=json.loads((folder/'configuration.json').read_text());reports,_=g.parse_case(meta)
    return meta,reports,result


def height_extrema(times,states,rotation):
    """Numerically refine every sampled local WGS84 height extremum, per coast piece."""
    times=np.asarray(times);states=np.asarray(states)
    itrs=np.einsum('nij,nj->ni',rotation(times),states[:,:3]);height=erfa.gc2gd(1,itrs)[2]
    low,high=float(height.min()),float(height.max())
    t_low,t_high=float(times[np.argmin(height)]),float(times[np.argmax(height)])
    if len(times)>2:
        trajectory=CubicHermiteSpline(times,states[:,:3],states[:,3:])
        def value(t):return float(erfa.gc2gd(1,rotation(float(t))@trajectory(float(t)))[2])
        for sign in [-1.,1.]:
            test=sign*height
            indices=np.flatnonzero((test[1:-1]>=test[:-2])&(test[1:-1]>=test[2:]))+1
            for index in indices:
                optimum=minimize_scalar(lambda t:-sign*value(t),bounds=(times[index-1],times[index+1]),method='bounded',options={'xatol':.0005})
                h=value(optimum.x)
                if h<low:low,t_low=h,float(optimum.x)
                if h>high:high,t_high=h,float(optimum.x)
    return {'min_m':low,'max_m':high,'min_time_s':t_low,'max_time_s':t_high}


def _job(job):
    root=Path(job['root']);g.configure_environment(root);base=Path(job['base']);base.mkdir(parents=True,exist_ok=True)
    done=base/'MAINTENANCE_COMPLETED.json'
    if done.exists():
        saved=json.loads(done.read_text())
        if saved['job_hash']!=g.canonical(job):raise ValueError('Changed completed maintenance experiment')
        return saved
    design=json.loads(Path(job['design_path']).read_text());mission0=design['mission'];states0=design['initial_states']
    ids=[s['satellite_id'] for s in mission0['satellites']]
    nodes0=np.array([s['raan_deg'] for s in mission0['satellites']],float)
    relative=(nodes0-nodes0[0])%360.;target_gaps=(np.roll(nodes0,-1)-nodes0)%360.
    refs=job['reference_mean_a_m'];rotation,_=frame_interpolators(job['frame_folder'])
    implementation={n:g.sha256(Path(__file__).parent/n) for n in ['constellation_gmat.py','constellation_coast.py','constellation_maintenance.py']}
    checkpoint=base/'CHECKPOINT.json'
    if checkpoint.exists():
        state=json.loads(checkpoint.read_text())
        if state['job_hash']!=g.canonical(job) or state['implementation']!=implementation:raise ValueError('Changed maintenance checkpoint')
    else:
        state={'job_hash':g.canonical(job),'implementation':implementation,'next_day':1,'elapsed_s':0.,'states':states0,
               'sequence':0,'last_case':None,'last_run_id':None,'last_case_sha256':None,
               'dv_m_s':{s:0. for s in ids},'maneuvers':[],'daily_rows':[],
               'pending':{s:{'t':[0.],'y':[states0[s]]} for s in ids},
               'height':{s:{'min_m':1e100,'max_m':-1e100,'min_time_s':0.,'max_time_s':0.} for s in ids},
               'peak_plane_gap_error_deg':0.,'segments':[]}

    def segment(duration,label,impulses=None,event_satellite=None,completion_update=None):
        sequence=state['sequence'];folder=base/'segments'/f'{sequence:05d}_{label}'/'attempt_001'
        mission=deepcopy(mission0);mission['epoch_utc']=g.add_elapsed_epoch(mission0['epoch_utc'],state['elapsed_s']);mission['duration_s']=float(duration)
        parent={'design_path':job['design_path'],'design_sha256':job['design_sha256']}
        if state['last_case']:
            parent.update(source_case_path=state['last_case'],source_case_sha256=state['last_case_sha256'],source_run_id=state['last_run_id'])
        config={'area_m2':job['area_m2'],'flux_sfu':job['flux_sfu'],'parent':parent}
        if impulses:config['impulses_m_s']={k:list(map(float,v)) for k,v in impulses.items()}
        if event_satellite:config.update(stop_mode='z_extremum',event_satellite=event_satellite)
        reused=(folder/'CASE_COMPLETED.json').exists()
        if reused:meta,reports,result=read_completed_segment(folder,mission,state['states'],config)
        else:
            meta,reports,_,result=g.run_case(root,mission,state['states'],folder,**config)
        times=[reports[s][0] for s in ids]
        if any(len(t)!=len(times[0]) or not np.allclose(t,times[0],atol=1e-7,rtol=0) for t in times):
            raise ValueError('Joint satellite report clocks differ')
        offset=state['elapsed_s'];nodes=[]
        for sid,(t,y) in reports.items():
            absolute=t+offset
            state['pending'][sid]['t'].extend(absolute.tolist());state['pending'][sid]['y'].extend(y.tolist())
            bounds=height_extrema(absolute,y,rotation)
            if bounds['min_m']<state['height'][sid]['min_m']:
                state['height'][sid].update(min_m=bounds['min_m'],min_time_s=bounds['min_time_s'])
            if bounds['max_m']>state['height'][sid]['max_m']:
                state['height'][sid].update(max_m=bounds['max_m'],max_time_s=bounds['max_time_s'])
            nodes.append(g.state_diagnostics(y)[1])
        nodes=np.stack(nodes);gaps=(np.roll(nodes,-1,axis=0)-nodes)%360.
        peak=float(np.max(np.abs(g.angle_error_deg(gaps,target_gaps[:,None]))))
        state['peak_plane_gap_error_deg']=max(state['peak_plane_gap_error_deg'],peak)
        state['elapsed_s']=offset+float(times[0][-1])
        state['states']={sid:reports[sid][1][-1].tolist() for sid in ids}
        state['sequence']+=1;state['last_case']=str(folder/'CASE_COMPLETED.json')
        state['last_case_sha256']=g.sha256(folder/'CASE_COMPLETED.json');state['last_run_id']=result['run_id']
        if impulses:
            for sid,vector in impulses.items():
                magnitude=float(np.linalg.norm(vector));state['dv_m_s'][sid]+=magnitude
                state['maneuvers'].append({'elapsed_s':offset,'satellite_id':sid,'kind':label,'delta_v_m_s':magnitude,
                                            'vector_gcrs_m_s':list(map(float,vector)),'run_id':result['run_id']})
        if not (folder/'RAW_COMPRESSION.json').exists():compress_native(root,meta,result)
        state['segments'].append({'folder':str(folder.relative_to(root)),'run_id':result['run_id'],'reused_completed_execution':reused})
        if completion_update:state.update(completion_update)
        atomic_json(checkpoint,state)

    for day in range(state['next_day'],job['days']+1):
        if state.get('control_day')!=day:
            remaining=day*g.DAY-state['elapsed_s']
            if remaining<-.001:raise ValueError('Maneuver coasts passed the next daily checkpoint')
            if remaining>.001:segment(remaining,f'day{day:03d}')
            means={};current_nodes=[]
            for sid in ids:
                t=np.asarray(state['pending'][sid]['t']);y=np.asarray(state['pending'][sid]['y']);a,_=g.state_diagnostics(y)
                means[sid]=float(np.trapezoid(a,t)/(t[-1]-t[0]))
                current_nodes.append(float(g.state_diagnostics(state['states'][sid])[1]))
                state['daily_rows'].append({'day_end':day,'satellite_id':sid,'elapsed_s':state['elapsed_s'],
                                            'mean_semimajor_axis_m':means[sid],'reference_mean_a_m':refs[sid],
                                            'mean_a_error_m':means[sid]-refs[sid],
                                            'cumulative_delta_v_m_s':state['dv_m_s'][sid]})
                state['pending'][sid]={'t':[state['elapsed_s']],'y':[state['states'][sid]]}
            gaps=(np.roll(current_nodes,-1)-current_nodes)%360.
            needs_plane=float(np.max(np.abs(g.angle_error_deg(gaps,target_gaps))))>1.5
            state.update(control_day=day,control_means=means,control_phase='plane' if needs_plane else 'altitude',plane_index=1)
            if day==job['days']:state['control_phase']='done'
            atomic_json(checkpoint,state)
        while state['control_phase'] in ['plane','plane_burn']:
            index=state['plane_index']
            if index>=len(ids):
                state['control_phase']='altitude';atomic_json(checkpoint,state);break
            sid=ids[index]
            if state['control_phase']=='plane':
                if abs(state['states'][sid][5])>.001:
                    segment(12000.,f'peak_{sid}',event_satellite=sid,completion_update={'control_phase':'plane_burn'})
                else:state['control_phase']='plane_burn';atomic_json(checkpoint,state)
            omega0=float(g.state_diagnostics(state['states'][ids[0]])[1])
            vector=g.plane_velocity_correction(state['states'][sid],(omega0+relative[index])%360.)
            segment(1.,f'node_{sid}',impulses={sid:vector},completion_update={'control_phase':'plane','plane_index':index+1})
        if state['control_phase']=='altitude':
            means=state['control_means']
            kicks={sid:g.energy_velocity_correction(state['states'][sid],refs[sid]-means[sid])
                   for sid in ids if abs(means[sid]-refs[sid])>3000.}
            if kicks:segment(1.,'altitude',impulses=kicks,completion_update={'control_phase':'done'})
            else:state['control_phase']='done';atomic_json(checkpoint,state)
        state.update(next_day=day+1,control_day=None);atomic_json(checkpoint,state)
        if day%10==0:
            write_csv(base/'daily_diagnostics.csv',state['daily_rows'])
            print(json.dumps({'maintenance':str(base),'day':day,'delta_v_m_s':state['dv_m_s'],'peak_plane_gap_error_deg':state['peak_plane_gap_error_deg']}),flush=True)
    if implementation!={n:g.sha256(Path(__file__).parent/n) for n in implementation}:raise ValueError('Implementation changed during maintenance experiment')
    write_csv(base/'daily_diagnostics.csv',state['daily_rows']);write_csv(base/'maneuvers.csv',state['maneuvers'])
    mean_error=max(abs(r['mean_a_error_m']) for r in state['daily_rows'])
    altitude_ok=all(h['min_m']>=450000-1 and h['max_m']<=550000+1 for h in state['height'].values())
    holding=mean_error<=5000 and state['peak_plane_gap_error_deg']<=2
    summary={'status':'passed' if holding and altitude_ok else 'failed','execution_status':'passed',
             'job_hash':g.canonical(job),'design':job['design'],'class':job['class'],
             'area_m2':job['area_m2'],'flux_sfu':job['flux_sfu'],'days':job['days'],'segments':len(state['segments']),
             'delta_v_per_satellite_m_s':state['dv_m_s'],
             'ideal5year_propellant_kg':{sid:g.propellant_budget(value) for sid,value in state['dv_m_s'].items()} if job['days']==365 else None,
             'partial_duration_prototype':job['days']!=365,
             'max_absolute_daily_mean_a_error_m':mean_error,'mean_a_5km_band_pass':mean_error<=5000,
             'peak_native_plane_gap_error_deg':state['peak_plane_gap_error_deg'],'plane_2deg_band_pass':state['peak_plane_gap_error_deg']<=2,
             'WGS84_refined_height':state['height'],'geometric_450_550km_pass':altitude_ok,
             'controller_holding_passed':mean_error<=5000 and state['peak_plane_gap_error_deg']<=2,
             'implementation_sha256':implementation,'frame_cache_read_only':job['frame_folder'],
             'frame_metadata_sha256':g.sha256(Path(job['frame_folder'])/'metadata.json'),
             'limitations':['Demonstrated nonoptimal direct node corrections, not a minimum delta-v budget.',
                            'RAAN spacing control does not regulate argument of latitude or along-track phase retention.',
                            'Constant50kg force runs; ideal5year rocket-equation budgets do not simulate mass depletion, hardware capacity or future weather.',
                            'Maneuver-time imaging/attitude availability is not modeled. Geometric opportunities must not be called successful imaging.']}
    g.save_json(done,summary);return summary


def _locked_job(job):
    root=Path(job['root']).resolve();base=Path(job['base']).resolve()
    if not base.is_relative_to(root):raise ValueError('Maintenance output escapes new root')
    base.mkdir(parents=True,exist_ok=True);lock=base/'CONTROLLER.lock'
    if lock.exists():
        old=json.loads(lock.read_text());current=_identity(old['pid'])
        if current and current['state']!='Z' and current['start_tick']==old['start_tick']:
            raise RuntimeError('Maintenance case is still live; no duplicate run')
        for proc in Path('/proc').iterdir():
            if not proc.name.isdigit():continue
            try:command=(proc/'cmdline').read_bytes()
            except (FileNotFoundError,PermissionError):continue
            if b'GmatConsole' in command and (str(base)+'/').encode() in command:
                raise RuntimeError('Orphan GMAT case is still live; wait instead of duplicating')
        lock.rename(base/('CONTROLLER.stale.'+str(time.time_ns())+'.json'))
    identity=_identity(os.getpid())
    with os.fdopen(os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o644),'w') as stream:
        json.dump({'pid':os.getpid(),'start_tick':identity['start_tick'] if identity else None},stream)
    try:return _job(job)
    finally:
        if lock.exists() and json.loads(lock.read_text())['pid']==os.getpid():lock.unlink()


def run(root,design_path,workers=4,days=365,only=None,exclude=None):
    root=g.verify_gates(root);g.configure_environment(root);design_path=Path(design_path).resolve();design=json.loads(design_path.read_text())
    base=design_path.parent;calibration=base/'calibration/attempt_001';cal_done=base/'CALIBRATION.json'
    if cal_done.exists():cal=json.loads(cal_done.read_text())
    else:
        mission=deepcopy(design['mission']);mission['duration_s']=g.DAY
        config={'drag_enabled':False,'parent':{'scope':'Predeclared no-drag full-force initial-day mean-a calibration','design_sha256':g.sha256(design_path)}}
        if (calibration/'CASE_COMPLETED.json').exists():meta,reports,result=read_completed_segment(calibration,mission,design['initial_states'],config)
        else:meta,reports,_,result=g.run_case(root,mission,design['initial_states'],calibration,**config)
        reference={sid:float(np.trapezoid(g.state_diagnostics(y)[0],t)/(t[-1]-t[0])) for sid,(t,y) in reports.items()}
        if not (calibration/'RAW_COMPRESSION.json').exists():compress_native(root,meta,result)
        cal={'status':'passed','reference_mean_a_m':reference,'case_completed_sha256':g.sha256(calibration/'CASE_COMPLETED.json')}
        g.save_json(cal_done,cal)
    frame=None
    for candidate in [root/'cache/frames_2025_extended',root/'cache/frames_2025',root.parent/'20261114_orbit_proposal_check/cache/frames_2025_extended']:
        if not all((candidate/n).exists() for n in ['metadata.json','times.npy','rotation.npy','sun_itrs.npy']):continue
        frame_meta=json.loads((candidate/'metadata.json').read_text());grid=np.load(candidate/'times.npy',mmap_mode='r')
        if frame_meta.get('epoch_utc')=='2025-01-01T00:00:00Z' and grid[0]<=0 and grid[-1]>=365*g.DAY:
            frame=candidate;break
    if frame is None:raise FileNotFoundError('Read-only compatible2025 frame cache required')
    jobs=[]
    for area in [.15,.25,.5]:
        for flux in [100,150,200]:
            if only and (area,flux)!=only:continue
            if exclude and (area,flux)==exclude:continue
            jobs.append({'root':str(root),'base':str(base/'maintenance'/f'{days}d'/f'A{area:g}_F{flux:g}'),'design_path':str(design_path),
                         'design_sha256':g.sha256(design_path),'reference_mean_a_m':cal['reference_mean_a_m'],
                         'frame_folder':str(frame),'area_m2':area,'flux_sfu':flux,'days':days,'design':design['design'],'class':design['class']})
    results=[]
    with ProcessPoolExecutor(max_workers=min(workers,len(jobs))) as pool:
        pending={pool.submit(_locked_job,j):j for j in jobs}
        for future in as_completed(pending):
            try:row=future.result()
            except Exception as exc:row={'status':'failed','job':pending[future],'error':str(exc)}
            suffix=f'_A{only[0]:g}_F{only[1]:g}' if only else f'_exclude_A{exclude[0]:g}_F{exclude[1]:g}' if exclude else '_all_grid'
            results.append(row);g.save_json(base/('MAINTENANCE_PROGRESS_'+str(days)+'d'+suffix+'.json'),{'completed':len(results),'total':len(jobs),'results':results})
    summary={'status':'passed' if all(r['status']=='passed' for r in results) else 'failed','days':days,'cases':results,'calibration':cal}
    g.save_json(base/('MAINTENANCE_SUMMARY_'+str(days)+'d'+suffix+'.json'),summary);return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True);parser.add_argument('--design',required=True)
    parser.add_argument('--workers',type=int,default=4);parser.add_argument('--days',type=int,default=365)
    parser.add_argument('--only-area',type=float);parser.add_argument('--only-flux',type=float)
    parser.add_argument('--exclude-area',type=float);parser.add_argument('--exclude-flux',type=float)
    args=parser.parse_args();only=(args.only_area,args.only_flux) if args.only_area is not None else None
    exclude=(args.exclude_area,args.exclude_flux) if args.exclude_area is not None else None
    result=run(args.root,args.design,args.workers,args.days,only,exclude)
    raise SystemExit(0 if result['status']=='passed' else 1)
