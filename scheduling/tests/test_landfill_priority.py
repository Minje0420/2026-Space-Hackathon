"""Team decision 2026-11-16: expected-detectable-emission score and the landfill target table."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import json
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.errors import InterfaceError
from src import priority as edm
from src.audit import audit_schedule
from src.model import run_model

_spec = importlib.util.spec_from_file_location("sched_test_model", Path(__file__).with_name("test_model.py"))
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)
make_case, selected = _helpers.make_case, _helpers.selected

_spec2 = importlib.util.spec_from_file_location("landfill_targets", ROOT/"scripts/landfill_targets.py")
lt = importlib.util.module_from_spec(_spec2)
_spec2.loader.exec_module(lt)
DAY = 86400.0


def by_id(rows):
    return {r["facility_id"]: r for r in rows}


class DocumentNumbersTests(unittest.TestCase):
    """The team document's table (A = 1) and scenarios must come out of the code."""

    def setUp(self):
        self.table = lt.build()

    def test_ranking_matches_document(self):
        r = by_id(lt.ranking(self.table))
        self.assertAlmostEqual(614.7, r["lf-busan-saenggok"]["score_A1_kg_h"], delta=0.1)
        self.assertAlmostEqual(582.4, r["lf-gwangju"]["score_A1_kg_h"], delta=0.1)
        self.assertAlmostEqual(354.9, r["lf-sudokwon"]["score_A1_kg_h"], delta=0.1)
        self.assertAlmostEqual(52.0, r["lf-yeonggwang"]["score_A1_kg_h"], delta=0.01)
        self.assertEqual(3 * 52.0, r["lf-yeonggwang"]["score_kg_h"])       # never looked at -> A = 3
        self.assertEqual(20, len(r))

    def test_scenarios(self):
        cfg = edm.settings(None, 20)
        one = cfg["revisit_s"]                                             # A = 1
        pri = self.table["facility_priorities"]
        repaired = dict(pri["lf-sudokwon"], repair_pending=True, last_observed_by_us_s=-one)
        self.assertAlmostEqual(546.6, edm.score(repaired, 0.0, cfg)[0], delta=0.1)
        g = pri["lf-gwangju"]
        for t in (-15 * DAY, -8 * DAY):                                    # two clean looks (Nov 1, Nov 8)
            g = edm.record_look(g, t)
        g["last_observed_by_us_s"] = -one
        self.assertAlmostEqual(337.7, edm.score(g, 0.0, cfg)[0], delta=0.2)
        new = edm.record_look({}, -DAY, 300.0)
        new["last_observed_by_us_s"] = -one
        self.assertAlmostEqual(203.9, edm.score(new, 0.0, cfg)[0], delta=0.2)
        clean = edm.record_look(edm.record_look({}, -11 * DAY), -4 * DAY)
        clean["last_observed_by_us_s"] = -one
        self.assertAlmostEqual(26.3, edm.score(clean, 0.0, cfg)[0], delta=0.2)

    def test_repair_verdict_clears_flag(self):
        d = lt.mark_repair(self.table, ["lf-sudokwon"])["facility_priorities"]["lf-sudokwon"]
        self.assertTrue(d["repair_pending"])
        self.assertFalse(edm.record_look(d, 100.0)["repair_pending"])

    def test_report_update_and_unknown_id(self):
        t = lt.apply_report(self.table, [{"facility_id": "lf-daegu-bangcheon", "time_s": 13100, "detected_kg_h": 300}])
        d = t["facility_priorities"]["lf-daegu-bangcheon"]
        self.assertEqual([[13100.0, 300.0]], d["detections"])
        self.assertEqual(13100.0, d["last_observed_by_us_s"])
        with self.assertRaises(ValueError):
            lt.apply_report(self.table, [{"facility_id": "nowhere", "time_s": 0}])

    def test_off_nadir_raises_detection_limit(self):
        cfg = edm.settings(None, 20)
        self.assertAlmostEqual(31.0, edm.gsd_m(30, cfg), delta=0.1)               # proposal p.23: 30-35 m
        self.assertAlmostEqual(124.0, edm.detect_limit_kg_h(30, cfg), delta=0.2)
        small = {}
        self.assertLess(edm.score(small, 0.0, cfg, 30)[0], edm.score(small, 0.0, cfg, 0)[0])
        big = {"detections": [[-DAY, 900.0]]}
        self.assertAlmostEqual(edm.score(big, 0.0, cfg, 30)[0], edm.score(big, 0.0, cfg, 0)[0])

    def test_bad_settings(self):
        with self.assertRaises(ValueError):
            edm.settings({"unknown": 1})
        with self.assertRaises(ValueError):
            edm.settings({"prior_p": 1.5})

    def test_script_writes_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"up.json"
            lt.main(["--output", str(out), "--repair", "lf-sudokwon"])
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(20, len(data["facilities"]))
            self.assertEqual("lf-busan-saenggok", data["ranking"][0]["facility_id"])
            self.assertTrue(data["facility_priorities"]["lf-sudokwon"]["repair_pending"])


class PlannerWithNewScoreTests(unittest.TestCase):
    def case(self):
        # Two overlapping windows; only one fits. Facility 0 has a big past leak, facility 1 none.
        request, inputs = make_case((("leak", 0, 30), ("quiet", 5, 35)), capacity=100)
        request["parameters"].update(priority_model="expected_detectable_emission", observation_extra_power_w=1,
                                     requested_duration_s=25)
        f0, f1 = (f["facility_id"] for f in request["mission"]["facilities"])
        request["parameters"]["facility_priorities"] = {f0: {"detections": [[-30 * DAY, 900.0]]}, f1: {}}
        return request, inputs, f0, f1

    def test_picks_higher_expected_emission_and_audits(self):
        request, inputs, f0, _ = self.case()
        out = run_model(request, inputs)
        self.assertEqual({"leak"}, selected(out))
        row = out["observation_schedule"][0]
        self.assertGreater(row["priority_score"], 156.0)
        self.assertEqual([], audit_schedule(request, inputs, out["observation_schedule"])["violations"])

    def test_repair_pending_flips_choice(self):
        request, inputs, f0, f1 = self.case()
        request["parameters"]["facility_priorities"][f0] = {"detections": [[-30 * DAY, 90.0]]}
        request["parameters"]["facility_priorities"][f1] = {"detections": [[-30 * DAY, 90.0]], "repair_pending": True}
        self.assertEqual({"quiet"}, selected(run_model(request, inputs)))

    def test_per_window_off_nadir(self):
        request, inputs, f0, f1 = self.case()
        request["parameters"]["facility_priorities"] = {f0: {}, f1: {}}
        request["parameters"]["window_parameters"] = {"leak": {"off_nadir_deg": 30}}
        out = run_model(request, inputs)
        self.assertEqual({"quiet"}, selected(out))                          # same site value, less tilt wins
        self.assertEqual([], audit_schedule(request, inputs, out["observation_schedule"])["violations"])

    def test_invalid_record_rejected(self):
        request, inputs, f0, _ = self.case()
        request["parameters"]["facility_priorities"][f0] = {"detections": [[0, -5]]}
        with self.assertRaises(InterfaceError):
            run_model(request, inputs)
        request, inputs, f0, _ = self.case()
        request["parameters"]["priority_settings"] = {"a_max": -1}
        with self.assertRaises(InterfaceError):
            run_model(request, inputs)


if __name__ == "__main__":
    unittest.main()
