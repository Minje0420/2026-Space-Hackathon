import json
import math
import unittest
from pathlib import Path

import numpy as np

from src.dynamics import Config, quat_rotate
from src.geometry import Ephemeris, Reference
from src.sequence import NadirReference, TiltLimitedReference, run_pass
from scripts.run_mekf_study import read_ephemeris

CASE = Path(__file__).resolve().parents[1]/'validation'/'basilisk'/'cases'/'proposal_500km'


class SequenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        req = json.loads((CASE/'adcs_request.json').read_text(encoding='utf-8'))
        cls.mission, cls.params = req['mission'], req['parameters']
        cls.config = Config.from_parameters(cls.params)
        cls.eph = Ephemeris(read_ephemeris(CASE/'ephemeris.csv'), 'sat-A', 5.)
        fac = {f['facility_id']: f for f in cls.mission['facilities']}
        # one pass, both synthetic targets (windows from the 500 km design run)
        wins = {'handoff-syn-1': (6721.45, 6796.92), 'handoff-syn-2': (6734.50, 6814.32)}
        cls.t0, cls.t1 = 6640.0, 6860.0
        cls.standby = NadirReference(cls.eph, cls.t0-1, cls.t1+1)
        cls.targets = [{'id': k, 'priority': 1.0, 'window': v,
                        'reference': TiltLimitedReference(Reference(cls.eph, fac[k], cls.mission, cls.params,
                                                                    time_range=(cls.t0-1, cls.t1+1)),
                                                          cls.eph, math.radians(30))} for k, v in wins.items()]
        cls.trace, cls.events, cls.final = run_pass(cls.config, cls.targets, cls.standby, cls.t0, cls.t1,
                                                    stare_s=10., max_slew_rate_deg_s=2.)

    def test_both_targets_observed_inside_windows(self):
        obs = [e for e in self.events if e['event'] == 'observed']
        self.assertEqual(len(obs), 2)
        win = {t['id']: t['window'] for t in self.targets}
        for e in obs:
            a, b = win[e['target']]
            self.assertGreaterEqual(e['stare_start'], a-1e-9)
            self.assertLessEqual(e['stare_end'], b+1e-9)
            self.assertEqual(len(e['frame_times']), 3)

    def test_wheel_state_is_continuous_never_reset(self):
        h = self.trace['h']; u = self.trace['u']
        jumps = np.abs(np.diff(h, axis=0)-u[:-1]*self.config.dt)
        self.assertLess(float(jumps.max()), 1e-12)        # h only changes by applied torque
        self.assertGreater(float(np.abs(h).max()), 1e-3)  # momentum was really exchanged

    def test_rate_and_tilt_limits(self):
        self.assertLess(math.degrees(self.trace['rate'].max()), 3.0)
        r = self.eph.position(self.trace['t']); n = -r/np.linalg.norm(r, axis=1)[:, None]
        off = np.degrees(np.arccos(np.clip(np.sum(self.trace['boresight']*n, axis=1), -1, 1)))
        self.assertLess(float(off.max()), 30.5)

    def test_tilt_limited_reference_holds_cone_and_passes_through_inside(self):
        ref = self.targets[0]['reference']
        for t in (6650., 6700., 6760.):
            q, _, _ = ref(t)
            b = quat_rotate(q, [0, 0, 1.]); r = self.eph.position(t); n = -r/np.linalg.norm(r)
            self.assertLessEqual(math.degrees(math.acos(np.clip(b@n, -1, 1))), 30.0+1e-6)
        q_in, _, _ = ref(6760.); q_raw, _, _ = ref.ref(6760.)
        self.assertLess(np.linalg.norm(np.abs(q_in)-np.abs(q_raw)), 1e-12)


if __name__ == '__main__':
    unittest.main()


