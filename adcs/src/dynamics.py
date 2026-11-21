"""Balanced-wheel rigid gyrostat and Hamilton quaternion attitude control.

All rotations are active body -> inertial, scalar-first Hamilton wxyz.  The
reduced wheel model is J*w_dot = -A*u - w x (J*w + A*h), h_dot = u.  J is
the effective rigid inertia and h is wheel spin momentum.  Axial wheel/body
acceleration corrections, imbalance, friction torques and structural modes
are excluded; Omega=h/Js is the spin-speed approximation used for power.
Numerical examples are assumptions, not qualified 50 kg flight hardware.
"""
from dataclasses import dataclass
import math

import numpy as np

# Proposal section 3(1): four reaction wheels in a pyramid about body +Z, each
# spin axis 54.74 deg (arccos(1/sqrt(3))) from +Z, azimuths 45/135/225/315 deg.
# Isotropic (A A^T = 4/3 I) and any three wheels still span 3 axes.
PYRAMID_CANT_DEG = math.degrees(math.acos(1/math.sqrt(3)))
PYRAMID_WHEEL_AXES = [[math.sin(math.radians(PYRAMID_CANT_DEG))*math.cos(math.radians(a)),
                       math.sin(math.radians(PYRAMID_CANT_DEG))*math.sin(math.radians(a)),
                       math.cos(math.radians(PYRAMID_CANT_DEG))] for a in (45., 135., 225., 315.)]


def cross(a, b):
    return np.array((a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2],
                     a[0]*b[1]-a[1]*b[0]))


def quat_normalize(q):
    q = np.asarray(q, dtype=float)
    n = np.linalg.norm(q)
    if q.shape != (4,) or not np.isfinite(n) or n < 1e-14:
        raise ValueError("Quaternion must be a finite nonzero wxyz vector")
    return q/n


def quat_conjugate(q):
    return np.array((q[0], -q[1], -q[2], -q[3]))


