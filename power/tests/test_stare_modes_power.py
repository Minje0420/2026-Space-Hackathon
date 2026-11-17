"""Power with two stare lengths (team decision 2026-11-16 afternoon): 40 s quantification, 1 s one-photo inspection."""
import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.segments import (event_loads, onboard_imaging_w, route_energy_wh, route_stares, route_table,
                          routes_from_landfill_ops, worst_day)

PROFILE = json.loads((ROOT/"config/segment_profile_20261116.json").read_text(encoding="utf-8"))


def assumed_only(cfg):
    """the profile without the flown routes -> falls back to the assumed 40 + 1 + 1 + 1 s pass"""
    c = copy.deepcopy(cfg)
    del c["events"]["onboard_pass_routes"]
    return c


class OnboardImagingTests(unittest.TestCase):
    def test_profile_uses_mixed_pass(self):
        e = PROFILE["events"]
        self.assertEqual([40.0, 1.0, 1.0, 1.0], e["onboard_pass_stares_s"])
        self.assertEqual(40.0, e["quantification_s"])
        # segment table (4): 4 rapid observations x (21.5 s slew + 2 s settle + 1 s stare)
        self.assertAlmostEqual(4*(21.5 + 2 + 1), e["inspection_s"])
        # assumed pass (no route list): (20 W x 43 s + 0.02 Wh x 4 x 3600) / 310 s = 3.70 W
        self.assertAlmostEqual((20*43 + 0.02*4*3600)/310, onboard_imaging_w(assumed_only(PROFILE)), places=9)
        # flown routes (2026-11-17): the worst one is two quantifications (80 s) -> 5.63 W
        self.assertEqual([40.0, 40.0], route_stares(PROFILE))
        self.assertAlmostEqual((20*80 + 0.02*2*3600)/310, onboard_imaging_w(PROFILE), places=9)
        self.assertAlmostEqual(onboard_imaging_w(PROFILE), event_loads(PROFILE)["onboard_imaging"])

    def test_longer_stares_cost_more(self):
        only_inspection = assumed_only(PROFILE)
        only_inspection["events"]["onboard_pass_stares_s"] = [1.0, 1.0, 1.0, 1.0]
        two_quant = assumed_only(PROFILE)
        two_quant["events"]["onboard_pass_stares_s"] = [40.0, 40.0]
        self.assertLess(onboard_imaging_w(only_inspection), onboard_imaging_w(assumed_only(PROFILE)))
        self.assertLess(onboard_imaging_w(assumed_only(PROFILE)), onboard_imaging_w(two_quant))

    def test_fallback_and_validation(self):
        old = assumed_only(PROFILE)
        del old["events"]["onboard_pass_stares_s"]
        self.assertEqual(PROFILE["loads_w"]["onboard_imaging_avg"], onboard_imaging_w(old))
        bad = assumed_only(PROFILE)
        bad["events"]["onboard_pass_stares_s"] = [40.0, -10.0]
        with self.assertRaises(ValueError):
            onboard_imaging_w(bad)
        long = assumed_only(PROFILE)
        long["events"]["onboard_pass_stares_s"] = [200.0, 200.0]
        with self.assertRaises(ValueError):
            onboard_imaging_w(long)


class WorstDayTests(unittest.TestCase):
    def test_no_shortfall_and_night_sets_minimum(self):
        for beta in PROFILE["orbit"]["beta_cases_deg"]:
            stats, _ = worst_day(PROFILE, beta)
            self.assertEqual(0.0, stats["shortfall_wh"], beta)
            self.assertGreater(stats["min_soc"], 0.79, beta)
        old = assumed_only(PROFILE)
        del old["events"]["onboard_pass_stares_s"]
        new0, _ = worst_day(PROFILE, 0.0)
        old0, _ = worst_day(old, 0.0)
        assumed0, _ = worst_day(assumed_only(PROFILE), 0.0)
        self.assertAlmostEqual(old0["min_soc"], new0["min_soc"], places=3)     # eclipse sets the minimum
        # 1 s inspections (assumed pass) cost a little less than the 10 s handoff passes,
        # the worst flown route (two 40 s quantifications) a little more; all within 1 Wh a day
        self.assertLess(assumed0["consumed_wh"], old0["consumed_wh"])
        self.assertLess(old0["consumed_wh"], new0["consumed_wh"])
        self.assertLess(new0["consumed_wh"] - assumed0["consumed_wh"], 1.0)


class RouteTests(unittest.TestCase):
    """2026-11-17: power follows the routes the on-board planner actually flies."""

    def test_flown_routes_listed(self):
        rows = {r["name"]: r for r in route_table(PROFILE)}
        self.assertEqual(6, len(rows))
        self.assertEqual((2, 0), (rows["pass01"]["quantification"], rows["pass01"]["inspection"]))
        self.assertEqual((1, 5), (rows["pass03"]["quantification"], rows["pass03"]["inspection"]))
        self.assertAlmostEqual(20*45/3600 + 0.02*6, rows["pass04"]["energy_wh"], places=12)
        self.assertEqual(max(r["energy_wh"] for r in rows.values()), route_energy_wh(PROFILE, route_stares(PROFILE)))

    def test_named_route_in_day_pass(self):
        one = copy.deepcopy(PROFILE)
        one["worst_day"]["day_passes"][0]["route"] = "pass06"
        light, _ = worst_day(one, 0.0)
        heavy, _ = worst_day(PROFILE, 0.0)
        diff = route_energy_wh(PROFILE, [40.0, 40.0]) - route_energy_wh(PROFILE, [1.0, 40.0])
        self.assertAlmostEqual(diff, heavy["consumed_wh"] - light["consumed_wh"], delta=0.02)
        one["worst_day"]["day_passes"][0]["route"] = "nope"
        with self.assertRaises(ValueError):
            worst_day(one, 0.0)

    def test_routes_from_landfill_ops_summary(self):
        summary = {"chain": [
            {"observed": [{"facility_id": "b", "stare_s": 1.0, "stare_start_s": 20.0, "mode": "inspection"},
                          {"facility_id": "a", "stare_s": 40.0, "stare_start_s": 5.0, "mode": "quantification"}]},
            {"observed": []}]}
        routes = routes_from_landfill_ops(summary)
        self.assertEqual([{"name": "pass01", "stares_s": [40.0, 1.0], "targets": ["a", "b"],
                           "modes": ["quantification", "inspection"]}], routes)
        with self.assertRaises(ValueError):
            routes_from_landfill_ops({"chain": [{"observed": []}]})


if __name__ == "__main__":
    unittest.main()
