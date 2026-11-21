"""Full-access rate guards and conservative WGS84 height envelopes."""
from pathlib import Path
import sys,json,os
for _name in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS']:os.environ[_name]='1'
import numpy as np
import erfa

ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT));sys.path.insert(0,str(ORBIT/'tools'))
from proposal_engine import cached_trajectory,frame_interpolators,read_windows,write_json,sha
from proposal_check import run_pool
from constellation_case_engine import write_study_csv,source_sites
from constellation_quality import rate_guard

DAY=86400.
HEIGHT_ACCEL_BOUND=30.

def quality_job(job):
    trajectory=cached_trajectory(job['trajectory_folder']);rotation,_=frame_interpolators(job['frame_folder'])
    result=rate_guard(job['windows'],job['request'],trajectory.state,rotation,return_rows=True)
    rows=result.pop('rows')
    write_study_csv(job['output'],[dict(r,case_id=job['case_id'],candidate_class=job['candidate_class']) for r in rows])
    return dict(result,facility_id=job['facility_id'],path=job['output'],sha256=sha(job['output']))

def _height(trajectory,rotation,sid,times):
    states=trajectory.state(sid,times);matrices=rotation(times)
    positions=np.einsum('...ij,...j->...i',matrices,states[...,:3])
    return erfa.gc2gd(1,positions)[2]

def upper_envelope(evaluate,times,values,threshold,*,acceleration_bound=HEIGHT_ACCEL_BOUND,max_levels=16):
    """Certified interval upper bounds for a function with bounded second derivative.

    max(endpoint values)+A*dt²/8 bounds the entire interpolated interval.
    Only unresolved intervals are bisected; a true sampled violation is never
    converted into a success. Returns null bound when resource-limited.
    """
    times=np.asarray(times,dtype=float);values=np.asarray(values,dtype=float)
    if len(times)!=len(values) or len(times)<2 or not np.all(np.isfinite(times)) or not np.all(np.isfinite(values)) or np.any(np.diff(times)<=0):raise ValueError('Invalid envelope samples')
    if np.max(values)>threshold:return {'status':'definite_violation','bound':float(np.max(values)),'refined_evaluations':0}
    lo,hi=times[:-1],times[1:];a,b=values[:-1],values[1:];resolved=-np.inf;count=0
    for level in range(max_levels+1):
        bounds=np.maximum(a,b)+acceleration_bound*(hi-lo)**2/8.
        done=bounds<=threshold
        if np.any(done):resolved=max(resolved,float(np.max(bounds[done])))
        pending=~done
        if not np.any(pending):return {'status':'certified','bound':resolved,'refined_evaluations':count,'levels':level}
        if level==max_levels or np.sum(pending)>2000000:
            return {'status':'undetermined','bound':None,'refined_evaluations':count,'levels':level}
        lo,hi,a,b=lo[pending],hi[pending],a[pending],b[pending]
        middle=(lo+hi)/2;mid=np.asarray(evaluate(middle),dtype=float);count+=len(mid)
        if np.max(mid)>threshold:return {'status':'definite_violation','bound':float(np.max(mid)),'refined_evaluations':count,'levels':level}
        lo,hi,a,b=np.r_[lo,middle],np.r_[middle,hi],np.r_[a,mid],np.r_[mid,b]
    raise AssertionError('Unreachable')

def altitude_job(job):
    trajectory=cached_trajectory(job['trajectory_folder']);rotation,_=frame_interpolators(job['frame_folder'])
    duration=job['days']*DAY;times=np.r_[np.arange(0.,duration,20.),duration];values=[];rmin=np.inf;vmax=0.
    derivative_max=second_max=rotation_norm_max=0.
    # Cubic R'' is piecewise linear; its norm maximum is attained at knots.
    for start in range(0,len(times),50000):
        t=times[start:start+50000];state=trajectory.state(job['satellite_id'],t)
        rmin=min(rmin,float(np.min(np.linalg.norm(state[:,:3],axis=1))));vmax=max(vmax,float(np.max(np.linalg.norm(state[:,3:],axis=1))))
        R=rotation(t);derivative_max=max(derivative_max,float(np.max(np.linalg.norm(rotation(t,1),axis=(1,2)))))
        second_max=max(second_max,float(np.max(np.linalg.norm(rotation(t,2),axis=(1,2)))))
        rotation_norm_max=max(rotation_norm_max,float(np.max(np.linalg.norm(R,ord=2,axis=(1,2)))))
        values.append(erfa.gc2gd(1,np.einsum('...ij,...j->...i',R,state[:,:3]))[2])
    height=np.concatenate(values);derivative_bound=derivative_max+second_max*30.
    # Between20s nodes, gravity<9m/s2 gives <100m/s speed change to the
    # nearest node. The displacement bound then certifies the radius domain.
    speed_bound=vmax+100.;radius_lower=rmin-speed_bound*10.;radius_upper=trajectory.meta['radius_max_m']+speed_bound*10.
    valid=(radius_lower>=6.7e6 and radius_upper<=7.2e6 and speed_bound<=1e4 and
        derivative_bound<=1.1e-4 and second_max<=1.e-8 and rotation_norm_max<=1.00001)
    if not valid:raise RuntimeError('Height second-derivative bound preconditions fail; no false certificate')
    sid=job['satellite_id'];evaluate=lambda t:_height(trajectory,rotation,sid,t)
    upper=upper_envelope(evaluate,times,height,550001.)
    lower=upper_envelope(lambda t:-evaluate(t),times,-height,-449999.)
    status='failed' if 'definite_violation' in [upper['status'],lower['status']] else 'passed' if upper['status']==lower['status']=='certified' else 'pending'
    return {'case_id':job['case_id'],'satellite_id':sid,'status':status,'sampled_minimum_m':float(np.min(height)),'sampled_maximum_m':float(np.max(height)),
        'guard_minimum_m':-lower['bound'] if lower['bound'] is not None else None,'guard_maximum_m':upper['bound'],
        'upper_envelope':upper,'negative_lower_envelope':lower,'sample_step_s':20.,'height_second_derivative_bound_m_s2':HEIGHT_ACCEL_BOUND,
        'bound_preconditions':{'radius_min_m':rmin,'radius_max_m':trajectory.meta['radius_max_m'],'speed_max_m_s':vmax,
            'between_node_radius_lower_m':radius_lower,'between_node_radius_upper_m':radius_upper,'between_node_speed_bound_m_s':speed_bound,
            'R_prime_frobenius_bound_s_inv':derivative_bound,'R_second_frobenius_bound_s_inv2':second_max,'rotation_operator_norm_max':rotation_norm_max},
        'bound_reason':'For frozenJ2 r>=6.7Mm,v<=10km/s,Rnorm~1,Rprime<=1.1e-4,Rsecond<=1e-8: |a_ITRS|<11.3m/s2; WGS84height Hessian velocity term<17.7m/s2; sum<30. Envelopes use A*dt^2/8, not sampledmax alone.'}

