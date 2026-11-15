"""Actual seasonal force propagation for frozen finalists and matched530kmSSO."""
from pathlib import Path
from copy import deepcopy
import argparse,json,os,subprocess,sys,time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g
from constellation_coast import compress_native,_identity
from proposal_engine import HermiteTrajectory,StudyPropagator
from src.dynamics import Propagator
import numpy as np


def initial_states(root,cid):
    qpath=root/'requests'/(cid+'.json');request=json.loads(qpath.read_text());gcpath=root/'cases'/cid/'GEOMETRY_COMPLETED.json';gc=json.loads(gcpath.read_text())
    if g.sha256(qpath)!=gc['request_sha256'] or request['mission']['epoch_utc']!='2025-01-01T00:00:00Z':raise ValueError('Wrong2025 initial-state source request')
    epochs=['2025-06-21T00:00:00Z','2025-12-21T00:00:00Z'];offsets=[float((g.Time(e,scale='utc').tai-g.Time(request['mission']['epoch_utc'],scale='utc').tai).to_value('sec')) for e in epochs]
    cache=Path(gc['physics_cache']);metadata=cache/'metadata.json';source={'source_request_path':str(qpath),'source_request_sha256':g.sha256(qpath),
        'source_geometry_receipt_path':str(gcpath),'source_geometry_receipt_sha256':g.sha256(gcpath),'source_epoch_utc':request['mission']['epoch_utc'],
        'scope':'Seasonal states sampled from continuous Jan1 J2 with the original Jan1 pole; no seasonal phase reset.'}
    if metadata.exists() and all((cache/(s['satellite_id']+'.npy')).exists() for s in request['mission']['satellites']):
        if g.sha256(metadata)!=gc['cache_metadata_sha256']:raise ValueError('Changed retained trajectory metadata')
        m=json.loads(metadata.read_text());trajectory=HermiteTrajectory(cache);own=Propagator(request['mission'],request['parameters']);ownmeta=own.metadata()
        if m['epoch_utc']!=request['mission']['epoch_utc'] or m['duration_s']<max(offsets) or m['cache_step_s']!=20:raise ValueError('Wrong retained trajectory epoch/coverage')
        statehash={}
        for part in m['parts']:
            sid=part['satellite_id'];path=cache/(sid+'.npy');statehash[sid]=g.sha256(path)
            if statehash[sid]!=part['state_sha256'] or not np.allclose(trajectory.state(sid,0),own.initial_state(sid),rtol=0,atol=1e-9):raise ValueError('Wrong retained initial state/array SHA')
            for key in ['force_model','rtol','atol','max_step_s','mu_m3_s2','equatorial_radius_m','j2','j2_axis_gcrs']:
                if g.canonical(part['propagator'][key])!=g.canonical(ownmeta[key]):raise ValueError('Changed retained physical/numerical condition')
        source.update(mode='read_only_retained_cache',trajectory_folder=str(cache),trajectory_metadata_sha256=g.sha256(metadata),source_state_sha256=statehash)
        values={e:{sat['satellite_id']:trajectory.state(sat['satellite_id'],t).tolist() for sat in request['mission']['satellites']} for e,t in zip(epochs,offsets)}
    else:
        # Evicted intermediate arrays are recreated as a NEW two-epoch artifact;
        # past geometry receipts and cache metadata are never overwritten.
        propagator=StudyPropagator(request['mission'],request['parameters']);source.update(mode='fresh_J2_two_epoch_recalculation_after_cache_eviction',
            evicted_trajectory_folder=str(cache),historical_cache_metadata_sha256=gc['cache_metadata_sha256'],
            dynamics_sha256=g.sha256(Path(__file__).resolve().parents[1]/'src/dynamics.py'),engine_sha256=g.sha256(Path(__file__).parent/'proposal_engine.py'))
        values={e:{} for e in epochs}
        for sat in request['mission']['satellites']:
            sid=sat['satellite_id'];states=propagator.state(sid,np.asarray(offsets))
            for e,y in zip(epochs,states):values[e][sid]=y.tolist()
        source['propagator_metadata']=propagator.metadata()
    if g.sha256(qpath)!=source['source_request_sha256']:raise ValueError('Source request changed during state preparation')
    return request,source,values


