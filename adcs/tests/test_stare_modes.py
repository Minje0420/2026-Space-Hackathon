"""촬영 모드 둘 (팀 결정 2026-11-16 오후, 김경은).

정밀 40 s (사진 0·16·32 s + 여유 8 s, 2026-11-17): 지금 새는 곳·수리 확인 대기
신속 관측 1 s (사진 1장, 메탄 농도만): 그 외 매립지
정밀 대상을 먼저 최대한 찍고 남는 시간에 신속 관측. 궤도 계산(erfa) 없이 도는 장난감 문제로 시험한다.
"""
import dataclasses
import json
import math
import types
import unittest
from pathlib import Path

import numpy as np

from src.dynamics import Config, quat_from_rotvec
from src.onboard import (CloudPolicy, FogPolicy, OnboardChecks, PassOptimizer, PowerPolicy, pass_report,
                         plan_energy_wh, plan_pass)
from src.priority import (INSPECT_FRAMES, INSPECT_STARE_S, QUANT_FRAME_INTERVAL_S, QUANT_STARE_S,
                          landfill_table, make_landfill_uplink)
from src.sequence import SelectionChecks, run_pass

# 장난감 문제의 창 길이는 2026-11-16 회전 예측(1.5°/s + 8 s, 진입 안정화 0 s)에 맞춰 만든 것이라 그 값을 그대로 쓴다.
# (2026-11-17 기본값 1.85°/s + 8.7 s + 진입 7 s는 tests/test_slew_predictor.py에서 따로 확인)
OLD_PREDICTOR = dict(slew_rate_est_rad_s=math.radians(1.5), slew_overhead_s=8.0, entry_settle_s=0.0)

CASE = Path(__file__).resolve().parents[1]/'validation'/'basilisk'/'cases'/'proposal_500km'/'adcs_request.json'


class fixed:
    def __init__(self, deg_z=0.0, deg_x=0.0):
        self.q = quat_from_rotvec(np.array([math.radians(deg_x), 0.0, math.radians(deg_z)]))

    def __call__(self, t):
        return self.q, np.zeros(3), np.zeros(3)


def quant(fid, score):
    return {'facility_id': fid, 'score': score, 'mode': 'quantification', 'stare_s': QUANT_STARE_S,
            'frame_interval_s': QUANT_FRAME_INTERVAL_S, 'frames': 3}


def inspect(fid, score):
    return {'facility_id': fid, 'score': score, 'mode': 'inspection', 'stare_s': INSPECT_STARE_S,
            'frame_interval_s': None, 'frames': INSPECT_FRAMES}


class ModeRuleTests(unittest.TestCase):
    def test_landfill_list_at_epoch(self):
        up = make_landfill_uplink(landfill_table(), 0.0)
        quant_ids = [u['facility_id'] for u in up if u['mode'] == 'quantification']
        self.assertEqual(['lf-busan-saenggok', 'lf-gwangju', 'lf-sudokwon'], quant_ids)   # 정밀이 목록 앞
        self.assertEqual(quant_ids, [u['facility_id'] for u in up[:3]])
        for u in up:
            q = u['mode'] == 'quantification'
            self.assertEqual((40.0, 3) if q else (1.0, 1), (u['stare_s'], u['frames']))

    def test_mode_changes_with_history(self):
        t = landfill_table()
        busan, daegu = t['lf-busan-saenggok'], t['lf-daegu-bangcheon']
        self.assertEqual('quantification', busan.mode(0.0)[0])
        busan.record_observation(1.0)                       # 우리 위성이 깨끗하게 봄 → 신속 관측으로
        self.assertEqual('inspection', busan.mode(2.0)[0])
        busan.notify_repair()                               # 수리 통보 → 정밀
        self.assertEqual(('quantification', 'repair_pending'), busan.mode(3.0))
        daegu.record_observation(1.0, detected_kg_h=300.0)  # 처음 발견 → 정밀
        self.assertEqual(('quantification', 'active_leak'), daegu.mode(2.0))
        self.assertEqual('inspection', daegu.mode(1.0+731)[0])   # 2년 넘게 다시 못 봄


