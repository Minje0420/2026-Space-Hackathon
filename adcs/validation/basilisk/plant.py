"""Our quaternion controller connected to the installed Basilisk RW spacecraft.

Only Basilisk spacecraft/ReactionWheelStateEffector advance external states.
The orchestration loop reads completed Basilisk states at a control boundary,
writes the held motor command, and advances native tasks to the next boundary.
No local dynamics integrator or predictor is called in this module.
"""
from __future__ import annotations

import importlib.metadata
import math
from pathlib import Path

import numpy as np

from src.dynamics import (State, control, quat_conjugate, quat_log,
                          quat_multiply, quat_normalize, quat_rotate)


def _runtime():
    """Import the official bsk distribution namespace only when execution starts."""
    import Basilisk
    from Basilisk.architecture import messaging
    from Basilisk.simulation import spacecraft, reactionWheelStateEffector
    from Basilisk.utilities import SimulationBaseClass, RigidBodyKinematics, macros
    return (Basilisk, messaging, spacecraft, reactionWheelStateEffector,
            SimulationBaseClass, RigidBodyKinematics, macros)


def runtime_metadata():
    bsk, _, spacecraft, wheels, _, _, _ = _runtime()
    try:
        version=importlib.metadata.version('bsk')
    except importlib.metadata.PackageNotFoundError:
        version=getattr(bsk,'__version__','unknown')
    return {'distribution':'bsk','import_namespace':'Basilisk','version':version,
            'namespace_path':str(Path(bsk.__file__).resolve()),
            'spacecraft_module':str(Path(spacecraft.__file__).resolve()),
            'wheel_module':str(Path(wheels.__file__).resolve()),
            'official_source':'https://github.com/AVSLab/basilisk',
            'integrating_modules':['Basilisk.simulation.spacecraft.Spacecraft',
                'Basilisk.simulation.reactionWheelStateEffector.ReactionWheelStateEffector']}


def _mrp(q):
    q=quat_normalize(q)
    if ((abs(q[0])>=1e-14 and q[0]<0) or
            (abs(q[0])<1e-14 and q[1+np.argmax(np.abs(q[1:]))]<0)):
        q=-q
    return q[1:]/(1+q[0])


def mapping_checks():
    """Check the installed BSK attitude convention and wheel unit conversions."""
    _,_,_,_,_,rbk,macros=_runtime()
    rng=np.random.default_rng(4801)
    vectors=np.vstack([[math.sqrt(.5),0.,0.,math.sqrt(.5)],
                       [0.,1.,0.,0.],[0.,0.,-1.,0.],rng.normal(size=(100,4))])
    matrix_error=0.; roundtrip=0.; double_cover=0.
    basis=np.eye(3)
    for value in vectors:
        q=quat_normalize(value)
        sigma=_mrp(q)
        recovered=np.asarray(rbk.MRP2EP(sigma),dtype=float)
        ours=np.column_stack([quat_rotate(q,v) for v in basis])
        matrix_error=max(matrix_error,float(np.max(np.abs(ours-np.asarray(rbk.MRP2C(sigma)).T))))
        roundtrip=max(roundtrip,float(np.linalg.norm(quat_log(quat_multiply(quat_conjugate(q),recovered)))))
        double_cover=max(double_cover,float(np.linalg.norm(_mrp(q)-_mrp(-q))))
    rate=np.array([-6000.,-1.,0.,1.,6000.])
    rpm=rate/float(macros.RPM)
    axes=np.array([[1.,1.,1.],[1.,-1.,-1.],[-1.,1.,-1.],[-1.,-1.,1.]]).T/math.sqrt(3.)
    spin_inertia=np.array([1e-4,1.2e-4,.9e-4,1.1e-4])
    body_rate=rng.uniform(-.1,.1,size=(101,3))
    absolute_h=rng.uniform(-.2,.2,size=(101,4))
    relative_omega=absolute_h/spin_inertia-body_rate@axes
    recovered_h=(relative_omega+body_rate@axes)*spin_inertia
    return {'samples':len(vectors),'active_dcm_vs_bsk_passive_transpose_max_abs':matrix_error,
            'quaternion_roundtrip_max_rad':roundtrip,'q_minus_q_mrp_max_abs':double_cover,
            'wheel_state_roundtrip_max_nms':float(np.max(np.abs(recovered_h-absolute_h))),
            'rpm_rad_s_roundtrip_max_abs':float(np.max(np.abs(rpm*float(macros.RPM)-rate))),
            'positive_z_90_rotates_x_to_y':quat_rotate(vectors[0],[1.,0.,0.]).tolist(),
            'rpm_to_rad_s_factor':float(macros.RPM)}