def complete_guards(root,results,workers=64):
    root=Path(root).resolve();sets,_=source_sites(root);baseids={f['facility_id'] for f in sets['K68_origin_lat0.0_lon0.0']}
    guard_ids=baseids|{f['facility_id'] for f in sets['N8_sites']}
    qjobs=[];hjobs=[]
    for item in results:
        case=item['case'];folder=Path(case['folder'])
        if (folder/'KINEMATIC_GUARDS_COMPLETED.json').exists():
            record=json.loads((folder/'KINEMATIC_GUARDS_COMPLETED.json').read_text())
            for name,digest in record.get('source_hashes',{}).items():
                if sha(ORBIT/'tools'/name)!=digest:raise RuntimeError('Guard implementation changed; use a fresh case')
            if sha(folder/'quality_guards.json')!=record['quality_sha256'] or sha(folder/'altitude_guards.json')!=record['altitude_sha256']:raise RuntimeError('Corrupt completed guard artifacts')
            continue
        request=json.loads(Path(case['request_path']).read_text());windows=read_windows(folder/'windows.csv')
        annual=[w for w in windows if 0<=w['start_s']<case['annual_days']*DAY]
        for facility in request['mission']['facilities']:
            fid=facility['facility_id']
            if fid not in guard_ids:continue
            qjobs.append({'windows':[w for w in annual if w['facility_id']==fid],
                'request':request,'case_id':case['case_id'],'candidate_class':case['candidate_class'],'facility_id':fid,
                'trajectory_folder':item['trajectory_folder'],'frame_folder':item['frame_folder'],
                'output':str(folder/'quality_parts'/(fid+'.csv'))})
        for sat in request['mission']['satellites']:
            hjobs.append({'case_id':case['case_id'],'satellite_id':sat['satellite_id'],'days':case['annual_days'],
                'trajectory_folder':item['trajectory_folder'],'frame_folder':item['frame_folder']})
    qresults=run_pool(root,'constellation_quality_guard',quality_job,qjobs,workers)
    hresults=run_pool(root,'constellation_altitude_guard',altitude_job,hjobs,min(workers,len(hjobs))) if hjobs else []
    # Results preserve submission identity explicitly; asynchronous order is irrelevant.
    qby={};hby={}
    for job in qjobs:qby[job['output']]=job['case_id']
    for result in qresults:result['case_id']=qby[result['path']]
    # altitude_job returns satellite IDs; add the stable case identity in its own output.
    for item in results:
        case=item['case'];folder=Path(case['folder']);marker=folder/'KINEMATIC_GUARDS_COMPLETED.json'
        if marker.exists():continue
        qs=[r for r in qresults if r['case_id']==case['case_id']]
        hs=[r for r in hresults if r.get('case_id')==case['case_id']]
        if len(hs)!=len(load_request(case)['mission']['satellites']):raise RuntimeError('Altitude result identity missing')
        k=[r for r in qs if r['facility_id'] in baseids];n=sum(r['access_count'] for r in k);n60=sum(r['dwell_ge60_count'] for r in k)
        peak=max((r['maximum_raw_fixed_north_deg_s'] for r in qs if r['maximum_raw_fixed_north_deg_s'] is not None),default=None)
        quality={'K63_dwell_ge60_count':n60,'K63_access_count':n,'K63_dwell_ge60_percent':100*n60/n if n else None,
            'maximum_raw_fixed_north_deg_s':peak,'per_facility':qs}
        altitude={'status':'failed' if any(r['status']=='failed' for r in hs) else 'pending' if any(r['status']=='pending' for r in hs) else 'passed',
            'guard_minimum_m':min(r['guard_minimum_m'] for r in hs) if all(r['guard_minimum_m'] is not None for r in hs) else None,
            'guard_maximum_m':max(r['guard_maximum_m'] for r in hs) if all(r['guard_maximum_m'] is not None for r in hs) else None,'satellites':hs}
        write_json(folder/'quality_guards.json',quality);write_json(folder/'altitude_guards.json',altitude)
        write_json(marker,{'case_id':case['case_id'],'candidate_class':case['candidate_class'],'quality_sha256':sha(folder/'quality_guards.json'),
            'altitude_sha256':sha(folder/'altitude_guards.json'),
            'source_hashes':{name:sha(ORBIT/'tools'/name) for name in ['constellation_guard_compute.py','constellation_quality.py','proposal_quality.py']},
            'status':'completed_kinematic_checks_not_lifetime_or_operational_certification'})
    return results

def load_request(case):return json.loads(Path(case['request_path']).read_text())