class TierPlannerTests(unittest.TestCase):
    """Q(정밀, 점수 1)는 창 [1000, 1045]에서 40 s를 쓰면 1040 s에 닫히는 I1·I2(신속 관측, 점수 2씩)를 못 찍는다.
    점수 합만 보면 I1+I2(4)가 크지만, 팀 결정대로 정밀 Q를 먼저 고른다."""

    def setUp(self):
        wins = [{'facility_id': 'Q', 'start_s': 1000.0, 'end_s': 1045.0},
                {'facility_id': 'I1', 'start_s': 1000.0, 'end_s': 1040.0},
                {'facility_id': 'I2', 'start_s': 1000.0, 'end_s': 1040.0}]
        refs = {'Q': fixed(0), 'I1': fixed(5), 'I2': fixed(10)}
        self.up = [quant('Q', 1.0), inspect('I1', 2.0), inspect('I2', 2.0)]
        self.p = plan_pass(self.up, wins, refs, now_s=1000.0-720, soc_now=0.85, power=PowerPolicy(), fog=FogPolicy())
        self.chk = OnboardChecks(self.p, PowerPolicy(), CloudPolicy(), None)
        self.opt = PassOptimizer(None, self.chk, **OLD_PREDICTOR)
        self.state = types.SimpleNamespace(q=np.array([1.0, 0, 0, 0]))

    def test_targets_carry_mode(self):
        tg = {x['id']: x for x in self.p.targets}
        self.assertEqual((40.0, [40.0], 16.0), (tg['Q']['stare_s'], tg['Q']['stare_options'], tg['Q']['frame_interval_s']))
        self.assertEqual((1.0, None, 1), (tg['I1']['stare_s'], tg['I1']['frame_interval_s'], tg['I1']['frames']))

    def test_quantification_first(self):
        seq = self.opt(940.0, self.state, self.p.targets, [])
        self.assertEqual(['Q'], [x[0]['id'] for x in seq])
        self.assertEqual(40.0, seq[0][2])
        self.assertLessEqual(seq[0][1]+40.0, 1045.0)

    def test_inspections_fill_when_no_quantification_fits(self):
        self.opt.chk.cloud_fn = lambda f, t: 0.9 if f == 'Q' else 0.0          # Q가 구름이면
        seq = self.opt(940.0, self.state, self.p.targets, [])
        self.assertEqual({'I1', 'I2'}, {x[0]['id'] for x in seq})
        self.assertTrue(all(x[2] == 1.0 for x in seq))

    def test_battery_budget_counts_stare_length(self):
        p = self.chk.power
        avail = p.available_bus_wh(self.p.soc_at_decision)-self.chk.spent_wh(940.0, [])
        base = plan_energy_wh(self.p, p, 940.0, self.p.t_end)
        # 탑재체에 0.008 Wh만 남게: 신속 관측 1 s(0.0056 Wh)는 하나 되고 정밀 40 s(0.222 Wh)는 안 됨
        self.chk.power = dataclasses.replace(p, reserve_bus_wh=avail-base-0.008)
        ev = []
        seq = self.opt(940.0, self.state, self.p.targets, ev)
        ids = [x[0]['id'] for x in seq]
        self.assertNotIn('Q', ids)
        self.assertEqual(1, len(ids))                        # 0.008 Wh로는 신속 관측 하나만
        self.assertTrue(any(e['target'] == 'Q' and e['reason'] == 'battery' for e in ev))


