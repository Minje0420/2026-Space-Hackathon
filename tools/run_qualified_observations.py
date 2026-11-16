"""Execute a declared design through qualified windows, scheduling and power.verify.

500km control and changed-altitude/free-roll designs retain the 0.8deg/s,
1.15 safety factor,30deg pointing and30deg Sun constraints. No flight or
actual-facility/image-success claim is inferred from this numerical experiment.
"""
import argparse
from copy import deepcopy
from datetime import datetime,timezone
from pathlib import Path
import sys
import time
import traceback
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from interface_sdk.runtime import write_json,write_artifact
from interface_sdk.validation import canonical_hash,contract_hash,file_hash,load_json,read_artifact
from interface_sdk.semantics import validate_relations
from run_pipeline import artifact_reference
from tools.verify_orbit_handoff import _case,_parameters,execute_step,window_metrics


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--altitude-km',type=float,default=500.)  # 제안서 표 4: 고도 약 500 km
    parser.add_argument('--roll-reference',choices=['projected_gcrs_north','parallel_transport'],default='parallel_transport')
    parser.add_argument('--exposure-s',type=float,default=80.)  # 제안서 표 10: 정량 응시 약 80초 (2026-11-16 팀 결정으로 운용은 점검 10 s, 이 도구는 긴 응시 검증용)
    parser.add_argument('--reference-step-s',type=float,default=.1)
    parser.add_argument('--raan-deg',type=float,nargs=3,default=[0.,120.,240.])
    parser.add_argument('--balanced-tasking',action='store_true',help='sat-A target1,sat-B target2,sat-C reserve; no duplicate-view count inflation')
    parser.add_argument('--allow-empty-control',action='store_true')
    parser.add_argument('--timeout-s',type=float,default=1800.)
    parser.add_argument('--rate-criterion',choices=['mission_target','hardware_capability'],default='mission_target',
                        help='mission_target: historical hard 0.8deg/s limit; hardware_capability: 0.8deg/s is the expected required rate and the limit is min(wheel capacity, star tracker rate)')
    parser.add_argument('--star-tracker-max-rate-deg-s',type=float,default=3.0)
    parser.add_argument('--stare-rate-target-deg-s',type=float,default=None,
                        help='Override mission stare_peak_rate_target_deg_s (team decision 2026-11-15: 1.1)')
    parser.add_argument('--adcs-natural-frequency',type=float,default=None,
                        help='override ADCS gains: kp=J*wn^2, kd=2*zeta*J*wn (rad/s)')
    parser.add_argument('--adcs-damping',type=float,default=None)
    parser.add_argument('--exposure-mode',choices=['fixed','cap_to_window'],default='fixed',
                        help='cap_to_window: each window requests min(exposure, window length floored to 0.1 s)')
    args=parser.parse_args()
    output=(ROOT/args.output).resolve()
    if not output.is_relative_to(ROOT) or output.exists():
        raise ValueError('Choose a NEW output folder within project')
    if not 0<args.exposure_s or not 500<=args.altitude_km<=1500:
        raise ValueError('Positive exposure; declared altitude must be500..1500km')
    output.mkdir(parents=True,exist_ok=False)
    mission=_case()
    mission['mission_id']=f'qualified-design-{args.altitude_km:g}km-{args.roll_reference}-v3'
    if args.stare_rate_target_deg_s is not None:
        if not args.stare_rate_target_deg_s>0:
            raise ValueError('stare rate target must be positive')
        mission['constraints']['stare_peak_rate_target_deg_s']=float(args.stare_rate_target_deg_s)
    for index,satellite in enumerate(mission['satellites']):
        satellite['altitude_m']=args.altitude_km*1000.
        satellite['raan_deg']=float(args.raan_deg[index])
    mission['assumptions']['design_change']=f'Explicit altitude {args.altitude_km:g}km and RAAN degrees {args.raan_deg};3sat count,40deg,u0 retained. Any changed altitude/node spacing is a redesign, not original500km/120deg target fulfillment.'
    mission['assumptions']['tasking']='sat-A assigned first facility,sat-B second facility,sat-C reserve' if args.balanced_tasking else 'All geometric parent windows nominated with equal task priority'
    mission['assumptions']['payload_roll']=('Roll is free for point-target tracking; images need geometric rotation correction; fixed-north sensor compatibility not established.' if args.roll_reference=='parallel_transport' else 'Original projected GCRS north roll maintained.')
    mission['assumptions']['scope']='Actual orbit/ADCS/budget/plan/verify numerical operations; synthetic facilities,clear sky,illustrative hardware,pre-acquired tracking entries; not image or methane success.'
    mission['assumptions']['resolution']=f'If optics unchanged,25m at500km scales to {25*args.altitude_km/500:g}m at this altitude;25m remains an unverified optical design target.'
    run_id='qualified-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    op,ap,pp=_parameters(args.reference_step_s)
    ap['roll_reference']=args.roll_reference
    ap['qualification_step_s']=min(.1,args.reference_step_s)
    if args.adcs_natural_frequency is not None:
        from adcs.src.dynamics import Config as _Cfg
        _J=np.diag(_Cfg.from_parameters(ap).J)
        _z=1.0 if args.adcs_damping is None else args.adcs_damping
        ap['kp_nm_rad']=(_J*args.adcs_natural_frequency**2).tolist()
        ap['kd_nms_rad']=(2*_z*_J*args.adcs_natural_frequency).tolist()
        ap['gain_design']=f'wn={args.adcs_natural_frequency:g} rad/s, zeta={_z:g} (2026-11-15 gain study, adcs/docs/GAIN_REDESIGN.md)'
    ap['tracking_rate_criterion']=args.rate_criterion
    ap['star_tracker_max_rate_deg_s']=args.star_tracker_max_rate_deg_s
    from adcs.src.dynamics import Config as _AdcsConfig
    from adcs.src.qualification import tracking_rate_limit
    rate_limit_rad_s,rate_basis=tracking_rate_limit(_AdcsConfig.from_parameters(ap),mission,ap)
    report={'status':'failed','schema_version':'1.1.0','run_id':run_id,'mission':mission,
      'mission_sha256':canonical_hash(mission),'contract_sha256':contract_hash(),
      'design':{'altitude_km':args.altitude_km,'raan_deg':args.raan_deg,'balanced_tasking':args.balanced_tasking,'roll_reference':args.roll_reference,'requested_exposure_s':args.exposure_s,
                'body_rate_limit_deg_s':float(np.rad2deg(rate_limit_rad_s)),'tracking_rate_basis':rate_basis,
                'exposure_mode':args.exposure_mode,'cost_safety_factor':ap.get('cost_safety_factor',1.15),
                'fixed_optics_pixel_estimate_m':25*args.altitude_km/500},'steps':[],
      'scope':'Five real numerical operations; full6stage/methane,actual facilities,weather,sensor/flight performance not established.'}
    started=time.perf_counter()
    write_json(output/'mission_snapshot.json',mission)
    def execute(step,module,operation,parameters,inputs):
        result,tables,entry=execute_step(output,step,module,operation,mission,parameters,inputs,run_id,sys.executable,args.timeout_s)
        report['steps'].append(entry)
        return result,tables
    def ref(step,result,name):
        return artifact_reference(output/'steps'/step/result['artifacts'][name]['path'],name,'derived',run_id,mission)
    try:
        orbit_result,orbit=execute('orbit','orbit','analyze',op,{})
        parents=orbit['observation_windows']; eph=orbit['ephemeris']
        report['geometric_windows']=window_metrics(parents)
        from adcs.src.model import analyze_qualified_intervals
        from orbit.src.model import AccessAnalysis
        local_request={'operation':'analyze','mission':mission,'parameters':ap}
        nominated=parents
        if args.balanced_tasking:
            assignment={mission['satellites'][0]['satellite_id']:mission['facilities'][0]['facility_id'],
                        mission['satellites'][1]['satellite_id']:mission['facilities'][1]['facility_id']}
            nominated=[w for w in parents if assignment.get(w['satellite_id'])==w['facility_id']]
        report['tasking_policy']={'nominated_parent_ids':[w['window_id'] for w in nominated],
          'not_nominated_parent_ids':[w['window_id'] for w in parents if w not in nominated],
          'reason':'Declared target assignment/reserve policy, before qualification; no feasibility or observation count claimed for untested parents'}
        qualified=analyze_qualified_intervals(local_request,{'ephemeris':eph,'observation_windows':nominated},validate_dynamics=True)
        write_json(output/'qualification.json',qualified)
        # Place each validated interval on the timeline. Never advertise the
        # longest duration on an unsplit parent window to a duration-only planner.
        physics=AccessAnalysis({'operation':'analyze','mission':mission,'parameters':op})
        sat_by_id={s['satellite_id']:s for s in mission['satellites']}
        facilities={f['facility_id']:f for f in mission['facilities']}
        children=[]; lineage=[]
        for parent_record in qualified['windows']:
            for index,interval in enumerate(parent_record['validated_intervals']):
                start,end=interval['start_s']+.02,interval['end_s']-.02
                if end-start<=0:
                    continue
                times=np.linspace(start,end,max(9,int(np.ceil((end-start)/.1))+1))
                state=physics.propagator.state(sat_by_id[parent_record['satellite_id']],times)
                positions=np.einsum('nij,nj->ni',physics.frames.rotation(times),state[:,:3])
                margins,off,sun=physics.geometry(positions,physics.frames.sun_itrs(times),facilities[parent_record['facility_id']])
                if np.min(margins)<-1e-10:
                    raise AssertionError('Child geometry does not satisfy original physical conditions')
                child={'window_id':f"qualified:{parent_record['parent_window_id']}:{index+1}",
                   'satellite_id':parent_record['satellite_id'],'facility_id':parent_record['facility_id'],
                   'start_s':float(start),'end_s':float(end),'off_nadir_max_deg':float(np.max(off)),
                   'sun_elevation_min_deg':float(np.min(sun)),'cloud_fraction':0.}
                children.append(child)
                lineage.append({'window_id':child['window_id'],'parent_window_id':parent_record['parent_window_id'],
                   'parent_start_s':parent_record['parent_start_s'],'parent_end_s':parent_record['parent_end_s'],
                   'start_s':start,'end_s':end,'extra_inward_numerical_guard_s':.02,
                   'source':'explicit dynamically validated interval; shared ADCS re-run follows'})
        derived=output/'derived'; derived.mkdir()
        write_artifact(derived/'observation_windows.csv','observation_windows',children)
        write_json(derived/'lineage.json',{'mission_sha256':canonical_hash(mission),'parents_artifact_sha256':orbit_result['artifacts']['observation_windows']['sha256'],
                   'qualified_artifact_sha256':file_hash(derived/'observation_windows.csv'),'windows':lineage})
        child_ref=artifact_reference(derived/'observation_windows.csv','observation_windows','derived',run_id,mission)
        input_adcs={'ephemeris':ref('orbit',orbit_result,'ephemeris'),'observation_windows':child_ref}
        adcs_result,adcs=execute('adcs','adcs','analyze',ap,input_adcs)
        track={row['window_id']:row for row in adcs['tracking_capability']}
        report['qualified_children']=window_metrics(children)
        report['tracking_rows']=adcs['tracking_capability']
        def requested(w):
            length=float(w['end_s'])-float(w['start_s'])
            # Floor to 0.1 s so external fixed-step replays (0.01 s plant / 0.1 s control) cover it exactly.
            return args.exposure_s if args.exposure_mode=='fixed' else min(args.exposure_s,np.floor(length*10+1e-9)/10)
        durations={w['window_id']:requested(w) for w in children}
        report['design']['per_window_exposure_s']=durations
        capable=[w for w in children if track[w['window_id']]['max_tracking_s']>=durations[w['window_id']]-1e-9]
        report['exposure_capable_windows']=len(capable)
        power_result,power=execute('power_budget','power','budget',pp,{'ephemeris':ref('orbit',orbit_result,'ephemeris')})
        schedule_parameters={'algorithm':'transition_aware','requested_duration_s':args.exposure_s,
            'observation_mode':'quantification','observation_extra_power_w':pp['imaging_incremental_w']['quantification'],
            'max_cloud_fraction':0.,'extra_settling_s':0.,'energy_reserve_wh':0.,'beam_width':256,
            'priority_weights':{'base':1.,'risk':0.,'age':0.,'repair':0.},
            'facility_priorities':{f['facility_id']:{'base_priority':1.,'risk_score':0.,'age_days':0.,'repair_priority':0.} for f in mission['facilities']}}
        # Only use accepted priority fields; no preference was fitted to a ratio.
        schedule_parameters.pop('facility_priorities')
        if args.exposure_mode=='cap_to_window':
            schedule_parameters['window_parameters']={wid:{'requested_duration_s':d} for wid,d in durations.items()
                                                      if d<args.exposure_s}
        scheduling_inputs={'observation_windows':child_ref,
            'tracking_capability':ref('adcs',adcs_result,'tracking_capability'),
            'maneuver_estimates':ref('adcs',adcs_result,'maneuver_estimates'),
            'energy_budget':ref('power_budget',power_result,'energy_budget')}
        schedule_result,schedule=execute('scheduling','scheduling','plan',schedule_parameters,scheduling_inputs)
        verify_inputs={'ephemeris':ref('orbit',orbit_result,'ephemeris'),'observation_windows':child_ref,
            'maneuver_estimates':ref('adcs',adcs_result,'maneuver_estimates'),
            'observation_schedule':ref('scheduling',schedule_result,'observation_schedule')}
        verify_result,verified=execute('power_verify','power','verify',pp,verify_inputs)
        if canonical_hash(power_result['parameters'])!=canonical_hash(verify_result['parameters']):
            raise AssertionError('Power budget/verify parameters differ')
        validate_relations({'mission':mission},{**orbit,**adcs,**power,**schedule,'observation_windows':children})
        observations=schedule['observation_schedule']
        report['schedule']=observations
        report['schedule_count']=len(observations)
        report['facility_scheduled_counts']={f['facility_id']:sum(o['facility_id']==f['facility_id'] for o in observations) for f in mission['facilities']}
        report['facility_scheduled_distinct_accesses']={}
        for facility in mission['facilities']:
            intervals=sorted((o['start_s'],o['end_s']) for o in observations if o['facility_id']==facility['facility_id'])
            merged=[]
            for start,end in intervals:
                if merged and start<=merged[-1][1]: merged[-1][1]=max(end,merged[-1][1])
                else: merged.append([start,end])
            report['facility_scheduled_distinct_accesses'][facility['facility_id']]=len(merged)
        report['power_assessment']=verified['power_assessment']
        if not args.allow_empty_control and (not observations or not capable):
            raise AssertionError('Design has no scheduled exposure meeting the unchanged mission constraints')
        if not verified['power_assessment']['feasible'] or verified['power_assessment']['requires_replan']:
            raise AssertionError('Selected schedule failed power.verify')
        for obs in observations:
            if obs['end_s']-obs['start_s']<durations[obs['window_id']]-1e-8:
                raise AssertionError('Exposure silently shortened')
            if track[obs['window_id']]['peak_rate_rad_s']>rate_limit_rad_s+1e-12:
                raise AssertionError('Rate constraint violated')
        source=[Path(__file__),ROOT/'tools/verify_orbit_handoff.py']
        for module in ['orbit','adcs','power','scheduling']:
            source.extend(sorted((ROOT/module/'src').glob('*.py')))
            source.append(ROOT/module/'requirements.txt')
        report['source_sha256']={p.relative_to(ROOT).as_posix():file_hash(p) for p in source}
        report['constraints_satisfied']=bool(observations and capable)
        report['status']='passed'
    except Exception as error:
        report['error']=str(error); report['traceback']=traceback.format_exc()
        raise
    finally:
        report['elapsed_s']=time.perf_counter()-started
        write_json(output/'qualified_observation_result.json',report)
        print({'status':report['status'],'scheduled':report.get('schedule_count'),'exposure_s':args.exposure_s,'report':str(output/'qualified_observation_result.json')},flush=True)


if __name__=='__main__':
    main()
