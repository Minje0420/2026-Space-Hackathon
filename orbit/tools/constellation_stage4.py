"""Actual full-force seasonal producer; metrics are a separate immutable analysis."""
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor, as_completed
import argparse
import json
import os
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g
from constellation_coast import compress_native, _identity
from proposal_engine import HermiteTrajectory
from src.dynamics import Propagator
from proposal_check import get_sites


def _case(job):
    root=Path(job['root']);g.configure_environment(root);folder=Path(job['folder']);done=folder.parent/'FORCE_CASE_COMPLETED.json'
    if done.exists():
        saved=json.loads(done.read_text())
        if saved['job_hash']!=g.canonical(job):raise ValueError('Changed Stage4 input; do not relabel old results')
        for item in saved['artifacts']:
            if g.sha256(folder.parent/item['path'])!=item['sha256']:raise ValueError('Corrupt completed Stage4 artifact')
        return saved
    before={n:g.sha256(Path(__file__).parent/n) for n in ['constellation_gmat.py','constellation_coast.py','constellation_stage4.py']}
    meta,reports,_,result=g.run_case(root,job['mission'],job['initial_states'],folder,
                                     area_m2=.25,flux_sfu=150,output_mode='native',
                                     parent={'scope':'Actual new GMAT propagation; seasonal Cartesian state read from an unchanged continuous Jan1 J2 cache.',
                                             'source_request_path':job['source_request_path'],'source_request_sha256':job['source_request_sha256'],
                                             'source_trajectory_folder':job['trajectory_folder'],'source_trajectory_metadata_sha256':job['trajectory_metadata_sha256'],
                                             'source_state_offset_s':job['offset_s'],'source_state_sha256':job['source_state_sha256']})
    if before!={n:g.sha256(Path(__file__).parent/n) for n in before}:raise ValueError('Stage4 implementation changed during actual propagation')
    compression=compress_native(root,meta,result)
    record={'status':'passed','scope':'Actual full-force propagation and parsed states; access/constellation analysis is separate, not independent geometry.',
            'architecture':job['architecture'],'class':job['class'],'season':job['season'],'altitude_nominal_m':500000,
            'run_id':result['run_id'],'case_id':result['case_id'],'job_hash':g.canonical(job),'source_hashes':before,
            'mission':job['mission'],'initial_state_source':{k:job[k] for k in ['source_request_path','source_request_sha256','trajectory_folder','trajectory_metadata_sha256','source_state_sha256','offset_s']},
            'native_reports':meta['native_reports'],'native_columns':meta['native_columns'],
            'native_samples':{sid:len(t) for sid,(t,y) in reports.items()},'maximum_native_step_s':meta['max_step_s'],
            'configuration_path':str((folder/'configuration.json').relative_to(folder.parent)),
            'execution_path':str((folder/'execution.json').relative_to(folder.parent)),
            'raw_compression':compression,'artifacts':[]}
    for path in sorted(folder.rglob('*')):
        if path.is_file():record['artifacts'].append({'path':path.relative_to(folder.parent).as_posix(),'sha256':g.sha256(path)})
    g.save_json(done,record);return record


