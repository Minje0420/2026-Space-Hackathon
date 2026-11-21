"""Check proposal load accounting without changing the original stress cases.

Expectations below use independent power-times-duty arithmetic from proposal
Table 11. They establish the synthetic load budget, not hardware qualification.
"""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from _interface.errors import InterfaceError
from _interface.runtime import load_inputs
from _interface.validation import canonical_hash, load_json, validate_artifact
from src.model import simulate
from test_model import physical_request


def profiles():
    return [
        dict(name="test-radio", category="communication", power_w=7,
             period_s=600, duty_fraction=0.3, phase_fraction=0.2),
        dict(name="test-heater", category="auxiliary", power_w=11,
             period_s=600, duty_fraction=0.5, phase_fraction=0),
    ]


def pass_load_wh(config, schedule, sat, duration):
    """Independent integral of pass_auxiliary_loads (handoff 2026-11-16: FOG, detector cooling)."""
    rows = sorted((r for r in schedule if r["satellite_id"] == sat), key=lambda r: r["start_s"])
    if not rows:
        return 0.0
    groups, first, last = [], rows[0]["start_s"], rows[0]["end_s"]
    for r in rows[1:]:
        if r["start_s"] - last > config.get("pass_gap_s", 1200.0):
            groups.append((first, last))
            first = r["start_s"]
        last = max(last, r["end_s"])
    groups.append((first, last))
    total = 0.0
    for load in config.get("pass_auxiliary_loads", []):
        for a, b in groups:
            total += load["power_w"] * (min(b, duration) - max(0.0, a - load["lead_s"])) / 3600
    return total


class ProposalBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_json(ROOT / "config/model_parameters.json")
        cls.cases = {}
        for operation in ("budget", "verify"):
            path = ROOT / "examples/proposal_cases" / f"request_{operation}.json"
            request = load_json(path)
            _, inputs, _ = load_inputs(request, path)
            cls.cases[operation] = (request, inputs, simulate(request, inputs))

    def test_table_11_mean_demand_and_generation_requirement_are_distinct(self):
        # SWIR, ADCS, computer, S-band, X-band, thermal/miscellaneous.
        # 2026-11-17 team decision: ADCS 9.5 W (was 8 W). The FOG average 0.6 W inside it is a pass load in the model.
        table = ((20, .15), (9.5, 1), (8, 1), (5, .30), (20, .10), (5, .50))
        mean_demand = sum(power * duty for power, duty in table)
        self.assertAlmostEqual(26.5, mean_demand)
        self.assertAlmostEqual(79.5, mean_demand / (2 / 3) * 2)
        self.assertAlmostEqual(16.9, self.config["baseline_load_w"])
        budget = self.config["load_budget_reference"]
        self.assertAlmostEqual(mean_demand, budget["reference_mean_consumption_w"])
        self.assertAlmostEqual(79.5, budget["concept_sunlit_generation_requirement_w"])
        self.assertEqual(20, self.config["imaging_incremental_w"]["inspection"])
        configured = self.config["periodic_loads"]
        radio_mean = sum(p["power_w"] * p["duty_fraction"] for p in configured
                         if p["category"] == "communication")
        auxiliary_mean = sum(p["power_w"] * p["duty_fraction"] for p in configured
                             if p["category"] == "auxiliary")
        self.assertAlmostEqual(3.5, radio_mean)
        self.assertAlmostEqual(2.5, auxiliary_mean)
        self.assertAlmostEqual(mean_demand, 16.9 + 0.6 + 20 * .15 + radio_mean + auxiliary_mean)

    def test_generation_unified_to_85_8_w(self):
        c = self.config
        flux_aphelion = c["solar_constant_w_m2"] / 1.0167 ** 2
        full = flux_aphelion * c["panel_area_m2"] * c["panel_efficiency"] * c["panel_degradation_factor"] * c["power_conversion_efficiency"]
        self.assertAlmostEqual(85.8, full, delta=0.05)

    def test_proposal_requests_use_the_same_explicit_configuration(self):
        for operation, (request, _, calculated) in self.cases.items():
            with self.subTest(operation=operation):
                self.assertEqual(self.config, request["parameters"])
                self.assertEqual(canonical_hash(self.config), canonical_hash(request["parameters"]))
                for artifact, value in calculated["outputs"].items():
                    validate_artifact(value, artifact)
        self.assertEqual(self.cases["budget"][0]["mission"], self.cases["verify"][0]["mission"])
        self.assertEqual(self.cases["budget"][0]["run_id"], self.cases["verify"][0]["run_id"])

    def test_24_hour_demand_matches_component_duty_integrals(self):
        request, inputs, calculated = self.cases["verify"]
        self.assertTrue(calculated["outputs"]["power_assessment"]["feasible"])
        for sat, diagnostic in calculated["diagnostics"].items():
            with self.subTest(satellite=sat):
                extra = pass_load_wh(self.config, inputs["observation_schedule"], sat, request["mission"]["duration_s"])
                self.assertGreater(extra, 0)
                self.assertAlmostEqual(8.9 * 24 + 8 * 24, diagnostic["baseline_wh"], places=7)
                self.assertAlmostEqual(20 * .15 * 24, diagnostic["imaging_wh"], places=7)
                self.assertAlmostEqual((5 * .30 + 20 * .10) * 24, diagnostic["communication_wh"], places=7)
                self.assertAlmostEqual(5 * .50 * 24 + extra, diagnostic["auxiliary_wh"], places=7)
                self.assertAlmostEqual(0, diagnostic["maneuver_wh"], places=10)
                self.assertAlmostEqual(25.9 * 24 + extra, diagnostic["load_wh"], places=7)
                self.assertAlmostEqual(0, diagnostic["energy_balance_residual_wh"], places=7)

    def test_budget_includes_radio_and_heater_but_defers_actual_imaging(self):
        for sat, diagnostic in self.cases["budget"][2]["diagnostics"].items():
            with self.subTest(satellite=sat):
                self.assertAlmostEqual((16.9 + 3.5 + 2.5) * 24, diagnostic["load_wh"], places=7)
                self.assertAlmostEqual(0, diagnostic["imaging_wh"])
                self.assertAlmostEqual(60, diagnostic["auxiliary_wh"], places=7)
                self.assertAlmostEqual(84, diagnostic["communication_wh"], places=7)
                request, inputs, verify = self.cases["verify"]
                extra = pass_load_wh(self.config, inputs["observation_schedule"], sat, request["mission"]["duration_s"])
                actual = verify["diagnostics"][sat]["load_wh"]
                self.assertAlmostEqual(72 + extra, actual - diagnostic["load_wh"], places=7)


