"""Gyro + dual star tracker attitude determination with a MEKF.

Conventions follow src/dynamics.py: Hamilton wxyz, active body -> GCRS.
The attitude error is a small body-frame rotation vector dtheta with
    q_true = q_est (x) exp(dtheta/2)
so star tracker residuals and the filter state are both body-frame vectors.

Filter: 6-state multiplicative EKF (3 attitude error + 3 gyro bias error),
Crassidis & Markley form ("Fundamentals of Spacecraft Attitude Determination
and Control", Markley & Crassidis 2014, ch. 6; Lefferts, Markley & Shuster
1982). The reference quaternion is kept outside the state; after each update
the error is folded into it and reset to zero, so the unit norm is never
violated by the linear update.

Sensor numbers are public datasheet values used as *simulation inputs*, not a
qualified hardware selection:
  gyro  : Safran/Sensonor STIM300 class MEMS, ARW 0.15 deg/sqrt(h),
          bias instability 0.3 deg/h, bias over temperature +-10 deg/h.
  tracker: Rocket Lab ST-16RT2 class, 5 arcsec cross-boresight RMS,
          55 arcsec around boresight RMS, 2 Hz, small-baffle sun exclusion
          34 deg.
Not modelled: scale factor/misalignment, tracker rate-dependent degradation,
latency, thermal distortion, gyro quantisation.
"""
from dataclasses import dataclass, field
import math

import numpy as np

from .dynamics import (quat_conjugate, quat_from_rotvec, quat_log,
                       quat_multiply, quat_normalize, quat_rotate)

ARCSEC = math.pi/180/3600
DEG_PER_HOUR = math.pi/180/3600


def skew(v):
    return np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])


def rot_x(angle):
    c, s = math.cos(angle), math.sin(angle)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


TRACKER_TILT_DEG = 50.0


def tracker_pair(tilt_deg):
    """Two trackers on -Z tilted +-tilt toward +-Y (rotation about body X)."""
    return np.array([rot_x(math.radians(tilt_deg))@[0, 0, -1.], rot_x(math.radians(-tilt_deg))@[0, 0, -1.]])


@dataclass
class SensorConfig:
    gyro_arw_rad_sqrt_s: float = 0.005*math.pi/180/60         # 0.005 deg/sqrt(h): FOG, Astrix NS class (team decision 2026-11-15; was 0.15 STIM300)
    gyro_rrw_rad_s_sqrt_s: float = 5e-8                       # bias random walk (assumed)
    gyro_initial_bias_max_rad_s: float = 10*DEG_PER_HOUR      # over-temperature bias
    gyro_dt_s: float = 0.1
    tracker_cross_rad: float = 5*ARCSEC
    tracker_boresight_rad: float = 55*ARCSEC
    tracker_period_s: float = 0.5                             # 2 Hz
    tracker_sun_exclusion_rad: float = math.radians(34)
    tracker_earth_exclusion_rad: float = math.radians(20)     # margin above limb (assumed)
    # Body-frame tracker boresights: -Z (space side) tilted +-50 deg toward +-Y
    # (about X), i.e. toward the solar-array wings.  Team decision 2026-11-15
    # (was +-30 deg): with yaw steering the Sun stays in the body X-Z plane.
    tracker_boresights_body: np.ndarray = field(default_factory=lambda: tracker_pair(TRACKER_TILT_DEG))

    @classmethod
    def from_parameters(cls, p):
        p = p or {}
        c = cls()
        for key in ("gyro_arw_rad_sqrt_s", "gyro_rrw_rad_s_sqrt_s", "gyro_initial_bias_max_rad_s",
                    "gyro_dt_s", "tracker_cross_rad", "tracker_boresight_rad", "tracker_period_s",
                    "tracker_sun_exclusion_rad", "tracker_earth_exclusion_rad"):
            if key in p:
                value = float(p[key])
                if not math.isfinite(value) or value < 0:
                    raise ValueError(f"{key} must be finite and nonnegative")
                setattr(c, key, value)
        if "tracker_boresights_body" in p:
            b = np.asarray(p["tracker_boresights_body"], dtype=float)
            if b.ndim != 2 or b.shape[1] != 3:
                raise ValueError("tracker_boresights_body must be Nx3")
            c.tracker_boresights_body = b
        c.tracker_boresights_body = c.tracker_boresights_body/np.linalg.norm(
            c.tracker_boresights_body, axis=1)[:, None]
        if c.gyro_dt_s <= 0 or c.tracker_period_s <= 0:
            raise ValueError("Sensor periods must be positive")
        return c

    def tracker_covariance_body(self, index):
        """Measurement covariance of a tracker's small-angle error, body frame."""
        b = self.tracker_boresights_body[index]
        # orthonormal frame with tracker z = boresight
        a = np.array([1., 0, 0]) if abs(b[0]) < .9 else np.array([0, 1., 0])
        x = np.cross(a, b); x /= np.linalg.norm(x); y = np.cross(b, x)
        m = np.column_stack([x, y, b])
        d = np.diag([self.tracker_cross_rad**2, self.tracker_cross_rad**2,
                     self.tracker_boresight_rad**2])
        return m@d@m.T


