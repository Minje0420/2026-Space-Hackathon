import math
import unittest

import numpy as np

from scripts.generate_cases import parameters
from scripts.run_wheel_failure import capability, case_params
from src.dynamics import Config, State, control


class WheelFailureTests(unittest.TestCase):
    def test_detected_failure_removes_wheel(self):
        p = parameters()
        for k in range(1, 5):
            q = case_params(p, f'fail_w{k}')
            cfg = Config.from_parameters(q)
            self.assertEqual(cfg.A.shape, (3, 3))
            self.assertEqual(np.linalg.matrix_rank(cfg.A), 3)

    def test_three_wheels_keep_capacity_above_stare_need(self):
        need = math.radians(1.1)
        c = capability(case_params(parameters(), 'fail_w2'), need)
        self.assertGreater(c['steady_rate_capacity_deg_s'], 1.1*3)
        self.assertGreater(c['torque_envelope_pinv_nm'], 0.02)

    def test_detected_failure_gives_same_body_torque_when_unsaturated(self):
        p = parameters()
        c4, c3 = Config.from_parameters(p), Config.from_parameters(case_params(p, 'fail_w3'))
        ref = (np.array([np.cos(.01), np.sin(.01), 0, 0]), np.zeros(3), np.zeros(3))
        s4 = State(np.array([1., 0, 0, 0]), np.array([1e-3, -2e-3, 5e-4]), np.zeros(4))
        s3 = State(s4.q, s4.w, np.zeros(3))
        u4, u3 = control(c4, s4, ref, .1)[0], control(c3, s3, ref, .1)[0]
        np.testing.assert_allclose(c4.A@u4, c3.A@u3, atol=1e-12)

    def test_undetected_dead_wheel_saturates_allocator(self):
        p = case_params(parameters(), 'undetected_w1')
        cfg = Config.from_parameters(p)
        ref = (np.array([np.cos(.01), np.sin(.01), 0, 0]), np.zeros(3), np.zeros(3))
        u, sat = control(cfg, State(np.array([1., 0, 0, 0]), np.zeros(3), np.zeros(4)), ref, .1)[:2]
        self.assertEqual(u[0], 0.0)
        self.assertTrue(sat)


if __name__ == '__main__':
    unittest.main()
