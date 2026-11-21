"""Fast exact-reference rate guards and orbit-side attitude requirements.

The old tracking geometry and peak refinement are reused without modification.
Angular accelerations and illustrative target transitions are requirements only.
"""
from collections import defaultdict
from math import ceil
import numpy as np
from scipy.optimize import minimize_scalar

from tools.proposal_quality import (tracking_geometry,_ground,_sample_times,
                                     _rotation_derivative_callable,_refined_peak,_angle_deg)


def tracking_vectors(states,rotation,rotation_dot,ground):
    """Full GCRS angular-velocity vectors for the two frozen roll references."""
    state=np.asarray(states);r=np.asarray(rotation);rd=np.asarray(rotation_dot)
    relative=np.einsum('...ji,j->...i',r,ground)-state[...,:3]
    velocity=np.einsum('...ji,j->...i',rd,ground)-state[...,3:]
    distance=np.linalg.norm(relative,axis=-1,keepdims=True);z=relative/distance
    zd=(velocity-z*np.sum(z*velocity,axis=-1,keepdims=True))/distance
    pole=np.array([0.,0.,1.]);cosine=np.sum(z*pole,axis=-1,keepdims=True)
    projected=pole-cosine*z;norm=np.linalg.norm(projected,axis=-1,keepdims=True)
    if np.any(norm<1e-10):raise ValueError('Fixed-north roll reference singularity')
    x=projected/norm;pd=-(np.sum(zd*pole,axis=-1,keepdims=True)*z+cosine*zd)
    xd=(pd-x*np.sum(x*pd,axis=-1,keepdims=True))/norm
    y=np.cross(z,x);yd=np.cross(zd,x)+np.cross(z,xd)
    return {'fixed_north_omega_gcrs_rad_s':.5*(np.cross(x,xd)+np.cross(y,yd)+np.cross(z,zd)),
            'min_rotation_omega_gcrs_rad_s':np.cross(z,zd),'los_unit_gcrs':z,
            'fixed_north_body_to_gcrs':np.stack((x,y,z),axis=-1)}


def _batches(windows,facilities,step,max_points):
    grouped=defaultdict(list)
    for w in windows:
        if w['facility_id'] not in facilities:raise ValueError('Access facility missing from mission')
        grouped[(w['satellite_id'],w['facility_id'])].append(w)
    for (sid,fid),items in sorted(grouped.items()):
        batch=[];grids=[];count=0
        for w in sorted(items,key=lambda x:(float(x['start_s']),str(x['window_id']))):
            a,b=float(w['start_s']),float(w['end_s'])
            if not np.isfinite(a+b) or not b>a:raise ValueError('Invalid access')
            grid=_sample_times(a,b,step)
            if batch and count+len(grid)>max_points:
                yield sid,fid,batch,grids,np.concatenate(grids)
                batch=[];grids=[];count=0
            batch.append(w);grids.append(grid);count+=len(grid)
        if batch:yield sid,fid,batch,grids,np.concatenate(grids)


def _derivative(vector_at,times,h,start,end):
    t=np.atleast_1d(np.asarray(times,dtype=float));scalar=np.ndim(times)==0
    result={};central=(t-h>=start)&(t+h<=end);forward=t-h<start;backward=~central&~forward
    if np.any(forward&(t+2*h>end)) or np.any(backward&(t-2*h<start)):
        raise ValueError('Mission horizon too short for derivative stencil')
    for key in ['fixed_north_omega_gcrs_rad_s','min_rotation_omega_gcrs_rad_s']:result[key]=np.empty((len(t),3))
    for mask,offsets,coefficients in [(central,[-h,h],[-1/(2*h),1/(2*h)]),
                                     (forward,[0,h,2*h],[-3/(2*h),4/(2*h),-1/(2*h)]),
                                     (backward,[0,-h,-2*h],[3/(2*h),-4/(2*h),1/(2*h)])]:
        if not np.any(mask):continue
        values=[vector_at(t[mask]+offset) for offset in offsets]
        for key in result:result[key][mask]=sum(coefficient*value[key] for coefficient,value in zip(coefficients,values))
    return {key:(value[0] if scalar else value) for key,value in result.items()}


