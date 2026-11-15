"""Fresh native15s annual GMAT trajectories for failed representation gates.

Original coast/lifetime output is immutable. Every refinement starts again at
the original Jan1 Cartesian state and is labelled as a new numerical run.
"""
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor,as_completed
import argparse
import json
import os
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g
from constellation_coast import compress_native,_identity
from constellation_native_interpolation import NativeHermite5
import numpy as np


def prepare(root,area,flux):
    design_path=root/'stage3/original/DESIGN.json';design=json.loads(design_path.read_text());mission=deepcopy(design['mission']);mission['duration_s']=365*g.DAY
    states=deepcopy(design['initial_states']);sources=[]
    for sat in mission['satellites']:
        sid=sat['satellite_id'];folder=root/'stage3/original/coast'/f'A{area:g}_F{flux:g}'/sid/'attempt_001'
        cp=folder/'CASE_COMPLETED.json';case=json.loads(cp.read_text());req=json.loads((folder/'request.json').read_text());meta=json.loads((folder/'configuration.json').read_text())
        if case['status']!='passed' or g.sha256(folder/'request.json')!=case['request_sha256']:raise ValueError('Invalid initial-condition reference')
        if req['mission']['epoch_utc']!=mission['epoch_utc'] or not np.array_equal(states[sid],req['initial_states'][sid]):raise ValueError('Refinement changed actual Jan1 epoch/Cartesian state')
        if req['configuration']['area_m2']!=area or req['configuration']['flux_sfu']!=flux:raise ValueError('Refinement changed physical force condition')
        if meta['force_model']['mass_kg']!=50 or meta['force_model']['degree']!=20 or meta['force_model']['order']!=20:raise ValueError('Wrong reference native force model')
        sources.append({'satellite_id':sid,'path':str(cp),'sha256':g.sha256(cp),'run_id':case['run_id'],
                        'request_sha256':case['request_sha256'],'configuration_path':str(folder/'configuration.json'),
                        'configuration_sha256':case['configuration_sha256']})
    return {'root':str(root),'mission':mission,'initial_states':states,'area_m2':area,'flux_sfu':flux,'initial_reference_cases':sources,
            'design_sha256':g.sha256(design_path),'folder':str(root/'stage3/original/annual_native_refinement_15s'/f'A{area:g}_F{flux:g}'/'attempt_001')}


def comparison(job,reports):
    answer={}
    for source in job['initial_reference_cases']:
        sid=source['satellite_id'];meta=json.loads(Path(source['configuration_path']).read_text())
        t,y=g.parse_native(meta['native_reports'][sid],meta['native_columns'][sid],meta['max_step_s'],
                            expected_initial=np.asarray(meta['expected_post_burn_states'][sid]),checkpoint_duplicates=True)
        nt,ny=reports[sid];reference=NativeHermite5(nt,ny);valid=(t>=reference.t[0])&(t<=reference.t[-1]);indices=np.flatnonzero(valid)
        posmax=velmax=possum=velsum=0.;count=0
        for start in range(0,len(indices),50000):
            chosen=indices[start:start+50000];delta=reference.state(t[chosen])-y[chosen]
            pe=np.linalg.norm(delta[:,:3],axis=1);ve=np.linalg.norm(delta[:,3:],axis=1)
            posmax=max(posmax,float(pe.max()));velmax=max(velmax,float(ve.max()));possum+=float(np.dot(pe,pe));velsum+=float(np.dot(ve,ve));count+=len(pe)
        answer[sid]={'samples':count,'excluded_clock_tail_samples':int(len(t)-count),'position_max_m':posmax,'velocity_max_m_s':velmax,
                     'position_rms_m':float(np.sqrt(possum/count)),'velocity_rms_m_s':float(np.sqrt(velsum/count)),
                     'diagnostic_1m_0p001mps_pass':posmax<=1 and velmax<=.001}
    return {'status':'passed' if all(v['diagnostic_1m_0p001mps_pass'] for v in answer.values()) else 'failed','satellites':answer,
            'scope':'Actual original30s daily-command states versus new15s continuous states at every covered original native epoch; new15s Hermite5 interpolation used, no extrapolation.',
            'limitations':['This changes both maximum integration step and daily command segmentation; it does not isolate the two contributions.',
                           'New joint-three-satellite versus original independent single-satellite integration also changes numerical error control, not the forces.',
                           'Diagnostic trajectory difference is distinct from the frozen representation qualification applied separately by the access adapter.']}


