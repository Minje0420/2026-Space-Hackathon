"""Power by segment: the code must reproduce the team hand calculation (2026-11-15)."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.segments import (generation_w, safe_mode, safe_mode_break_even_deg, segment_table, separation,
                          stare_w, tracking_w, worst_day)

CFG = json.loads((ROOT/"config/segment_profile.json").read_text(encoding="utf-8"))


def row(table, key):
    return next(r for r in table["rows"] if r["segment"] == key)


class CommonValueTests(unittest.TestCase):
    def test_generation_chain(self):
        self.assertAlmostEqual(69.2, generation_w(CFG), delta=0.05)
        self.assertAlmostEqual(68.9, tracking_w(CFG), delta=0.05)
        self.assertAlmostEqual(59.9, stare_w(CFG, 0), delta=0.05)
        self.assertAlmostEqual(26.8, stare_w(CFG, 63.4), delta=0.05)

    def test_eclipse_length(self):
        t = segment_table(CFG, 0)
        self.assertAlmostEqual(94.6, t["period_s"]/60, delta=0.05)
        self.assertAlmostEqual(35.8, t["eclipse_s"]/60, delta=0.05)
        self.assertAlmostEqual(58.9, t["sunlit_s"]/60, delta=0.05)


class SegmentTests(unittest.TestCase):
    def test_beta0_rows_match_hand_calc(self):
        t = segment_table(CFG, 0)
        expected = {  # segment: (load W, net W, battery Wh)
            "1": (18, 50.9, 44.9), "2": (22, -22, -14.6), "3": (34, 34.9, 2.62), "4": (44.4, 15.5, 0.41),
            "5": (52.6, 7.3, 0.22), "6": (39, 20.9, 0.42), "7": (42, 26.9, 1.61), "8": (46, -46, -6.81),
            "9": (20, 48.9, 14.7), "9e": (24, -24, -8.9)}
        for key, (load, net, wh) in expected.items():
            r = row(t, key)
            self.assertAlmostEqual(load, r["load_w"], delta=0.06, msg=key)
            self.assertAlmostEqual(net, r["net_w"], delta=0.06, msg=key)
            self.assertAlmostEqual(wh, r["battery_wh"], delta=0.1, msg=key)   # hand calc rounds mid-way

    def test_night_lowest_point_and_current(self):
        t = segment_table(CFG, 0)
        self.assertAlmostEqual(-0.151, row(t, "8+2")["soc_change"], delta=0.001)
        self.assertAlmostEqual(0.799, row(t, "8+2")["soc_after_from_full"], delta=0.001)
        self.assertAlmostEqual(1.83, row(t, "8")["discharge_current_a"], delta=0.01)
        self.assertAlmostEqual(0.43, row(t, "8")["c_rate"], delta=0.01)

    def test_high_beta_stare_rows_discharge(self):
        t = segment_table(CFG, 63.4)
        self.assertAlmostEqual(-0.57, row(t, "4")["battery_wh"], delta=0.02)
        self.assertAlmostEqual(-25.8, row(t, "5")["net_w"], delta=0.06)
        self.assertAlmostEqual(-0.30, row(t, "6")["battery_wh"], delta=0.02)


class SpecialModeTests(unittest.TestCase):
    def test_safe_mode(self):
        s = safe_mode(CFG)
        self.assertAlmostEqual(46.9, s["sunlit_wh"], delta=0.1)
        self.assertAlmostEqual(-12.6, s["eclipse_wh"], delta=0.1)
        self.assertAlmostEqual(0.286, s["net_soc_per_orbit"], delta=0.002)
        # Hand calc wrote 3.4 h; 2.27 orbits x 94.6 min is 3.6 h.
        self.assertAlmostEqual(3.6, s["recovery_hours"], delta=0.05)
        self.assertAlmostEqual(65.0, safe_mode_break_even_deg(CFG), delta=0.1)
        self.assertGreater(safe_mode(CFG, 0, 60)["recovery_hours"], 22.5)   # 26 h, hand calc wrote 22.5 h

    def test_separation(self):
        self.assertAlmostEqual(3.4, separation(CFG)["hours"], delta=0.05)
        self.assertAlmostEqual(10.4, separation(CFG, 10.8)["hours"], delta=0.1)


class WorstDayTests(unittest.TestCase):
    def test_beta0_and_beta63(self):
        s0, _ = worst_day(CFG, 0)
        self.assertAlmostEqual(0.799, s0["min_soc"], delta=0.002)
        self.assertEqual(0.0, s0["shortfall_wh"])
        self.assertAlmostEqual(484, s0["consumed_wh"], delta=2)
        self.assertAlmostEqual(20.2, s0["mean_load_w"], delta=0.1)
        self.assertAlmostEqual(52.6, s0["peak_load_w"], delta=0.1)
        s63, _ = worst_day(CFG, 63.4)
        self.assertAlmostEqual(0.861, s63["min_soc"], delta=0.002)
        self.assertAlmostEqual(465, s63["consumed_wh"], delta=2)
        self.assertAlmostEqual(1346, s63["available_wh"], delta=5)

    def test_shortfall_is_detected(self):
        weak = copy.deepcopy(CFG)
        weak["battery"]["capacity_wh"] = 20.0
        stats, _ = worst_day(weak, 0)
        self.assertGreater(stats["shortfall_wh"], 0)
        self.assertAlmostEqual(0.30, stats["min_soc"], delta=1e-9)

    def test_pass_must_fit_in_sunlight(self):
        bad = copy.deepcopy(CFG)
        bad["events"]["downlink_day_s"] = 7000
        with self.assertRaises(ValueError):
            worst_day(bad, 0)


class ScriptTests(unittest.TestCase):
    def test_script_writes_outputs(self):
        sys.path.insert(0, str(ROOT/"scripts"))
        import segment_analysis
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"seg"
            segment_analysis.main(["--output", str(out)])
            for name in ("segment_table.csv", "worst_day_beta0.csv", "segments.json", "summary.md"):
                self.assertTrue((out/name).exists(), name)
            self.assertIn("79.9%", (out/"summary.md").read_text(encoding="utf-8"))
            with self.assertRaises(SystemExit):
                segment_analysis.main(["--output", str(out)])


if __name__ == "__main__":
    unittest.main()
