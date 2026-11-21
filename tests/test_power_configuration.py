"""Regression checks for selecting model power settings without changing fixtures."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from interface_sdk.errors import InterfaceError
from interface_sdk.validation import canonical_hash, load_json
from run_pipeline import load_power_parameters


class PowerConfigurationTests(unittest.TestCase):
    def test_model_selects_complete_settings_instead_of_fixture(self):
        parameters = load_power_parameters("model")
        self.assertGreater(parameters["panel_area_m2"], 0)
        self.assertEqual(16.9, parameters["baseline_load_w"])
        self.assertEqual(3, len(parameters["periodic_loads"]))
        self.assertEqual("ideal_sun_tracking", parameters["solar_pointing_model"])
        self.assertNotEqual(canonical_hash(parameters), canonical_hash(load_power_parameters("fixture")))

    def test_fixture_settings_and_pair_check_remain_unchanged(self):
        expected = load_json(ROOT / "power/examples/request.json")["parameters"]
        self.assertEqual(expected, load_power_parameters("fixture"))
        with self.assertRaises(InterfaceError):
            load_power_parameters("fixture", ROOT / "power/config/model_parameters.json")

    def test_explicit_model_configuration_is_used_without_rewriting(self):
        # --power-parameters is a parameter-only JSON, so exercise the provided
        # configuration file itself, including its documented provenance.
        path = ROOT / "power/config/model_parameters.json"
        self.assertEqual(load_json(path), load_power_parameters("model", path))


if __name__ == "__main__":
    unittest.main()
