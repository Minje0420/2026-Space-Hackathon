"""External validation orchestration, with honest blocked/runtime statuses."""
from copy import deepcopy
from datetime import datetime,timezone
import importlib.metadata
import json,platform,re,sys,traceback
from pathlib import Path
import numpy as np

from _interface.runtime import load_inputs
from _interface.validation import load_json,canonical_hash
from src.dynamics import Config,State,initial_state,simulate,quat_normalize
from src.model import _reference_map,acquired_state
from .plant import run_plant,runtime_metadata,mapping_checks
from .comparison import simulate_causal,compare_traces,metrics,qualify
from .artifacts import (sha,write_json,write_trace,read_trace,plot_comparison,plot_local_sampling,
                        export_attitude,scenario_attitude_metadata)

ROOT=Path(__file__).resolve().parents[2]


def read_request(path):
    path=Path(path).resolve(); request=load_json(path)
    if request.get('validation_schema_version')!='1.0' or request.get('module')!='adcs':
        raise ValueError('External request must be ADCS validation_schema_version 1.0')
    for key in ('run_id','case_id'):
        if not isinstance(request.get(key),str) or not re.fullmatch(r'[A-Za-z0-9_.-]+',request[key]):
            raise ValueError('Safe nonempty run_id/case_id required')
    scenarios=request.get('scenarios')
    if not isinstance(scenarios,list) or not scenarios:
        raise ValueError('At least one external scenario is required')
    ids=[s.get('case_id') for s in scenarios]
    if any(not isinstance(sid,str) or sid in ('.','..') or not re.fullmatch(r'[A-Za-z0-9_.-]+',sid) for sid in ids):
        raise ValueError('Unsafe scenario case_id')
    if len({sid.casefold() for sid in ids})!=len(ids): raise ValueError('Duplicate scenario case_id')
    adcs_path=(path.parent/request['adcs_request']).resolve()
    adcs=load_json(adcs_path)
    _,inputs,provenance=load_inputs(adcs,adcs_path)
    criteria_path=(path.parent/request['criteria']).resolve(); criteria=load_json(criteria_path)
    hashes={'validation_request':sha(path),'adcs_request':sha(adcs_path),'criteria':sha(criteria_path),
        'mission':canonical_hash(adcs['mission']),'parameters':canonical_hash(adcs['parameters'])}
    hashes.update({f'input:{row["name"]}':row['sha256'] for row in provenance})
    for source in ('dynamics.py','geometry.py','frames.py','qualification.py','model.py'):
        hashes['source:'+source]=sha(ROOT/'src'/source)
    for source in sorted((ROOT/'validation'/'basilisk').glob('*.py')):
        hashes['adapter:'+source.name]=sha(source)
    hashes['adapter:validate_external.py']=sha(ROOT/'validate_external.py')
    for scenario in request['scenarios']:
        if not re.fullmatch(r'[A-Za-z0-9_.-]+',scenario['case_id']): raise ValueError('Unsafe scenario case_id')
        if 'frozen_reference_trace' in scenario:
            hashes['frozen:'+scenario['case_id']]=sha(path.parent/scenario['frozen_reference_trace'])
    return request,adcs,inputs,criteria,hashes


