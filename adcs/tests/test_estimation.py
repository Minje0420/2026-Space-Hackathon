import math
import unittest

import numpy as np

from src.dynamics import quat_from_rotvec, quat_multiply, quat_normalize
from src.estimation import (ARCSEC, DEG_PER_HOUR, MEKF, Gyro, SensorConfig, StarTracker,
                            attitude_error_body)


def rotating_truth(n, dt, w):
    q = [np.array([1., 0, 0, 0])]
    for _ in range(n):
        q.append(quat_normalize(quat_multiply(q[-1], quat_from_rotvec(np.asarray(w)*dt))))
    return q


class EstimationTests(unittest.TestCase):
    def run_filter(self, seconds, tracker_on=lambda t: True, seed=1, w=(0.01, -0.008, 0.005)):
        s = SensorConfig()
        rng = np.random.default_rng(seed)
        dt = s.gyro_dt_s; n = int(seconds/dt)
        truth = rotating_truth(n, dt, w)
        gyro = Gyro(s, rng)
        trackers = [StarTracker(s, i, rng) for i in range(2)]
        f = MEKF(truth[0], np.zeros(3), s)
        every = int(round(s.tracker_period_s/dt))
        errors = []
        for k in range(n):
            f.propagate(gyro.measure(truth[k], truth[k+1], dt), dt)
            if (k+1) % every == 0 and tracker_on((k+1)*dt):
                for st in trackers:
                    f.update_quaternion(st.measure(truth[k+1]), st.cov)
            errors.append(attitude_error_body(truth[k+1], f.q))
        return np.array(errors), gyro, f

    def test_perfect_measurement_gives_zero_residual(self):
        s = SensorConfig(); q = quat_normalize([.9, .1, -.2, .3])
        f = MEKF(q, np.zeros(3), s)
        r, _ = f.update_quaternion(q, s.tracker_covariance_body(0))
        self.assertLess(np.linalg.norm(r), 1e-12)
        self.assertAlmostEqual(np.linalg.norm(f.q), 1.0, places=14)

    def test_tracker_covariance_is_anisotropic_along_boresight(self):
        s = SensorConfig(); c = s.tracker_covariance_body(0); b = s.tracker_boresights_body[0]
        self.assertAlmostEqual(math.sqrt(b@c@b), s.tracker_boresight_rad, places=12)
        x = np.cross(b, [1, 0, 0]); x /= np.linalg.norm(x)
        self.assertAlmostEqual(math.sqrt(x@c@x), s.tracker_cross_rad, places=12)

    def test_bias_converges_and_attitude_is_arcsec_level(self):
        errors, gyro, f = self.run_filter(600)
        # Initial bias 5..10 deg/h is reduced to about the filter's 1-sigma
        # (~0.4 deg/h) and the error stays inside 3.5 sigma on every axis.
        self.assertGreater(np.linalg.norm(gyro.bias), 4*DEG_PER_HOUR)
        self.assertTrue(np.all(np.abs(f.b-gyro.bias) < 3.5*f.sigma_bias_rad_s))
        self.assertLess(np.linalg.norm(f.b-gyro.bias), 1.5*DEG_PER_HOUR)
        # Between 2 Hz tracker updates gyro ARW adds ~6 arcsec/axis.
        late = np.linalg.norm(errors[-1000:], axis=1)
        self.assertLess(np.sqrt(np.mean(late**2)), 15*ARCSEC)

    def test_covariance_is_consistent(self):
        # Normalized estimation error squared over many runs ~ chi2(3) mean 3.
        values = []
        for seed in range(20):
            errors, _, f = self.run_filter(200, seed=seed)
            e = errors[-1]; P = f.P[:3, :3]
            values.append(e@np.linalg.solve(P, e))
        self.assertTrue(1.0 < np.mean(values) < 6.0, np.mean(values))

    def test_gyro_only_coast_grows_error_then_recovers(self):
        outage = lambda t: not (300 <= t < 360)
        errors, _, _ = self.run_filter(420, tracker_on=outage)
        norm = np.linalg.norm(errors, axis=1); t = np.arange(1, len(norm)+1)*.1
        before = np.max(norm[(t > 280) & (t < 300)])
        during_end = np.max(norm[(t > 355) & (t < 360)])
        after = np.max(norm[(t > 380)])
        self.assertGreater(during_end, before)
        self.assertLess(after, during_end)

    def test_sun_exclusion_blocks_tracker(self):
        s = SensorConfig(); st = StarTracker(s, 0, np.random.default_rng(0))
        q = np.array([1., 0, 0, 0]); bore = s.tracker_boresights_body[0]
        self.assertFalse(st.available(q, sun_gcrs=bore))
        self.assertTrue(st.available(q, sun_gcrs=-bore))


if __name__ == "__main__":
    unittest.main()
