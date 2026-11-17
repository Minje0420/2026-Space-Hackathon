"""Power with two stare lengths (team decision 2026-11-16 afternoon): 40 s quantification, 1 s one-photo inspection."""
import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.segments import event_loads, onboard_imaging_w, worst_day

PROFILE = json.loads((ROOT/"config/segment_profile_20261116.json").read_text(encoding="utf-8"))


class OnboardImagingTests(unittest.TestCase):
    def test_profile_uses_mixed_pass(self):
        e = PROFILE["events"]
        self.assertEqual([40.0, 1.0, 1.0, 1.0], e["onboard_pass_stares_s"])
        self.assertEqual(40.0, e["quantification_s"])
        # segment table (4): 4 rapid observations x (21.5 s slew + 2 s settle + 1 s stare)
        self.assertAlmostEqual(4*(21.5 + 2 + 1), e["inspection_s"])
        # (20 W x 43 s + 0.02 Wh x 4 x 3600) / 310 s = 3.70 W
        self.assertAlmostEqual((20*43 + 0.02*4*3600)/310, onboard_imaging_w(PROFILE), places=9)
        self.assertAlmostEqual(onboard_imaging_w(PROFILE), event_loads(PROFILE)["onboard_imaging"])

    def test_longer_stares_cost_more(self):
        only_inspection = copy.deepcopy(PROFILE)
        only_inspection["events"]["onboard_pass_stares_s"] = [1.0, 1.0, 1.0, 1.0]
        two_quant = copy.deepcopy(PROFILE)
        two_quant["events"]["onboard_pass_stares_s"] = [40.0, 40.0]
        self.assertLess(onboard_imaging_w(only_inspection), onboard_imaging_w(PROFILE))
        self.assertLess(onboard_imaging_w(PROFILE), onboard_imaging_w(two_quant))

    def test_fallback_and_validation(self):
        old = copy.deepcopy(PROFILE)
        del old["events"]["onboard_pass_stares_s"]
        self.assertEqual(PROFILE["loads_w"]["onboard_imaging_avg"], onboard_imaging_w(old))
        bad = copy.deepcopy(PROFILE)
        bad["events"]["onboard_pass_stares_s"] = [40.0, -10.0]
        with self.assertRaises(ValueError):
            onboard_imaging_w(bad)
        long = copy.deepcopy(PROFILE)
        long["events"]["onboard_pass_stares_s"] = [200.0, 200.0]
        with self.assertRaises(ValueError):
            onboard_imaging_w(long)


class WorstDayTests(unittest.TestCase):
    def test_no_shortfall_and_night_sets_minimum(self):
        for beta in PROFILE["orbit"]["beta_cases_deg"]:
            stats, _ = worst_day(PROFILE, beta)
            self.assertEqual(0.0, stats["shortfall_wh"], beta)
            self.assertGreater(stats["min_soc"], 0.79, beta)
        old = copy.deepcopy(PROFILE)
        del old["events"]["onboard_pass_stares_s"]
        new0, _ = worst_day(PROFILE, 0.0)
        old0, _ = worst_day(old, 0.0)
        self.assertAlmostEqual(old0["min_soc"], new0["min_soc"], places=3)     # eclipse sets the minimum
        # 1 s inspections: the imaging window costs a little less than the 10 s handoff passes
        self.assertLess(new0["consumed_wh"], old0["consumed_wh"])
        self.assertLess(old0["consumed_wh"] - new0["consumed_wh"], 1.0)        # under 1 Wh a day


if __name__ == "__main__":
    unittest.main()
