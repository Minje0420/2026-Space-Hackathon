"""Sun-pointing safe mode with coarse sun sensors, gyro and reaction wheels.

No star tracker and no attitude estimate: the controller only uses
  * six coarse sun sensors (CSS) on the +-X/+-Y/+-Z faces (cosine response,
    noise, nothing in eclipse) -> body sun vector s_b,
  * the gyro rate with its bias NOT estimated (no star tracker to calibrate).

Rate-command law (sunlit):
    w_cmd = clip( k_att * (n_p x s_b), w_max ),  tau = J * k_rate * (w_cmd - w_gyro) + w x H
where n_p is the solar panel normal in body axes.  In eclipse w_cmd = 0
(rate damping only) and the attitude drifts with the uncalibrated gyro bias.
When the sun is almost exactly behind the panel (n_p . s_b < -0.95) a fixed
perpendicular axis is commanded to leave the unstable equilibrium.

Plant: rigid body + wheels with the same wheel torque/momentum clipping as
src.dynamics (wheel allocation by pseudoinverse).  Earth albedo on the CSS is
not modelled (a real CSS sees several degrees of albedo error near nadir).
"""
from dataclasses import dataclass, field
import math

import numpy as np

from .dynamics import State, cross, quat_conjugate, quat_multiply, quat_normalize, quat_rotate

EARTH_RADIUS_M = 6378137.0


@dataclass
class SafeModeConfig:
    panel_normal_body: tuple = (0.0, 0.0, -1.0)   # array drive (about body Y) locked at 0 deg -> normal -Z (team decision 2026-11-15)
    k_att_per_s: float = 0.05                     # attitude -> rate command gain
    k_rate_per_s: float = 0.5                     # rate loop bandwidth
    max_rate_deg_s: float = 1.0
    css_noise: float = 0.01                       # 1-sigma, fraction of full-scale cosine
    css_faces: np.ndarray = field(default_factory=lambda: np.array(
        [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], dtype=float))
    gyro_arw_rad_sqrt_s: float = 0.15*math.pi/180/60
    gyro_bias_max_rad_s: float = 10*math.pi/180/3600
    dt: float = 0.5


def in_eclipse(r_gcrs, sun_unit):
    """Cylindrical Earth shadow."""
    along = float(r_gcrs@sun_unit)
    if along > 0:
        return False
    return float(np.linalg.norm(r_gcrs-along*sun_unit)) < EARTH_RADIUS_M


def css_sun_vector(s_body, faces, noise, rng):
    """Six-face cosine sensors -> unit body sun vector estimate (None if nothing lit)."""
    i = np.maximum(faces@s_body, 0)+rng.normal(scale=noise, size=len(faces))
    i = np.maximum(i, 0)
    v = np.array([i[0]-i[1], i[2]-i[3], i[4]-i[5]])
    n = np.linalg.norm(v)
    return None if n < 5*noise else v/n


def rate_command(n_p, s_b, k_att, w_max):
    c = float(n_p@s_b)
    axis = np.cross(n_p, s_b)
    if c < -0.95:                                   # sun behind panel: leave the unstable point
        perp = np.cross(n_p, [1., 0, 0])
        if np.linalg.norm(perp) < 1e-3:
            perp = np.cross(n_p, [0, 1., 0])
        axis = perp/np.linalg.norm(perp)
    w = k_att*axis
    n = np.linalg.norm(w)
    return w if n <= w_max else w/n*w_max


def _rhs(config, s, u):
    H = config.J@s.w+config.A@s.h
    return (.5*quat_multiply(s.q, np.r_[0., s.w]), config.J_inv@(-config.A@u-cross(s.w, H)), np.asarray(u))


def _step(config, s, u, dt):
    def add(st, d, k):
        return State(st.q+k*d[0], st.w+k*d[1], st.h+k*d[2])
    k1 = _rhs(config, s, u); k2 = _rhs(config, add(s, k1, dt/2), u)
    k3 = _rhs(config, add(s, k2, dt/2), u); k4 = _rhs(config, add(s, k3, dt), u)
    return State(quat_normalize(s.q+dt/6*(k1[0]+2*k2[0]+2*k3[0]+k4[0])),
                 s.w+dt/6*(k1[1]+2*k2[1]+2*k3[1]+k4[1]), s.h+dt*np.asarray(u))


def simulate_safe_mode(config, sm, sun_fn, pos_fn, start_s, duration_s, q0, w0, h0, rng, log_every_s=5.0):
    """sun_fn(t) -> unit sun vector GCRS; pos_fn(t) -> satellite position GCRS [m]."""
    n_p = np.asarray(sm.panel_normal_body, dtype=float); n_p /= np.linalg.norm(n_p)
    d = rng.normal(size=3); d /= np.linalg.norm(d)
    bias = d*sm.gyro_bias_max_rad_s*rng.uniform(.5, 1.)
    w_max = math.radians(sm.max_rate_deg_s)
    s = State(quat_normalize(q0), np.asarray(w0, float).copy(), np.asarray(h0, float).copy())
    dt = sm.dt; n = int(round(duration_s/dt)); every = max(1, int(round(log_every_s/dt)))
    log = {k: [] for k in ('t', 'angle', 'eclipse', 'rate', 'h', 'sat', 'sun_body', 'nadir_body')}
    for i in range(n+1):
        t = start_s+i*dt
        sun = sun_fn(t); r = pos_fn(t)
        ecl = in_eclipse(r, sun)
        s_true = quat_rotate(quat_conjugate(s.q), sun)
        s_meas = None if ecl else css_sun_vector(s_true, sm.css_faces, sm.css_noise, rng)
        w_meas = s.w+bias+rng.normal(scale=sm.gyro_arw_rad_sqrt_s/math.sqrt(dt), size=3)
        w_cmd = np.zeros(3) if s_meas is None else rate_command(n_p, s_meas, sm.k_att_per_s, w_max)
        H = config.J@s.w+config.A@s.h
        tau = config.J@(sm.k_rate_per_s*(w_cmd-w_meas))+cross(w_meas, H)
        raw = -config.A_pinv@tau
        lo = np.maximum(-config.u_limit, (-config.h_limit-s.h)/dt)
        hi = np.minimum(config.u_limit, (config.h_limit-s.h)/dt)
        u = np.clip(raw, lo, hi)
        if i % every == 0:
            log['t'].append(t-start_s)
            log['angle'].append(math.degrees(math.acos(float(np.clip(n_p@s_true, -1, 1)))))
            log['eclipse'].append(ecl); log['rate'].append(float(np.linalg.norm(s.w)))
            log['h'].append(s.h.copy()); log['sun_body'].append(s_true.copy()); log['nadir_body'].append(quat_rotate(quat_conjugate(s.q), -r/np.linalg.norm(r))); log['sat'].append(bool(np.any(np.abs(raw-u) > 1e-10)))
        if i == n:
            break
        s = _step(config, s, u, dt)
    out = {k: np.asarray(v) for k, v in log.items()}
    out['gyro_bias_rad_s'] = bias
    return out


def acquisition_time(trace, threshold_deg=10.0):
    """First sunlit time after which the panel stays within threshold until the next eclipse."""
    ok = (trace['angle'] <= threshold_deg) | trace['eclipse']
    lit = ~trace['eclipse']
    idx = np.flatnonzero(lit & (trace['angle'] <= threshold_deg))
    for i in idx:
        nxt = np.flatnonzero(trace['eclipse'][i:])
        end = i+nxt[0] if len(nxt) else len(ok)
        if np.all(ok[i:end]):
            return float(trace['t'][i])
    return None
