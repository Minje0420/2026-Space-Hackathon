"""Replay each selected exposure at its exact start/end with declared ADCS.

The replay starts on the declared acquired reference with configured wheel
momentum. It does not validate initial acquisition or continuous wheel history.
All sampled limits remain unchanged, including the conservative body-rate test.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime,timezone
from pathlib import Path
import sys
import time
import traceback

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from interface_sdk.runtime import load_inputs,write_json
from interface_sdk.validation import load_json,file_hash,read_artifact,canonical_hash
from interface_sdk.semantics import validate_relations
from run_pipeline import verify_result
from adcs.src.model import _reference_map
from adcs.src.dynamics import Config,State,simulate
from adcs.src.qualification import tracking_rate_limit


def require(ok,message):
    if not ok:
        raise AssertionError(message)


def within_project(value):
    path=(ROOT/Path(value)).resolve()
    require(path.is_relative_to(ROOT),'Paths must remain inside methane_project')
    return path


def save_trace(path,trace):
    columns=['time_s','q_w','q_x','q_y','q_z','omega_x_rad_s','omega_y_rad_s','omega_z_rad_s',
             'body_rate_norm_rad_s','attitude_error_rad','pointing_error_rad','rate_error_rad_s',
             'additional_bus_energy_wh']
    wheels=trace['h'].shape[1]
    columns += [f'wheel_{i+1}_momentum_nms' for i in range(wheels)]
    columns += [f'wheel_{i+1}_torque_nm' for i in range(wheels)]
    with path.open('w',encoding='utf8',newline='') as handle:
        writer=csv.writer(handle)
        writer.writerow(columns)
        for i,t in enumerate(trace['time_s']):
            writer.writerow([float(t),*map(float,trace['q'][i]),*map(float,trace['w'][i]),
               float(np.linalg.norm(trace['w'][i])),float(trace['attitude_error_rad'][i]),
               float(trace['pointing_error_rad'][i]),float(trace['rate_error_rad_s'][i]),
               float(trace['energy_wh'][i]),*map(float,trace['h'][i]),*map(float,trace['u'][i])])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path,help='Completed qualified_observation_result.json')
    parser.add_argument('--output',type=Path,help='New output folder inside project')
    args=parser.parse_args()
    input_path=within_project(args.input)
    completed=load_json(input_path)
    require(completed.get('status')=='passed' and completed.get('constraints_satisfied') is True,
            'A passed design with an actual nonempty qualified schedule is required')
    source=input_path.parent
    output=within_project(args.output or Path('outputs')/('selected_replay_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')))
    output.mkdir(parents=True,exist_ok=False)
    started=time.perf_counter()
    report={'status':'failed','created_at_utc':datetime.now(timezone.utc).isoformat(),
       'input_result':input_path.relative_to(ROOT).as_posix(),'input_result_sha256':file_hash(input_path),
       'entry_scope':'Exact scheduled start/end; pre-acquired reference attitude/rate and configured initial wheel state for each observation',
       'limitations':'Sampled closed-loop replay; not continuous-time extrema proof, initial acquisition, linked transition state, or continuous wheel history',
       'observations':[]}
    try:
        declared=completed['source_sha256']
        for name,digest in declared.items():
            require(file_hash(within_project(name))==digest,'Production source changed since design execution: '+name)
        source_paths=[within_project(name) for name in declared]+[Path(__file__).resolve()]
        before={p.relative_to(ROOT).as_posix():file_hash(p) for p in source_paths}
        report['source_sha256_before']=before
        request_path=source/'requests/adcs.json'
        request=load_json(request_path)
        _,inputs,_=load_inputs(request,request_path)
        require(request['mission']==completed['mission'],'ADCS request mission differs from design result')
        require(request['run_id']==completed['run_id'],'ADCS run identity differs from design result')
        mission=request['mission']; parameters=request['parameters']
        require(canonical_hash(mission)==completed['mission_sha256'],'Mission digest mismatch')
        scheduling_result=verify_result(source/'steps/scheduling/result.json',request['run_id'],mission,'model','scheduling','plan')
        schedule=read_artifact(source/'steps/scheduling'/scheduling_result['artifacts']['observation_schedule']['path'],'observation_schedule')
        require(schedule and schedule==completed['schedule'],'Stored schedule is empty or differs from declared result')
        adcs_result=verify_result(source/'steps/adcs/result.json',request['run_id'],mission,'model','adcs','analyze')
        tracking=read_artifact(source/'steps/adcs'/adcs_result['artifacts']['tracking_capability']['path'],'tracking_capability')
        transitions=read_artifact(source/'steps/adcs'/adcs_result['artifacts']['maneuver_estimates']['path'],'maneuver_estimates')
        validate_relations(request,{**inputs,'observation_schedule':schedule,'tracking_capability':tracking,'maneuver_estimates':transitions})
        report['request_sha256']=file_hash(request_path)
        report['schedule_sha256']=scheduling_result['artifacts']['observation_schedule']['sha256']
        report['mission_sha256']=canonical_hash(mission)
        report['roll_reference']=parameters.get('roll_reference','projected_gcrs_north')
        config=Config.from_parameters(parameters)
        references=_reference_map(mission,parameters,inputs['observation_windows'],inputs['ephemeris'])
        factor=float(parameters.get('cost_safety_factor',1.15))
        rate_limit,rate_basis=tracking_rate_limit(config,mission,parameters)
        report['tracking_rate_basis']=rate_basis
        attitude_tolerance=float(parameters.get('pointing_tolerance_rad',.001))
        rate_error_tolerance=float(parameters.get('rate_tolerance_rad_s',.0005))
        require(factor>=1.15-1e-12,'Safety factor was relaxed')
        require(rate_basis['criterion']=='hardware_capability' or
                abs(rate_limit-np.deg2rad(mission['constraints']['stare_peak_rate_target_deg_s']))<1e-12,'Rate constraint differs from mission')
        require(abs(rate_limit-np.deg2rad(completed['design']['body_rate_limit_deg_s']))<1e-9,'Rate limit differs from design run')
        per_window=completed['design'].get('per_window_exposure_s',{})
        windows={w['window_id']:w for w in inputs['observation_windows']}
        for index,observation in enumerate(schedule,1):
            start,end=float(observation['start_s']),float(observation['end_s'])
            window=windows[observation['window_id']]
            require(window['start_s']<=start<end<=window['end_s'],'Scheduled exposure escaped qualified window')
            require(end-start>=per_window.get(observation['window_id'],completed['design']['requested_exposure_s'])-1e-8,'Requested exposure was shortened')
            reference=references[(observation['satellite_id'],observation['facility_id'])]
            q,w,_=reference(start)
            result=simulate(config,reference,start,end,State(q.copy(),w.copy(),config.h0.copy()))
            trace=result['trace']
            require(abs(float(trace['time_s'][0])-start)<1e-10 and abs(float(trace['time_s'][-1])-end)<1e-10,
                    'Replay did not cover exact scheduled exposure')
            require(all(np.all(np.isfinite(v)) for v in trace.values()),'Non-finite dynamics trace')
            raw_rate=float(np.max(np.linalg.norm(trace['w'],axis=1)))
            attitude=float(np.max(trace['attitude_error_rad']))
            pointing=float(np.max(trace['pointing_error_rad']))
            rate_error=float(np.max(trace['rate_error_rad_s']))
            h=np.max(np.abs(trace['h']),axis=0)
            u=np.max(np.abs(trace['u']),axis=0)
            checks={
              'geometry':bool(reference.visible(start,end,mission['constraints']['off_nadir_max_deg'])),
              'conservative_body_rate':bool(factor*raw_rate<=rate_limit),
              'conservative_attitude_error':bool(factor*attitude<=attitude_tolerance),
              'conservative_pointing_error':bool(factor*pointing<=attitude_tolerance),
              'conservative_rate_error':bool(factor*rate_error<=rate_error_tolerance),
              'conservative_wheel_headroom':bool(np.all(factor*h<config.h_limit*(1-1e-7))),
              'conservative_wheel_torque':bool(np.all(factor*u<=config.u_limit+1e-12)),
              'quaternion_normalization':bool(np.max(np.abs(np.linalg.norm(trace['q'],axis=1)-1))<1e-10)}
            path=output/f'observation_{index:03d}_trace.csv'
            save_trace(path,trace)
            item={'observation_id':observation['observation_id'],'window_id':observation['window_id'],
               'satellite_id':observation['satellite_id'],'facility_id':observation['facility_id'],
               'start_s':start,'end_s':end,'duration_s':end-start,'checks':checks,
               'passed':all(checks.values()),'safety_factor':factor,'body_rate_limit_deg_s':float(np.rad2deg(rate_limit)),
               'rate_criterion':rate_basis['criterion'],'mission_expected_rate_deg_s':float(np.rad2deg(rate_basis['mission_expected_rate_rad_s'])),
               'raw_peak_body_rate_deg_s':float(np.rad2deg(raw_rate)),
               'conservative_peak_body_rate_deg_s':float(np.rad2deg(factor*raw_rate)),
               'conservative_attitude_error_rad':factor*attitude,'conservative_pointing_error_rad':factor*pointing,
               'conservative_rate_error_rad_s':factor*rate_error,
               'conservative_wheel_momentum_nms':(factor*h).tolist(),
               'conservative_wheel_torque_nm':(factor*u).tolist(),
               'incremental_bus_energy_wh':float(trace['energy_wh'][-1]),
               'integration_step_s':config.dt,'trace_samples':len(trace['time_s']),
               'trace_path':path.name,'trace_sha256':file_hash(path)}
            report['observations'].append(item)
            require(item['passed'],'Selected observation failed closed-loop replay: '+str(checks))
            print(f"{observation['observation_id']}: exact {end-start:.6f}s replay passed; conservative body rate {factor*raw_rate*180/np.pi:.6f}deg/s",flush=True)
        after={p.relative_to(ROOT).as_posix():file_hash(p) for p in source_paths}
        report['source_sha256_after']=after
        require(before==after,'Source changed during selected-exposure validation')
        report['all_sources_unchanged']=True
        report['observation_count']=len(report['observations'])
        report['status']='passed'
    except Exception as error:
        report['error']=str(error)
        report['traceback']=traceback.format_exc()
        raise
    finally:
        report['elapsed_s']=time.perf_counter()-started
        write_json(output/'selected_observation_validation.json',report)
        print({'status':report['status'],'output':str(output),'observations':len(report['observations'])},flush=True)


if __name__=='__main__':
    main()
