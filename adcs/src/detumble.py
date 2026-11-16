"""Post-separation detumbling with magnetorquers and the B-dot law.

Field model: IGRF-14 epoch 2025.0 dipole terms only (g10, g11, h11), i.e. a
tilted centered dipole in ITRS.  Higher harmonics (~10% local deviations at
LEO) and secular variation are omitted.  GCRS<->ITRS uses src.frames.

Control: B-dot with field-normalised gain (Avanzini & Giulietti 2012)
    m = -(k/|B|^2) * dB/dt  (body frame, finite difference of magnetometer)
    k = 2 n (1 + sin xi_m) J_min
saturated per axis at the magnetorquer dipole limit.  Torque m x B can only
act perpendicular to B, so the residual body rate settles near about twice
the orbital rate rather than zero; that is expected B-dot behaviour.

Plant: rigid body (wheels idle, zero wheel momentum), RK4, with optional
gravity-gradient torque.  Numbers are illustrative, not qualified hardware.
"""
from dataclasses import dataclass
import math

import numpy as np

from .dynamics import cross, quat_from_rotvec, quat_multiply, quat_normalize, quat_rotate, quat_conjugate

EARTH_RADIUS_IGRF_M = 6371200.0
MU_EARTH = 3.986004418e14
# IGRF-14, epoch 2025.0, nT
IGRF14_2025_DIPOLE_NT = {'g10': -29350.0, 'g11': -1410.3, 'h11': 4545.5}


def dipole_field_itrs(r_itrs_m):
    """Tilted-dipole field [T] at ITRS position(s) [m]."""
    r = np.atleast_2d(np.asarray(r_itrs_m, dtype=float))
    c = IGRF14_2025_DIPOLE_NT
    d = np.array([c['g11'], c['h11'], c['g10']])*1e-9
    n = np.linalg.norm(r, axis=1)[:, None]
    rh = r/n
    b = (EARTH_RADIUS_IGRF_M/n)**3*(3*(rh@d)[:, None]*rh-d)
    return b[0] if np.ndim(r_itrs_m) == 1 else b


@dataclass
class DetumbleConfig:
    J: np.ndarray
    dipole_limit_am2: float = 2.0          # per axis (assumed 50 kg-class torquer)
    magnetometer_noise_t: float = 50e-9    # 1-sigma per axis (assumed)
    control_period_s: float = 1.0
    integration_step_s: float = 0.5
    gain_nms: float = None                 # k; None -> Avanzini-Giulietti
    magnetometer_filter_tau_s: float = 0.0 # first-order low-pass before differencing (0 = off)
    gravity_gradient: bool = True

    def gain(self, orbital_rate_rad_s, inclination_rad):
        if self.gain_nms is not None:
            return float(self.gain_nms)
        # Geomagnetic inclination of the orbit ~ orbit inclination + dipole tilt.
        c = IGRF14_2025_DIPOLE_NT
        tilt = math.atan2(math.hypot(c['g11'], c['h11']), abs(c['g10']))
        xi = min(inclination_rad+tilt, math.pi/2)
        return 2*orbital_rate_rad_s*(1+math.sin(xi))*float(np.min(np.linalg.eigvalsh(self.J)))


def bdot_dipole(b_now, b_prev, dt, k, limit):
    """Finite-difference B-dot command, field-normalised, per-axis saturated."""
    bdot = (np.asarray(b_now)-np.asarray(b_prev))/dt
    m = -k*bdot/max(float(np.dot(b_now, b_now)), 1e-30)
    return np.clip(m, -limit, limit)


def _rhs(J, Jinv, q, w, torque):
    return .5*quat_multiply(q, np.r_[0., w]), Jinv@(torque-cross(w, J@w))


