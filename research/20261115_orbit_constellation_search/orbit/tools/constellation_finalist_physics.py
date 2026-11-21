"""Lease-based actual GMAT queue for the immutable2025 finalist selection.

Workers may be added later without restarting active GMAT or duplicating jobs.
The numerical coast/maintenance implementations are reused unchanged.
"""
from pathlib import Path
from copy import deepcopy
import argparse,json,os,re,subprocess,sys,time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g
import constellation_coast as coast
import constellation_maintenance as maintenance
from src.dynamics import circular_initial_state
import numpy as np


def atomic(path,value):
    path=Path(path);temp=path.with_name(path.name+'.tmp.'+str(os.getpid()));temp.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n');temp.replace(path)


def prepare(root):
    root=g.verify_gates(root);g.configure_environment(root);selection=root/'control/FINALISTS_FROZEN_2025.json';frozen=json.loads(selection.read_text());digest=g.sha256(selection)
    if digest!=(selection.with_suffix('.sha256')).read_text().split()[0]:raise ValueError('Finalist freeze SHA mismatch')
    if frozen['selection_year']!=2025 or frozen['holdout_used_for_selection'] or not frozen['never_read2024_outcomes']:raise ValueError('Finalists must be selected without2024 outcomes')
    if len(frozen['selected'])!=3:raise ValueError('Expected exactly the frozen three finalists')
    planpath=root/'control/FINALIST_PHYSICS_PLAN.json'
    if planpath.exists():
        saved=json.loads(planpath.read_text())
        if saved['selection_sha256']!=digest or saved['scheduler_sha256']!=g.sha256(__file__):raise ValueError('Existing finalist physics plan changed')
        return saved
    expected={v['path']:v['sha256'] for v in frozen['input_artifacts']};frame=None
    for p in [root/'cache/frames_2025_extended',root/'cache/frames_2025',root.parent/'20261114_orbit_proposal_check/cache/frames_2025_extended']:
        if all((p/n).exists() for n in ['metadata.json','times.npy','rotation.npy','sun_itrs.npy']):
            meta=json.loads((p/'metadata.json').read_text());tt=np.load(p/'times.npy',mmap_mode='r')
            if meta['epoch_utc']=='2025-01-01T00:00:00Z' and tt[-1]>=365*g.DAY:frame=p;break
    if frame is None:raise ValueError('Compatible read-only2025 frame cache required')
    designs=[]
    for selected in frozen['selected']:
        cid=selected['case_id']
        if not re.fullmatch('[A-Za-z0-9_-]+',cid):raise ValueError('Unsafe finalist identifier')
        source=root/'requests'/(cid+'.json');rel=source.relative_to(root).as_posix()
        if rel not in expected or g.sha256(source)!=expected[rel]:raise ValueError('Frozen selected request SHA mismatch: '+cid)
        request=json.loads(source.read_text());mission=deepcopy(request['mission']);mission['duration_s']=365*g.DAY;satellites=mission['satellites'];arch=selected['spec']['architecture']
        if mission['epoch_utc']!='2025-01-01T00:00:00Z' or len(satellites)!=3:raise ValueError('Wrong finalist epoch/satellite count')
        for i,sat in enumerate(satellites):
            for key,want in [('altitude_m',arch['altitude_m']),('inclination_deg',arch['inclination_deg']),('raan_deg',arch['raan_deg'][i]),('argument_of_latitude_deg',arch['u_deg'][i]),('mass_kg',50)]:
                if sat[key]!=want:raise ValueError('Finalist source does not match frozen architecture')
        states={s['satellite_id']:circular_initial_state(s).tolist() for s in satellites};base=root/'stage3'/cid;base.mkdir(parents=True,exist_ok=True)
        record={'design':cid,'class':selected['candidate_class'],'mission':mission,'initial_states':states,
                'main_definitions_sha256':g.sha256(root/'control/CONSTELLATION_DEFINITIONS.json'),'upkeep_method_sha256':g.sha256(root/'control/UPKEEP_METHOD.json'),
                'frozen_selection_path':str(selection),'frozen_selection_sha256':digest,'source_request_path':str(source),'source_request_sha256':g.sha256(source),
                'scope':'Frozen2025 finalist, exact selected Jan1 elements converted by the unchanged circular_initial_state; no2024 outcome read.'}
        dp=base/'DESIGN.json'
        if dp.exists():
            if g.canonical(json.loads(dp.read_text()))!=g.canonical(record):raise ValueError('Existing finalist design differs')
        else:g.save_json(dp,record)
        calpath=base/'CALIBRATION.json';cf=base/'calibration/attempt_001'
        if calpath.exists():cal=json.loads(calpath.read_text())
        else:
            m=deepcopy(mission);m['duration_s']=g.DAY;meta,reports,_,case=g.run_case(root,m,states,cf,drag_enabled=False,
                parent={'scope':'Same frozen no-drag initial-day mean-a calibration as original upkeep method','design_sha256':g.sha256(dp),'frozen_selection_sha256':digest})
            means={sid:float(np.trapezoid(g.state_diagnostics(y)[0],t)/(t[-1]-t[0])) for sid,(t,y) in reports.items()};coast.compress_native(root,meta,case)
            cal={'status':'passed','reference_mean_a_m':means,'case_completed_sha256':g.sha256(cf/'CASE_COMPLETED.json')};g.save_json(calpath,cal)
        designs.append({'record':record,'path':str(dp),'sha256':g.sha256(dp),'calibration':cal})
    jobs=[];conditions=[(.15,100),(.25,150)]+[(a,f) for a in [.15,.25,.5] for f in [100,150,200] if (a,f) not in [(.15,100),(.25,150)]]
    epoch=g.Time('2025-01-01T00:00:00Z',scale='utc');limit25=float((g.Time('2050-01-01T00:00:00Z',scale='utc').tai-epoch.tai).to_value('sec'));limit5=float((g.Time('2030-01-01T00:00:00Z',scale='utc').tai-epoch.tai).to_value('sec'))
    for area,flux in conditions:
        for design in designs:
            d=design['record'];cid=d['design'];base=root/'stage3'/cid
            for sat in d['mission']['satellites']:
                sid=sat['satellite_id'];payload={'root':str(root),'folder':str(base/'coast'/f'A{area:g}_F{flux:g}'/sid/'attempt_001'),
                    'mission':d['mission'],'initial_states':d['initial_states'],'satellite_id':sid,'area_m2':area,'flux_sfu':flux,
                    'duration_s':limit25,'five_year_s':limit5,'calendar_year_limit':25,'role':'frozen_finalist_actual_all9_physical',
                    'design':cid,'class':d['class'],'design_path':design['path'],'design_sha256':design['sha256']}
                jobs.append({'id':f'coast_{len(jobs):04d}','kind':'coast','design':cid,'payload':payload})
    for area,flux in [(.25,150)]+[(a,f) for a in [.15,.25,.5] for f in [100,150,200] if (a,f)!=(.25,150)]:
        for design in designs:
            d=design['record'];cid=d['design'];payload={'root':str(root),'base':str(root/'stage3'/cid/'maintenance/365d'/f'A{area:g}_F{flux:g}'),
                'design_path':design['path'],'design_sha256':design['sha256'],'reference_mean_a_m':design['calibration']['reference_mean_a_m'],
                'frame_folder':str(frame),'area_m2':area,'flux_sfu':flux,'days':365,'design':cid,'class':d['class']}
            jobs.append({'id':f'maintenance_{len(jobs):04d}','kind':'maintenance','design':cid,'payload':payload})
    plan={'status':'frozen','selection_sha256':digest,'scheduler_sha256':g.sha256(__file__),'designs':[d['record'] for d in designs],
          'jobs':jobs,'expected_coast_satellite_series':81,'expected_maintenance_scenario_years':27,
          'scope':'All9 decay scenarios directly propagate to120km or original25calendar years; no extrapolated grid pass.'}
    for folder in ['leases','completed','workers']:(root/'control/FINALIST_PHYSICS_QUEUE'/folder).mkdir(parents=True,exist_ok=True)
    g.save_json(planpath,plan)
    for design in designs:
        cid=design['record']['design'];g.save_json(root/'stage3'/cid/'COAST_PLAN.json',{'jobs':[j['payload'] for j in jobs if j['kind']=='coast' and j['design']==cid],'expected_cases':27,'long_physical_cases':27})
    return plan


