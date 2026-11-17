"""The analysis scripts recompute every load independently of the model.

Found 2026-11-17: the pass loads (FOG 7 W, detector cooling 12 W, handoff 2026-11-16) were added to
the model but not to scripts/analyze_cases.py independent_load, so analyze_proposal.py stopped with
"Energy balance or independent load check failed". These tests run that check on the stored cases.
"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from _interface.runtime import load_inputs
from _interface.validation import load_json
from src.model import simulate
from analyze_cases import independent_load, summarize


class IndependentLoadTests(unittest.TestCase):
    def check(self, rel):
        path = ROOT / rel
        request = load_json(path)
        _, inputs, _ = load_inputs(request, path)
        result = simulate(request, inputs)
        summarize(request, inputs, result)          # raises ArithmeticError on any mismatch
        return request, inputs, result

    def test_proposal_cases(self):
        for op in ("budget", "verify"):
            with self.subTest(op=op):
                self.check(f"examples/proposal_cases/request_{op}.json")

    def test_verify_counts_pass_loads(self):
        request, inputs, result = self.check("examples/proposal_cases/request_verify.json")
        self.assertTrue(request["parameters"]["pass_auxiliary_loads"])
        without = dict(request, parameters=dict(request["parameters"], pass_auxiliary_loads=[]))
        sat = request["mission"]["satellites"][0]["satellite_id"]
        extra = independent_load(request, inputs)[sat]["auxiliary_wh"] - independent_load(without, inputs)[sat]["auxiliary_wh"]
        self.assertGreater(extra, 0.0)
        # FOG and cooling run longer than the observations themselves
        imaging_s = sum(r["end_s"] - r["start_s"] for r in inputs["observation_schedule"] if r["satellite_id"] == sat)
        self.assertGreater(extra, (7.0 + 12.0) * imaging_s / 3600 - 1e-9)


if __name__ == "__main__":
    unittest.main()
