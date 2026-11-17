"""후보 루트 기록 (발표·검증용, 2026-11-17). 실제 운영에서는 끄는 기능이라
(1) 기본값은 꺼져 있고 (2) 켜도 고르는 루트가 같아야 한다. 궤도 계산(erfa) 없이 도는 장난감 문제로 시험한다.
"""
import math
import random
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np

from src.dynamics import quat_from_rotvec
from src.onboard import CloudPolicy, FogPolicy, OnboardChecks, PassOptimizer, PowerPolicy, plan_pass
from src.priority import INSPECT_FRAMES, INSPECT_STARE_S, QUANT_FRAME_INTERVAL_S, QUANT_STARE_S
from src.route_records import route_rows, to_markdown, write_records

# 장난감 문제의 창 길이는 2026-11-16 회전 예측(1.5°/s + 8 s, 진입 안정화 0 s)에 맞춰 만든 것이라 그 값을 그대로 쓴다.
# (2026-11-17 기본값 1.85°/s + 8.7 s + 진입 7 s는 tests/test_slew_predictor.py에서 따로 확인)
OLD_PREDICTOR = dict(slew_rate_est_rad_s=math.radians(1.5), slew_overhead_s=8.0, entry_settle_s=0.0)

STATE = types.SimpleNamespace(q=np.array([1.0, 0, 0, 0]))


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


def make(wins, refs, up, record_top=0, cloud_fn=None):
    p = plan_pass(up, wins, refs, now_s=1000.0-720, soc_now=0.85, power=PowerPolicy(), fog=FogPolicy())
    return p, PassOptimizer(None, OnboardChecks(p, PowerPolicy(), CloudPolicy(), cloud_fn), record_top=record_top, **OLD_PREDICTOR)


def ids(seq):
    return [x[0]['id'] for x in seq]


def tier_problem():
    """test_stare_modes와 같은 문제: 정밀 Q(1점)를 40 s 찍으면 신속 I1·I2(2점씩)는 창이 닫힌다."""
    wins = [{'facility_id': 'Q', 'start_s': 1000.0, 'end_s': 1045.0},
            {'facility_id': 'I1', 'start_s': 1000.0, 'end_s': 1040.0},
            {'facility_id': 'I2', 'start_s': 1000.0, 'end_s': 1040.0}]
    refs = {'Q': fixed(0), 'I1': fixed(5), 'I2': fixed(10)}
    return wins, refs, [quant('Q', 1.0), inspect('I1', 2.0), inspect('I2', 2.0)]


class OffByDefaultTests(unittest.TestCase):
    def test_no_records_by_default(self):
        p, opt = make(*tier_problem())
        seq = opt(940.0, STATE, p.targets, [])
        self.assertEqual(['Q'], ids(seq))
        self.assertEqual(0, opt.record_top)
        self.assertEqual([], opt.records)


