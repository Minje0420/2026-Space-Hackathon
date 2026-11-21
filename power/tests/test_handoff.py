"""Scheduling -> power handoff (2026-11-16): panel geometry, SOC, daily balance, pass loads."""
import copy
import importlib.util
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/"tests"))
from src.handoff import best_drive_angle, incidence, normal, read_timeline, simulate
from src.model import simulate as power_simulate
from src.segments import tracking_w, worst_day
from test_model import physical_request

_spec = importlib.util.spec_from_file_location("handoff_analysis", ROOT/"scripts/handoff_analysis.py")
ha = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ha)
DATA = ROOT/"examples/handoff_20261116"
PROFILE = json.loads((ROOT/"config/segment_profile_20261116.json").read_text(encoding="utf-8"))


def row(mode, sun, load=20.0, t=0.0):
    return {"t_s": t, "mode": mode, "target": "", "base_w": load, "fog_w": 0, "cooling_w": 0, "payload_w": 0,
            "wheel_w": 0, "total_w": load, "sun": sun}


class GeometryTests(unittest.TestCase):
    def test_drive_axis_conventions(self):
        self.assertAlmostEqual(1.0, incidence(row("slew", (0, 0, -1)), None, True, 0, "tracking")[0])
        self.assertAlmostEqual(1.0, incidence(row("slew", (1, 0, 0)), None, True, 0, "tracking")[0])
        # Sun along the drive axis: a 1-axis drive cannot face it
        self.assertAlmostEqual(0.0, incidence(row("slew", (0, 1, 0)), None, True, 0, "tracking")[0])
        s = (0.0, 0.8, -0.6)
        self.assertAlmostEqual(0.6, incidence(row("slew", s), None, True, 0, "tracking")[0])
        phi = best_drive_angle((1, 0, 0))
        self.assertAlmostEqual(1.0, sum(a*b for a, b in zip(normal(phi), (1, 0, 0))))
        # frozen at -Z, Sun moved to +X: 0
        self.assertAlmostEqual(0.0, incidence(row("stare", (1, 0, 0)), 0.0, True, 0, "frozen_during_stare")[0])

    def test_standby_yaw_rule(self):
        self.assertEqual(1.0, incidence(row("standby", None), None, True, 50, "tracking")[0])
        self.assertAlmostEqual(math.cos(math.radians(15)),
                               incidence(row("standby", None), None, False, 15, "tracking")[0])
        self.assertAlmostEqual(85.8, tracking_w(PROFILE, 30.0))
        self.assertAlmostEqual(85.8*math.cos(math.radians(15)), tracking_w(PROFILE, 15.0))

    def test_soc_and_current(self):
        rows = [row("stare", (0, 1, 0), load=56.0, t=t) for t in range(3600)]      # 56 W, no generation
        out, _ = simulate(rows, soc0=0.85, sunlit=lambda t: True)
        self.assertAlmostEqual(56/0.9/28, out["max_discharge_a"])
        self.assertAlmostEqual(0.85 - 56/0.9/120, out["end_soc"], places=6)
        out, _ = simulate(rows, soc0=0.31)
        self.assertGreater(out["shortfall_wh"], 0)
        with self.assertRaises(ValueError):
            simulate(rows, policy="spin")