def prepare_original(root):
    root=g.verify_gates(root);old=root.parent/'20261114_orbit_proposal_check'
    plan=json.loads((old/'control/RUN_PLAN.json').read_text());sets,byid=get_sites(root)
    selected=sets['K68_origin_lat0.0_lon0.0']+sets['N8_sites']
    facilities=[{k:f[k] for k in ['facility_id','name','latitude_deg','longitude_deg','altitude_m']} for f in selected]
    aliases={'original':'baseline__inc40','sso_three_1030':'baseline__sso_three_1030','sso_one_1030':'baseline__sso_one_1030',
             'sso_one_1200':'baseline__sso_one_1200','sso_one_1330':'baseline__sso_one_1330'}
    jobs=[];reuse=[]
    for label,source_id in aliases.items():
        case=next(c for c in plan['cases'] if c['id']==source_id);request_path=Path(case['request_path']);request=json.loads(request_path.read_text())
        legacy_key=g.canonical({'epoch':request['mission']['epoch_utc'],'satellites':request['mission']['satellites'],
                                'force':request['parameters'].get('force_model','j2'),
                                'numerics':[request['parameters'].get(k,d) for k,d in [('rtol',1e-10),('atol',1e-5),('max_step_s',120.)]]})[:24]
        if g.sha256(request_path)!=case['request_sha256'] or legacy_key!=case['physical_key']:
            raise ValueError('Predecessor state reuse does not have exact request/physics identity')
        if g.sha256(old/'orbit/src/dynamics.py')!=g.sha256(Path(__file__).resolve().parents[1]/'src/dynamics.py'):
            raise ValueError('Predecessor and copied dynamics source differ')
        if any(s['altitude_m']!=500000 for s in request['mission']['satellites']):raise ValueError('Same500km SSO reference is required')
        trajectory_folder=old/'cache/trajectories'/case['physical_key'];metadata_path=trajectory_folder/'metadata.json';metadata=json.loads(metadata_path.read_text())
        if metadata['epoch_utc']!='2025-01-01T00:00:00Z' or metadata['cache_step_s']!=20:
            raise ValueError('Wrong predecessor epoch/cadence')
        state_hashes={part['satellite_id']:part['state_sha256'] for part in metadata['parts']}
        for sid,digest in state_hashes.items():
            if g.sha256(trajectory_folder/(sid+'.npy'))!=digest:raise ValueError('Corrupt read-only predecessor trajectory')
        trajectory=HermiteTrajectory(trajectory_folder)
        initial=Propagator(request['mission'],request['parameters'])
        for sid in metadata['satellites']:
            import numpy as np
            if not np.allclose(trajectory.state(sid,0),initial.initial_state(sid),rtol=0,atol=1e-9):
                raise ValueError('Cached initial Cartesian state does not match selected epoch/elements')
            part=next(p for p in metadata['parts'] if p['satellite_id']==sid)
            own=initial.metadata();recorded=part['propagator']
            for name in ['force_model','rtol','atol','max_step_s','mu_m3_s2','equatorial_radius_m','j2','j2_axis_gcrs']:
                if g.canonical(own[name])!=g.canonical(recorded[name]):
                    raise ValueError('Predecessor numerical/physical metadata differs: '+name)
        reuse.append({'architecture':label,'source_request_path':str(request_path),'source_request_sha256':case['request_sha256'],
                      'trajectory_folder':str(trajectory_folder),'trajectory_metadata_sha256':g.sha256(metadata_path),'source_state_sha256':state_hashes,
                      'cache_key_algorithm':'Actual predecessor RUN_PLAN legacy epoch/satellites/force/numerics key; newer source/duration key is different and was not substituted.',
                      'reuse_mode':'Read-only np.load mmap_mode=r; exact initial states/constants/pole/numerics and dynamics source verified. Full request hash preserved separately; facilities and seasonal epoch are changed explicitly.'})
        for epoch in ['2025-06-21T00:00:00Z','2025-12-21T00:00:00Z']:
            offset=float((g.Time(epoch,scale='utc').tai-g.Time(metadata['epoch_utc'],scale='utc').tai).to_value('sec'))
            if offset+90*g.DAY>metadata['duration_s']+.001:raise ValueError('Insufficient continuous J2 state horizon')
            mission=deepcopy(request['mission']);mission.update(epoch_utc=epoch,duration_s=90*g.DAY,facilities=facilities)
            states={sid:trajectory.state(sid,offset).tolist() for sid in metadata['satellites']}
            season=epoch[:10];folder=root/'stage4/original_and_SSO500'/label/season/'attempt_001'
            jobs.append({'root':str(root),'folder':str(folder),'architecture':label,'class':'A' if label=='original' else 'SSO_reference',
                         'season':season,'mission':mission,'initial_states':states,'offset_s':offset,
                         'source_request_path':str(request_path),'source_request_sha256':case['request_sha256'],
                         'trajectory_folder':str(trajectory_folder),'trajectory_metadata_sha256':g.sha256(metadata_path),'source_state_sha256':state_hashes})
    g.save_json(root/'control/STAGE4_READONLY_INITIAL_STATE_REUSE.json',{'status':'passed','architectures':reuse})
    return jobs


def run(root,workers=4):
    root=g.verify_gates(root);g.configure_environment(root);base=root/'stage4/original_and_SSO500';base.mkdir(parents=True,exist_ok=True)
    lock=base/'CONTROLLER.lock'
    if lock.exists():
        old=json.loads(lock.read_text());current=_identity(old['pid'])
        if current and current['state']!='Z' and current['start_tick']==old['start_tick']:raise RuntimeError('Stage4 controller is still live')
        lock.rename(base/('CONTROLLER.stale.'+str(time.time_ns())+'.json'))
    identity=_identity(os.getpid())
    with os.fdopen(os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o644),'w') as stream:
        json.dump({'pid':os.getpid(),'start_tick':identity['start_tick'] if identity else None},stream)
    try:
        jobs=prepare_original(root);g.save_json(base/'PLAN.json',{'jobs':jobs,'expected_actual_GMAT_cases':10,'workers':workers,
                                                             'metric_specific_best_SSO':'All four force-matched references must be analyzed and published; no assumed J2 winner.'})
        records=[]
        with ProcessPoolExecutor(max_workers=min(workers,len(jobs))) as pool:
            pending={pool.submit(_case,job):job for job in jobs}
            for future in as_completed(pending):
                try:record=future.result()
                except Exception as exc:record={'status':'failed','job':pending[future],'error':str(exc)}
                records.append(record);g.save_json(base/'PROGRESS.json',{'completed':len(records),'total':10,'records':records})
                print(json.dumps({'stage':4,'completed':len(records),'total':10,'status':record['status']}),flush=True)
        summary={'status':'passed' if len(records)==10 and all(r['status']=='passed' for r in records) else 'failed',
                 'actual_GMAT_cases':10,'cases':records,'access_analysis_status':'pending',
                 'limitations':['This producer confirms actual propagation, not imaging/detection success or independent access geometry.',
                                'All initial states branch from continuous Jan1 J2 trajectories. Native Earth high-order constants/pole and omitted forces differ from J2.']}
        g.save_json(base/'PROPAGATION_SUMMARY.json',summary);return summary
    finally:
        if lock.exists() and json.loads(lock.read_text())['pid']==os.getpid():lock.unlink()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True);parser.add_argument('--workers',type=int,default=4)
    args=parser.parse_args();result=run(args.root,args.workers);raise SystemExit(0 if result['status']=='passed' else 1)