def worker(root,kind):
    root=g.verify_gates(root);g.configure_environment(root);planpath=root/'control/FINALIST_PHYSICS_PLAN.json';plan=json.loads(planpath.read_text());queue=root/'control/FINALIST_PHYSICS_QUEUE';identity=coast._identity(os.getpid());count=0
    if plan['scheduler_sha256']!=g.sha256(__file__):raise ValueError('Frozen scheduler source changed')
    for job in plan['jobs']:
        if job['kind']!=kind:continue
        done=queue/'completed'/(job['id']+'.json');lease=queue/'leases'/(job['id']+'.json')
        if done.exists() or lease.exists():continue
        try:fd=os.open(lease,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o644)
        except FileExistsError:continue
        with os.fdopen(fd,'w') as stream:json.dump({'pid':os.getpid(),'start_tick':identity['start_tick'],'job_hash':g.canonical(job),'job':job},stream)
        print(json.dumps({'event':'started','kind':kind,'job':job['id'],'design':job['design'],'pid':os.getpid()}),flush=True)
        try:
            result=coast._coast_job(job['payload']) if kind=='coast' else maintenance._locked_job(job['payload'])
            execution_status=result.get('execution_status',result['status']);path=Path(job['payload']['folder']).parent/'COAST_COMPLETED.json' if kind=='coast' else Path(job['payload']['base'])/'MAINTENANCE_COMPLETED.json'
            record={'status':'completed' if execution_status=='passed' else 'failed','engineering_status':result['status'],'job_hash':g.canonical(job),
                    'kind':kind,'design':job['design'],'result_path':path.relative_to(root).as_posix(),'result_sha256':g.sha256(path),'worker_pid':os.getpid()}
        except Exception as error:record={'status':'failed','kind':kind,'design':job['design'],'job_hash':g.canonical(job),'error':str(error),'worker_pid':os.getpid()}
        atomic(done,record);count+=1;print(json.dumps({'event':'completed','job':job['id'],**record}),flush=True)
    atomic(queue/'workers'/(str(os.getpid())+'.json'),{'status':'queue_claims_exhausted','kind':kind,'completed_by_worker':count,'pid':os.getpid()})


