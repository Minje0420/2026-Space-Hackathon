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

from src.dynamics import Config, quat_from_rotvec
from src.onboard import CloudPolicy, OnboardChecks, PassOptimizer, PowerPolicy
from src.sequence import SelectionChecks, run_pass

CASE = Path(__file__).resolve().parents[1]/'validation'/'basilisk'/'cases'/'proposal_500km'/'adcs_request.json'


class fixed:
    def __init__(self, deg_x=0.0):
        self.q = quat_from_rotvec(np.array([math.radians(deg_x), 0.0, 0.0]))

    def __call__(self, t):
        return self.q, np.zeros(3), np.zeros(3)


class DefaultsTests(unittest.TestCase):
    def test_planner_and_executor_use_same_predictor(self):
        rp = inspect.signature(run_pass).parameters
        po = inspect.signature(PassOptimizer.__init__).parameters
        for name, value in (('slew_rate_est_rad_s', math.radians(1.85)), ('slew_overhead_s', 8.7), ('entry_settle_s', 7.0)):
            self.assertAlmostEqual(value, rp[name].default)
            self.assertAlmostEqual(value, po[name].default)
        self.assertFalse(rp['rate_limit_total'].default)        # 전체 회전속도 제한은 기본 꺼짐 (팀 결정 후 켬)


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