def quat_multiply(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return np.array((aw*bw-ax*bx-ay*by-az*bz,
                     aw*bx+ax*bw+ay*bz-az*by,
                     aw*by-ax*bz+ay*bw+az*bx,
                     aw*bz+ax*by-ay*bx+az*bw))


def quat_rotate(q, v):
    """Rotate a vector by a unit active quaternion."""
    t = 2*cross(q[1:], v)
    return np.asarray(v) + q[0]*t + cross(q[1:], t)


def quat_from_rotvec(v):
    v = np.asarray(v, dtype=float)
    a = np.linalg.norm(v)
    if a < 1e-10:
        return quat_normalize(np.r_[1-a*a/8, (0.5-a*a/48)*v])
    return np.r_[math.cos(a/2), math.sin(a/2)*v/a]


def quat_log(q):
    """Shortest rotation vector, with q/-q equivalence including pi ties."""
    q = quat_normalize(q)
    if ((abs(q[0]) >= 1e-14 and q[0] < 0) or
            (abs(q[0]) < 1e-14 and q[1+np.argmax(np.abs(q[1:]))] < 0)):
        q = -q
    s = np.linalg.norm(q[1:])
    if s < 1e-12:
        return 2*q[1:]
    return (2*math.atan2(s, max(q[0], 0.0))/s)*q[1:]


def quat_from_matrix(r):
    """Active DCM columns are body axes expressed in inertial coordinates."""
    r = np.asarray(r, dtype=float)
    if r.shape != (3, 3) or not np.all(np.isfinite(r)):
        raise ValueError("Rotation matrix must be finite 3x3")
    tr = np.trace(r)
    if tr > 0:
        s = math.sqrt(1+tr)*2
        q = [s/4, (r[2, 1]-r[1, 2])/s, (r[0, 2]-r[2, 0])/s,
             (r[1, 0]-r[0, 1])/s]
    else:
        i = int(np.argmax(np.diag(r)))
        j, k = (i+1) % 3, (i+2) % 3
        s = math.sqrt(max(0, 1+r[i, i]-r[j, j]-r[k, k]))*2
        if s < 1e-14:
            raise ValueError("Invalid rotation matrix")
        q = np.zeros(4)
        q[0] = (r[k, j]-r[j, k])/s
        q[i+1] = s/4
        q[j+1] = (r[j, i]+r[i, j])/s
        q[k+1] = (r[k, i]+r[i, k])/s
    return quat_normalize(q)


def _array(value, n, label, positive=False, nonnegative=False):
    a = np.asarray(value, dtype=float)
    if a.ndim == 0:
        a = np.full(n, float(a))
    if a.shape != (n,) or not np.all(np.isfinite(a)):
        raise ValueError(f"{label} must be finite scalar or length {n}")
    if positive and np.any(a <= 0):
        raise ValueError(f"{label} must be positive")
    if nonnegative and np.any(a < 0):
        raise ValueError(f"{label} must be nonnegative")
    return a


@dataclass
class State:
    q: np.ndarray
    w: np.ndarray
    h: np.ndarray

    def copy(self):
        return State(np.array(self.q, dtype=float), np.array(self.w, dtype=float),
                     np.array(self.h, dtype=float))


@dataclass
class Config:
    J: np.ndarray
    J_inv: np.ndarray
    A: np.ndarray
    A_pinv: np.ndarray
    Js: np.ndarray
    u_limit: np.ndarray
    h_limit: np.ndarray
    speed_limit: np.ndarray
    kp: np.ndarray
    kd: np.ndarray
    q0: np.ndarray
    w0: np.ndarray
    h0: np.ndarray
    dt: float
    controller_mode: str
    motor_efficiency: float
    torque_loss: np.ndarray
    speed_loss: np.ndarray
    active_driver_loss: np.ndarray
    gyro_compensation: bool
    boresight: np.ndarray

    @classmethod
    def from_parameters(cls, p):
        J = np.asarray(p.get("inertia_tensor_kg_m2",
                           np.diag(p.get("inertia_diagonal_kg_m2", [3.0038, 2.4368, 2.6087]))), dtype=float)
        if J.shape != (3, 3) or not np.all(np.isfinite(J)) or not np.allclose(J, J.T, atol=1e-12):
            raise ValueError("inertia_tensor_kg_m2 must be finite symmetric 3x3")
        if np.min(np.linalg.eigvalsh(J)) <= 0:
            raise ValueError("Inertia must be positive definite")
        axes = np.asarray(p.get("wheel_axes_body", PYRAMID_WHEEL_AXES), dtype=float)
        if axes.ndim != 2 or axes.shape[1] != 3 or not np.all(np.isfinite(axes)):
            raise ValueError("wheel_axes_body must be finite Nx3")
        norms = np.linalg.norm(axes, axis=1)
        if np.any(norms < 1e-12):
            raise ValueError("Wheel axes must be nonzero")
        A = (axes/norms[:, None]).T
        if np.linalg.matrix_rank(A) < 3:
            raise ValueError("Wheel layout must span three axes")
        n = A.shape[1]
        Js = _array(p.get("wheel_inertia_kg_m2", 1e-4), n, "wheel_inertia_kg_m2", positive=True)
        ul = _array(p.get("wheel_torque_limit_nm", .04), n, "wheel_torque_limit_nm", nonnegative=True)
        hl = _array(p.get("wheel_momentum_limit_nms", .3), n, "wheel_momentum_limit_nms", positive=True)
        sl = _array(p.get("wheel_speed_limit_rad_s", 6000.), n, "wheel_speed_limit_rad_s", positive=True)
        hl = np.minimum(hl, Js*sl)
        wn = float(p.get("natural_frequency_rad_s", .5))
        damping = float(p.get("damping_ratio", 1.0))
        if not math.isfinite(wn) or wn <= 0 or not math.isfinite(damping) or damping <= 0:
            raise ValueError("natural_frequency_rad_s and damping_ratio must be positive")
        kp = _array(p.get("kp_nm_rad", np.diag(J)*wn**2), 3, "kp_nm_rad", nonnegative=True)
        kd = _array(p.get("kd_nms_rad", 2*damping*np.diag(J)*wn), 3, "kd_nms_rad", nonnegative=True)
        q0 = quat_normalize(p.get("initial_quaternion_wxyz", [1, 0, 0, 0]))
        w0 = _array(p.get("initial_body_rate_rad_s", [0, 0, 0]), 3, "initial_body_rate_rad_s")
        if "initial_wheel_momentum_nms" in p and "initial_wheel_speed_rad_s" in p:
            raise ValueError("Specify initial wheel momentum OR speed")
        h0 = _array(p.get("initial_wheel_momentum_nms", np.asarray(p.get("initial_wheel_speed_rad_s", 0))*Js), n, "initial_wheel_momentum_nms")
        if np.any(np.abs(h0) > hl+1e-12):
            raise ValueError("Initial wheel state exceeds momentum/speed limits")
        dt = float(p.get("integration_step_s", .1))
        eff = float(p.get("motor_efficiency", .75))
        if not math.isfinite(dt) or dt <= 0 or not math.isfinite(eff) or not 0 < eff <= 1:
            raise ValueError("Step must be positive and motor_efficiency in (0,1]")
        mode = p.get("controller_mode", "full_ff")
        if mode not in ("pd", "rate_ff", "full_ff", "coast"):
            raise ValueError("controller_mode must be pd/rate_ff/full_ff/coast")
        bore = _array(p.get("boresight_body", [0, 0, 1]), 3, "boresight_body")
        if np.linalg.norm(bore) < 1e-12:
            raise ValueError("Boresight must be nonzero")
        return cls(J, np.linalg.inv(J), A, np.linalg.pinv(A), Js, ul, hl, sl, kp, kd,
                   q0, w0, h0, dt, mode, eff,
                   _array(p.get("torque_loss_w_per_nm2", 100), n, "torque_loss_w_per_nm2", nonnegative=True),
                   _array(p.get("speed_loss_w_per_rad_s2", 1e-8), n, "speed_loss_w_per_rad_s2", nonnegative=True),
                   _array(p.get("active_driver_loss_w", 0), n, "active_driver_loss_w", nonnegative=True),
                   bool(p.get("gyro_compensation", True)), bore/np.linalg.norm(bore))


def initial_state(config):
    return State(config.q0.copy(), config.w0.copy(), config.h0.copy())


def angular_momentum_inertial(config, state):
    return quat_rotate(state.q, config.J@state.w + config.A@state.h)


def rhs(config, state, u):
    return State(.5*quat_multiply(state.q, np.r_[0., state.w]),
                 config.J_inv@(-config.A@u - cross(state.w, config.J@state.w+config.A@state.h)),
                 np.asarray(u, dtype=float))


def _add(s, ds, scale):
    return State(s.q+scale*ds.q, s.w+scale*ds.w, s.h+scale*ds.h)


def step(config, state, u, dt):
    """RK4 for a held wheel torque; does not clip a user's external test torque."""
    a = rhs(config, state, u)
    b = rhs(config, _add(state, a, dt/2), u)
    c = rhs(config, _add(state, b, dt/2), u)
    d = rhs(config, _add(state, c, dt), u)
    return State(quat_normalize(state.q+dt/6*(a.q+2*b.q+2*c.q+d.q)),
                 state.w+dt/6*(a.w+2*b.w+2*c.w+d.w), state.h+dt*np.asarray(u))


def bus_power(config, u, h):
    """Incremental bus W. No regeneration credit; negative shaft work is dumped.

    Includes motoring shaft work / efficiency, torque-squared copper/driver
    loss and excess speed-dependent loss above initial wheel maintenance.
    Static electronics and initial-speed maintenance belong to power baseline.
    This phenomenological loss law is not a calibrated wheel power map.
    """
    omega = np.asarray(h)/config.Js
    omega0 = config.h0/config.Js
    u = np.asarray(u)
    shaft = np.maximum(u*omega, 0)/config.motor_efficiency
    copper = config.torque_loss*u*u
    speed = config.speed_loss*np.maximum(omega*omega-omega0*omega0, 0)
    driver = config.active_driver_loss*(np.abs(u) > 1e-12)
    return float(np.sum(shaft+copper+speed+driver))


def control(config, state, reference, dt, mode=None):
    """Shortest-path quaternion PD; wheel torques have opposite body sign.

    Reference rates/accelerations are reference-frame components.  rate_ff
    subtracts the transported reference rate. full_ff additionally includes
    J(R*alpha_ref - w x R*w_ref). Optional gyro compensation is shared across
    all three PD modes. Allocation clips a pseudoinverse solution; it does not
    exploit redundant-wheel nullspace optimization.
    """
    mode = mode or config.controller_mode
    qr, wr, ar = reference
    qe = quat_multiply(quat_conjugate(state.q), quat_normalize(qr))
    if ((abs(qe[0]) >= 1e-14 and qe[0] < 0) or
            (abs(qe[0]) < 1e-14 and qe[1+np.argmax(np.abs(qe[1:]))] < 0)):
        qe = -qe
    wr_body = quat_rotate(qe, np.asarray(wr))
    rate_error = state.w-wr_body
    if mode == "coast":
        return np.zeros_like(state.h), False, float(np.linalg.norm(rate_error)), 0.
    wd = np.zeros(3) if mode == "pd" else wr_body
    tau = 2*config.kp*qe[1:] - config.kd*(state.w-wd)
    if config.gyro_compensation:
        tau += cross(state.w, config.J@state.w+config.A@state.h)
    if mode == "full_ff":
        tau += config.J@(quat_rotate(qe, np.asarray(ar))-cross(state.w, wr_body))
    raw = -config.A_pinv@tau
    lo = np.maximum(-config.u_limit, (-config.h_limit-state.h)/dt)
    hi = np.minimum(config.u_limit, (config.h_limit-state.h)/dt)
    u = np.clip(raw, lo, hi)
    saturated = bool(np.any(np.abs(raw-u) > 1e-10))
    return u, saturated, float(np.linalg.norm(rate_error)), float(np.linalg.norm(tau+config.A@u))


def _errors(config, state, reference):
    qr, _, _ = reference
    qe = quat_multiply(quat_conjugate(state.q), quat_normalize(qr))
    attitude = float(np.linalg.norm(quat_log(qe)))
    b = quat_rotate(qe, config.boresight)
    pointing = math.atan2(np.linalg.norm(cross(config.boresight, b)),
                          np.dot(config.boresight, b))
    return pointing, attitude


def simulate(config, reference, start_s, end_s, state, dt=None, controller_mode=None):
    """Closed-loop midpoint sampled control and RK4 rigid dynamics.

    trace u/power describe the held interval starting at that time; the final
    sample repeats the last interval torque only for plotting. Summaries include
    actual bounded wheel demands and unmet body torque. Saturation is reported,
    never silently interpreted as feasibility. Array maxima are sampled values.
    """
    dt = config.dt if dt is None else float(dt)
    if not math.isfinite(dt) or dt <= 0 or end_s < start_s:
        raise ValueError("Invalid integration interval/step")
    s = state.copy()
    s.q = quat_normalize(s.q)
    if s.w.shape != (3,) or s.h.shape != config.h0.shape or not np.all(np.isfinite(s.w)) or not np.all(np.isfinite(s.h)):
        raise ValueError("Initial state has invalid dimensions or values")
    if np.any(np.abs(s.h) > config.h_limit+1e-10):
        raise ValueError("Initial wheel state exceeds limits")
    count = max(1, int(math.ceil((end_s-start_s)/dt)))
    times = np.linspace(start_s, end_s, count+1) if end_s > start_s else np.array([float(start_s)])
    n, nw = len(times), len(s.h)
    trace = {"time_s": times, "q": np.empty((n, 4)), "w": np.empty((n, 3)),
             "h": np.empty((n, nw)), "u": np.zeros((n, nw)),
             "pointing_error_rad": np.empty(n), "attitude_error_rad": np.empty(n),
             "rate_error_rad_s": np.empty(n), "power_w": np.zeros(n),
             "interval_peak_power_w": np.zeros(n),
             "energy_wh": np.zeros(n), "saturated": np.zeros(n, dtype=bool),
             "unmet_body_torque_nm": np.zeros(n)}
    energy = 0.
    max_norm_drift = 0.
    for i, t in enumerate(times):
        ref = reference(float(t))
        trace["q"][i], trace["w"][i], trace["h"][i] = s.q, s.w, s.h
        trace["pointing_error_rad"][i], trace["attitude_error_rad"][i] = _errors(config, s, ref)
        qe = quat_multiply(quat_conjugate(s.q), quat_normalize(ref[0]))
        trace["rate_error_rad_s"][i] = np.linalg.norm(s.w-quat_rotate(qe, ref[1]))
        trace["energy_wh"][i] = energy
        max_norm_drift = max(max_norm_drift, abs(np.linalg.norm(s.q)-1))
        if i == n-1:
            if i:
                trace["u"][i] = trace["u"][i-1]
                trace["power_w"][i] = bus_power(config, trace["u"][i], s.h)
                trace["interval_peak_power_w"][i] = trace["power_w"][i]
                trace["saturated"][i] = trace["saturated"][i-1]
                trace["unmet_body_torque_nm"][i] = trace["unmet_body_torque_nm"][i-1]
            break
        ds = times[i+1]-t
        u0, _, _, _ = control(config, s, ref, ds, controller_mode)
        mid = step(config, s, u0, ds/2)
        um, sat, _, residual = control(config, mid, reference(float(t+ds/2)), ds, controller_mode)
        # Full-interval limit uses the actual starting h, not predicted midpoint.
        lo = np.maximum(-config.u_limit, (-config.h_limit-s.h)/ds)
        hi = np.minimum(config.u_limit, (config.h_limit-s.h)/ds)
        u = np.clip(um, lo, hi)
        sat = sat or bool(np.any(np.abs(u-um) > 1e-10))
        trace["u"][i], trace["saturated"][i], trace["unmet_body_torque_nm"][i] = u, sat, residual
        trace["power_w"][i] = bus_power(config, u, s.h)
        # This loss law is convex in h for held u, so interval endpoints bound
        # power continuously inside the numerical zero-order hold interval.
        trace["interval_peak_power_w"][i] = max(trace["power_w"][i], bus_power(config, u, s.h+ds*u))
        # Two-point Gauss quadrature resolves the piecewise linear/quadratic
        # shaft/loss law; splitting at zero speed handles braking/motoring kink.
        breaks = [0., ds]
        for hj, uj, h0j in zip(s.h, u, config.h0):
            if abs(uj) > 1e-16:
                for level in (0., abs(h0j), -abs(h0j)):
                    crossing = (level-hj)/uj
                    if 0 < crossing < ds:
                        breaks.append(float(crossing))
        breaks.sort()
        for left, right in zip(breaks[:-1], breaks[1:]):
            center, half = (left+right)/2, (right-left)/2
            energy += half*(bus_power(config, u, s.h+u*(center-half/math.sqrt(3)))+
                            bus_power(config, u, s.h+u*(center+half/math.sqrt(3))))/3600
        s = step(config, s, u, ds)
    rate = np.linalg.norm(trace["w"], axis=1)
    summary = {"duration_s": float(end_s-start_s), "energy_wh": float(energy),
               "pointing_error_rad": float(np.max(trace["pointing_error_rad"])),
               "attitude_error_rad": float(np.max(trace["attitude_error_rad"])),
               "peak_rate_rad_s": float(np.max(rate)),
               "peak_torque_nm": float(np.max(np.abs(trace["u"]))),
               "peak_momentum_nms": float(np.max(np.abs(trace["h"]))),
               "peak_speed_rad_s": float(np.max(np.abs(trace["h"])/config.Js)),
               "peak_power_w": float(np.max(trace["interval_peak_power_w"])),
               "peak_rate_error_rad_s": float(np.max(trace["rate_error_rad_s"])),
               "saturation_fraction": float(np.mean(trace["saturated"][:-1])) if n > 1 else 0.,
               "saturated": bool(np.any(trace["saturated"])),
               "peak_unmet_body_torque_nm": float(np.max(trace["unmet_body_torque_nm"])),
               "quaternion_norm_error": float(max_norm_drift)}
    return {"trace": trace, "summary": summary, "final_state": s}
