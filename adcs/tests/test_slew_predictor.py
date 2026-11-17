"""회전 시간 예측 보정 (2026-11-17, docs/SLEW_TIMING.md). 궤도 계산(erfa) 없이 도는 장난감 문제로 시험한다.

응시 시작 예측 = t + 8.7 s + 각도/1.85°/s. 창이 열리기 전에 도착하면 창이 열린 뒤 7 s에 응시 시작.
탑재 경로 계획(PassOptimizer)과 실행(run_pass)이 같은 예측 규칙을 써야 계획한 루트가 그대로 실행된다.
"""
import inspect
import json
import math
import unittest
from pathlib import Path

import numpy as np

from src.dynamics import Config, quat_from_rotvec, quat_multiply
from src.onboard import (CloudPolicy, MAX_SLEW_RATE_DEG_S, OnboardChecks, PassOptimizer, PowerPolicy, RATE_LIMIT_TOTAL,
                         run_onboard_pass)
from src.sequence import SelectionChecks, run_pass

CASE = Path(__file__).resolve().parents[1]/'validation'/'basilisk'/'cases'/'proposal_500km'/'adcs_request.json'


class fixed:
    def __init__(self, deg_x=0.0):
        self.q = quat_from_rotvec(np.array([math.radians(deg_x), 0.0, 0.0]))

    def __call__(self, t):
        return self.q, np.zeros(3), np.zeros(3)


class moving:
    """표적 따라가기 흉내: 0.8°/s로 계속 도는 기준 자세 (실제 통과 중 추적 각속도 약 0.8°/s)"""
    def __init__(self, deg_x):
        self.q0 = quat_from_rotvec(np.array([math.radians(deg_x), 0.0, 0.0]))
        self.w = math.radians(0.8)

    def __call__(self, t):
        return quat_multiply(self.q0, quat_from_rotvec(np.array([0.0, self.w*t, 0.0]))), np.array([0.0, self.w, 0.0]), np.zeros(3)


class DefaultsTests(unittest.TestCase):
    def test_planner_and_executor_use_same_predictor(self):
        rp = inspect.signature(run_pass).parameters
        po = inspect.signature(PassOptimizer.__init__).parameters
        for name, value in (('slew_rate_est_rad_s', math.radians(1.85)), ('slew_overhead_s', 8.7), ('entry_settle_s', 7.0)):
            self.assertAlmostEqual(value, rp[name].default)
            self.assertAlmostEqual(value, po[name].default)
        self.assertFalse(rp['rate_limit_total'].default)        # run_pass 자체는 예전과 같게 기본 꺼짐

    def test_onboard_uses_team_rate_limit(self):
        # 팀 결정 2026-11-17: 위성 탑재 통과 실행은 추적 + 회전 합계 2.5°/s
        self.assertEqual((2.5, True), (MAX_SLEW_RATE_DEG_S, RATE_LIMIT_TOTAL))
        po = inspect.signature(run_onboard_pass).parameters
        self.assertEqual(2.5, po['max_slew_rate_deg_s'].default)
        self.assertTrue(po['rate_limit_total'].default)


class PredictedStartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = Config.from_parameters(json.loads(CASE.read_text(encoding='utf-8'))['parameters'])

    def start(self, window):
        tg = [{'id': 'x', 'priority': 1.0, 'window': window, 'reference': fixed(deg_x=10)}]
        _, ev, _ = run_pass(self.config, tg, fixed(), 0.0, 200.0, stare_s=10.0,
                            max_slew_rate_deg_s=2.0, selection='priority_deadline', checks=SelectionChecks())
        return next(e for e in ev if e['event'] == 'select')['predicted_stare_start_s']

    def test_window_already_open(self):
        self.assertAlmostEqual(8.7+10/1.85, self.start((0.0, 200.0)), places=6)

    def test_window_opens_later_waits_entry_settle(self):
        self.assertAlmostEqual(100.0+7.0, self.start((100.0, 200.0)), places=6)

    def test_total_rate_limit(self):
        # 회전분만 2°/s로 막으면 추적이 더해져 2°/s를 넘고, 전체 제한 2.5°/s면 2.5°/s를 넘지 않는다
        def peak(lim, total):
            tg = [{'id': 'x', 'priority': 1.0, 'window': (0.0, 200.0), 'reference': moving(40)}]
            tr, ev, _ = run_pass(self.config, tg, fixed(), 0.0, 80.0, stare_s=10.0, max_slew_rate_deg_s=lim,
                                 rate_limit_total=total, selection='priority_deadline', checks=SelectionChecks())
            self.assertTrue(any(e['event'] == 'observed' for e in ev))
            return math.degrees(float(np.max(tr['rate'])))
        self.assertGreater(peak(2.0, False), 2.05)
        self.assertLessEqual(peak(2.5, True), 2.5+0.01)

    def test_planner_leg_uses_same_rule(self):
        opt = PassOptimizer(None, OnboardChecks(None, PowerPolicy(), CloudPolicy(), None))
        q0 = np.array([1.0, 0, 0, 0])
        est = 8.7+10/1.85
        for t, window, expected in ((0.0, (100.0, 200.0), 107.0),        # 창이 늦게 열림 → 연 뒤 7 s
                                    (95.0, (100.0, 200.0), 95.0+est),    # 7 s보다 늦게 도착 → 예측 그대로
                                    (0.0, (0.0, 200.0), est)):
            tg = {'id': 'x', 'priority': 1.0, 'window': window, 'reference': fixed(deg_x=10), 'stare_s': 10.0}
            leg = opt._leg(t, q0, None, tg)
            self.assertAlmostEqual(expected, leg['begin'], places=6)

if __name__ == '__main__':
    unittest.main()
