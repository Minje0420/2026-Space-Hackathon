import json
import math
import unittest
from pathlib import Path

import numpy as np

from src.dynamics import Config
from src.momentum import DumpConfig, dump_dipole, simulate_hold, time_to_below
from tests.test_detumble import InertialDipoleOrbit

CASE = Path(__file__).resolve().parents[1]/'validation'/'basilisk'/'cases'/'proposal_500km'/'adcs_request.json'


class FixedRef:
    def __call__(self, t):
        return np.array([1., 0, 0, 0]), np.zeros(3), np.zeros(3)


class MomentumTests(unittest.TestCase):
    def test_cross_product_torque_removes_perpendicular_momentum(self):
        rng = np.random.default_rng(0)
        for _ in range(200):
            h = rng.normal(size=3)*.1; b = rng.normal(size=3)*3e-5; k = 1e-3
            tau = np.cross(dump_dipole(h, b, k, 1e9), b)
            bh = b/np.linalg.norm(b)
            np.testing.assert_allclose(tau, -k*(h-(h@bh)*bh), atol=1e-15)
            self.assertLessEqual(float(tau@h), 1e-18)

    def test_dipole_clipped(self):
        m = dump_dipole(np.array([.3, .2, -.1]), np.array([1e-6, 2e-6, 0.]), 1., 2.)
        self.assertTrue(np.all(np.abs(m) <= 2.+1e-12))

    def test_dump_down_while_holding_attitude(self):
        p = json.loads(CASE.read_text(encoding='utf-8'))['parameters']
        cfg = Config.from_parameters(p); orbit = InertialDipoleOrbit()
        h0 = np.linalg.pinv(cfg.A)@np.array([.1, -.08, .06])
        dump = DumpConfig(gravity_gradient=False, residual_dipole_am2=(0, 0, 0), aero_torque_nm=(0, 0, 0))
        period = 2*math.pi/orbit.n
        tr, _ = simulate_hold(cfg, FixedRef(), orbit, 0., 1.5*period, h0, dump, np.random.default_rng(1), dt=.5)
        self.assertIsNotNone(time_to_below(tr, .02))
        self.assertLess(math.degrees(tr['max_attitude_error_rad'])*3600, 60.)
        off = DumpConfig(enabled=False, gravity_gradient=False, residual_dipole_am2=(0, 0, 0), aero_torque_nm=(0, 0, 0))
        tr2, _ = simulate_hold(cfg, FixedRef(), orbit, 0., .2*period, h0, off, np.random.default_rng(1), dt=.5)
        Hn = np.linalg.norm(tr2['H'], axis=1)
        self.assertLess(abs(Hn[-1]-Hn[0]), 1e-6)       # no external torque -> stored momentum conserved


if __name__ == '__main__':
    unittest.main()
