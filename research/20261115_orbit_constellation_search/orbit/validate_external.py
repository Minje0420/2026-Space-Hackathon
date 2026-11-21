"""Run actual NASA GMAT and compare with orbit without changing contract 1.1.0."""
import argparse
from copy import deepcopy
from datetime import datetime,timezone
from importlib.metadata import version
import json
from pathlib import Path
import shutil
import sys
import traceback
import numpy as np

from _interface.runtime import load_inputs
from _interface.validation import canonical_hash,contract_hash,load_json
from src.dynamics import Propagator
from src.model import sample_times
from validation.gmat.io import artifacts,digest,reference,write_json
from validation.gmat.generator import generate_script
from validation.gmat.parser import parse_report,ReportTrajectory
from validation.gmat.runner import discover_executable,run_gmat,version_probe,ExternalUnavailable
from validation.gmat.comparison import compare_states,compare_windows,local_at_report_times

ROOT=Path(__file__).resolve().parent


def protected_hashes():
    paths=[ROOT/'run.py',ROOT/'requirements.txt',ROOT/'validate_external.py',*sorted((ROOT/'validation'/'gmat').glob('*.py')),
           ROOT/'validation'/'gmat'/'criteria.json',*sorted((ROOT/'src').glob('*.py')),*sorted((ROOT/'_interface').rglob('*.py')),
           ROOT/'_interface'/'contract.json',*sorted((ROOT/'_interface'/'schemas').glob('*.json'))]
    return {p.relative_to(ROOT).as_posix():digest(p) for p in paths}


