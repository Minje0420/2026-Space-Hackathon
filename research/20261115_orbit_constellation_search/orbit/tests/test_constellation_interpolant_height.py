from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

import numpy as np
import erfa
from scipy.interpolate import CubicHermiteSpline, CubicSpline

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_interpolant_height import (A_WGS84, interval_height_bounds, certify_satellite)


class IdentityRotation:
    def __call__(self, times, nu=0):
        shape = np.asarray(times).shape+(3, 3)
        return np.zeros(shape) if nu else np.broadcast_to(np.eye(3), shape).copy()


class ArrayTrajectory:
    def __init__(self, times, states):
        self.step, self.duration, self.data = 20., float(times[-1]), {'s': np.asarray(states)}
        self.spline = CubicHermiteSpline(times, states[:, :3], states[:, 3:], axis=0)
    def state(self, sid, times):
        return np.concatenate((self.spline(times), self.spline(times, 1)), axis=-1)


def circle(times):
    t = np.asarray(times); r, n = A_WGS84+500000., .0011
    p = np.stack((r*np.cos(n*t), r*np.sin(n*t), np.zeros_like(t)), axis=-1)
    v = np.stack((-r*n*np.sin(n*t), r*n*np.cos(n*t), np.zeros_like(t)), axis=-1)
    return np.concatenate((p, v), axis=-1)


class InterpolantHeightTests(unittest.TestCase):
    def test_constant_height_is_certified_without_a_force_law(self):
        times = np.arange(0., 101., 20.)
        states = np.tile([A_WGS84+500000., 0, 0, 0, 0, 0], (len(times), 1))
        result = certify_satellite(ArrayTrajectory(times, states), IdentityRotation(), 's')
        self.assertEqual('passed', result['status'])
        self.assertLessEqual(result['guard_minimum_m'], 500000.)
        self.assertGreaterEqual(result['guard_maximum_m'], 500000.)

    def test_actual_guard_violation_is_never_converted_into_a_pass(self):
        times = np.arange(0., 101., 20.)
        states = np.stack((A_WGS84+500000.+1000*times, np.zeros_like(times), np.zeros_like(times),
                           np.full_like(times, 1000.), np.zeros_like(times), np.zeros_like(times)), axis=-1)
        self.assertEqual('failed', certify_satellite(ArrayTrajectory(times, states), IdentityRotation(), 's')['status'])

    def test_bernstein_bounds_enclose_dense_samples_of_the_saved_cubic(self):
        times = np.arange(0., 1001., 20.); states = circle(times)
        trajectory = ArrayTrajectory(times, states)
        bounds = interval_height_bounds(times[:-1], times[1:], states[:-1], states[1:], IdentityRotation())
        for i in range(len(times)-1):
            sample = np.linspace(times[i], times[i+1], 51)
            heights = erfa.gc2gd(1, trajectory.state('s', sample)[:, :3])[2]
            self.assertLessEqual(bounds['lower_m'][i], heights.min())
            self.assertGreaterEqual(bounds['upper_m'][i], heights.max())

    def test_tiny_actual_terminal_interval_uses_its_local_width(self):
        times = np.r_[np.arange(0., 81., 20.), 80.000001]
        result = certify_satellite(ArrayTrajectory(times, circle(times)), IdentityRotation(), 's')
        self.assertEqual('passed', result['status'])
        self.assertEqual(0, result['unresolved_intervals'])

    def test_rotation_knot_crossing_is_rejected_until_split(self):
        knots = np.array([0., 30., 60., 90.]); matrices = []
        for angle in knots*.0000729:
            c, s = np.cos(angle), np.sin(angle)
            matrices.append([[c, -s, 0], [s, c, 0], [0, 0, 1]])
        rotation = CubicSpline(knots, matrices, axis=0)
        with self.assertRaisesRegex(ValueError, 'Split'):
            interval_height_bounds([20.], [40.], circle([20.]), circle([40.]), rotation)

    def test_rounding_reserve_can_leave_a_borderline_case_pending(self):
        times = np.array([0., 20., 40.])
        states = np.tile([A_WGS84+449999.005, 0, 0, 0, 0, 0], (3, 1))
        result = certify_satellite(ArrayTrajectory(times, states), IdentityRotation(), 's', max_levels=2)
        self.assertEqual('pending', result['status'])
        self.assertIsNone(result['guard_minimum_m'])

    def test_missing_trajectory_intervals_are_rejected(self):
        empty = SimpleNamespace(data={'s': np.zeros((1, 6))}, duration=0., step=20.)
        with self.assertRaisesRegex(ValueError, 'nonempty'):
            certify_satellite(empty, IdentityRotation(), 's')


if __name__ == '__main__':
    unittest.main()