def scenario_setup(scenario,config,references,windows):
    kind=scenario['type']; start=float(scenario['start_s']); end=float(scenario['end_s'])
    if kind in ('tracking','transition'):
        window=windows[scenario['window_id']]
        reference=references[(window['satellite_id'],window['facility_id'])]
        if kind=='transition':
            source=windows[scenario['source_window_id']]
            source_ref=references[(source['satellite_id'],source['facility_id'])]
            state=acquired_state(config,source_ref,start)
        else:
            if start<window['start_s']-1e-8 or end>window['end_s']+1e-8:
                raise ValueError('Selected exact observation lies outside parent window')
            state=acquired_state(config,reference,start)
        return reference,state,None,window
    state=State(quat_normalize(scenario.get('initial_quaternion_wxyz',config.q0)),
        np.asarray(scenario.get('initial_body_rate_rad_s',config.w0),dtype=float),
        np.asarray(scenario.get('initial_wheel_momentum_nms',config.h0),dtype=float))
    q=quat_normalize(scenario.get('reference_quaternion_wxyz',state.q))
    reference=lambda t:(q.copy(),np.zeros(3),np.zeros(3))
    torque=np.zeros_like(config.h0) if kind=='coast' else (
        np.asarray(scenario['wheel_torque_nm'],dtype=float) if kind=='constant_torque' else None)
    if kind not in ('coast','constant_torque','static'): raise ValueError('Unsupported external scenario')
    return reference,state,torque,None


