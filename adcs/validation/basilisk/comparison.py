"""Local comparator. This integrator is NEVER the Basilisk external plant."""
import numpy as np
from src.qualification import tracking_rate_limit
from src.dynamics import (State, control, step, quat_normalize, quat_log,
                          quat_multiply, quat_conjugate, quat_rotate)
from src.model import settling_time
from .plant import _timing, _errors


def simulate_causal(config, reference, start, end, state, plant_step_s=.01,
                    control_step_s=.1, mode=None, prescribed_torque=None):
    """Local gyrostat RK4 with exactly the external causal hold policy."""
    plant_ns,_,ticks=_timing(start,end,plant_step_s,control_step_s)
    s=state.copy(); s.q=quat_normalize(s.q)
    n=len(ticks); nw=len(s.h)
    tr={'time_s':start+ticks.astype(float)/1e9,'q':np.empty((n,4)),
        'w':np.empty((n,3)),'h':np.empty((n,nw)),'u':np.zeros((n,nw)),
        'wheel_speed_rad_s':np.empty((n,nw)),
        'pointing_error_rad':np.empty(n),'attitude_error_rad':np.empty(n),
        'rate_error_rad_s':np.empty(n),'saturated':np.zeros(n,dtype=bool)}
    for i,tick in enumerate(ticks):
        now=start+float(tick)/1e9; ref=reference(now)
        tr['q'][i]=s.q; tr['w'][i]=s.w; tr['h'][i]=s.h
        tr['wheel_speed_rad_s'][i]=s.h/config.Js-config.A.T@s.w
        tr['pointing_error_rad'][i],tr['attitude_error_rad'][i],tr['rate_error_rad_s'][i]=_errors(config,s,ref)
        if i==n-1:
            if i: tr['u'][i]=tr['u'][i-1]
            break
        span=float(ticks[i+1]-tick)/1e9
        if prescribed_torque is None:
            u,sat,_,_=control(config,s,ref,span,mode)
        else:
            u=np.asarray(prescribed_torque(now,s) if callable(prescribed_torque) else prescribed_torque,dtype=float)
            sat=False
        tr['u'][i]=u; tr['saturated'][i]=sat
        for sub in range(int((ticks[i+1]-tick)//plant_ns)):
            s=step(config,s,u,plant_ns/1e9)
    return {'trace':tr,'final_state':s,'backend':'local gyrostat RK4 comparator, not external dynamics'}


def compare_traces(external, local, criteria):
    if len(external['time_s'])!=len(local['time_s']) or not np.allclose(external['time_s'],local['time_s'],rtol=0,atol=1e-8):
        raise ValueError('Comparison requires the same control sampling times')
    distance=np.array([np.linalg.norm(quat_log(quat_multiply(quat_conjugate(a),b)))
                       for a,b in zip(external['q'],local['q'])])
    metrics={'attitude_difference_rad':float(np.max(distance)),
        'body_rate_difference_rad_s':float(np.max(np.linalg.norm(external['w']-local['w'],axis=1))),
        'wheel_momentum_difference_nms':float(np.max(np.abs(external['h']-local['h']))),
        'wheel_torque_difference_nm':float(np.max(np.abs(external['u']-local['u']))),
        'relative_wheel_speed_difference_rad_s':float(np.max(np.abs(external['wheel_speed_rad_s']-local['wheel_speed_rad_s'])))}
    checks={key:value<=criteria[key] for key,value in metrics.items()}
    return {'metrics':metrics,'checks':checks,'passed':all(checks.values())}


def metrics(trace, config, parameters):
    u=trace.get('applied_u',trace['u'])
    return {'duration_s':float(trace['time_s'][-1]-trace['time_s'][0]),
        'pointing_error_rad':float(np.max(trace['pointing_error_rad'])),
        'attitude_error_rad':float(np.max(trace['attitude_error_rad'])),
        'peak_rate_rad_s':float(np.max(np.linalg.norm(trace['w'],axis=1))),
        'peak_torque_nm':float(np.max(np.abs(u))),
        'peak_momentum_nms':float(np.max(np.abs(trace['h']))),
        'peak_relative_speed_rad_s':float(np.max(np.abs(trace.get('wheel_speed_rad_s',trace['h']/config.Js-trace['w']@config.A)))),
        'settling_s_including_hold':settling_time(trace,parameters)}


def qualify(trace, config, mission, parameters, reference, window):
    factor=float(parameters.get('cost_safety_factor',1.15))
    start,end=float(trace['time_s'][0]),float(trace['time_s'][-1])
    geometry=reference.visible(start,end,min(window['off_nadir_max_deg'],mission['constraints']['off_nadir_max_deg']))
    rate=float(np.max(np.linalg.norm(trace['w'],axis=1)))*factor
    checks={'geometry':bool(geometry),
        'attitude':bool(np.max(trace['attitude_error_rad'])*factor<=parameters.get('pointing_tolerance_rad',.001)),
        'tracking_rate':bool(rate<=tracking_rate_limit(config,mission,parameters)[0]),
        'wheel_momentum':bool(np.all(np.max(np.abs(trace['h']),axis=0)*factor<config.h_limit*(1-1e-7))),
        'wheel_torque':bool(np.all(np.max(np.abs(trace.get('applied_u',trace['u'])),axis=0)<=config.u_limit+1e-10)),
        'relative_wheel_speed':bool(np.all(np.max(np.abs(trace.get('wheel_speed_rad_s',trace['h']/config.Js-trace['w']@config.A)),axis=0)<=config.speed_limit+1e-10))}
    return {'mission_qualified':all(checks.values()),'checks':checks,
            'conservative_peak_body_rate_rad_s':rate,'safety_factor':factor,
            'entry_scope':'This exact acquired start with configured h0; not arbitrary later starts or continuous operation'}
