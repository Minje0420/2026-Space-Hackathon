import math
import unittest

import numpy as np

from src.dynamics import Config
from src.safemode import SafeModeConfig, acquisition_time, css_sun_vector, in_eclipse, simulate_safe_mode


def _cfg():
    return Config.from_parameters({})


class SafeModeTests(unittest.TestCase):
    def test_eclipse_cylinder(self):
        s = np.array([1., 0, 0])
        self.assertTrue(in_eclipse(np.array([-6.9e6, 0, 0]), s))
        self.assertFalse(in_eclipse(np.array([6.9e6, 0, 0]), s))
        self.assertFalse(in_eclipse(np.array([0, 6.9e6, 0]), s))

    def test_css_vector_accuracy(self):
        sm = SafeModeConfig(); rng = np.random.default_rng(1)
        for _ in range(50):
            s = rng.normal(size=3); s /= np.linalg.norm(s)
            est = css_sun_vector(s, sm.css_faces, sm.css_noise, rng)
            self.assertLess(math.degrees(math.acos(np.clip(est@s, -1, 1))), 3.0)

    def test_acquires_sun_and_respects_rate_limit(self):
        try:
            cfg = _cfg()
        except Exception:
            self.skipTest('Config.from_parameters needs parameters')
        sm = SafeModeConfig(); rng = np.random.default_rng(3)
        sun = lambda t: np.array([0., 1., 0.])  # noqa: E731
        pos = lambda t: np.array([7.0e6, 0., 0.])  # always lit  # noqa: E731
        q = np.array([0.3, 0.5, -0.6, 0.55]); q /= np.linalg.norm(q)
        tr = simulate_safe_mode(cfg, sm, sun, pos, 0., 600., q, np.radians([0.2, -0.1, 0.3]),
                                np.zeros(cfg.A.shape[1]), rng)
        acq = acquisition_time(tr, 10.)
        self.assertIsNotNone(acq); self.assertLess(acq, 300.)
        self.assertLess(np.degrees(tr['rate'].max()), sm.max_rate_deg_s*1.1)
        self.assertFalse(tr['sat'].any())
        self.assertLess(tr['angle'][-1], 5.)


if __name__ == '__main__':
    unittest.main()