def execute(input_path,output):
    input_path,output=Path(input_path).resolve(),Path(output).resolve()
    if not output.is_relative_to(ROOT) or output==ROOT:
        raise ValueError('External-validation output must be inside orbit')
    if output.exists():
        raise FileExistsError('Choose a NEW output directory: '+str(output))
    output.mkdir(parents=True)
    before=protected_hashes()
    summary=dict(validation_schema_version='1.0',module='orbit',run_id=None,case_id=None,status='not_run',
                 tool_versions={},input_hashes={},criteria={},metrics={},artifacts=[],limitations=[],
                 external_execution={'attempted':False,'completed_runs':0,'parsed_runs':0},
                 created_at_utc=datetime.now(timezone.utc).isoformat())
    write_json(output/'source_hashes_before.json',before)
    for relative in before:
        target=output/'source_snapshot'/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/relative,target)
    try:
        case=load_json(input_path)
        if case.get('validation_schema_version')!='1.0' or not case.get('run_id') or not case.get('case_id'):
            raise ValueError('External request requires validation_schema_version 1.0, run_id and case_id')
        summary.update(run_id=case['run_id'],case_id=case['case_id'])
        model_path=reference(input_path,case['request']); criteria_path=reference(input_path,case['criteria'])
        request=load_json(model_path); criteria=load_json(criteria_path)
        if request.get('module')!='orbit' or request.get('operation')!='analyze':
            raise ValueError('Expected orbit.analyze model request')
        load_inputs(request,model_path)  # Original SDK validation and relation/hash checks.
        actual=dict(schema_version=request['schema_version'],mission_sha256=canonical_hash(request['mission']),
                    parameters_sha256=canonical_hash(request['parameters']),contract_sha256=contract_hash(),model_run_id=request['run_id'])
        if case.get('expected')!=actual:
            raise ValueError('External expected mission/contract/parameters/run provenance mismatch')
        if criteria.get('validation_schema_version')!='1.0':
            raise ValueError('Invalid criteria version')
        summary['input_hashes']=dict(external_request_sha256=digest(input_path),model_request_sha256=digest(model_path),
                                     criteria_sha256=digest(criteria_path),**actual)
        summary['criteria']=criteria
        for src,name in [(input_path,'external_request.json'),(model_path,'model_request.json'),(criteria_path,'criteria.json')]:
            shutil.copyfile(src,output/name)
        comparison=case['comparison']; step=float(comparison['sample_step_s'])
        coarse_step=float(comparison['external_max_step_s']); fine_step=float(comparison['refined_max_step_s'])
        if not 0<step<=criteria['maximum_report_step_s'] or not 0<fine_step<coarse_step<=step:
            raise ValueError('Require actual step refinement and report cadence <= frozen criteria')
        if request['mission']['duration_s']>86400 or request['parameters'].get('event_tolerance_s',.001)>.001:
            raise ValueError('Case exceeds frozen one-day or event-tolerance scope')
        executable=discover_executable(case.get('gmat',{}),input_path)
        summary['tool_versions']=dict(python=sys.version,**{n:version(n) for n in ['numpy','scipy','astropy','pyerfa']},
                                     gmat=version_probe(executable,output),distribution_source=case['gmat']['source_url'])
        reports_by_level={}
        for level,maxstep,reportstep in [('coarse',coarse_step,step),('refined',fine_step,step/2)]:
            leveldir=output/level
            meta=generate_script(request,leveldir,max_step_s=maxstep,report_step_s=reportstep,
                                 axis_policy=case.get('gmat',{}).get('axis_policy','native_earth'),gmat_root=executable.parent.parent)
            write_json(leveldir/'configuration.json',meta)
            summary['external_execution']['attempted']=True
            run_gmat(executable,meta['script_path'],leveldir,case['gmat'].get('timeout_s',300))
            summary['external_execution']['completed_runs']+=1
            reports={}
            for sid,path in meta['reports'].items():
                reports[sid]=parse_report(path,columns=meta['report_columns'][sid],duration_s=request['mission']['duration_s'],
                                           sample_step_s=reportstep,timestamp_tolerance_s=criteria['timestamp_max_s'],
                                           uniform_grid=meta.get('report_sampling')!='integrator_steps')
            reports_by_level[level]=reports
            summary['external_execution']['parsed_runs']+=1
        prop=Propagator(request['mission'],request['parameters'])
        metrics=summary['metrics']
        metrics['states']=compare_states(reports_by_level['coarse'],prop,output/'state_comparison.csv')
        metrics['refined_states']=compare_states(reports_by_level['refined'],prop,output/'refined_state_comparison.csv')
        metrics['frames']=meta['conventions'];metrics['local_model']=prop.metadata()
        prop.frames.rotation(np.array([0.,request['mission']['duration_s']]))
        metrics['local_frames']=prop.frames.metadata()
        metrics['external_execution']=True
        # Independent actual runs at halved integration/report intervals.
        coarse=ReportTrajectory(reports_by_level['coarse']); fine=ReportTrajectory(reports_by_level['refined'])
        grid=sample_times(float(request['mission']['duration_s']),float(comparison.get('interpolation_step_s',1.)))
        deltas=[fine.state(s,grid)-coarse.state(s,grid) for s in reports_by_level['coarse']]
        metrics['external_step_and_interpolation_convergence']=dict(
            position_max_m=max(float(np.max(np.linalg.norm(d[:,:3],axis=1))) for d in deltas),
            velocity_max_m_s=max(float(np.max(np.linalg.norm(d[:,3:],axis=1))) for d in deltas),
            coarse_max_step_s=coarse_step,refined_max_step_s=fine_step,coarse_report_step_s=step,refined_report_step_s=step/2,
            evaluation_step_s=comparison.get('interpolation_step_s',1.),method='Two actual GMAT runs and Hermite interpolation at common times')
        tighter=deepcopy(request['parameters']);tighter['max_step_s']=float(tighter.get('max_step_s',120))/2
        fine_local=Propagator(request['mission'],tighter)
        diffs=[local_at_report_times(fine_local,sid,t)-local_at_report_times(prop,sid,t) for sid,(t,y) in reports_by_level['coarse'].items()]
        metrics['local_step_convergence']=dict(position_max_m=max(float(np.max(np.linalg.norm(d[:,:3],axis=1))) for d in diffs),
                                               velocity_max_m_s=max(float(np.max(np.linalg.norm(d[:,3:],axis=1))) for d in diffs))
        if comparison.get('compare_windows',True):
            metrics['windows']=compare_windows(request,reports_by_level['coarse'],output)
            (output/'refined_windows').mkdir()
            metrics['refined_windows']=compare_windows(request,reports_by_level['refined'],output/'refined_windows')
        checks={}
        for label in ['states','refined_states']:
            for key in ['position_max_m','velocity_max_m_s','initial_position_max_m','initial_velocity_max_m_s']:
                checks[label+'.'+key]=metrics[label][key]<=criteria[key]
        for label in ['external_step_and_interpolation_convergence','local_step_convergence']:
            for key in ['position_max_m','velocity_max_m_s']:
                checks[label+'.'+key]=metrics[label][key]<=criteria['convergence_'+key]
        for label in ['windows','refined_windows']:
            if label in metrics:
                checks[label+'.count_match']=metrics[label]['count_match']
                checks[label+'.boundary']=metrics[label]['boundary_max_s']<=criteria['window_boundary_max_s']
                checks[label+'.duration']=metrics[label]['duration_max_s']<=criteria['window_duration_max_s']
        summary['checks']=checks
        summary['limitations']=[
            'One-day nonrelativistic design-model comparison; no absolute orbit accuracy or flight certification.',
            'Shared AccessAnalysis means window differences test propagation sensitivity, NOT independent GMAT observation geometry.',
            'Synthetic point facilities; clear-sky assumption; geometric opportunity is not ADCS/exposure/detection qualification.',
            '500 km original control and changed 650 km v4 are separate mission snapshots; no partial child windows generated here.',
            meta['conventions'].get('j2_axis_difference','See force-axis conventions'),
            'ICRF parallel axes used geocentrically; no relativistic GCRS/BCRS scaling or barycentric origin conversion.'
        ]
        summary['status']='passed' if all(checks.values()) else 'failed'
        summary['validation_scopes']=dict(external_propagation=summary['status'],shared_geometry_replay=summary['status'],
                                          independent_observation_geometry='not_run',adcs_exposure='not_run',absolute_orbit_accuracy='not_run')
        from validation.gmat.plots import generate_plots
        generate_plots(output)
    except ExternalUnavailable as exc:
        summary.update(status='blocked',error=str(exc))
        summary['limitations'].append('Actual external validation could not complete; no propagation success is asserted.')
    except Exception as exc:
        summary.update(status='failed',error=str(exc))
        (output/'failure_traceback.log').write_text(traceback.format_exc(),encoding='utf-8')
    after=protected_hashes();write_json(output/'source_hashes_after.json',after)
    summary['protected_source_unchanged']=before==after
    if before!=after:
        summary['status']='failed';summary['source_changed_during_run']=True
    if summary.get('input_hashes'):
        unchanged=(digest(input_path)==summary['input_hashes']['external_request_sha256']
                   and digest(model_path)==summary['input_hashes']['model_request_sha256']
                   and digest(criteria_path)==summary['input_hashes']['criteria_sha256'])
        summary['input_sources_unchanged']=unchanged
        if not unchanged:summary['status']='failed'
    summary['artifacts']=artifacts(output)
    write_json(output/'validation_summary.json',summary)
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args()
    try:
        summary=execute(args.input,args.output)
    except Exception as exc:
        print(str(exc),file=sys.stderr);return 2
    print(json.dumps({k:summary[k] for k in ['run_id','case_id','status']},ensure_ascii=False))
    if summary.get('error'):print(summary['error'],file=sys.stderr)
    return 0 if summary['status']=='passed' else 3 if summary['status']=='blocked' else 1


if __name__=='__main__':
    raise SystemExit(main())