class YawSteeringTests(unittest.TestCase):
    class _Eph:
        def __init__(self, beta_deg):
            self.R = 6878137.0; self.w = math.sqrt(3.986004418e14/self.R**3)
            self.t = np.array([0., 6000.])
            b = math.radians(beta_deg); self.sun = np.array([math.cos(b), 0, math.sin(b)])

        def position(self, t):
            t = np.asarray(t, dtype=float); u = self.w*t
            return self.R*np.stack([np.cos(u), np.sin(u), np.zeros_like(u)], axis=-1)

    def _run(self, beta):
        from src.sequence import YawSteeredNadirReference
        from src.dynamics import quat_rotate
        e = self._Eph(beta)
        ref = YawSteeredNadirReference(e, 10., 5900., lambda t: e.sun, step=2.)
        return e, ref, quat_rotate

    def test_beta_above_threshold_puts_sun_in_body_xz_plane(self):
        e, ref, qr = self._run(30.)
        self.assertTrue(ref.steering)
        self.assertAlmostEqual(ref.beta_deg, 30., places=3)
        for t in (100., 1000., 2500.):
            q, w, _ = ref(t)
            r = e.position(t)
            if r@e.sun > 0:   # sunlit side
                y = qr(q, [0, 1., 0])
                self.assertLess(abs(y@e.sun), 1e-3)
                self.assertLess(np.degrees(np.linalg.norm(w)), 0.5)

    def test_small_beta_keeps_plain_nadir(self):
        e, ref, qr = self._run(15.)
        self.assertFalse(ref.steering)
        q, _, _ = ref(1000.)
        r = e.position(1000.)
        self.assertGreater(qr(q, [0, 0, 1.])@(-r/np.linalg.norm(r)), 1-1e-9)


class SelectionCheckTests(unittest.TestCase):
    def _cfg(self, H=(0., 0., 0.)):
        from scripts.generate_cases import parameters
        p = parameters()
        c = Config.from_parameters(p)
        p['initial_wheel_momentum_nms'] = (np.linalg.pinv(c.A)@np.asarray(H, dtype=float)).tolist()
        return Config.from_parameters(p)

    def test_wheel_predictor_matches_momentum_conservation(self):
        from src.dynamics import State, quat_from_rotvec
        from src.sequence import SelectionChecks
        cfg = self._cfg((0.2, 0., 0.))
        st = State(np.array([1., 0, 0, 0]), np.zeros(3), cfg.h0.copy())
        chk = SelectionChecks(wheel_margin=0.9)
        q90 = quat_from_rotvec([0, 0, math.pi/2])
        # rotating 90 deg about Z moves the stored +X inertial momentum to body -Y
        fr = chk.wheel_peak_fraction(cfg, st, [], [(q90, np.zeros(3))], 0.0)
        hb = np.array([0., -0.2, 0.])
        expect = np.max(np.abs(cfg.h0+cfg.A_pinv@(hb-cfg.A@cfg.h0))/cfg.h_limit)
        self.assertAlmostEqual(fr, expect, places=9)

    def test_tracker_count_sun_and_earth(self):
        from src.sequence import SelectionChecks
        from src.estimation import SensorConfig
        B = SensorConfig().tracker_boresights_body
        r = np.array([6878137., 0, 0])
        # identity attitude: body -Z = inertial -Z; Earth is along -X (far from both trackers)
        chk = SelectionChecks(sun_fn=lambda t: np.array([0, 0, -1.]), pos_fn=lambda t: r, tracker_boresights_body=B)
        self.assertEqual(chk.trackers_available(np.array([1., 0, 0, 0]), 0.), 2)       # sun 50 deg from both
        chk.sun_fn = lambda t: B[0]/np.linalg.norm(B[0])
        self.assertEqual(chk.trackers_available(np.array([1., 0, 0, 0]), 0.), 1)       # sun in tracker 0
        chk.sun_fn = lambda t: np.array([0, 0, -1.])
        b1 = B[1]/np.linalg.norm(B[1])
        chk.pos_fn = lambda t: -6878137.*b1                                             # Earth straight in tracker 1
        self.assertEqual(chk.trackers_available(np.array([1., 0, 0, 0]), 0.), 1)