def _errors(config,state,reference):
    qr,wr,_=reference
    qe=quat_multiply(quat_conjugate(state.q),quat_normalize(qr))
    attitude=float(np.linalg.norm(quat_log(qe)))
    bore=quat_rotate(qe,config.boresight)
    pointing=float(math.atan2(np.linalg.norm(np.cross(config.boresight,bore)),
                              np.dot(config.boresight,bore)))
    rate=float(np.linalg.norm(state.w-quat_rotate(qe,wr)))
    return pointing,attitude,rate


def _timing(start,end,plant_step,control_step):
    values=np.asarray([start,end,plant_step,control_step],dtype=float)
    if not np.all(np.isfinite(values)) or end<=start or plant_step<=0 or control_step<plant_step:
        raise ValueError('Finite positive span and 0<plant_step_s<=control_step_s required')
    plant_ns=int(round(plant_step*1e9)); control_ns=int(round(control_step*1e9))
    if plant_ns<1 or control_ns%plant_ns:
        raise ValueError('Control period must be an integer multiple of native plant step')
    duration_ns=int(round((end-start)*1e9))
    if duration_ns%plant_ns:
        raise ValueError('Case duration must be an integer multiple of native plant step; inputs are not rounded silently')
    ticks=list(range(0,duration_ns,control_ns))+[duration_ns]
    return plant_ns,control_ns,np.asarray(ticks,dtype=np.int64)


