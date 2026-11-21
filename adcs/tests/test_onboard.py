"""위성 탑재 스케줄러 판단 규칙 단위 테스트 (시뮬레이션 없이 빠르게)."""
import math
import unittest

from src.onboard import (CloudPolicy, cloud_book_from_uplink, FogPolicy, GroundEntry, OnboardChecks, PowerPolicy,
                         make_uplink, pass_report, plan_pass, score, update_ground_table)

# 장난감 문제의 창 길이는 2026-11-16 회전 예측(1.5°/s + 8 s, 진입 안정화 0 s)에 맞춰 만든 것이라 그 값을 그대로 쓴다.
# (2026-11-17 기본값 1.85°/s + 8.7 s + 진입 7 s는 tests/test_slew_predictor.py에서 따로 확인)
OLD_PREDICTOR = dict(slew_rate_est_rad_s=math.radians(1.5), slew_overhead_s=8.0, entry_settle_s=0.0)

WINS = [{'facility_id': 'a', 'start_s': 1000.0, 'end_s': 1090.0}, {'facility_id': 'b', 'start_s': 1020.0, 'end_s': 1070.0}]
REFS = {'a': None, 'b': None}
UP = [{'facility_id': 'a', 'score': 3.0}, {'facility_id': 'b', 'score': 1.0}]


def plan(soc=0.85, now=1000.0-720, fog=None):
    return plan_pass(UP, WINS, REFS, now_s=now, soc_now=soc, power=PowerPolicy(), fog=fog or FogPolicy())


def extra(p, *, tg_id='a', stare=10.0, t=950.0, begin=1002.0, clouds=None, events=()):
    chk = OnboardChecks(p, PowerPolicy(), CloudPolicy(), (lambda f, _t: (clouds or {}).get(f)))
    tg = next(x for x in p.targets if x['id'] == tg_id)
    return chk.extra(t, None, tg, begin, stare, {}, list(events))


class GroundTests(unittest.TestCase):
    def test_score_grows_with_age_and_skips(self):
        e = GroundEntry('x', base_priority=2.0, last_observed_s=0.0)
        self.assertAlmostEqual(score(e, 0.0), 2.0)
        self.assertAlmostEqual(score(e, 86400.0), 2.4)              # 하루 지나면 x1.2
        e.consecutive_skips = 5
        self.assertAlmostEqual(score(e, 0.0), 2.0+0.5*3)             # 건너뜀 보너스는 3회까지만

    def test_update_resets_on_observation_and_counts_skips(self):
        t = {'a': GroundEntry('a', consecutive_skips=2), 'b': GroundEntry('b')}
        rep = {'observed': [{'facility_id': 'a', 'stare_end_s': 50.0}], 'not_observed': [{'facility_id': 'b', 'reason': 'cloud'}]}
        update_ground_table(t, rep, 60.0)
        self.assertEqual((t['a'].consecutive_skips, t['a'].last_observed_s), (0, 50.0))
        self.assertEqual((t['b'].consecutive_skips, t['b'].last_skip_reason), (1, 'cloud'))
        self.assertEqual([u['facility_id'] for u in make_uplink(t, 60.0)], ['b', 'a'])  # 건너뛴 b가 위로


class PrePassTests(unittest.TestCase):
    def test_fog_on_12_min_before_first_window(self):
        p = plan()
        self.assertAlmostEqual(p.fog_on_s, 1000.0-720)
        self.assertAlmostEqual(p.fog_ready_s, 1000.0-720+600)
        self.assertEqual([t['id'] for t in p.targets], ['a', 'b'])

    def test_late_uplink_turns_fog_on_now(self):
        p = plan(now=1000.0-180)
        self.assertAlmostEqual(p.fog_on_s, 820.0)
        self.assertGreater(p.fog_ready_s, 1000.0)

    def test_low_battery_skips_pass(self):
        self.assertTrue(plan(soc=0.85).go)
        self.assertFalse(plan(soc=0.40).go)

    def test_failed_fog(self):
        p = plan(fog=FogPolicy(failed=True))
        self.assertIsNone(p.fog_on_s)
        self.assertTrue(p.go)