class PeriodicLoadTests(unittest.TestCase):
    def test_partial_final_period_preserves_declared_duty_integrals(self):
        # 1650 seconds is two whole 600 s blocks plus a 450 s block.
        request, inputs = physical_request(1650, periodic_loads=profiles())
        result = simulate(request, inputs)
        d = result["diagnostics"]["test-sat"]
        self.assertAlmostEqual(7 * .3 * 1650 / 3600, d["communication_wh"], places=9)
        self.assertAlmostEqual(11 * .5 * 1650 / 3600, d["auxiliary_wh"], places=9)
        self.assertAlmostEqual((25 + 7 * .3 + 11 * .5) * 1650 / 3600, d["load_wh"], places=9)

    def test_optional_profiles_apply_to_each_satellite_without_energy_transfer(self):
        request, inputs = physical_request(1800, "verify", periodic_loads=profiles(),
            initial_acquisition_energy_wh=0, initial_acquisition_duration_s=0)
        second = "test-sat-B"
        request["mission"]["satellites"].append(dict(request["mission"]["satellites"][0], satellite_id=second))
        inputs["ephemeris"] += [dict(row, satellite_id=second) for row in inputs["ephemeris"]]
        before = simulate(request, inputs)
        changed = deepcopy(inputs)
        changed["observation_windows"] = [dict(window_id="feedback-window", satellite_id="test-sat",
            facility_id="test-target", start_s=500, end_s=560, off_nadir_max_deg=0,
            sun_elevation_min_deg=45, cloud_fraction=0)]
        changed["observation_schedule"] = [dict(observation_id="feedback-observation", satellite_id="test-sat",
            facility_id="test-target", window_id="feedback-window", start_s=500, end_s=560,
            mode="inspection", priority_score=1)]
        after = simulate(request, changed)
        self.assertEqual(before["diagnostics"][second], after["diagnostics"][second])
        self.assertAlmostEqual(35 * 60 / 3600,
            after["diagnostics"]["test-sat"]["load_wh"] - before["diagnostics"]["test-sat"]["load_wh"], places=9)
        for sat in ("test-sat", second):
            self.assertAlmostEqual(7 * .3 * 1800 / 3600,
                after["diagnostics"][sat]["communication_wh"], places=9)

    def test_invalid_periodic_loads_fail_as_input_errors(self):
        invalid = ["not-a-list", [{}], ["not-a-profile"]]
        for key, value in (("period_s", 0), ("period_s", -10), ("power_w", float("nan")),
                           ("duty_fraction", -.1), ("duty_fraction", 1.1),
                           ("phase_fraction", -.1), ("phase_fraction", .9),
                           ("category", "unrecognised")):
            entry = profiles()[0]
            entry[key] = value
            invalid.append([entry])
        for entries in invalid:
            with self.subTest(periodic_loads=entries):
                request, inputs = physical_request(600, periodic_loads=entries)
                with self.assertRaises(InterfaceError) as error:
                    simulate(request, inputs)
                self.assertEqual("MODEL_INPUT_INVALID", error.exception.code)


if __name__ == "__main__":
    unittest.main()
