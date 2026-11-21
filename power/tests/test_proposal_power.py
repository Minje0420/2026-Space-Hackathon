"""Proposal p.19 power additions: pointing panel loss, MPPT, seasonal beta angle."""
from copy import deepcopy
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.errors import InterfaceError
from _interface.runtime import load_inputs
from _interface.validation import load_json
from src.model import pointing_incidence, simulate
from src.mppt import PVString, leo_profile, simulate_orbit
from src.season import eclipse_fraction, required_sunlit_generation_w, season_table

CASE = ROOT/"examples/proposal_cases/request_verify.json"


def proposal_case(model):
    request = load_json(CASE)
    inputs = load_inputs(request, CASE)[1]
    request = deepcopy(request)
    request["parameters"]["pointing_power_loss_model"] = model
    # The stored synthetic schedule images in eclipse; a SWIR sensor needs Sun
    # elevation >= 30 deg, so move each exposure half an orbit into daylight.
    half = 5676.978028526/2
    inputs["observation_schedule"] = [dict(r, start_s=r["start_s"]+half, end_s=r["end_s"]+half)
                                      for r in inputs["observation_schedule"]
                                      if r["end_s"]+half < request["mission"]["duration_s"]]
    return request, inputs


class PointingLossTests(unittest.TestCase):
    def test_incidence_geometry(self):
        self.assertAlmostEqual(1.0, pointing_incidence((7e6, 0, 0), (1.5e11, 0, 0)))
        self.assertEqual(0.0, pointing_incidence((7e6, 0, 0), (-1.5e11, 0, 0)))
        self.assertAlmostEqual(0.0, pointing_incidence((7e6, 0, 0), (7e6, 1.5e11, 0)), places=6)

    def test_staring_reduces_generation_and_is_reported(self):
        ideal = simulate(*proposal_case("none"))
        coupled = simulate(*proposal_case("zenith_fixed_panel"))
        for sat, d in coupled["diagnostics"].items():
            self.assertLess(d["generated_wh"], ideal["diagnostics"][sat]["generated_wh"])
            self.assertGreater(d["pointing_loss_wh"], 0)
            self.assertAlmostEqual(ideal["diagnostics"][sat]["generated_wh"]-d["pointing_loss_wh"],
                                   d["generated_wh"], places=6)
            self.assertLess(abs(d["energy_balance_residual_wh"]), 1e-6)
        self.assertIn("zenith_fixed_panel", coupled["outputs"]["power_assessment"]["note"])

    def test_default_is_unchanged_and_bad_value_rejected(self):
        request, inputs = proposal_case("none")
        del request["parameters"]["pointing_power_loss_model"]
        base = simulate(request, inputs)
        self.assertEqual(0.0, sum(d["pointing_loss_wh"] for d in base["diagnostics"].values()))
        request, inputs = proposal_case("sometimes")
        with self.assertRaises(InterfaceError):
            simulate(request, inputs)


class MpptTests(unittest.TestCase):
    def test_perturb_and_observe_tracks_true_mpp(self):
        array = PVString()
        result = simulate_orbit(array, leo_profile(), fixed_voltage=array.maximum_power_point(1361, 28)[0])
        self.assertGreater(result["tracking_efficiency"], 0.98)
        self.assertGreater(result["fixed_vs_mppt_loss_fraction"], 0.05)

    def test_mpp_voltage_falls_when_hot_and_zero_in_eclipse(self):
        array = PVString()
        self.assertLess(array.maximum_power_point(1361, 80)[0], array.maximum_power_point(1361, -20)[0])
        self.assertEqual((0.0, 0.0), array.maximum_power_point(0, 20))


class SeasonTests(unittest.TestCase):
    def test_eclipse_fraction_at_500km(self):
        self.assertAlmostEqual(0.378, eclipse_fraction(500, 0), places=3)
        self.assertEqual(0.0, eclipse_fraction(500, 70))

    def test_beta_stays_within_inclination_plus_obliquity(self):
        rows = season_table("2026-01-01T00:00:00Z", 365, 500, 40, 120)
        self.assertLessEqual(max(abs(r["beta_deg"]) for r in rows), 40+23.45)
        self.assertGreater(max(abs(r["beta_deg"]) for r in rows), 55)

    def test_proposal_sizing_rule(self):
        # Proposal p.24: 25 W average, 1/3 eclipse, ~2x margin -> ~70-80 W
        self.assertAlmostEqual(80.86, required_sunlit_generation_w(25, 1/3, .9, .9, 2), places=1)


if __name__ == "__main__":
    unittest.main()