class HandoffDataTests(unittest.TestCase):
    def test_six_passes(self):
        res, traces = ha.analyse(DATA)
        self.assertEqual(6, len(res["passes"]))
        for p in res["passes"]:
            f = p["frozen_during_stare@0.85"]
            self.assertTrue(-56 < p["beta_deg"] < -36)                      # sat-B, Nov 16-21
            self.assertTrue(0.45 < f["sim_incidence_mean"] < 0.65)          # Sun near the drive axis
            self.assertLess(f["generated_wh"], f["ideal_wh"])
            self.assertGreater(f["end_soc"], 0.85)                          # still charging overall
            self.assertLess(f["max_discharge_a"], 2.0)
            self.assertAlmostEqual(f["generated_wh"], p["tracking@0.85"]["generated_wh"], delta=0.05)
            self.assertEqual(0.0, p["frozen_during_stare@0.47"]["shortfall_wh"])
        # load energy equals the handoff summary
        summary = json.loads((DATA/"summary.json").read_text(encoding="utf-8"))
        first = summary["passes"][0]
        self.assertAlmostEqual(first["energy_total_wh"], res["passes"][0]["frozen_during_stare@0.85"]["load_wh"], delta=0.02)

    def test_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            ha.main(["--output", str(Path(tmp)/"h")])
            self.assertTrue((Path(tmp)/"h"/"summary.md").exists())
            self.assertEqual(6, len(list((Path(tmp)/"h").glob("soc_*.csv"))))

    def test_read_rejects_missing_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"x.csv"
            p.write_text("t_s,mode\n0,standby\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_timeline(p)


class DailyBalanceTests(unittest.TestCase):
    def test_new_profile(self):
        s0, _ = worst_day(PROFILE, 0.0)
        self.assertAlmostEqual(0.794, s0["min_soc"], delta=0.002)     # ADCS 8.9 W continuous (2026-11-17; was 0.799 with 8 W)
        self.assertEqual(0.0, s0["shortfall_wh"])
        s63, _ = worst_day(PROFILE, 63.4)
        self.assertAlmostEqual(0.859, s63["min_soc"], delta=0.002)
        three = copy.deepcopy(PROFILE)
        three["worst_day"]["day_passes"] = [{"orbit": k, "mode": "onboard"} for k in (1, 2, 3)]
        s3, _ = worst_day(three, 0.0)
        self.assertGreater(s3["consumed_wh"], s0["consumed_wh"])
        self.assertEqual(0.0, s3["shortfall_wh"])

    def test_pass_must_fit(self):
        bad = copy.deepcopy(PROFILE)
        bad["events"]["fog_lead_s"] = 4000
        with self.assertRaises(ValueError):
            worst_day(bad, 0.0)


class PassLoadTests(unittest.TestCase):
    def test_fog_and_cooling_integrals(self):
        # Realistic schedule: one 80 s + three 5 s stares per sunlit orbit (scripts/component_spec_check.py).
        spec = importlib.util.spec_from_file_location("component_spec_check", ROOT/"scripts/component_spec_check.py")
        csc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(csc)
        from test_feedback import pass_load_wh
        request, inputs = csc.build_case()
        loads = [{"name": "FOG", "power_w": 7.0, "lead_s": 720.0}, {"name": "cooling", "power_w": 12.0, "lead_s": 300.0}]
        on, off = copy.deepcopy(request), copy.deepcopy(request)
        on["parameters"].update(pass_auxiliary_loads=loads, pass_gap_s=1200.0)
        off["parameters"]["pass_auxiliary_loads"] = []
        with_loads, without = power_simulate(on, inputs), power_simulate(off, inputs)
        sat = next(iter(with_loads["diagnostics"]))
        extra = with_loads["diagnostics"][sat]["auxiliary_wh"] - without["diagnostics"][sat]["auxiliary_wh"]
        expected = pass_load_wh(on["parameters"], inputs["observation_schedule"], sat, request["mission"]["duration_s"])
        self.assertAlmostEqual(expected, extra, places=6)
        self.assertGreater(extra, 10*(7*720 + 12*300)/3600)              # about one pass per sunlit orbit
        self.assertIn("Pass loads", json.dumps(with_loads, ensure_ascii=False))

    def test_bad_pass_load(self):
        request, inputs = physical_request(3600)
        request["parameters"]["pass_auxiliary_loads"] = [{"name": "FOG", "power_w": 7.0}]
        with self.assertRaises(Exception):
            power_simulate(request, inputs)


if __name__ == "__main__":
    unittest.main()