def run_plant(config,reference,start_s,end_s,state,plant_step_s=.01,
              control_step_s=.1,mode=None,prescribed_torque=None,mass_kg=50.0):
    """Run true BSK balanced-wheel dynamics with causal held controller commands.

    ``reference`` is queried at absolute mission seconds. ``prescribed_torque``
    may be a length-N array or callable(absolute_time, State); it replaces the
    controller only for explicit open-loop conservation/actuator validation.
    ``trace`` is logged at control boundaries; ``native_trace`` contains raw
    spacecraft/wheel recorder samples at every Basilisk plant task update.
    """
    (bsk,messaging,spacecraft,wheels,simulation,rbk,macros)=_runtime()
    start,end=float(start_s),float(end_s)
    plant_ns,control_ns,ticks=_timing(start,end,float(plant_step_s),float(control_step_s))
    if not np.isfinite(mass_kg) or mass_kg<=0:
        raise ValueError('mass_kg must be positive')
    initial=state.copy(); initial.q=quat_normalize(initial.q)
    n_wheels=len(config.Js)
    if initial.w.shape!=(3,) or initial.h.shape!=(n_wheels,) or not np.all(np.isfinite(initial.w)) or not np.all(np.isfinite(initial.h)):
        raise ValueError('Invalid initial angular-rate/wheel state')
    if np.any(np.abs(initial.h)>config.h_limit+1e-12):
        raise ValueError('Initial absolute wheel momentum exceeds controller limit')
    # BalancedWheels does not add IEffPntB_B; its backsubstitution subtracts
    # A*Js*A.T from IHub.  IHub therefore receives the locked assembly inertia.
    axial=config.A@np.diag(config.Js)@config.A.T
    locked=config.J+axial
    if np.min(np.linalg.eigvalsh(locked))<=0:
        raise ValueError('Mapped Basilisk locked inertia is not positive definite')
    relative_initial=initial.h/config.Js-config.A.T@initial.w
    if np.any(np.abs(relative_initial)>config.speed_limit+1e-10):
        raise ValueError('Initial physical relative wheel speed exceeds Basilisk speed limit')

    sim=simulation.SimBaseClass()
    process=sim.CreateNewProcess('externalDynamicsProcess')
    process.addTask(sim.CreateNewTask('externalPlantTask',plant_ns))
    sc=spacecraft.Spacecraft(); sc.ModelTag='externalRigidSpacecraft'
    sc.hub.mHub=float(mass_kg)
    sc.hub.r_BcB_B=[[0.],[0.],[0.]]
    sc.hub.IHubPntBc_B=locked.tolist()
    sc.hub.sigma_BNInit=_mrp(initial.q).reshape(3,1).tolist()
    sc.hub.omega_BN_BInit=initial.w.reshape(3,1).tolist()
    # Translation is intentionally not the reference ephemeris plant; it is
    # uncoupled free motion with no gravity/force/gradient torque attached.
    sc.hub.r_CN_NInit=[[0.],[0.],[0.]]
    sc.hub.v_CN_NInit=[[0.],[0.],[0.]]
    rw=wheels.ReactionWheelStateEffector(); rw.ModelTag='externalFourWheels'
    max_wheel_acceleration=float(rw.getMaxWheelAcceleration())
    wheel_payloads=[]
    for i in range(n_wheels):
        item=wheels.RWConfigPayload()
        axis=np.asarray(config.A[:,i],dtype=float)
        cross_axis=np.cross(axis,[1.,0.,0.])
        if np.linalg.norm(cross_axis)<.01:
            cross_axis=np.cross(axis,[0.,1.,0.])
        cross_axis/=np.linalg.norm(cross_axis)
        third=np.cross(axis,cross_axis)
        item.RWModel=messaging.BalancedWheels
        item.gsHat_B=axis.reshape(3,1).tolist()
        item.w2Hat0_B=cross_axis.reshape(3,1).tolist()
        item.w3Hat0_B=third.reshape(3,1).tolist()
        item.rWB_B=[[0.],[0.],[0.]]
        item.Js=float(config.Js[i]); item.Jt=float(config.Js[i]/2); item.Jg=float(config.Js[i]/2)
        item.Omega=float(relative_initial[i]); item.Omega_max=float(config.speed_limit[i])
        item.u_max=float(config.u_limit[i]) if config.u_limit[i]>0 else 0.
        item.u_min=0.; item.P_max=-1.
        item.fCoulomb=0.; item.fStatic=0.; item.cViscous=0.; item.betaStatic=-1.
        item.U_s=0.; item.U_d=0.; item.theta=0.; item.label=f'RW{i+1}'
        rw.addReactionWheel(item)
        wheel_payloads.append(item)
    sc.addStateEffector(rw)
    command=messaging.ArrayMotorTorqueMsg()
    payload=messaging.ArrayMotorTorqueMsgPayload()
    payload.motorTorque=[0.]*n_wheels
    command.write(payload,0)
    rw.rwMotorCmdInMsg.subscribeTo(command)
    # Native task order follows the official RW scenario: actuator update,
    # spacecraft integration, then state/torque recorders.
    sim.AddModelToTask('externalPlantTask',rw,3)
    sim.AddModelToTask('externalPlantTask',sc,2)
    sc_log=sc.scStateOutMsg.recorder()
    rw_log=rw.rwSpeedOutMsg.recorder()
    torque_logs=[rw.rwOutMsgs[i].recorder() for i in range(n_wheels)]
    sim.AddModelToTask('externalPlantTask',sc_log,0)
    sim.AddModelToTask('externalPlantTask',rw_log,0)
    for logger in torque_logs:
        sim.AddModelToTask('externalPlantTask',logger,0)
    sim.InitializeSimulation()
    sim.ConfigureStopTime(0)
    sim.ExecuteSimulation()

    def read_state(previous_q=None):
        msg=sc.scStateOutMsg.read()
        q=quat_normalize(np.asarray(rbk.MRP2EP(msg.sigma_BN),dtype=float))
        if previous_q is not None and np.dot(q,previous_q)<0:
            q=-q
        w=np.asarray(msg.omega_BN_B,dtype=float)
        omega=np.asarray(rw.rwSpeedOutMsg.read().wheelSpeeds,dtype=float)[:n_wheels]
        h=config.Js*(omega+config.A.T@w)
        return State(q,w,h),omega

    n=len(ticks)
    trace={'time_s':start+ticks.astype(float)/1e9,'q':np.empty((n,4)),
           'w':np.empty((n,3)),'h':np.empty((n,n_wheels)),
           'u':np.zeros((n,n_wheels)),'applied_u':np.zeros((n,n_wheels)),
           'wheel_speed_rad_s':np.empty((n,n_wheels)),
           'pointing_error_rad':np.empty(n),'attitude_error_rad':np.empty(n),
           'rate_error_rad_s':np.empty(n),'saturated':np.zeros(n,dtype=bool),
           'unmet_body_torque_nm':np.zeros(n)}
    previous=None
    for i,tick in enumerate(ticks):
        now=start+float(tick)/1e9
        current,omega=read_state(previous)
        previous=current.q.copy()
        trace['q'][i]=current.q; trace['w'][i]=current.w; trace['h'][i]=current.h
        trace['wheel_speed_rad_s'][i]=omega
        ref=reference(now)
        trace['pointing_error_rad'][i],trace['attitude_error_rad'][i],trace['rate_error_rad_s'][i]=_errors(config,current,ref)
        if i==n-1:
            if i:
                trace['u'][i]=trace['u'][i-1]
                trace['applied_u'][i]=trace['applied_u'][i-1]
                trace['saturated'][i]=trace['saturated'][i-1]
            break
        dt=float(ticks[i+1]-tick)/1e9
        if prescribed_torque is None:
            u,saturated,_,residual=control(config,current,ref,dt,mode)
        else:
            u=np.asarray(prescribed_torque(now,current) if callable(prescribed_torque) else prescribed_torque,dtype=float)
            if u.shape!=(n_wheels,) or not np.all(np.isfinite(u)):
                raise ValueError('prescribed_torque must provide finite length-N wheel torques')
            if np.any((config.u_limit==0)&(u!=0)):
                raise ValueError('A zero-limit disabled wheel cannot receive a nonzero prescribed torque; Basilisk uses u_max=0 for unlimited torque')
            saturated=False; residual=0.
        payload=messaging.ArrayMotorTorqueMsgPayload()
        payload.motorTorque=np.asarray(u,dtype=float).tolist()
        command.write(payload,int(tick))
        trace['u'][i]=u; trace['saturated'][i]=saturated
        trace['unmet_body_torque_nm'][i]=residual
        sim.ConfigureStopTime(int(ticks[i+1]))
        sim.ExecuteSimulation()
        # Measured native torque at the end of this held interval; native logs
        # preserve every in-interval motor update including speed saturation.
        trace['applied_u'][i]=[float(log.u_current[-1]) for log in torque_logs]

    native_time=np.asarray(sc_log.times(),dtype=np.int64)
    native_sigma=np.asarray(sc_log.sigma_BN,dtype=float)
    native_w=np.asarray(sc_log.omega_BN_B,dtype=float)
    native_omega=np.asarray(rw_log.wheelSpeeds,dtype=float)[:,:n_wheels]
    native_q=np.asarray([quat_normalize(np.asarray(rbk.MRP2EP(s),dtype=float)) for s in native_sigma])
    for i in range(1,len(native_q)):
        if np.dot(native_q[i],native_q[i-1])<0:
            native_q[i]=-native_q[i]
    native_h=(native_omega+native_w@config.A)*config.Js
    # Qualification uses the native plant grid as well as control boundaries;
    # a between-control peak must not disappear from a successful verdict.
    native_errors=np.asarray([_errors(config,State(q,w,h),reference(float(start+t/1e9)))
        for t,q,w,h in zip(native_time,native_q,native_w,native_h)])
    command_indices=np.maximum(0,np.searchsorted(ticks,native_time,side='left')-1)
    native_trace={'time_s':start+native_time.astype(float)/1e9,'q':native_q,
        'sigma_BN':native_sigma,'w':native_w,'wheel_speed_rad_s':native_omega,
        'h':native_h,'u_command':trace['u'][command_indices],
        'u':trace['u'][command_indices],
        'pointing_error_rad':native_errors[:,0],
        'attitude_error_rad':native_errors[:,1],
        'rate_error_rad_s':native_errors[:,2],
        'applied_u':np.column_stack([np.asarray(log.u_current,dtype=float) for log in torque_logs])}
    h_inertial=np.asarray([quat_rotate(q,config.J@w+config.A@h)
                          for q,w,h in zip(native_q,native_w,native_h)])
    moment_error=np.linalg.norm(h_inertial-h_inertial[0],axis=1)
    summary={'duration_s':end-start,'pointing_error_rad':float(np.max(native_errors[:,0])),
        'attitude_error_rad':float(np.max(native_errors[:,1])),
        'peak_rate_rad_s':float(np.max(np.linalg.norm(native_w,axis=1))),
        'peak_torque_nm':float(np.max(np.abs(native_trace['applied_u']))),
        'peak_momentum_nms':float(np.max(np.abs(native_h))),
        'peak_speed_rad_s':float(np.max(np.abs(native_omega))),
        'peak_rate_error_rad_s':float(np.max(native_errors[:,2])),
        'saturated':bool(np.any(trace['saturated'])),
        'quaternion_norm_error':float(np.max(np.abs(np.linalg.norm(native_q,axis=1)-1))),
        'max_inertial_momentum_drift_nms':float(np.max(moment_error)),
        'native_state_samples':len(native_time),'controller_samples':n}
    mapping={'inertia_effective_kg_m2':config.J.tolist(),
        'basilisk_IHub_locked_kg_m2':locked.tolist(),'wheel_spin_inertia_kg_m2':config.Js.tolist(),
        'wheel_transverse_inertia_kg_m2':(config.Js/2).tolist(),
        'wheel_axes_body':config.A.T.tolist(),'initial_h_absolute_nms':initial.h.tolist(),
        'initial_quaternion_Hamilton_wxyz_body_to_GCRS':initial.q.tolist(),
        'initial_body_rate_rad_s':initial.w.tolist(),
        'initial_relative_speed_rad_s':relative_initial.tolist(),
        'initial_relative_speed_rpm':(relative_initial/float(macros.RPM)).tolist(),
        'controller_absolute_momentum_limits_nms':config.h_limit.tolist(),
        'native_relative_speed_limits_rad_s':config.speed_limit.tolist(),
        'native_torque_limits_nm':config.u_limit.tolist(),'mass_kg':float(mass_kg),
        'native_max_wheel_acceleration_rad_s2':max_wheel_acceleration,
        'native_max_wheel_acceleration_origin':'Actual installed effector getter, unchanged default',
        'wheel_model':'BalancedWheels','friction':'zero','imbalance':'zero','wheel_COM_body_m':[0.,0.,0.],
        'inertia_mapping':'IHub=J_effective+A diag(Jspin) A^T; BalancedWheels contributes no mass/inertia in updateEffectorMassProps',
        'momentum_mapping':'h_absolute=Jspin*(Omega_relative+A^T omega_body)',
        'power_speed_difference':'native relative Omega differs from reduced h/Jspin by -A^T omega_body',
        'quaternion_norm_metric':'Converted normalized quaternions from integrated Basilisk MRPs; algebraic mapping check, not a native quaternion-integrator drift measure',
        'sampling':'causal boundary feedback and zero-order hold; no local midpoint predictor',
        'qualification_sampling':'native plant task grid; paired trajectory comparison stays on control boundaries',
        'plant_step_s':plant_ns/1e9,'control_step_s':control_ns/1e9,
        'controller_mode':mode or config.controller_mode,
        'gravity_and_external_torques':'none; reference ephemeris supplied independently',
        'native_log_torque_semantics':'applied_u is the native motor torque for the interval ending at each native timestamp'}
    return {'trace':trace,'native_trace':native_trace,'summary':summary,
            'final_state':current,'mapping':mapping,'runtime':runtime_metadata()}
