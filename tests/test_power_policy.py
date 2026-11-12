"""Contract tests for the restricted power model and accounting boundary."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from interface_sdk.errors import InterfaceError
from interface_sdk.power_policy import validate_power_parameters


class PowerPolicyTests(unittest.TestCase):
    def setUp(self):
        self.valid = {
            "solar_pointing_model": "ideal_sun_tracking",
            "attitude_power_coupling": "not_modelled",
            "maneuver_energy_basis": "incremental_bus_wh_above_baseline",
            "usable_energy_basis": "deliverable_bus_wh_above_soc_floor",
        }

    def assert_policy_error(self, parameters, field=None):
        with self.assertRaises(InterfaceError) as caught:
            validate_power_parameters(parameters)
        self.assertEqual("POWER_POLICY_INVALID", caught.exception.code)
        if field is not None:
            self.assertIn(field, str(caught.exception))

    def test_accepts_the_complete_reference_policy(self):
        self.assertIsNone(validate_power_parameters(self.valid))

    def test_all_four_policy_fields_are_mandatory(self):
        for field in self.valid:
            with self.subTest(field=field):
                parameters = dict(self.valid)
                del parameters[field]
                self.assert_policy_error(parameters, field)

    def test_rejects_non_object_parameters(self):
        for parameters in (None, [], (), "ideal_sun_tracking", True, 1):
            with self.subTest(parameters=parameters):
                self.assert_policy_error(parameters)

    def test_rejects_other_or_implicitly_normalized_pointing_models(self):
        for value in ("fixed_body", "actual_panel_attitude", "Ideal_Sun_Tracking", "ideal_sun_tracking "):
            with self.subTest(value=value):
                self.assert_policy_error({**self.valid, "solar_pointing_model": value},
                                         "solar_pointing_model")

    def test_rejects_actual_attitude_coupling_claims(self):
        for value in ("actual_attitude", "coupled", "modelled", "fully_modelled", True):
            with self.subTest(value=value):
                self.assert_policy_error({**self.valid, "attitude_power_coupling": value},
                                         "attitude_power_coupling")

    def test_rejects_incompatible_energy_accounting_boundaries(self):
        alternatives = {
            "maneuver_energy_basis": ("total_bus_wh", "wheel_mechanical_work_j", "includes_baseline"),
            "usable_energy_basis": ("stored_battery_wh", "raw_soc_times_capacity_wh", "sum_of_snapshots_wh"),
        }
        for field, values in alternatives.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.assert_policy_error({**self.valid, field: value}, field)

    def test_policy_fields_require_exact_string_values(self):
        for field in self.valid:
            for value in (None, 0, False, [], {}):
                with self.subTest(field=field, value=value):
                    self.assert_policy_error({**self.valid, field: value}, field)

    def test_allows_additional_model_parameters_without_mutation(self):
        parameters = {
            **self.valid,
            "battery_capacity_wh": 120,
            "initial_soc_fraction": 0.8,
            "charge_efficiency": 0.9,
            "discharge_efficiency": 0.9,
            "minimum_soc_fraction": 0.3,
            "hardware": {"panel_area_m2": 0.4, "bus_voltage_v": 24},
            "load_modes": {"baseline_w": 25, "imaging_increment_w": 20},
            "integration_step_s": 1,
        }
        original = deepcopy(parameters)
        self.assertIsNone(validate_power_parameters(parameters))
        self.assertEqual(original, parameters)
        self.assertIsNone(validate_power_parameters(parameters))
        self.assertEqual(original, parameters)


if __name__ == "__main__":
    unittest.main()