def requirements_rows(windows,request,trajectory_eval,rotation_at,*,sample_step_s=.5,
                      derivative_half_step_s=None,safety_factor=1.15,max_batch_points=20000,
                      include_acceleration=True,full_quality=True):
    """Batch frozen sample geometry; preserve its per-window bounded refinements.

    Guard mode skips off-nadir/LOS optimisations, never fixed-north peak
    refinement. Thus the raw fixed-north guard has the old peak definition.
    """
    if not np.isfinite(sample_step_s) or sample_step_s<=0:raise ValueError('Invalid sample step')
    h=float(derivative_half_step_s if derivative_half_step_s is not None else sample_step_s/2)
    if h<=0 or not np.isfinite(h) or max_batch_points<1:raise ValueError('Invalid derivative/batch settings')
    mission=request.get('mission',request);facilities={f['facility_id']:f for f in mission['facilities']}
    grounds={fid:_ground(f) for fid,f in facilities.items()};rd_at=_rotation_derivative_callable(rotation_at)
    horizon=float(mission['duration_s']);result=[]
    for sid,fid,batch,grids,times in _batches(windows,facilities,sample_step_s,max_batch_points):
        ground=grounds[fid]
        def geometry(t):return tracking_geometry(trajectory_eval(sid,t),rotation_at(t),rd_at(t),ground)
        def vectors(t):return tracking_vectors(trajectory_eval(sid,t),rotation_at(t),rd_at(t),ground)
        data=geometry(times)
        if include_acceleration:
            derivative=_derivative(vectors,times,h,0.,horizon)
            accelerations={roll:np.linalg.norm(derivative[roll+'_omega_gcrs_rad_s'],axis=-1) for roll in ['fixed_north','min_rotation']}
        offset=0
        for w,grid in zip(batch,grids):
            stop=offset+len(grid);selected=slice(offset,stop);a,b=float(w['start_s']),float(w['end_s'])
            fixed=_refined_peak(grid,data['fixed_north_body_rate_rad_s'][selected],lambda t:geometry(t)['fixed_north_body_rate_rad_s'])
            row={'window_id':w['window_id'],'satellite_id':sid,'facility_id':fid,'start_s':a,'end_s':b,'dwell_s':b-a,
                 'peak_fixed_north_body_rate_deg_s':float(np.rad2deg(fixed)),
                 'peak_fixed_north_body_rate_safety_deg_s':float(np.rad2deg(fixed))*safety_factor}
            if full_quality:
                los=_refined_peak(grid,data['los_rate_rad_s'][selected],lambda t:geometry(t)['los_rate_rad_s'])
                minimum=float(np.min(data['off_nadir_deg'][selected]))
                optimized=minimize_scalar(lambda t:float(geometry(t)['off_nadir_deg']),bounds=(a,b),method='bounded',options={'xatol':1e-5})
                if optimized.success:minimum=min(minimum,float(optimized.fun))
                los_deg=float(np.rad2deg(los));span_itrs=float(_angle_deg(data['target_to_satellite_itrs'][offset],data['target_to_satellite_itrs'][stop-1]))
                row.update(min_off_nadir_deg=minimum,angular_span_deg=span_itrs,angular_span_target_itrs_deg=span_itrs,
                    angular_span_gcrs_deg=float(_angle_deg(data['target_to_satellite_gcrs'][offset],data['target_to_satellite_gcrs'][stop-1])),
                    peak_los_rate_deg_s=los_deg,peak_los_rate_safety_deg_s=los_deg*safety_factor,
                    peak_min_rotation_body_rate_deg_s=los_deg,peak_min_rotation_body_rate_safety_deg_s=los_deg*safety_factor)
            if include_acceleration:
                for roll in ['fixed_north','min_rotation']:
                    def evaluate_alpha(t):
                        derivative=_derivative(vectors,t,h,0.,horizon)
                        return np.linalg.norm(derivative[roll+'_omega_gcrs_rad_s'])
                    peak=_refined_peak(grid,accelerations[roll][selected],evaluate_alpha)
                    row['peak_'+roll+'_angular_acceleration_deg_s2']=float(np.rad2deg(peak))
                    row['peak_'+roll+'_angular_acceleration_safety_deg_s2']=float(np.rad2deg(peak))*safety_factor
            result.append(row);offset=stop
    return sorted(result,key=lambda r:(r['start_s'],r['satellite_id'],r['facility_id'],r['window_id']))


