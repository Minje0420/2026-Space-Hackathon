"""Team decision 2026-11-16 (afternoon): 40 s quantification vs 1 s one-photo inspection, quantification first.

quantification (40 s, frames 0/15/30 s + 10 s margin): active leak (latest look a detection, within
730 days) or a reported repair awaiting confirmation. inspection (1 s, one photo): every other facility.
With priority_tiers the plan with the larger quantification value wins, then the larger total.
"""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import priority as edm
from src.audit import audit_schedule
from src.model import run_model


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tm = load("test_model_for_modes", "tests/test_model.py")
lt = load("landfill_targets_for_modes", "scripts/landfill_targets.py")
DAY = 86400.0
CFG = edm.settings(None, 20)


class ObservationModeTests(unittest.TestCase):
    def mode(self, data, now=0.0):
        return edm.observation_mode(data, now, CFG)[0]

    def test_rules(self):
        self.assertEqual("inspection", self.mode({}))
        self.assertEqual("quantification", self.mode({"repair_pending": True}))
        recent = {"detections": [[-30 * DAY, 300.0]], "observations_s": [-30 * DAY]}
        self.assertEqual("quantification", self.mode(recent))
        cleaned = {"detections": [[-30 * DAY, 300.0]], "observations_s": [-30 * DAY, -2 * DAY]}
        self.assertEqual("inspection", self.mode(cleaned))          # our clean look came after the detection
        old = {"detections": [[-800 * DAY, 300.0]], "observations_s": [-800 * DAY]}
        self.assertEqual("inspection", self.mode(old))              # older than 730 days
        relapse = dict(cleaned, repair_pending=True)
        self.assertEqual("quantification", self.mode(relapse))

    def test_landfill_list_at_epoch(self):
        table = lt.build()
        modes = {fid: self.mode(d) for fid, d in table["facility_priorities"].items()}
        quant = {fid for fid, m in modes.items() if m == "quantification"}
        self.assertEqual({"lf-busan-saenggok", "lf-gwangju", "lf-sudokwon"}, quant)
        self.assertEqual(17, sum(m == "inspection" for m in modes.values()))

    def test_setting_validated(self):
        with self.assertRaises(ValueError):
            edm.settings({"active_leak_days": 0})


class TieredPlanTests(unittest.TestCase):
    """Quantification target q (exactly 40 s, [10, 50]) conflicts with two 1 s inspections inside it.
    Value: q = 120 x 0.68 x 3 = 245 kg/h; each inspection = 100 x 0.52 x 3 = 156 kg/h (two = 312)."""

    def case(self, tiers):
        request, inputs = tm.make_case((("q", 10, 50), ("i1", 15, 30), ("i2", 35, 50)), capacity=20)
        f = [x["facility_id"] for x in request["mission"]["facilities"]]
        request["parameters"].update(
            priority_model="expected_detectable_emission", mode_policy="status", priority_tiers=tiers,
            mode_durations_s={"inspection": 1, "quantification": 40},
            facility_priorities={f[0]: {"detections": [[-DAY, 120.0]], "observations_s": [-DAY]}, f[1]: {}, f[2]: {}})
        request["parameters"].pop("requested_duration_s")
        request["parameters"].pop("observation_mode")
        return request, inputs

    def test_without_tiers_total_value_wins(self):
        out = run_model(*self.case(False))
        self.assertEqual({"i1", "i2"}, tm.selected(out))

    def test_with_tiers_quantification_first(self):
        request, inputs = self.case(True)
        out = run_model(request, inputs)
        self.assertEqual({"q"}, tm.selected(out))
        row = out["observation_schedule"][0]
        self.assertEqual(("quantification", 40.0), (row["mode"], row["end_s"] - row["start_s"]))
        self.assertEqual([], audit_schedule(request, inputs, out["observation_schedule"])["violations"])

    def test_inspection_rows_are_1_s_and_audited(self):
        request, inputs = self.case(False)
        out = run_model(request, inputs)
        for row in out["observation_schedule"]:
            self.assertEqual(("inspection", 1.0), (row["mode"], row["end_s"] - row["start_s"]))
        self.assertEqual([], audit_schedule(request, inputs, out["observation_schedule"])["violations"])

    def test_audit_catches_wrong_mode(self):
        request, inputs = self.case(False)
        out = run_model(request, inputs)
        bad = [dict(r, mode="quantification") for r in out["observation_schedule"]]
        codes = {v["code"] for v in audit_schedule(request, inputs, bad)["violations"]}
        self.assertIn("OBSERVATION_MODE", codes)

    def _quant_case(self, specs, detections, inspections=()):
        request, inputs = tm.make_case(specs, capacity=20)
        f = [x["facility_id"] for x in request["mission"]["facilities"]]
        pri = {}
        for i, (wid, *_rest) in enumerate(specs):
            pri[f[i]] = ({} if wid in inspections else
                         {"detections": [[-DAY, detections[wid]]], "observations_s": [-DAY]})
        request["parameters"].update(
            priority_model="expected_detectable_emission", mode_policy="status", priority_tiers=True,
            mode_durations_s={"inspection": 1, "quantification": 40}, facility_priorities=pri)
        request["parameters"].pop("requested_duration_s")
        request["parameters"].pop("observation_mode")
        return request, inputs

    def test_more_quantification_targets_beat_one_big_one(self):
        # Team decision 2026-11-17: the number of quantification targets comes first.
        # q3 (1000 kg/h) overlaps both q1 and q2 (120 kg/h each); q1 + q2 wins although q3 scores more.
        request, inputs = self._quant_case((("q1", 10, 50), ("q2", 50, 90), ("q3", 30, 70)),
                                           {"q1": 120.0, "q2": 120.0, "q3": 1000.0})
        out = run_model(request, inputs)
        self.assertEqual({"q1", "q2"}, tm.selected(out))
        self.assertEqual([], audit_schedule(request, inputs, out["observation_schedule"])["violations"])

    def test_then_total_score_of_both_modes(self):
        # Same number of quantification targets (one) -> the larger total (quantification + rapid) wins.
        # qa (120 kg/h, 245) + rapid i (156) = 401 beats qb (150 kg/h, 306) alone; i only fits after qa.
        request, inputs = self._quant_case((("qa", 10, 50), ("qb", 20, 60), ("i", 52, 55)),
                                           {"qa": 120.0, "qb": 150.0}, inspections=("i",))
        out = run_model(request, inputs)
        self.assertEqual({"qa", "i"}, tm.selected(out))

    def test_status_needs_new_score(self):
        request, inputs = self.case(True)
        request["parameters"]["priority_model"] = "additive"
        request["parameters"].pop("facility_priorities")
        with self.assertRaises(Exception):
            run_model(request, inputs)


if __name__ == "__main__":
    unittest.main()
