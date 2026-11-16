import math
import unittest

import numpy as np

from src.detumble import (IGRF14_2025_DIPOLE_NT, DetumbleConfig, bdot_dipole, dipole_field_itrs,
                          simulate_detumble, time_below)
from src.dynamics import cross


class InertialDipoleOrbit:
    """Circular equatorial-plane test orbit in a fixed dipole (no Earth rotation)."""

    def __init__(self, altitude_m=500e3, inclination_deg=40.):
        self.a = 6378137.+altitude_m
        self.n = math.sqrt(3.986004418e14/self.a**3)
        self.i = math.radians(inclination_deg)

    def position(self, t):
        u = self.n*t
        return self.a*np.array([math.cos(u), math.sin(u)*math.cos(self.i), math.sin(u)*math.sin(self.i)])

    def field(self, t):
        return dipole_field_itrs(self.position(t))


class DetumbleTests(unittest.TestCase):
    def test_dipole_magnitude_matches_igrf_dipole(self):
        c = IGRF14_2025_DIPOLE_NT
        b0 = math.sqrt(c['g10']**2+c['g11']**2+c['h11']**2)*1e-9
        axis = np.array([c['g11'], c['h11'], c['g10']]); axis /= np.linalg.norm(axis)
        pole = dipole_field_itrs(-axis*6371200.)          # field doubles at the dipole pole
        self.assertAlmostEqual(np.linalg.norm(pole), 2*b0, delta=1e-12)
        eq = np.cross(axis, [0, 0, 1.]); eq /= np.linalg.norm(eq)
        self.assertAlmostEqual(np.linalg.norm(dipole_field_itrs(eq*6371200.)), b0, delta=1e-12)
        # 1/r^3 falloff
        self.assertAlmostEqual(np.linalg.norm(dipole_field_itrs(eq*2*6371200.)), b0/8, delta=1e-12)

    def test_ideal_bdot_torque_never_adds_energy(self):
        rng = np.random.default_rng(0)
        J = np.diag([2., 2.5, 3.])
        for _ in range(200):
            w = rng.normal(size=3)*.05; b = rng.normal(size=3)*3e-5
            dt = .01
            b_next = b-cross(w, b)*dt          # body-frame field change from rotation only
            m = bdot_dipole(b_next, b, dt, 1e-2, 1e9)
            tau = cross(m, b_next)
            self.assertLessEqual(float(w@tau), 1e-15)
            self.assertLess(abs(float(tau@b_next)), 1e-18)

    def test_saturation_respected(self):
        m = bdot_dipole([3e-5, 0, 0], [0, 3e-5, 0], 1., 10., 2.)
        self.assertTrue(np.all(np.abs(m) <= 2.+1e-12))

    def test_detumbles_from_five_deg_per_second(self):
        orbit = InertialDipoleOrbit()
        cfg = DetumbleConfig(J=np.diag([2., 2.5, 3.]), gravity_gradient=False, integration_step_s=1.)
        w0 = np.radians([4., -3., 2.])
        tr = simulate_detumble(cfg, orbit, [1, 0, 0, 0], w0, 0., 3*2*math.pi/orbit.n,
                               np.random.default_rng(1), orbit.n, orbit.i)
        self.assertIsNotNone(time_below(tr, math.radians(.5)))
        self.assertLess(tr['rate'][-1], math.radians(.5))
        self.assertTrue(np.all(np.abs(tr['m']) <= cfg.dipole_limit_am2+1e-12))
        filtered = DetumbleConfig(J=np.diag([2., 2.5, 3.]), gravity_gradient=False, integration_step_s=1.,
                                  magnetometer_filter_tau_s=2.)
        tf = simulate_detumble(filtered, orbit, [1, 0, 0, 0], w0, 0., 3*2*math.pi/orbit.n,
                               np.random.default_rng(1), orbit.n, orbit.i)
        self.assertLess(tf['rate'][-1], math.radians(.5))
        late = tr['t'] > 2*2*math.pi/orbit.n
        self.assertLess(np.sqrt(np.mean(tf['m'][late]**2)), np.sqrt(np.mean(tr['m'][late]**2)))


if __name__ == '__main__':
    unittest.main()