def rigid_step(J, Jinv, q, w, torque_fn, t, dt):
    """RK4; torque_fn(t, q, w) returns body torque (dipole held, field varies)."""
    k1 = _rhs(J, Jinv, q, w, torque_fn(t, q, w))
    q2, w2 = q+dt/2*k1[0], w+dt/2*k1[1]
    k2 = _rhs(J, Jinv, q2, w2, torque_fn(t+dt/2, q2, w2))
    q3, w3 = q+dt/2*k2[0], w+dt/2*k2[1]
    k3 = _rhs(J, Jinv, q3, w3, torque_fn(t+dt/2, q3, w3))
    q4, w4 = q+dt*k3[0], w+dt*k3[1]
    k4 = _rhs(J, Jinv, q4, w4, torque_fn(t+dt, q4, w4))
    return (quat_normalize(q+dt/6*(k1[0]+2*k2[0]+2*k3[0]+k4[0])),
            w+dt/6*(k1[1]+2*k2[1]+2*k3[1]+k4[1]))


class OrbitField:
    """Satellite position and field in GCRS on a uniform grid, interpolated."""

    def __init__(self, ephemeris, frames, start_s, end_s, step_s=1.0):
        self.t = np.arange(start_s, end_s+step_s, step_s)
        self.r = ephemeris.position(self.t)
        rot = frames.rotation(self.t)                       # GCRS -> ITRS
        r_itrs = np.einsum('nij,nj->ni', rot, self.r)
        self.b = np.einsum('nji,nj->ni', rot, dipole_field_itrs(r_itrs))  # back to GCRS
        self.step = step_s

    def _interp(self, a, t):
        x = (t-self.t[0])/self.step
        i = int(np.clip(math.floor(x), 0, len(self.t)-2)); f = x-i
        return (1-f)*a[i]+f*a[i+1]

    def field(self, t):
        return self._interp(self.b, t)

    def position(self, t):
        return self._interp(self.r, t)


def simulate_detumble(config, orbit, q0, w0, start_s, duration_s, rng, orbital_rate, inclination):
    J = np.asarray(config.J, dtype=float); Jinv = np.linalg.inv(J)
    k = config.gain(orbital_rate, inclination)
    dt = config.integration_step_s; tc = config.control_period_s
    ratio = int(round(tc/dt))
    if ratio < 1 or abs(ratio*dt-tc) > 1e-9:
        raise ValueError('control period must be an integer multiple of integration step')
    q, w = quat_normalize(q0), np.asarray(w0, dtype=float)
    m = np.zeros(3)
    tau_f = float(config.magnetometer_filter_tau_s)
    alpha = 1.0 if tau_f <= 0 else tc/(tau_f+tc)

    def measure(t, q):
        b = quat_rotate(quat_conjugate(q), orbit.field(t))
        return b+rng.normal(scale=config.magnetometer_noise_t, size=3)

    def torque(t, qq, ww):
        b_body = quat_rotate(quat_conjugate(qq), orbit.field(t))
        tau = cross(m, b_body)
        if config.gravity_gradient:
            r = orbit.position(t); rn = np.linalg.norm(r)
            rb = quat_rotate(quat_conjugate(qq), r/rn)
            tau = tau+3*MU_EARTH/rn**3*cross(rb, J@rb)
        return tau

    n = int(round(duration_s/dt))
    out = {k_: [] for k_ in ('t', 'rate', 'w', 'm', 'b_norm')}
    b_prev = measure(start_s, q)
    for i in range(n+1):
        t = start_s+i*dt
        if i % ratio == 0:
            if i > 0:
                b_now = b_prev+alpha*(measure(t, q)-b_prev)
                m = bdot_dipole(b_now, b_prev, tc, k, config.dipole_limit_am2)
                b_prev = b_now
            out['t'].append(t-start_s); out['rate'].append(np.linalg.norm(w)); out['w'].append(w.copy())
            out['m'].append(m.copy()); out['b_norm'].append(np.linalg.norm(orbit.field(t)))
        if i == n:
            break
        q, w = rigid_step(J, Jinv, q, w, torque, t, dt)
    tr = {k_: np.asarray(v) for k_, v in out.items()}
    tr['gain_nms'] = k
    return tr


def time_below(trace, threshold_rad_s):
    """First time after which the body rate stays below the threshold."""
    above = np.flatnonzero(trace['rate'] >= threshold_rad_s)
    if len(above) == 0:
        return 0.0
    if above[-1] == len(trace['rate'])-1:
        return None
    return float(trace['t'][above[-1]+1])
