"""Reaction-wheel momentum management with magnetorquers (cross-product law).

Stored body-frame wheel momentum H_w = A h.  The magnetorquer dipole
    m = (k/|B|^2) (H_w x B)                       (clipped per axis)
gives the external torque  tau = m x B = -k [H_w - (H_w.b)b],  i.e. it removes
the part of the stored momentum perpendicular to the local field.  The wheels
keep holding the commanded attitude with the existing PD+FF controller, so
the attitude loop sees tau only as a small disturbance.  Because B rotates
along the orbit, every direction is reached within part of an orbit.

Dumping runs with hysteresis: it starts when |H_w| exceeds start_nms and
stops below stop_nms (proposal: dump after passes as needed).

Plant: rigid body + wheels with external torque (magnetorquer + optional
gravity gradient, body-fixed residual magnetic dipole and a constant
aerodynamic torque).  Values are illustrative assumptions.
"""
from dataclasses import dataclass
import math

import numpy as np

from .detumble import MU_EARTH
from .dynamics import (State, control, cross, quat_conjugate, quat_multiply, quat_normalize,
                       quat_rotate, quat_log)


@dataclass
class DumpConfig:
    gain_per_s: float = 1e-3               # k [1/s]
    dipole_limit_am2: float = 2.0          # per axis, same torquers as B-dot
    start_nms: float = 0.05                # |H_w| to start dumping
    stop_nms: float = 0.01                 # |H_w| to stop dumping
    magnetometer_noise_t: float = 50e-9
    residual_dipole_am2: tuple = (0.03, -0.02, 0.04)   # body-fixed, assumed
    aero_torque_nm: tuple = (0.0, 3e-7, 0.0)            # constant body torque, assumed
    gravity_gradient: bool = True
    enabled: bool = True


def dump_dipole(h_body, b_body, gain, limit):
    m = gain*np.cross(h_body, b_body)/max(float(b_body@b_body), 1e-30)
    return np.clip(m, -limit, limit)


def _rhs(config, s, u, tau_ext):
    H = config.J@s.w+config.A@s.h
    return (.5*quat_multiply(s.q, np.r_[0., s.w]),
            config.J_inv@(-config.A@u-cross(s.w, H)+tau_ext),
            np.asarray(u, dtype=float))


def _step(config, s, u, tau_fn, t, dt):
    def add(st, d, k):
        return State(st.q+k*d[0], st.w+k*d[1], st.h+k*d[2])
    k1 = _rhs(config, s, u, tau_fn(t, s))
    s2 = add(s, k1, dt/2); k2 = _rhs(config, s2, u, tau_fn(t+dt/2, s2))
    s3 = add(s, k2, dt/2); k3 = _rhs(config, s3, u, tau_fn(t+dt/2, s3))
    s4 = add(s, k3, dt); k4 = _rhs(config, s4, u, tau_fn(t+dt, s4))
    return State(quat_normalize(s.q+dt/6*(k1[0]+2*k2[0]+2*k3[0]+k4[0])),
                 s.w+dt/6*(k1[1]+2*k2[1]+2*k3[1]+k4[1]),
                 s.h+dt*np.asarray(u))


def simulate_hold(config, reference, orbit, start_s, duration_s, h0, dump, rng, dt=0.25, log_every_s=10.0):
    """Hold `reference` attitude with wheels while optionally dumping momentum."""
    q, w, _ = reference(start_s)
    s = State(q.copy(), w.copy(), np.asarray(h0, dtype=float).copy())
    m = np.zeros(3); dumping = False
    res_dip = np.asarray(dump.residual_dipole_am2, dtype=float)
    aero = np.asarray(dump.aero_torque_nm, dtype=float)
    J = config.J

    def tau_ext(t, st):
        b = quat_rotate(quat_conjugate(st.q), orbit.field(t))
        tau = cross(m+res_dip, b)+aero
        if dump.gravity_gradient:
            r = orbit.position(t); rn = np.linalg.norm(r)
            rb = quat_rotate(quat_conjugate(st.q), r/rn)
            tau = tau+3*MU_EARTH/rn**3*cross(rb, J@rb)
        return tau

    n = int(round(duration_s/dt)); every = max(1, int(round(log_every_s/dt)))
    ctrl_every = max(1, int(round(1.0/dt)))   # magnetorquer command at 1 Hz
    log = {k: [] for k in ('t', 'H', 'h', 'att_err', 'm', 'dumping', 'sat')}
    max_att = 0.0; sat_steps = 0
    for i in range(n+1):
        t = start_s+i*dt
        ref = reference(t)
        if i % ctrl_every == 0:
            H = config.A@s.h
            Hn = float(np.linalg.norm(H))
            if dump.enabled:
                if not dumping and Hn > dump.start_nms:
                    dumping = True
                elif dumping and Hn < dump.stop_nms:
                    dumping = False
            b_meas = quat_rotate(quat_conjugate(s.q), orbit.field(t))+rng.normal(scale=dump.magnetometer_noise_t, size=3)
            m = dump_dipole(H, b_meas, dump.gain_per_s, dump.dipole_limit_am2) if dumping else np.zeros(3)
        u, sat, _, _ = control(config, s, ref, dt)
        sat_steps += bool(sat)
        att = float(np.linalg.norm(quat_log(quat_multiply(quat_conjugate(s.q), ref[0]))))
        max_att = max(max_att, att)
        if i % every == 0:
            log['t'].append(t-start_s); log['H'].append(config.A@s.h); log['h'].append(s.h.copy())
            log['att_err'].append(att); log['m'].append(m.copy()); log['dumping'].append(dumping); log['sat'].append(bool(sat))
        if i == n:
            break
        s = _step(config, s, u, tau_ext, t, dt)
    out = {k: np.asarray(v) for k, v in log.items()}
    out['max_attitude_error_rad'] = max_att
    out['saturated_fraction'] = sat_steps/(n+1)
    return out, s


def time_to_below(trace, level_nms):
    Hn = np.linalg.norm(trace['H'], axis=1)
    idx = np.flatnonzero(Hn < level_nms)
    return None if len(idx) == 0 else float(trace['t'][idx[0]])