def prepare(root):
    root=g.verify_gates(root);g.configure_environment(root);base=root/'stage4/frozen_finalists';base.mkdir(parents=True,exist_ok=True);planpath=base/'PLAN.json'
    frozenpath=root/'control/FINALISTS_FROZEN_2025.json';frozen=json.loads(frozenpath.read_text());digest=g.sha256(frozenpath)
    if digest!=frozenpath.with_suffix('.sha256').read_text().split()[0] or frozen['holdout_used_for_selection']:raise ValueError('Finalist freeze changed')
    if planpath.exists():
        plan=json.loads(planpath.read_text())
        if plan['frozen_selection_sha256']!=digest or plan['source_sha256']!=g.sha256(__file__):raise ValueError('Existing Stage4 plan changed')
        return plan
    definitions=[(v['case_id'],v['case_id'],v['candidate_class'],True) for v in frozen['selected']]
    definitions.extend((f'reference_{name}_alt530000_2025',name,'SSO_reference',False) for name in ['sso_three_1030','sso_one_1030','sso_one_1200','sso_one_1330'])
    expected={v['path']:v['sha256'] for v in frozen['input_artifacts']};jobs=[]
    initialbase=base/'initial_states';initialbase.mkdir(exist_ok=True)
    for cid,label,cls,candidate in definitions:
        if candidate and g.sha256(root/'requests'/(cid+'.json'))!=expected['requests/'+cid+'.json']:raise ValueError('Selected candidate request changed')
        request,source,states=initial_states(root,cid);initialfile=initialbase/(cid+'.json');g.save_json(initialfile,{'request_sha256':source['source_request_sha256'],'source':source,'states':states})
        for epoch,initial in states.items():
            mission=deepcopy(request['mission']);mission.update(epoch_utc=epoch,duration_s=90*g.DAY);height=float(mission['satellites'][0]['altitude_m'])
            folder=base/(cid if candidate else 'SSO530_'+label)/epoch[:10]/'attempt_001'
            jobs.append({'root':str(root),'folder':str(folder),'architecture':label,'source_case_id':cid,'class':cls,'mission':mission,'initial_states':initial,
                         'initial_state_source':dict(source,source_state_offset_s=float((g.Time(epoch,scale='utc').tai-g.Time(source['source_epoch_utc'],scale='utc').tai).to_value('sec')),
                                                     seasonal_state_artifact_path=str(initialfile),seasonal_state_artifact_sha256=g.sha256(initialfile)),
                         'altitude_nominal_m':height,'frozen_selection_sha256':digest})
    plan={'status':'frozen','source_sha256':g.sha256(__file__),'frozen_selection_sha256':digest,'jobs':jobs,'expected_new_actual_GMAT_cases':14,
          'integration_max_step_s':15.,'sampling_scope':'All new candidates and530kmSSO use native15s, prospectively chosen after annual30s representation gate failures; physical limits/force models unchanged.',
          'existing500kmSSO':'Reuse original actual8seasonal sources only with original run IDs and SHA verification, not relabeling them as new runs.'}
    g.save_json(planpath,plan)
    for name in ['leases','completed','workers']:(base/name).mkdir(exist_ok=True)
    return plan


def _job(job):
    root=Path(job['root']);g.configure_environment(root);folder=Path(job['folder']);done=folder.parent/'FORCE_CASE_COMPLETED.json'
    before={name:g.sha256(Path(__file__).parent/name) for name in ['constellation_gmat.py','constellation_coast.py','constellation_finalist_stage4.py']}
    meta,reports,_,result=g.run_case(root,job['mission'],job['initial_states'],folder,max_step_s=15.,area_m2=.25,flux_sfu=150,output_mode='native',
        parent={'scope':'Actual frozen finalist/530kmSSO seasonal branch from continuous originalJan1J2 states; no seasonal phase reset.',
                'initial_state_source':job['initial_state_source'],'frozen_selection_sha256':job['frozen_selection_sha256']})
    if before!={name:g.sha256(Path(__file__).parent/name) for name in before}:raise ValueError('Stage4 source changed during actual GMAT')
    compression=compress_native(root,meta,result);record={'status':'passed','run_id':result['run_id'],'case_id':result['case_id'],'architecture':job['architecture'],
        'class':job['class'],'season':job['mission']['epoch_utc'][:10],'altitude_nominal_m':job['altitude_nominal_m'],'mission':job['mission'],
        'initial_state_source':job['initial_state_source'],'configuration_path':'attempt_001/configuration.json','execution_path':'attempt_001/execution.json',
        'raw_compression':compression,'source_hashes':before,'native_reports':meta['native_reports'],'native_columns':meta['native_columns'],'artifacts':[],
        'scope':'Actual new full-force propagation only; shared-geometry/representation qualification is a separate frozen adapter.'}
    for p in sorted(folder.rglob('*')):
        if p.is_file():record['artifacts'].append({'path':p.relative_to(folder.parent).as_posix(),'sha256':g.sha256(p)})
    g.save_json(done,record);return record


def worker(root):
    root=g.verify_gates(root);g.configure_environment(root);base=root/'stage4/frozen_finalists';plan=json.loads((base/'PLAN.json').read_text())
    if plan['source_sha256']!=g.sha256(__file__):raise ValueError('Frozen Stage4 scheduler source changed')
    for index,job in enumerate(plan['jobs']):
        lease=base/'leases'/(str(index)+'.json');completed=base/'completed'/(str(index)+'.json')
        if lease.exists() or completed.exists():continue
        try:fd=os.open(lease,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o644)
        except FileExistsError:continue
        with os.fdopen(fd,'w') as f:json.dump({'pid':os.getpid(),'start_tick':_identity(os.getpid())['start_tick'],'job_hash':g.canonical(job)},f)
        try:
            record=_job(job);path=Path(job['folder']).parent/'FORCE_CASE_COMPLETED.json';out={'status':'passed','force_completed_path':path.relative_to(root).as_posix(),'force_completed_sha256':g.sha256(path),'run_id':record['run_id']}
        except Exception as e:out={'status':'failed','job_index':index,'error':str(e)}
        g.save_json(completed,out);print(json.dumps(out),flush=True)


def launch(root,workers):
    root=g.verify_gates(root);g.configure_environment(root);prepare(root);base=root/'stage4/frozen_finalists';rows=[];nonce=str(time.time_ns())
    for index in range(workers):
        log=base/'workers'/(nonce+'_'+str(index)+'.log');cmd=[sys.executable,'-B','-u',str(Path(__file__).resolve()),'worker','--root',str(root)]
        with log.open('xb') as f:p=subprocess.Popen(cmd,cwd=root,env=os.environ.copy(),stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
        rows.append({'pid':p.pid,'start_tick':_identity(p.pid)['start_tick'],'command':cmd,'log':log.relative_to(root).as_posix()})
    g.save_json(root/'control'/('FINALIST_STAGE4_LAUNCH_'+nonce+'.json'),{'status':'started','workers':rows});print(json.dumps(rows),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('operation',choices=['prepare','worker','launch']);p.add_argument('--root',required=True);p.add_argument('--workers',type=int,default=0);a=p.parse_args()
    if a.operation=='prepare':prepare(a.root)
    elif a.operation=='worker':worker(a.root)
    else:launch(a.root,a.workers)
