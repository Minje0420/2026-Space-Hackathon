import unittest

import numpy as np

from scripts.generate_cases import parameters
from src.dynamics import Config, State, quat_from_rotvec
from src.nullspace import NullspaceManager, WheelFriction, null_vector, zero_crossings


class NullspaceTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Config.from_parameters(parameters())

    def test_pyramid_null_vector(self):
        n = null_vector(self.cfg.A)
        np.testing.assert_allclose(self.cfg.A@n, 0, atol=1e-12)
        np.testing.assert_allclose(np.abs(n), .5, atol=1e-12)
        self.assertEqual(list(np.sign(n)), [1, -1, 1, -1])

    def test_manager_adds_no_body_torque_and_reaches_bias(self):
        m = NullspaceManager(self.cfg, h_bias_nms=0.04)
        s = State(np.array([1., 0, 0, 0]), np.zeros(3), self.cfg.A_pinv@np.array([0.03, -0.02, 0.01]))
        u0 = np.zeros(4)
        for _ in range(400):
            u = m(self.cfg, s, u0, 0.1)
            np.testing.assert_allclose(self.cfg.A@u, 0, atol=1e-12)
            s = State(s.q, s.w, s.h+u*0.1)
        self.assertGreaterEqual(np.min(np.abs(s.h)), 0.04-1e-3)
        self.assertTrue(np.all(np.sign(s.h) == np.sign(null_vector(self.cfg.A))))

    def test_biased_coulomb_friction_cancels_in_body(self):
        n = null_vector(self.cfg.A)
        s = State(np.array([1., 0, 0, 0]), np.zeros(3), 0.08*n)
        f = WheelFriction(coulomb_nm=5e-4)(self.cfg, s)
        self.assertLess(np.linalg.norm(self.cfg.A@f), 1e-9+abs(1e-7*np.max(np.abs(s.h/self.cfg.Js))))

    def test_zero_crossing_count(self):
        h = np.array([[1e-3], [1e-6], [-1e-3], [-1e-6], [1e-3]])
        self.assertEqual(zero_crossings(h, np.array([1e-4]), threshold_rad_s=1.0), [2])


if __name__ == '__main__':
    unittest.main()