class RecordTests(unittest.TestCase):
    def setUp(self):
        self.p, self.opt = make(*tier_problem(), record_top=10)
        self.seq = self.opt(940.0, STATE, self.p.targets, [])
        self.rec = self.opt.records[-1]

    def test_chosen_is_same_and_first(self):
        self.assertEqual(['Q'], ids(self.seq))
        self.assertEqual(['Q'], self.rec['chosen'])
        top = self.rec['top_routes'][0]
        self.assertTrue(top['chosen'])
        self.assertEqual((['Q'], 1, None), (top['route'], top['rank'], top['lost_at']))
        self.assertEqual(1, sum(r['chosen'] for r in self.rec['top_routes']))

    def test_loser_lost_at_count_tier(self):
        # I1+I2는 점수 합(4)이 더 크지만 정밀 개수 0 → 1단계에서 짐
        r = next(r for r in self.rec['top_routes'] if set(r['route']) == {'I1', 'I2'})
        self.assertEqual((1, '정밀 개수', 0), (r['lost_at_tier'], r['lost_at'], r['n_quantification']))
        self.assertEqual(4.0, r['total_value'])
        self.assertEqual(['inspection', 'inspection'], [l['mode'] for l in r['legs']])

    def test_rejected_routes_have_reasons(self):
        # Q(40 s)를 찍고 나면 I1·I2 창이 닫힘, I를 먼저 찍고 Q로 가면 Q 40 s가 창에 안 들어감
        rj = self.rec['rejected_by_reason']['no time left in window']
        self.assertGreater(rj['count'], 0)
        self.assertIn(['Q', 'I1'], rj['examples']+[['Q', 'I1']])
        self.assertEqual(self.rec['n_rejected_routes'], sum(r['count'] for r in self.rec['rejected_by_reason'].values()))

    def test_leg_times(self):
        leg = self.rec['top_routes'][0]['legs'][0]
        self.assertEqual(('Q', 'quantification', 40.0), (leg['target'], leg['mode'], leg['stare_s']))
        self.assertAlmostEqual(leg['stare_end_s']-leg['stare_start_s'], 40.0, places=6)
        self.assertLessEqual(leg['stare_end_s'], 1045.0)

    def test_top_limit_keeps_chosen(self):
        p, opt = make(*tier_problem(), record_top=1)
        opt(940.0, STATE, p.targets, [])
        top = opt.records[-1]['top_routes']
        self.assertEqual(1, len(top))
        self.assertTrue(top[0]['chosen'])

    def test_cloud_excluded(self):
        p, opt = make(*tier_problem(), record_top=10, cloud_fn=lambda f, t: 0.9 if f == 'Q' else 0.0)
        seq = opt(940.0, STATE, p.targets, [])
        rec = opt.records[-1]
        self.assertEqual({'I1', 'I2'}, set(ids(seq)))
        self.assertEqual([{'target': 'Q', 'reason': 'cloud', 'cloud_fraction': 0.9}], rec['excluded_targets'])
        self.assertNotIn('Q', {x for r in rec['top_routes'] for x in r['route']})

    def test_total_score_tier(self):
        # test_stare_modes의 '전체 점수 합' 문제: 정밀 1곳은 같고 Qa(1)+I(5) > Qb(3) → Qb 혼자는 2단계에서 짐
        w = [{'facility_id': 'Qa', 'start_s': 1000.0, 'end_s': 1045.0},
             {'facility_id': 'I', 'start_s': 1050.0, 'end_s': 1060.0},
             {'facility_id': 'Qb', 'start_s': 1000.0, 'end_s': 1045.0}]
        refs = {'Qa': fixed(0), 'I': fixed(2), 'Qb': fixed(30)}
        p, opt = make(w, refs, [quant('Qa', 1.0), inspect('I', 5.0), quant('Qb', 3.0)], record_top=10)
        self.assertEqual(['Qa', 'I'], ids(opt(940.0, STATE, p.targets, [])))
        by = {tuple(r['route']): r for r in opt.records[-1]['top_routes']}
        self.assertTrue(by[('Qa', 'I')]['chosen'])
        self.assertEqual((2, '점수 합'), (by[('Qb',)]['lost_at_tier'], by[('Qb',)]['lost_at']))
        self.assertEqual(1, by[('I',)]['lost_at_tier'])

    def test_markdown_and_files(self):
        names = {'Q': '부산', 'I1': '대구', 'I2': '경주'}
        md = to_markdown(self.rec, names)
        self.assertIn('| 1 | 부산(정밀) | 선택 |', md)
        self.assertIn('1단계(정밀 개수)에서 짐', md)
        self.assertIn('관측창 시간 부족', md)
        self.assertEqual(len(self.rec['top_routes']), len(route_rows(self.rec, names)))
        with tempfile.TemporaryDirectory() as d:
            js, mdp = write_records(self.opt.records, Path(d)/'pass01', names=names)
            self.assertTrue(js.exists() and mdp.exists())
            self.assertIn('실제 운영에서는 쓰지 않음', mdp.read_text(encoding='utf-8'))


class SameChoiceTests(unittest.TestCase):
    """기록을 켜면 가지치기를 끄고 모든 루트를 계산한다. 무작위 문제 60개에서 고르는 루트가 같아야 한다."""

    def test_random_problems(self):
        rng = random.Random(20261117)
        n_routes = []
        for case in range(60):
            n = rng.randint(3, 6)
            wins, refs, up = [], {}, []
            for i in range(n):
                fid = f'T{i}'
                a = 1000.0+rng.uniform(0, 80)
                wins.append({'facility_id': fid, 'start_s': a, 'end_s': a+rng.uniform(15, 90)})
                refs[fid] = fixed(deg_z=rng.uniform(-35, 35), deg_x=rng.uniform(-20, 20))
                up.append((quant if rng.random() < 0.35 else inspect)(fid, round(rng.uniform(0.5, 10), 3)))
            p, off = make(wins, refs, up)
            _, on = make(wins, refs, up, record_top=5)
            a = ids(off(940.0, STATE, p.targets, []))
            b = ids(on(940.0, STATE, p.targets, []))
            self.assertEqual(a, b, f'case {case}')
            rec = on.records[-1]
            self.assertEqual(a, rec['chosen'])
            if a:
                self.assertEqual(1, sum(r['chosen'] for r in rec['top_routes']))
                self.assertTrue(all(r['lost_at_tier'] is not None for r in rec['top_routes'] if not r['chosen']))
            n_routes.append(rec['n_feasible_routes'])
        self.assertGreater(max(n_routes), 5)        # 루트가 여러 개인 문제가 실제로 섞여 있음


if __name__ == '__main__':
    unittest.main()