def launch(root,coast_workers,maintenance_workers):
    root=g.verify_gates(root);g.configure_environment(root);plan=prepare(root);records=[];nonce=str(time.time_ns());folder=root/'control/FINALIST_PHYSICS_QUEUE/workers'
    for kind,number in [('coast',coast_workers),('maintenance',maintenance_workers)]:
        for index in range(number):
            log=folder/(kind+'_'+nonce+'_'+str(index)+'.log');cmd=[sys.executable,'-B','-u',str(Path(__file__).resolve()),'worker','--root',str(root),'--kind',kind]
            with log.open('xb') as stream:p=subprocess.Popen(cmd,cwd=root,stdout=stream,stderr=subprocess.STDOUT,env=os.environ.copy(),start_new_session=True)
            ident=coast._identity(p.pid);records.append({'pid':p.pid,'start_tick':ident['start_tick'],'kind':kind,'command':cmd,'log':log.relative_to(root).as_posix()})
    proof={'status':'started','selection_sha256':plan['selection_sha256'],'source_sha256':g.sha256(__file__),'workers':records};g.save_json(root/'control'/('FINALIST_PHYSICS_LAUNCH_'+nonce+'.json'),proof);print(json.dumps(proof),flush=True);return proof


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('operation',choices=['prepare','worker','launch']);p.add_argument('--root',required=True);p.add_argument('--kind',choices=['coast','maintenance']);p.add_argument('--coast-workers',type=int,default=0);p.add_argument('--maintenance-workers',type=int,default=0);a=p.parse_args()
    if a.operation=='prepare':prepare(a.root)
    elif a.operation=='worker':worker(a.root,a.kind)
    else:launch(a.root,a.coast_workers,a.maintenance_workers)