def _job(job):
    root=Path(job['root']);g.configure_environment(root);folder=Path(job['folder']);base=folder.parent;done=base/'REFINEMENT_CASE_COMPLETED.json';base.mkdir(parents=True,exist_ok=True)
    if done.exists():
        saved=json.loads(done.read_text())
        if saved['job_hash']!=g.canonical(job):raise ValueError('Changed completed refinement')
        for item in saved['artifacts']:
            if g.sha256(base/item['path'])!=item['sha256']:raise ValueError('Changed completed refinement artifact')
        return saved
    lock=base/'CONTROLLER.lock'
    if lock.exists():raise RuntimeError('Refinement lock exists; inspect PID before any duplicate start')
    identity=_identity(os.getpid())
    with os.fdopen(os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o644),'w') as stream:json.dump({'pid':os.getpid(),'start_tick':identity['start_tick']},stream)
    try:
        before={n:g.sha256(Path(__file__).parent/n) for n in ['constellation_gmat.py','constellation_coast.py','constellation_annual_refinement.py','constellation_native_interpolation.py']}
        meta,reports,_,result=g.run_case(root,job['mission'],job['initial_states'],folder,max_step_s=15.,output_mode='native',stop_mode='duration',
            area_m2=job['area_m2'],flux_sfu=job['flux_sfu'],timeout_s=14400,
            parent={'scope':'Fresh initial-condition refinement, not a terminal-state continuation or old-output relabeling.',
                    'source_initial_cases':job['initial_reference_cases'],'source_design_sha256':job['design_sha256']})
        if before!={n:g.sha256(Path(__file__).parent/n) for n in before}:raise ValueError('Refinement implementation changed during actual GMAT propagation')
        convergence=comparison(job,reports);g.save_json(folder/'PREVIOUS_30S_COMPARISON.json',convergence);compression=compress_native(root,meta,result)
        record={'status':'passed','job_hash':g.canonical(job),'run_id':result['run_id'],'case_id':result['case_id'],'mission':job['mission'],
                'area_m2':job['area_m2'],'flux_sfu':job['flux_sfu'],'max_step_s':15.,'configuration_path':'attempt_001/configuration.json',
                'execution_path':'attempt_001/execution.json','native_reports':meta['native_reports'],'native_columns':meta['native_columns'],
                'raw_compression':compression,'initial_reference_cases':job['initial_reference_cases'],'source_hashes':before,
                'previous30s_comparison':convergence,'artifacts':[],
                'scope':'Actual new continuous365day full-force GMAT propagation; access representation requires the unchanged frozen interpolation gate.',
                'limitations':['Original lifetime and maintenance results remain separate and unmodified.','No independent observation-geometry validation or imaging success claim.']}
        for path in sorted(folder.rglob('*')):
            if path.is_file():record['artifacts'].append({'path':path.relative_to(base).as_posix(),'sha256':g.sha256(path)})
        g.save_json(done,record);return record
    finally:
        if lock.exists() and json.loads(lock.read_text())['pid']==os.getpid():lock.unlink()


def run(root,conditions,workers=1):
    root=g.verify_gates(root);g.configure_environment(root);base=root/'stage3/original/annual_native_refinement_15s';base.mkdir(parents=True,exist_ok=True)
    criteria={'status':'frozen_before_refinement','integration_max_step_s':15.,'force_accuracy':1e-12,'physical_conditions':'Identical selected Jan1 Cartesian states, EGM96degree/order20,50kg,Sun/Moon,MSISE90,SRP; area/flux unchanged.',
              'representation_qualification':'Unchanged control/NATIVE_ACCESS_INTERPOLATION_METHOD.json and NativeHermite5,1m/0.001mps.',
              'previous_trajectory_comparison':{'maximum_position_error_m':1.,'maximum_velocity_error_m_s':.001,'scope':'Diagnostic before comparison; failures are reported and not hidden or used to inflate tolerances.'}}
    cp=base/'CRITERIA.json'
    if cp.exists():
        if g.canonical(json.loads(cp.read_text()))!=g.canonical(criteria):raise ValueError('Refinement criteria changed')
    else:g.save_json(cp,criteria)
    jobs=[prepare(root,a,f) for a,f in conditions];key=g.canonical(conditions)[:12];g.save_json(base/('PLAN_'+key+'.json'),{'jobs':jobs,'workers':workers,'criteria_sha256':g.sha256(cp)})
    records=[]
    with ProcessPoolExecutor(max_workers=min(workers,len(jobs))) as pool:
        pending={pool.submit(_job,j):j for j in jobs}
        for future in as_completed(pending):
            try:a=future.result()
            except Exception as e:a={'status':'failed','job':pending[future],'error':str(e)}
            records.append(a);g.save_json(base/('PROGRESS_'+key+'.json'),{'completed':len(records),'total':len(jobs),'records':records});print(json.dumps({'experiment':'actual15s_annual_refinement','completed':len(records),'total':len(jobs),'status':a['status']}),flush=True)
    summary={'status':'passed' if all(v['status']=='passed' for v in records) else 'failed','cases':records,'scope':'Only listed failed representation scenarios are refined; old source results are immutable.'};g.save_json(base/('SUMMARY_'+key+'.json'),summary)
    if summary['status']=='passed':
        manifest={'status':'passed','actual_external_parent_runs':len(records),'upstream_original30s_parent_runs':3*len(records),
                  'scope':'Actual new15s native sources, not independent geometry or frozen-interpolation qualification.','cases':[]}
        for record in sorted(records,key=lambda v:(v['area_m2'],v['flux_sfu'])):
            path=(root/record['case_id']).parent/'REFINEMENT_CASE_COMPLETED.json'
            manifest['cases'].append({'area_m2':record['area_m2'],'flux_sfu':record['flux_sfu'],
                'force_completed_path':path.relative_to(root).as_posix(),'force_completed_sha256':g.sha256(path),'run_id':record['run_id']})
        g.save_json(base/('MANIFEST_'+key+'.json'),manifest)
        if len(records)==9:g.save_json(root/'control/ANNUAL_15S_REFINEMENT_MANIFEST.json',manifest)
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--conditions',required=True,help='Comma-separated area:flux, e.g.0.15:100');p.add_argument('--workers',type=int,default=1);a=p.parse_args();conditions=[(float(s.split(':')[0]),int(s.split(':')[1])) for s in a.conditions.split(',')]
    if any(area not in [.15,.25,.5] or flux not in [100,150,200] for area,flux in conditions) or len(set(conditions))!=len(conditions):raise ValueError('Only unique frozen-grid conditions are allowed')
    x=run(a.root,conditions,a.workers);raise SystemExit(0 if x['status']=='passed' else 1)
