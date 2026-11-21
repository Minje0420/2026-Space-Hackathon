"""Model mode uses the proposal scheduling settings; fixtures stay untouched."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from interface_sdk.errors import InterfaceError
from interface_sdk.validation import load_json
from run_pipeline import load_scheduling_parameters


class SchedulingConfigurationTests(unittest.TestCase):
    def test_model_uses_team_settings(self):
        # Team decision 2026-11-16 (afternoon): 40 s quantification for active leaks and pending repairs,
        # 1 s one-photo inspection for the rest, quantification first; expected-detectable-emission score,
        # beam search for the highest total value, 0.4 N*m*s wheels at 90 %, 16.3 Wh reserve.
        p = load_scheduling_parameters("model")
        self.assertEqual("transition_aware", p["algorithm"])
        self.assertEqual("expected_detectable_emission", p["priority_model"])
        self.assertEqual(("status", True), (p["mode_policy"], p["priority_tiers"]))
        self.assertEqual({"inspection": 1, "quantification": 40}, p["mode_durations_s"])
        self.assertEqual((0.36, 0.05, 16.3), (p["wheel_momentum_limit_nms"], p["wheel_torque_limit_nm"], p["energy_reserve_wh"]))
        self.assertEqual(1.1, p["tracking_rate_limit_deg_s"])

    def test_fixture_keeps_example_and_rejects_override(self):
        self.assertEqual(load_json(ROOT / "scheduling/examples/request.json")["parameters"],
                         load_scheduling_parameters("fixture"))
        with self.assertRaises(InterfaceError):
            load_scheduling_parameters("fixture", ROOT / "scheduling/config/model_parameters.json")


if __name__ == "__main__":
    unittest.main()