class CountFirstTests(unittest.TestCase):
    """팀 결정 2026-11-17: 정밀 개수 → 정밀+신속 전체 점수 합 → 여유 → 회전각."""

    def run_opt(self, wins, refs, up):
        p = plan_pass(up, wins, refs, now_s=1000.0-720, soc_now=0.85, power=PowerPolicy(), fog=FogPolicy())
        opt = PassOptimizer(None, OnboardChecks(p, PowerPolicy(), CloudPolicy(), None), **OLD_PREDICTOR)
        seq = opt(940.0, types.SimpleNamespace(q=np.array([1.0, 0, 0, 0])), p.targets, [])
        return [x[0]['id'] for x in seq]

    def test_more_quantification_targets_first(self):
        # Q3(점수 10)는 Q1·Q2(점수 1씩)와 겹친다. 점수는 Q3가 크지만 정밀 2곳(Q1, Q2)을 고른다.
        w = [{'facility_id': 'Q1', 'start_s': 1000.0, 'end_s': 1045.0},
             {'facility_id': 'Q2', 'start_s': 1060.0, 'end_s': 1110.0},
             {'facility_id': 'Q3', 'start_s': 1030.0, 'end_s': 1075.0}]
        refs = {'Q1': fixed(0), 'Q2': fixed(5), 'Q3': fixed(10)}
        self.assertEqual(['Q1', 'Q2'], self.run_opt(w, refs, [quant('Q1', 1.0), quant('Q2', 1.0), quant('Q3', 10.0)]))

    def test_then_total_score(self):
        # 정밀 1곳은 같다. Qa(1) + 신속 I(5) = 6 > Qb(3) 혼자. I는 Qa 다음에만 들어간다(Qb는 30° 떨어짐).
        w = [{'facility_id': 'Qa', 'start_s': 1000.0, 'end_s': 1045.0},
             {'facility_id': 'I', 'start_s': 1050.0, 'end_s': 1060.0},
             {'facility_id': 'Qb', 'start_s': 1000.0, 'end_s': 1045.0}]
        refs = {'Qa': fixed(0), 'I': fixed(2), 'Qb': fixed(30)}
        self.assertEqual(['Qa', 'I'], self.run_opt(w, refs, [quant('Qa', 1.0), inspect('I', 5.0), quant('Qb', 3.0)]))


class FrameTimesTests(unittest.TestCase):
    """run_pass: 정밀은 0·16·32 s에 3장, 신속 관측은 응시 시작에 1장 (표적별 frame_interval_s·frames)."""

    @classmethod
    def setUpClass(cls):
        cls.config = Config.from_parameters(json.loads(CASE.read_text(encoding='utf-8'))['parameters'])

    def test_per_target_frames_and_report(self):
        targets = [{'id': 'q', 'priority': 2.0, 'window': (0.0, 300.0), 'reference': fixed(deg_x=8),
                    'stare_options': [40.0], 'frame_interval_s': 16.0, 'mode': 'quantification'},
                   {'id': 'i', 'priority': 1.0, 'window': (0.0, 300.0), 'reference': fixed(deg_z=8),
                    'stare_options': [1.0], 'frame_interval_s': None, 'frames': 1, 'mode': 'inspection'}]
        _, ev, _ = run_pass(self.config, targets, fixed(), 0.0, 300.0, stare_s=40.0, frame_interval_s=16.0,
                            max_slew_rate_deg_s=2.0, selection='priority_deadline', checks=SelectionChecks())
        obs = {e['target']: e for e in ev if e['event'] == 'observed'}
        self.assertEqual({'q', 'i'}, set(obs))
        q, i = obs['q'], obs['i']
        self.assertEqual(40.0, q['stare_s'])
        self.assertEqual([0.0, 16.0, 32.0], [round(x-q['stare_start'], 6) for x in q['frame_times']])
        self.assertEqual(1.0, i['stare_s'])
        self.assertEqual([0.0], [round(x-i['stare_start'], 6) for x in i['frame_times']])
        plan = types.SimpleNamespace(targets=targets, go=True, decisions=[], fog_on_s=None, fog_ready_s=None,
                                     t_end=300.0)
        rep = pass_report(plan, ev, pass_id='toy')
        modes = {o['facility_id']: (o['mode'], o['stare_s'], len(o['frame_times_s'])) for o in rep['observed']}
        self.assertEqual({'q': ('quantification', 40.0, 3), 'i': ('inspection', 1.0, 1)}, modes)

    def test_legacy_targets_keep_three_frames(self):
        targets = [{'id': 'x', 'priority': 1.0, 'window': (0.0, 200.0), 'reference': fixed(deg_x=8)}]
        _, ev, _ = run_pass(self.config, targets, fixed(), 0.0, 200.0, stare_s=10.0,
                            max_slew_rate_deg_s=2.0, selection='priority_deadline', checks=SelectionChecks())
        obs = next(e for e in ev if e['event'] == 'observed')
        self.assertEqual([0.0, 5.0, 10.0], [round(x-obs['stare_start'], 6) for x in obs['frame_times']])


if __name__ == '__main__':
    unittest.main()
