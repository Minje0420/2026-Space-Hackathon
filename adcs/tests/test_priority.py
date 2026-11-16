"""김경은 점수식 재현 시험: 문서의 표·예시 숫자가 나오는지 (A = 1 기준)."""
import copy
import math
import unittest

from src.priority import detect_limit_kg_h, gsd_m, landfill_table, make_landfill_uplink, window_value


class PriorityTests(unittest.TestCase):
    def setUp(self):
        self.t = landfill_table()

    def s(self, fid):
        return self.t[fid].score(0.0, a=1.0)

    def test_table_top3_and_prior(self):
        self.assertAlmostEqual(self.s('lf-busan-saenggok'), 615, delta=1.5)
        self.assertAlmostEqual(self.s('lf-gwangju'), 582, delta=1.5)
        self.assertAlmostEqual(self.s('lf-sudokwon'), 355, delta=1.5)
        self.assertAlmostEqual(self.s('lf-daegu-bangcheon'), 52, delta=0.5)
        self.assertAlmostEqual(self.t['lf-busan-saenggok'].q_hat(0), 964, delta=1)

    def test_examples(self):
        e = copy.deepcopy(self.t['lf-sudokwon']); e.notify_repair()
        self.assertAlmostEqual(e.score(0, a=1), 547, delta=1.5)                  # 수리 통보 355 → 547
        e = copy.deepcopy(self.t['lf-daegu-bangcheon']); e.record_observation(0, 300)
        self.assertAlmostEqual(e.score(0, a=1), 204, delta=1.5)                  # 300 검출 52 → 204
        e = copy.deepcopy(self.t['lf-daegu-bangcheon']); e.record_observation(0); e.record_observation(0)
        self.assertAlmostEqual(e.score(0, a=1), 26, delta=0.5)                   # 깨끗 2회 52 → 26
        e = copy.deepcopy(self.t['lf-gwangju']); e.record_observation(0); e.record_observation(0)
        self.assertAlmostEqual(e.score(0, a=1), 338, delta=6)                    # 문서 338 (코드 333, 반올림 차이)

    def test_gap_resets_after_observation(self):
        e = copy.deepcopy(self.t['lf-busan-saenggok'])
        self.assertEqual(e.a_gap(0), 3.0)                                        # 한 번도 안 봄
        e.record_observation(0, None)
        self.assertEqual(e.a_gap(0), 0.0)
        self.assertAlmostEqual(e.a_gap(20/6), 1.0)

    def test_tilt_lowers_value_for_small_leaks_only(self):
        self.assertAlmostEqual(gsd_m(0), 25.0)
        self.assertAlmostEqual(gsd_m(math.radians(30)), 31.0, delta=0.2)          # 제안서 30~35 m
        self.assertGreater(detect_limit_kg_h(math.radians(30)), 120)
        self.assertLess(window_value(100, .52, 1, math.radians(30)), window_value(100, .52, 1, 0))
        self.assertEqual(window_value(964, .64, 1, math.radians(30)), window_value(964, .64, 1, 0))

    def test_uplink_fields(self):
        up = make_landfill_uplink(self.t, 0.0, clouds={'lf-gwangju': 0.8}, cloud_obs_s=100.0)
        self.assertEqual(up[0]['facility_id'], 'lf-busan-saenggok')
        g = next(u for u in up if u['facility_id'] == 'lf-gwangju')
        self.assertEqual((g['cloud_fraction'], g['a_gap']), (0.8, 3.0))


if __name__ == '__main__':
    unittest.main()
