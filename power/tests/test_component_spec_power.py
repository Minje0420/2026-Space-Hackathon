"""Component spec 2026-11-15 (500 km, 1.1 deg/s): ADCS load, slew energy, frozen panel."""
import importlib.util
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.errors import InterfaceError
from src.adcs_load import COMPONENTS, adcs_load_summary, bang_bang_duration_s, slew_energy_wh
from src.model import frozen_panel_incidence

_spec = importlib.util.spec_from_file_location("component_spec_check", ROOT/"scripts/component_spec_check.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


class AdcsLoadTests(unittest.TestCase):
    def test_team_parts_total_and_gnss_rule(self):
        # ADCS_POWER.md: 6.3-8.5 W without GNSS; with the spec's 1 W GNSS 7.3-9.5 W.
        s = adcs_load_summary(8.0)
        self.assertAlmostEqual(7.3, s["average_low_w"])
        self.assertAlmostEqual(9.5, s["average_high_w"])
        self.assertEqual("raise_adcs_budget", s["action"])          # 8.5 W even without GNSS
        self.assertEqual("move_gnss_to_bus", adcs_load_summary(8.6)["action"])
        self.assertEqual("fits_budget", adcs_load_summary(9.5)["action"])
        self.assertEqual({"star_tracker", "reaction_wheel", "mems_gyro", "fog_gyro_duty_average",
                          "magnetorquer_and_sensors", "gnss"}, {c[0] for c in COMPONENTS})


class SlewEnergyTests(unittest.TestCase):
    def test_datasheet_bounds_and_scaling(self):
        peak = slew_energy_wh(20, 0.02, model="datasheet_peak")
        self.assertAlmostEqual(4*60*20/3600, peak)
        scaled = slew_energy_wh(18.2, 0.028, peak_momentum_nms=0.022)
        self.assertGreater(scaled, 0.047)          # repo nominal underestimates
        self.assertLess(scaled, slew_energy_wh(18.2, 0.028, model="datasheet_peak"))
        self.assertEqual(0.0, slew_energy_wh(0, 0.028))
        with self.assertRaises(ValueError):
            slew_energy_wh(10, 0.01, model="guess")

    def test_bang_bang_time(self):
        # 30 deg, 3 kg m^2, 28 mN m -> about 15 s (spec: transition 15-20 s)
        self.assertAlmostEqual(15.0, bang_bang_duration_s(30, 3.0, 0.028), delta=0.1)


class FrozenPanelTests(unittest.TestCase):
    def test_geometry(self):
        x, y, z = (1, 0, 0), (0, 1, 0), (0, 0, 1)
        self.assertAlmostEqual(1.0, frozen_panel_incidence(x, x, z, z))
        # body turns 60 deg about z: a panel facing +x (Sun) now faces 60 deg away
        u1 = (math.cos(math.radians(60)), math.sin(math.radians(60)), 0)
        self.assertAlmostEqual(0.5, frozen_panel_incidence(x, u1, x, x))
        # rotation axis along the Sun: no loss
        self.assertAlmostEqual(1.0, frozen_panel_incidence(x, y, z, z))

    def test_overhead_scenario_small_loss_and_feasible(self):
        request, inputs = check.build_case()
        self.assertGreater(len(inputs["observation_schedule"]), 40)
        ideal = check.run_variant(request, inputs, "none", "adcs_estimate")
        frozen = check.run_variant(request, inputs, "single_axis_yaw_frozen_stare", "datasheet_scaled")
        self.assertGreater(frozen["pointing_loss_wh"], 0)
        self.assertLess(frozen["pointing_loss_wh"], 0.02*ideal["generated_wh"])
        self.assertGreater(frozen["maneuver_wh"], ideal["maneuver_wh"])
        self.assertTrue(frozen["feasible"])

    def test_bad_option_rejected(self):
        request, inputs = check.build_case()
        with self.assertRaises(InterfaceError):
            check.run_variant(request, inputs, "none", "made_up")


if __name__ == "__main__":
    unittest.main()
