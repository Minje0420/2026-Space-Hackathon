"""도착 후 카메라 구름 확인 (2026-11-16 추가, 팀 미구현 사례 G).

run_pass의 on_arrival 훅, OnboardChecks.on_arrival, OmniCloudMask 판단 연결을 시험한다.
궤도 계산(erfa) 없이 돌도록 고정 자세 표적을 쓴다.
"""
import json
import math
import unittest
from pathlib import Path

import numpy as np

from src.cloud_ocm import CloudBook, OmniCloudJudge, THICK, to_ocm_input
from src.dynamics import Config, quat_from_rotvec
from src.onboard import CloudPolicy, OnboardChecks, PowerPolicy, camera_fn_from_judge
from src.sequence import SelectionChecks, run_pass
from tests.test_onboard import plan

CASE = Path(__file__).resolve().parents[1]/'validation'/'basilisk'/'cases'/'proposal_500km'/'adcs_request.json'


class fixed:
    """Inertially fixed attitude reference: (q, w, w_dot) with zero rate."""

    def __init__(self, q):
        self.q = np.asarray(q, dtype=float)

    def __call__(self, t):
        return self.q, np.zeros(3), np.zeros(3)


class ArrivalOnly(SelectionChecks):
    def __init__(self, cloudy):
        super().__init__()
        self.cloudy = set(cloudy)

    def on_arrival(self, t, tg, events):
        if tg['id'] in self.cloudy:
            return 'cloud (camera on arrival)', {'arrival_cloud_fraction': 0.9}
        return None, {'arrival_cloud_fraction': 0.1}


class RunPassArrivalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = Config.from_parameters(json.loads(CASE.read_text(encoding='utf-8'))['parameters'])
        cls.standby = fixed([1.0, 0.0, 0.0, 0.0])
        cls.targets = [{'id': 'a', 'priority': 2.0, 'window': (0.0, 200.0),
                        'reference': fixed(quat_from_rotvec([math.radians(8), 0, 0]))},
                       {'id': 'b', 'priority': 1.0, 'window': (0.0, 200.0),
                        'reference': fixed(quat_from_rotvec([0, math.radians(8), 0]))}]

    def run_with(self, checks):
        _, events, _ = run_pass(self.config, self.targets, self.standby, 0.0, 200.0, stare_s=10.0,
                                max_slew_rate_deg_s=2.0, selection='priority_deadline', checks=checks)
        return events

    def test_without_hook_both_observed(self):
        ev = self.run_with(SelectionChecks())
        self.assertEqual(['a', 'b'], [e['target'] for e in ev if e['event'] == 'observed'])

    def test_cloudy_arrival_cancels_stare_and_moves_on(self):
        ev = self.run_with(ArrivalOnly({'a'}))
        self.assertEqual(['b'], [e['target'] for e in ev if e['event'] == 'observed'])
        skip = [e for e in ev if e['event'] == 'skip' and e['target'] == 'a']
        self.assertEqual(1, len(skip))
        self.assertEqual('arrival_check', skip[0]['by'])
        self.assertEqual('cloud (camera on arrival)', skip[0]['reason'])
        settled = next(e for e in ev if e['event'] == 'settled' and e['target'] == 'a')
        self.assertAlmostEqual(settled['t'], skip[0]['t'])          # judged at the settle instant, no stare spent

    def test_clear_arrival_changes_nothing(self):
        ev = self.run_with(ArrivalOnly(set()))
        self.assertEqual(['a', 'b'], [e['target'] for e in ev if e['event'] == 'observed'])


class OnboardArrivalTests(unittest.TestCase):
    def chk(self, camera_fn, book=None):
        return OnboardChecks(plan(), PowerPolicy(), CloudPolicy(), None, camera_fn=camera_fn, cloud_book=book)

    def test_no_camera_means_no_check(self):
        self.assertIsNone(self.chk(None).on_arrival(1005.0, {'id': 'a'}, []))

    def test_camera_failure_still_images(self):
        r, d = self.chk(lambda f, t: None).on_arrival(1005.0, {'id': 'a'}, [])
        self.assertIsNone(r)
        self.assertIsNone(d['arrival_cloud_fraction'])

    def test_threshold_and_cloud_book(self):
        book = CloudBook()
        r, d = self.chk(lambda f, t: {'cloud_fraction': 0.7}, book).on_arrival(1005.0, {'id': 'a'}, [])
        self.assertEqual('cloud (camera on arrival)', r)
        self.assertEqual('onboard_camera', book.source('a'))
        self.assertAlmostEqual(0.7, book.cloud_fn('a', 1100.0))
        self.assertIsNone(book.cloud_fn('a', 1005.0+601))           # 10 min rule still applies
        r, _ = self.chk(lambda f, t: {'cloud_fraction': 0.5}).on_arrival(1005.0, {'id': 'a'}, [])
        self.assertIsNone(r)                                         # 0.5 is allowed (<= max)


class OmniCloudMaskGlueTests(unittest.TestCase):
    def test_rgb_only_camera_gets_zero_nir(self):
        x = to_ocm_input(np.ones((4, 5)), 2*np.ones((4, 5)))
        self.assertEqual((3, 4, 5), x.shape)
        self.assertEqual(0.0, float(np.abs(x[2]).max()))
        with self.assertRaises(ValueError):
            to_ocm_input(np.ones((4, 5)), np.ones((4, 4)))

    def test_judge_through_camera_fn(self):
        def fake_predict(a):                          # thick cloud on the left half, clear on the right
            m = np.zeros((1,)+a.shape[1:], dtype=np.uint8)
            m[0, :, :a.shape[2]//2] = THICK
            return m
        judge = OmniCloudJudge(fake_predict, judge_gsd_m=50.0, half_width_m=6000.0)
        img = np.ones((3, 1200, 1200), dtype=np.float32)               # 10 m camera, 12 km square
        cam = camera_fn_from_judge(judge, lambda f, t: (img, 10.0, (600, 600)))
        res = cam('a', 1000.0)
        self.assertAlmostEqual(0.5, res['cloud_fraction'], delta=0.01)
        self.assertEqual(50.0, res['judge_gsd_m'])
        self.assertIsNone(camera_fn_from_judge(judge, lambda f, t: None)('a', 1000.0))


if __name__ == '__main__':
    unittest.main()