class Gyro:
    """Rate-integrating gyro: outputs mean rate over each interval + bias + ARW."""

    def __init__(self, sensors, rng, initial_bias=None):
        self.s = sensors; self.rng = rng
        if initial_bias is None:
            direction = rng.normal(size=3); direction /= np.linalg.norm(direction)
            initial_bias = direction*sensors.gyro_initial_bias_max_rad_s*rng.uniform(.5, 1)
        self.bias = np.asarray(initial_bias, dtype=float)

    def measure(self, q0, q1, dt):
        true_mean = quat_log(quat_multiply(quat_conjugate(q0), q1))/dt
        # Bias evolves over the interval; use the interval-start bias for output.
        out = true_mean + self.bias + self.rng.normal(scale=self.s.gyro_arw_rad_sqrt_s/math.sqrt(dt), size=3)
        self.bias = self.bias + self.rng.normal(scale=self.s.gyro_rrw_rad_s_sqrt_s*math.sqrt(dt), size=3)
        return out


class StarTracker:
    def __init__(self, sensors, index, rng):
        self.s = sensors; self.i = index; self.rng = rng
        self.cov = sensors.tracker_covariance_body(index)
        self.chol = np.linalg.cholesky(self.cov)

    def available(self, q_true, sun_gcrs=None, nadir_gcrs=None, earth_half_angle=None):
        bore = quat_rotate(q_true, self.s.tracker_boresights_body[self.i])
        if sun_gcrs is not None:
            if math.acos(np.clip(bore@sun_gcrs, -1, 1)) < self.s.tracker_sun_exclusion_rad:
                return False
        if nadir_gcrs is not None and earth_half_angle is not None:
            if math.acos(np.clip(bore@nadir_gcrs, -1, 1)) < earth_half_angle+self.s.tracker_earth_exclusion_rad:
                return False
        return True

    def measure(self, q_true):
        return quat_normalize(quat_multiply(q_true, quat_from_rotvec(self.chol@self.rng.normal(size=3))))


class MEKF:
    """6-state multiplicative EKF; body-frame error, body-frame bias."""

    def __init__(self, q0, bias0, sensors, p0_att_rad=math.radians(.1), p0_bias_rad_s=20*DEG_PER_HOUR):
        self.q = quat_normalize(q0); self.b = np.asarray(bias0, dtype=float).copy()
        self.s = sensors
        self.P = np.diag([p0_att_rad**2]*3+[p0_bias_rad_s**2]*3)
        self.w = np.zeros(3)

    def propagate(self, gyro_rate, dt):
        w = np.asarray(gyro_rate, dtype=float)-self.b
        self.w = w
        self.q = quat_normalize(quat_multiply(self.q, quat_from_rotvec(w*dt)))
        # Discrete error transition for constant w over dt (exact small-angle form).
        n = np.linalg.norm(w); W = skew(w)
        if n < 1e-9:
            phi11 = np.eye(3)-W*dt; phi12 = -np.eye(3)*dt+W*dt*dt/2
        else:
            s, c = math.sin(n*dt), math.cos(n*dt)
            phi11 = np.eye(3)-W*s/n+W@W*(1-c)/n**2
            phi12 = W*(1-c)/n**2-np.eye(3)*dt-W@W*(n*dt-s)/n**3
        Phi = np.block([[phi11, phi12], [np.zeros((3, 3)), np.eye(3)]])
        sv2, su2 = self.s.gyro_arw_rad_sqrt_s**2, self.s.gyro_rrw_rad_s_sqrt_s**2
        Q = np.block([[(sv2*dt+su2*dt**3/3)*np.eye(3), -(su2*dt**2/2)*np.eye(3)],
                      [-(su2*dt**2/2)*np.eye(3), su2*dt*np.eye(3)]])
        self.P = Phi@self.P@Phi.T+Q
        self.P = (self.P+self.P.T)/2

    def update_quaternion(self, q_meas, R):
        """Star tracker quaternion: residual is body-frame small rotation."""
        residual = quat_log(quat_multiply(quat_conjugate(self.q), q_meas))
        H = np.hstack([np.eye(3), np.zeros((3, 3))])
        S = H@self.P@H.T+R
        K = self.P@H.T@np.linalg.inv(S)
        dx = K@residual
        self.q = quat_normalize(quat_multiply(self.q, quat_from_rotvec(dx[:3])))
        self.b = self.b+dx[3:]
        I_KH = np.eye(6)-K@H
        self.P = I_KH@self.P@I_KH.T+K@R@K.T  # Joseph form
        self.P = (self.P+self.P.T)/2
        return residual, S

    @property
    def sigma_att_rad(self):
        return np.sqrt(np.diag(self.P)[:3])

    @property
    def sigma_bias_rad_s(self):
        return np.sqrt(np.diag(self.P)[3:])


def attitude_error_body(q_true, q_est):
    """Body-frame rotation vector taking the estimate to the truth."""
    return quat_log(quat_multiply(quat_conjugate(q_est), q_true))
