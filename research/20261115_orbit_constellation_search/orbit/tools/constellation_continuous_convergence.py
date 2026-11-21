"""Actual same-force, same-IC continuous joint3 GMAT step convergence."""
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor,as_completed
import argparse,json,sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g
from constellation_coast import compress_native
from constellation_native_interpolation import NativeHermite5
import numpy as np


def pair_metrics(reference,actual,step):
    metrics={}
    for sid,(at,ay) in actual.items():
        bt,by=reference[sid];ct,cy,ft,fy=(at,ay,bt,by) if step>15 else (bt,by,at,ay)
        curve=NativeHermite5(ft,fy);indices=np.flatnonzero((ct>=curve.t[0])&(ct<=curve.t[-1]));pmax=vmax=0.
        for start in range(0,len(indices),50000):
            chosen=indices[start:start+50000];delta=curve.state(ct[chosen])-cy[chosen]
            pmax=max(pmax,float(np.linalg.norm(delta[:,:3],axis=1).max()));vmax=max(vmax,float(np.linalg.norm(delta[:,3:],axis=1).max()))
        endpoint={}
        speed=float(max(np.linalg.norm(ay[:,3:],axis=1).max(),np.linalg.norm(by[:,3:],axis=1).max()))
        for label,index in [('first',0),('last',-1)]:
            dt=float(at[index]-bt[index]);endpoint[label]={'actual_elapsed_difference_s':dt,
                'raw_actual_position_difference_m':float(np.linalg.norm(ay[index,:3]-by[index,:3])),
                'raw_actual_velocity_difference_m_s':float(np.linalg.norm(ay[index,3:]-by[index,3:])),
                'maximum_actual_sampled_speed_m_s':speed,'position_clock_uncertainty_upper_bound_m':speed*abs(dt),
                'velocity_clock_uncertainty_upper_bound_m_s':20.*abs(dt),
                'clock_uncertainty_scope':'Reported separately, never fitted or subtracted;20m/s2 is a conservative LEO acceleration bound.'}
        metrics[sid]={'samples':len(indices),'coarser_step_s':max(step,15.),'finer_step_s':min(step,15.),'position_max_m':pmax,'velocity_max_m_s':vmax,
                      'curve_fixed_criteria_pass':pmax<=1 and vmax<=.001,'actual_native_endpoints_no_interpolation':endpoint}
    return {'status':'passed' if all(m['curve_fixed_criteria_pass'] for m in metrics.values()) else 'failed','satellites':metrics,
            'scope':'Identical initial Cartesian state, force, accuracy and continuous joint3 propagation. Only maximum integration step changes.',
            'comparison':'All coarser actual native nodes versus finer NativeHermite5; first/last native nodes separately compared without interpolation.',
            'no_phase_fit_or_epoch_shift_applied':True}


def _job(job):
    root=Path(job['root']);g.configure_environment(root);folder=Path(job['folder']);envelope=folder.parent/'CONVERGENCE_CASE_COMPLETED.json'
    if envelope.exists():raise FileExistsError('Preserve existing convergence result; no automatic rerun')
    source=Path(job['source15']);record=json.loads(source.read_text());request=json.loads((source.parent/record['configuration_path']).with_name('request.json').read_text())
    mission=deepcopy(request['mission']);states=deepcopy(request['initial_states']);before={n:g.sha256(Path(__file__).parent/n) for n in ['constellation_gmat.py','constellation_coast.py','constellation_continuous_convergence.py','constellation_native_interpolation.py']}
    meta,reports,_,result=g.run_case(root,mission,states,folder,max_step_s=job['step_s'],accuracy=1e-12,area_m2=.25,flux_sfu=150,output_mode='native',stop_mode='duration',timeout_s=28800,
        parent={'scope':'Fresh continuous joint3 max-step convergence from identical Jan1 IC; not a terminal-state continuation.',
                'source_initial_reference15_case':str(source),'source_initial_reference15_sha256':g.sha256(source),'source_initial_reference15_run_id':record['run_id']})
    if before!={n:g.sha256(Path(__file__).parent/n) for n in before}:raise ValueError('Convergence implementation changed during actual execution')
    original_meta=json.loads((source.parent/record['configuration_path']).read_text());reference,_=g.parse_case(original_meta)
    comparison=pair_metrics(reference,reports,job['step_s']);g.save_json(folder/'STEP_COMPARISON.json',comparison);compression=compress_native(root,meta,result)
    out={'status':'passed','run_id':result['run_id'],'case_id':result['case_id'],'mission':mission,'max_step_s':job['step_s'],
         'configuration_path':'attempt_001/configuration.json','execution_path':'attempt_001/execution.json','raw_compression':compression,
         'source_hashes':before,'comparison_to_continuous15':comparison,'artifacts':[],
         'scope':'Actual execution completion and raw parsing; numerical convergence status is the separate comparison field.'}
    for p in sorted(folder.rglob('*')):
        if p.is_file():out['artifacts'].append({'path':p.relative_to(folder.parent).as_posix(),'sha256':g.sha256(p)})
    g.save_json(envelope,out);return out


def run(root,steps):
    root=g.verify_gates(root);g.configure_environment(root);source=root/'stage3/original/annual_native_refinement_15s/A0.25_F150/REFINEMENT_CASE_COMPLETED.json';assert json.loads(source.read_text())['status']=='passed'
    base=root/'stage3/original/continuous_convergence_nominal';base.mkdir(parents=True,exist_ok=True)
    criteria={'status':'fixed_before_comparison','maximum_position_error_m':1.,'maximum_velocity_error_m_s':.001,'accuracy':1e-12,
              'sequence':[30.,15.,7.5,3.75],'stop_rule':'If15to7.5fails, run3.75at sameaccuracy; then reportnot_converged rather than inflate criteria.',
              'scope':'Same nominal A0.25/F150 Jan1 state, fixed50kg, same full forces, continuous joint3, only maximumstep changes.',
              'raw_endpoints':'No interpolation, phase fit, epoch shift or error subtraction; elapsed mismatch uncertainty reported separately.',
              'reference15_envelope_sha256':g.sha256(source)}
    cp=base/'CRITERIA.json'
    if cp.exists():
        if g.canonical(json.loads(cp.read_text()))!=g.canonical(criteria):raise ValueError('Convergence criteria changed')
    else:g.save_json(cp,criteria)
    jobs=[{'root':str(root),'source15':str(source),'step_s':float(s),'folder':str(base/('step'+f'{s:g}'.replace('.','p'))/'attempt_001')} for s in steps];key=g.canonical(steps)[:12];g.save_json(base/('PLAN_'+key+'.json'),{'jobs':jobs,'criteria_sha256':g.sha256(cp)});records=[]
    with ProcessPoolExecutor(max_workers=min(2,len(jobs))) as pool:
        pending={pool.submit(_job,j):j for j in jobs}
        for f in as_completed(pending):
            try:a=f.result()
            except Exception as e:a={'status':'failed','job':pending[f],'error':str(e)}
            records.append(a);g.save_json(base/('PROGRESS_'+key+'.json'),{'completed':len(records),'total':len(jobs),'records':records})
    summary={'status':'passed' if all(v['status']=='passed' for v in records) else 'failed','cases':records};g.save_json(base/('SUMMARY_'+key+'.json'),summary);return summary


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--steps',default='30,7.5');a=p.parse_args();steps=list(map(float,a.steps.split(',')))
    if any(v not in [30.,7.5,3.75] for v in steps) or len(steps)!=len(set(steps)):raise ValueError('Only preregistered unique steps')
    x=run(a.root,steps);raise SystemExit(0 if x['status']=='passed' else 1)