class InPassTests(unittest.TestCase):
    def test_cloud_rejects(self):
        self.assertEqual(extra(plan(), clouds={'a': 0.8})[0], 'cloud')
        self.assertIsNone(extra(plan(), clouds={'a': 0.3})[0])
        self.assertIsNone(extra(plan(), clouds={})[0])                  # 모르면 찍으러 감

    def test_fog_not_ready_still_images_but_flags(self):
        p = plan(now=1000.0-180)                                        # FOG가 늦게 켜짐
        reason, d = extra(p)
        self.assertIsNone(reason); self.assertFalse(d['fog_ready'])
        self.assertTrue(extra(plan())[1]['fog_ready'])

    def test_battery_guard_in_pass(self):
        p = plan(soc=0.85)
        ok, d = extra(p)
        self.assertIsNone(ok); self.assertGreater(d['battery_margin_wh'], 0)
        p.soc_at_decision = 0.47                                        # 통과 중 SOC가 낮다고 측정되면
        self.assertEqual(extra(p)[0], 'battery')

    def test_report_lists_reasons(self):
        p = plan()
        ev = [{'event': 'select', 't': 900.0, 'target': 'a', 'stare_s': 10.0, 'fog_ready': True},
              {'event': 'observed', 't': 1017.0, 'target': 'a', 'stare_start': 1007.0, 'stare_end': 1017.0, 'stare_s': 10.0},
              {'event': 'skip', 't': 1017.0, 'target': 'b', 'reason': 'cloud'}]
        r = pass_report(p, ev, pass_id='t')
        self.assertFalse(r['observed'][0]['degraded_pointing'])
        self.assertEqual(r['not_observed'], [{'facility_id': 'b', 'reason': 'cloud', 'all_reasons': ['cloud']}])


if __name__ == '__main__':
    unittest.main()


class OptimizerTests(unittest.TestCase):
    """장난감 문제: 점수 높은 A를 먼저 찍으면 B, C를 놓치는 경우 최적 계획기는 B → C → (A 불가) 대신 점수 합이 큰 경로를 고른다."""

    def setUp(self):
        import math
        import types

        import numpy as np

        from src.dynamics import quat_from_rotvec
        from src.onboard import PassOptimizer

        def ref(deg):
            q = quat_from_rotvec(np.array([0.0, 0.0, math.radians(deg)]))
            return lambda t: (q, np.zeros(3), np.zeros(3))
        wins = [{'facility_id': 'A', 'start_s': 1000.0, 'end_s': 1030.0},     # 멀리 있음(90°), 창 짧음
                {'facility_id': 'B', 'start_s': 1000.0, 'end_s': 1060.0},
                {'facility_id': 'C', 'start_s': 1000.0, 'end_s': 1080.0}]
        refs = {'A': ref(90), 'B': ref(5), 'C': ref(10)}
        up = [{'facility_id': 'A', 'score': 3.0}, {'facility_id': 'B', 'score': 2.0}, {'facility_id': 'C', 'score': 2.0}]
        self.p = plan_pass(up, wins, refs, now_s=1000.0-720, soc_now=0.85, power=PowerPolicy(), fog=FogPolicy())
        chk = OnboardChecks(self.p, PowerPolicy(), CloudPolicy(), None)       # 휠·별추적기 확인 끔
        self.opt = PassOptimizer(None, chk, stare_s=10.0, **OLD_PREDICTOR)          # 장난감 문제는 10 s 응시 기준
        self.state = types.SimpleNamespace(q=np.array([1.0, 0, 0, 0]))

    def test_picks_max_score_sum(self):
        seq = self.opt(940.0, self.state, self.p.targets, [])
        ids = [x[0]['id'] for x in seq]
        self.assertEqual(set(ids), {'B', 'C'})                                # 2+2=4 > A 하나(3)
        for tg, begin, so in seq:
            self.assertLessEqual(begin+so, tg['window'][1])

    def test_cloud_excluded_and_logged(self):
        self.opt.chk.cloud_fn = lambda f, t: 0.9 if f == 'B' else 0.0
        ev = []
        seq = self.opt(940.0, self.state, self.p.targets, ev)
        self.assertNotIn('B', [x[0]['id'] for x in seq])
        self.assertTrue(any(e['target'] == 'B' and e['reason'] == 'cloud' for e in ev))


class UplinkCloudTests(unittest.TestCase):
    def test_uplink_carries_gk2a_cloud_and_expires_after_10_min(self):
        t = {'a': GroundEntry('a'), 'b': GroundEntry('b')}
        up = make_uplink(t, 0.0, clouds={'a': 0.8}, cloud_obs_s=1000.0)
        ua = next(u for u in up if u['facility_id'] == 'a'); ub = next(u for u in up if u['facility_id'] == 'b')
        self.assertEqual((ua['cloud_fraction'], ua['cloud_obs_s'], ua['cloud_source']), (0.8, 1000.0, 'GK2A'))
        self.assertIsNone(ub['cloud_fraction'])
        book = cloud_book_from_uplink(up)
        self.assertEqual(book.cloud_fn('a', 1599.0), 0.8)
        self.assertIsNone(book.cloud_fn('a', 1601.0))
        self.assertIsNone(book.cloud_fn('b', 1100.0))


class StareTimingTests(unittest.TestCase):
    def test_default_stare_40s_frames_every_15s(self):
        from src.onboard import FRAME_INTERVAL_S, STARE_S
        self.assertEqual((STARE_S, FRAME_INTERVAL_S), (40.0, 16.0))
        n = int(STARE_S/FRAME_INTERVAL_S+1e-9)+1
        self.assertEqual([i*FRAME_INTERVAL_S for i in range(n)], [0.0, 16.0, 32.0])
        self.assertEqual(8.0, STARE_S - 2*FRAME_INTERVAL_S)       # 여유 8 s