def rate_guard(windows,request,trajectory_eval,rotation_at,*,sample_step_s=.5,max_batch_points=20000,
               raw_limit_deg_s=2.5,return_rows=False):
    """All supplied accesses, no sample/window selection and no safety cut."""
    windows=list(windows)
    rows=requirements_rows(windows,request,trajectory_eval,rotation_at,sample_step_s=sample_step_s,
                          max_batch_points=max_batch_points,include_acceleration=False,full_quality=False)
    maximum=max(rows,key=lambda x:x['peak_fixed_north_body_rate_deg_s']) if rows else None
    count60=sum(r['dwell_s']>=60 for r in rows);n=len(rows)
    result={'status':'not_assessed' if maximum is None else 'passed' if maximum['peak_fixed_north_body_rate_deg_s']<=raw_limit_deg_s else 'failed',
            'access_count':n,'dwell_ge60_count':count60,'dwell_ge60_denominator':n,
            'dwell_ge60_percent':100*count60/n if n else None,
            'maximum_raw_fixed_north_deg_s':maximum['peak_fixed_north_body_rate_deg_s'] if maximum else None,
            'maximum_window_id':maximum['window_id'] if maximum else None,'raw_limit_deg_s':raw_limit_deg_s,
            'sample_step_s':sample_step_s,'peak_refinement':'unchanged proposal_quality._refined_peak xatol1e-5',
            'scope':'kinematic rate guard; not hardware, torque, momentum or exposure-stability certification'}
    if return_rows:result['rows']=rows
    return result


def _principal_rotation_deg(left,right):
    relative=np.asarray(left).T@np.asarray(right)
    sine=np.linalg.norm(np.array([relative[2,1]-relative[1,2],relative[0,2]-relative[2,0],relative[1,0]-relative[0,1]]))/2
    cosine=(np.trace(relative)-1)/2
    return float(np.rad2deg(np.arctan2(sine,cosine)))


def slew_rows(passes,windows,request,trajectory_eval,rotation_at):
    """Fixed first-start order; instantaneous-inspection illustration only."""
    mission=request.get('mission',request);grounds={f['facility_id']:_ground(f) for f in mission['facilities']}
    lookup={w['window_id']:w for w in windows};rd_at=_rotation_derivative_callable(rotation_at);result=[]
    for p in passes:
        members=sorted([lookup[i] for i in p['member_window_ids']],key=lambda w:(float(w['start_s']),w['facility_id'],w['window_id']))
        selected=[];seen=set();omitted=[]
        for w in members:
            if w['facility_id'] in seen:omitted.append(w['window_id']);continue
            selected.append(w);seen.add(w['facility_id'])
        sid=p['satellite_id']
        def target(fid,t):return tracking_vectors(trajectory_eval(sid,t),rotation_at(t),rd_at(t),grounds[fid])
        for order,(left,right) in enumerate(zip(selected,selected[1:]),1):
            a,b=float(left['start_s']),float(right['start_s']);first=target(left['facility_id'],a);second=target(right['facility_id'],b)
            at_handover=target(left['facility_id'],b)
            fixed=_principal_rotation_deg(first['fixed_north_body_to_gcrs'],second['fixed_north_body_to_gcrs'])
            minimum=float(_angle_deg(first['los_unit_gcrs'],second['los_unit_gcrs']))
            common=float(_angle_deg(at_handover['los_unit_gcrs'],second['los_unit_gcrs']))
            dt=b-a;gap=b-float(left['end_s'])
            result.append({'pass_id':p['pass_id'],'source_run_id':p['source_run_id'],'candidate_class':p['candidate_class'],
                           'site_set':p['site_set'],'satellite_id':sid,'order':order,
                           'previous_window_id':left['window_id'],'next_window_id':right['window_id'],
                           'previous_facility_id':left['facility_id'],'next_facility_id':right['facility_id'],
                           'previous_target_start_s':a,'next_target_start_s':b,
                           'available_start_to_start_s':dt,'signed_full_window_end_to_start_gap_s':gap,
                           'full_window_overlap_s':max(0.,-gap),'common_handover_target_LOS_angle_deg':common,
                           'fixed_north_start_attitude_slew_deg':fixed,'free_optical_roll_minimum_alignment_deg':minimum,
                           'fixed_north_minimum_average_rate_deg_s':fixed/dt if dt>0 else None,
                           'free_roll_minimum_average_rate_deg_s':minimum/dt if dt>0 else None,
                           'omitted_repeat_target_window_ids':omitted,
                           'assumption':'instantaneous inspection at access START; free-roll value is a geometric lower bound; no actual schedule or maneuver feasibility'})
    return result