def execute(path,output):
    path=Path(path).resolve(); output=Path(output).resolve()
    if not output.is_relative_to(ROOT) or output.is_relative_to(ROOT/'_interface'):
        raise ValueError('Outputs must stay in ADCS and outside its read-only _interface')
    if output.exists(): raise FileExistsError('Choose a new external output directory')
    request,adcs,inputs,criteria,hashes=read_request(path)
    output.mkdir(parents=True)
    write_json(output/'validation_request.json',request)
    write_json(output/'criteria_frozen.json',criteria)
    versions={'python':platform.python_version(),'interpreter':sys.executable,'platform':platform.platform(),
              'numpy':np.__version__,'criteria_sha256_before_execution':hashes['criteria']}
    for name in ('scipy','astropy','pyerfa','bsk'):
        try: versions[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError: versions[name]=None
    summary={'validation_schema_version':'1.0','module':'adcs','run_id':request['run_id'],
        'case_id':request['case_id'],'status':'not_run','tool_versions':versions,'input_hashes':hashes,
        'criteria':criteria,'metrics':{},'artifacts':{},'limitations':[
            'Independent pre-acquired observation starts and reset configured h0; no continuous wheel-history verification',
            'Perfect state knowledge, balanced rigid wheels, no friction/imbalance/flexible jitter or hardware certification',
            'Same existing reference guidance feeds both plants; this does not independently validate orbit/LOS/EOP',
            'External causal control differs from original midpoint policy; matched local causal comparison is separately identified',
            'Relative physical wheel speed differs from the reduced h/Js approximation; original inputs are not retuned'],
        'external_runtime_executed':False,'generated_utc':datetime.now(timezone.utc).isoformat(),'scenarios':[]}
    write_json(output/'validation_summary.json',summary)
    backend_error=None
    try:
        versions['Basilisk']=runtime_metadata()
        if versions['Basilisk']['version']!='2.12.2':
            raise RuntimeError('This validation pins official bsk==2.12.2; unexpected distribution version')
        maps=mapping_checks(); write_json(output/'mapping_checks.json',maps)
        mapping_pass=(maps['active_dcm_vs_bsk_passive_transpose_max_abs']<=criteria['mapping']['rotation_vector_error_rad']
            and maps['quaternion_roundtrip_max_rad']<=criteria['mapping']['rotation_vector_error_rad']
            and maps['wheel_state_roundtrip_max_nms']<=criteria['mapping']['wheel_state_roundtrip_nms']
            and maps['q_minus_q_mrp_max_abs']<=criteria['mapping']['quaternion_double_cover_rad']
            and maps['rpm_rad_s_roundtrip_max_abs']<=criteria['mapping']['rpm_roundtrip_rad_s'])
        summary['metrics']['mapping']={'checks':maps,'passed':mapping_pass}
        if not mapping_pass: raise ValueError('Installed Basilisk convention mapping failed fixed tolerances')
    except (ImportError,RuntimeError) as exc:
        backend_error=f'{type(exc).__name__}: {exc}'
        summary['runtime_blocker']=backend_error
        (output/'runtime_error.log').write_text(traceback.format_exc(),encoding='utf8')
    except Exception as exc:
        summary['status']='failed'; summary['runtime_error']=repr(exc)
        write_json(output/'validation_summary.json',summary); return summary

    config=Config.from_parameters(adcs['parameters'])
    if not np.allclose(config.boresight,[0,0,1]): raise ValueError('Reference guidance only supports +Z boresight')
    windows={w['window_id']:w for w in inputs['observation_windows']}
    references=_reference_map(adcs['mission'],adcs['parameters'],list(windows.values()),inputs['ephemeris'])
    settings=request['settings']; plant_dt=float(settings['plant_step_s']); control_dt=float(settings['control_step_s'])
    for scenario in request['scenarios']:
        folder=output/scenario['case_id'];folder.mkdir()
        record={'case_id':scenario['case_id'],'type':scenario['type'],'status':'not_run',
            'requested_interval_s':[scenario['start_s'],scenario['end_s']], 'external_runtime_executed':False}
        summary['scenarios'].append(record)
        print('scenario',scenario['case_id'],flush=True)
        try:
            reference,state,torque,window=scenario_setup(scenario,config,references,windows)
            start,end=float(scenario['start_s']),float(scenario['end_s'])
            original=None
            write_json(folder/'initial_state.json',{'source':'exact scenario/acquired reference entry',
                'quaternion_wxyz':state.q,'body_rate_rad_s':state.w,'absolute_wheel_momentum_nms':state.h,
                'relative_wheel_speed_rad_s':state.h/config.Js-config.A.T@state.w,
                'effective_inertia_kg_m2':config.J,'planned_Basilisk_locked_inertia_kg_m2':config.J+config.A@np.diag(config.Js)@config.A.T,
                'wheel_axes_body':config.A.T,'spin_inertia_kg_m2':config.Js,
                'torque_limit_nm':config.u_limit,'absolute_momentum_limit_nms':config.h_limit,
                'relative_speed_limit_rad_s':config.speed_limit,
                'external_runtime_available':backend_error is None})
            local=simulate_causal(config,reference,start,end,state,plant_dt,control_dt,
                                  config.controller_mode,torque)
            write_trace(folder/'local_matched_causal_trace.csv',local['trace'])
            record['local_causal']=metrics(local['trace'],config,adcs['parameters'])
            if scenario['type'] not in ('coast','constant_torque'):
                original=simulate(config,reference,start,end,state)
                write_trace(folder/'local_native_midpoint_trace.csv',original['trace'])
                record['local_native_midpoint']=original['summary']
                record['local_native_midpoint']['settling_s_including_hold']=metrics(original['trace'],config,adcs['parameters'])['settling_s_including_hold']
                replay=dict(original['trace'])
                replay['wheel_speed_rad_s']=replay['h']/config.Js-replay['w']@config.A
                policy_check=compare_traces(replay,local['trace'],criteria['matched_causal'])
                policy_check['scope']='Different control sampling policies; diagnostic only, excluded from external verdict'
                record['local_midpoint_vs_causal']=policy_check
                if 'frozen_reference_trace' in scenario:
                    frozen=read_trace(path.parent/scenario['frozen_reference_trace'],config)
                    check=compare_traces(replay,frozen,criteria['matched_causal'])
                    check['scope']='Existing local midpoint replay versus frozen v4; not external validation'
                    record['frozen_native_replay_comparison']=check
                    if not check['passed']: raise ValueError('Frozen v4 local replay differs beyond fixed tolerance')
            if window is not None and scenario['type']=='tracking':
                record['local_qualification']=qualify(local['trace'],config,adcs['mission'],adcs['parameters'],reference,window)
            if backend_error:
                record['status']='blocked'; record['blocker']=backend_error
                record['external_metrics']=None
                if (folder/'local_native_midpoint_trace.csv').exists():
                    plot_local_sampling(folder,scenario['case_id'])
                continue
            satellite_id=scenario.get('satellite_id',adcs['mission']['satellites'][0]['satellite_id'])
            mass=next(s['mass_kg'] for s in adcs['mission']['satellites'] if s['satellite_id']==satellite_id)
            external=run_plant(config,reference,start,end,state,plant_dt,control_dt,
                               config.controller_mode,torque,mass_kg=mass)
            record['external_runtime_executed']=True; summary['external_runtime_executed']=True
            write_trace(folder/'basilisk_control_trace.csv',external['trace'])
            write_trace(folder/'basilisk_native_state_and_torque.csv',external['native_trace'])
            write_json(folder/'plant_mapping.json',external['mapping'])
            record['external_metrics']=metrics(external['native_trace'],config,adcs['parameters'])
            record['external_metrics'].update(external['summary'])
            comparison=compare_traces(external['trace'],local['trace'],criteria['matched_causal'])
            es=record['external_metrics']['settling_s_including_hold'];ls=record['local_causal']['settling_s_including_hold']
            comparison['settling_difference_s']=None if es is None or ls is None else abs(es-ls)
            comparison['settling_comparison_pass']=(es is None and ls is None) or (
                es is not None and ls is not None and abs(es-ls)<=criteria['matched_causal']['settling_difference_s'])
            record['comparison']=comparison
            if original is not None:
                diagnostic=compare_traces(external['trace'],replay,criteria['matched_causal'])
                diagnostic['scope']='External causal versus existing midpoint policy; diagnostic only, excluded from external verdict'
                record['external_vs_existing_midpoint']=diagnostic
            passed=comparison['passed'] and comparison['settling_comparison_pass']
            if scenario['type'] in ('coast','constant_torque'):
                record['conservation_pass']=external['summary']['max_inertial_momentum_drift_nms']<=criteria['conservation']['angular_momentum_inertial_drift_nms']
                passed=passed and record['conservation_pass']
            if scenario['type']=='tracking':
                qualification=qualify(external['native_trace'],config,adcs['mission'],adcs['parameters'],reference,window)
                record['external_qualification']=qualification
                expected=scenario.get('expected_mission_qualified')
                record['expected_qualification_matches']=expected is None or qualification['mission_qualified']==expected
                passed=passed and record['expected_qualification_matches']
            if scenario['type'] in ('static','transition'):
                record['transition_20s_goal_pass']=es is not None and es<=adcs['mission']['constraints']['transition_time_target_s'][1]
                passed=passed and record['transition_20s_goal_pass']
            record['status']='passed' if passed else 'failed'
            plot_comparison(folder/'comparison.png',external['trace'],local['trace'],scenario['case_id'])
            export_attitude(folder,external['native_trace'],adcs['mission'],satellite_id,hashes,
                            scenario.get('observation_id'),**scenario_attitude_metadata(scenario,state))
        except Exception as exc:
            record['status']='failed';record['error']=f'{type(exc).__name__}: {exc}'
            (folder/'execution_error.log').write_text(traceback.format_exc(),encoding='utf8')
        finally:
            write_json(folder/'scenario_summary.json',record)
            write_json(output/'validation_summary.json',summary)
    states=[s['status'] for s in summary['scenarios']]
    summary['status']='failed' if 'failed' in states else ('blocked' if 'blocked' in states else 'passed')
    summary['metrics']['scenarios_total']=len(states)
    summary['metrics']['externally_executed']=sum(s['external_runtime_executed'] for s in summary['scenarios'])
    if backend_error:
        summary['limitations'].append('Basilisk was not executed. Local traces are preparation evidence only; no external attitude handoff files exist.')
    summary['artifacts']={p.relative_to(output).as_posix():{'sha256':sha(p),'bytes':p.stat().st_size}
                          for p in output.rglob('*') if p.is_file() and p!=output/'validation_summary.json'}
    write_json(output/'validation_summary.json',summary)
    return summary
