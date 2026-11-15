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
    def test_model_uses_proposal_settings(self):
        p = load_scheduling_parameters("model")
        self.assertEqual("priority_slew", p["algorithm"])
        self.assertEqual("auto", p["mode_policy"])
        self.assertEqual({"inspection": 5, "quantification": 80}, p["mode_durations_s"])

    def test_fixture_keeps_example_and_rejects_override(self):
        self.assertEqual(load_json(ROOT / "scheduling/examples/request.json")["parameters"],
                         load_scheduling_parameters("fixture"))
        with self.assertRaises(InterfaceError):
            load_scheduling_parameters("fixture", ROOT / "scheduling/config/model_parameters.json")


if __name__ == "__main__":
    unittest.main()
