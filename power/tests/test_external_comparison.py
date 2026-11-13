"""Comparator unit tests with synthetic rows, never evidence of a BSK run."""
from copy import deepcopy
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from _interface.validation import load_json
from src.model import AU_M, EARTH_RADIUS_M, Ephemeris, solar_vector
from test_model import physical_request
from validation.basilisk.comparison import compare


def context_and_synthetic_rows(duration=900, load_w=25, initial_soc=.8, panel_area=0.24):
    """Independent clip arithmetic; all rows are explicitly synthetic fixtures."""
    request, inputs = physical_request(duration, "verify", charge_efficiency=1,
        discharge_efficiency=1, baseline_load_w=load_w, initial_soc_fraction=initial_soc,
        panel_area_m2=panel_area, initial_acquisition_energy_wh=0, initial_acquisition_duration_s=0)
    p = request["parameters"]
    cap = p["battery_capacity_wh"]
    floor, ceiling = cap*p["minimum_soc_fraction"], cap*p["maximum_soc_fraction"]
    energy = initial_soc*cap
    ephemeris = Ephemeris(inputs["ephemeris"], duration, 120)
    rows = []
    times = [float(t) for t in range(0, int(duration), 10)] + [float(duration)]
    for i, end in enumerate(times):
        start = times[max(0, i-1)]
        t = (start+end)/2
        position = ephemeris.position(t)
        to_sun = tuple(s-r for s, r in zip(solar_vector(request["mission"]["epoch_utc"], t), position))
        distance = math.sqrt(sum(x*x for x in to_sun))
        radius = math.sqrt(sum(x*x for x in position))
        separation = math.acos(max(-1, min(1, sum(-a*b for a, b in zip(position, to_sun))/(distance*radius))))
        shadow = 0.0 if separation < math.asin(EARTH_RADIUS_M/radius) else 1.0
        generated = (1361*p["panel_area_m2"]*p["panel_efficiency"]*p["panel_degradation_factor"]
                     *p["power_conversion_efficiency"]*(AU_M/distance)**2*shadow)
        dt = end-start
        change = (generated-load_w)*dt/3600
        unserved = max(floor-(energy+change), 0)
        curtailed = max((energy+change)-ceiling, 0)
        energy = min(ceiling, max(floor, energy+change))
        rows.append(dict(satellite_id="test-sat", time_s=end, interval_start_s=start,
            forcing_time_s=t, dt_s=dt, generation_w=generated, load_w=load_w,
            energy_wh=energy, soc_fraction=energy/cap, shadow_factor=shadow,
            unserved_wh=unserved, curtailed_wh=curtailed,
            raw_storage_j=(energy-floor)*3600, raw_capacity_j=(ceiling-floor)*3600))
    context = dict(request=request, inputs=inputs, satellite_id="test-sat", step_s=10,
        mesh=times, criteria=load_json(ROOT/"validation/basilisk/criteria.json"), events=[],
        fixture_kind="synthetic_comparator_unit_test_not_external_runtime")
    return context, rows


class ExternalComparisonUnitTests(unittest.TestCase):
    def test_empty_or_incomplete_native_output_never_passes(self):
        context, rows = context_and_synthetic_rows()
        for bad in ([], rows[:-1]):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                compare(context, bad)
        broken = deepcopy(rows)
        broken[1]["raw_storage_j"] = float("nan")
        with self.assertRaises(ValueError):
            compare(context, broken)

    def test_zero_reserve_storage_is_nominal_floor_not_zero_soc(self):
        context, rows = context_and_synthetic_rows(duration=900, load_w=1000)
        result = compare(context, rows)
        self.assertEqual("passed", result["comparison_status"])
        self.assertGreater(result["metrics"]["basilisk"]["unserved_wh"], 0)
        self.assertAlmostEqual(.3, result["metrics"]["basilisk"]["minimum_soc_fraction"])
        self.assertAlmostEqual(36, rows[-1]["energy_wh"])
        self.assertAlmostEqual(0, rows[-1]["raw_storage_j"])
        self.assertFalse(any(check["passed"] is False for check in result["checks"]))

    def test_curtailed_energy_and_lossless_balance_are_preserved(self):
        context, rows = context_and_synthetic_rows(duration=6000, load_w=0, initial_soc=.95)
        result = compare(context, rows)
        self.assertEqual("passed", result["comparison_status"])
        self.assertGreater(result["metrics"]["basilisk"]["curtailed_wh"], 0)
        self.assertAlmostEqual(0, result["metrics"]["basilisk"]["energy_balance_residual_wh"], places=8)
        self.assertAlmostEqual(114, result["metrics"]["basilisk"]["final_energy_wh"], places=8)

    def test_native_storage_tampering_fails_conditional_battery_check(self):
        context, rows = context_and_synthetic_rows()
        changed = deepcopy(rows)
        changed[10]["energy_wh"] += .01
        changed[10]["soc_fraction"] = changed[10]["energy_wh"] / 120
        changed[10]["raw_storage_j"] += .01*3600
        result = compare(context, changed)
        self.assertEqual("failed", result["comparison_status"])
        failed = {c["name"] for c in result["checks"] if c["passed"] is False}
        self.assertIn("battery_energy_common_external_forcing_wh", failed)

    def test_generation_error_outside_contact_band_is_not_excused(self):
        context, rows = context_and_synthetic_rows()
        changed = deepcopy(rows)
        changed[10]["generation_w"] += 1
        result = compare(context, changed)
        self.assertEqual("failed", result["comparison_status"])
        failed = {c["name"] for c in result["checks"] if c["passed"] is False}
        self.assertIn("generation_outside_penumbra_w", failed)

    def test_raw_reserve_and_nominal_soc_mapping_are_checked(self):
        context, rows = context_and_synthetic_rows()
        changed = deepcopy(rows)
        changed[5]["raw_capacity_j"] = 120*3600  # Wrong: usable reserve capacity is 78 Wh.
        changed[6]["soc_fraction"] = (changed[6]["energy_wh"]-36)/78
        result = compare(context, changed)
        failed = {c["name"] for c in result["checks"] if c["passed"] is False}
        self.assertIn("native_reserve_window_mapping_wh", failed)
        self.assertIn("native_nominal_soc_mapping", failed)

    def test_eta_or_below_floor_never_claims_native_equivalence(self):
        context, rows = context_and_synthetic_rows()
        for key, value in (("charge_efficiency", .9), ("discharge_efficiency", .9), ("initial_soc_fraction", .2)):
            changed = deepcopy(context)
            changed["request"]["parameters"][key] = value
            with self.subTest(parameter=key), self.assertRaises(ValueError):
                compare(changed, rows)

    def test_declared_event_edges_and_load_integral_are_verified(self):
        context, rows = context_and_synthetic_rows()
        context["events"] = [(10.5, 30.5, 20, "imaging")]
        result = compare(context, rows)
        failed = {c["name"] for c in result["checks"] if c["passed"] is False}
        self.assertIn("load_transition_boundary_s", failed)
        self.assertIn("load_integral_wh", failed)
        self.assertIn("load_power_w", failed)

    def test_attitude_experiment_does_not_claim_ideal_generation_equivalence(self):
        context, rows = context_and_synthetic_rows(duration=6000)
        context["attitude_mode"] = "trace"
        energy = 96.0
        for row in rows:
            # An independent deliberately unilluminated panel experiment. This
            # synthetic fixture tests scope handling, not quaternion dynamics.
            row["generation_w"] = 0.0
            demanded = row["load_w"]*row["dt_s"]/3600
            served = min(demanded, max(energy-36.0, 0))
            row["unserved_wh"] = demanded-served
            row["curtailed_wh"] = 0.0
            energy -= served
            row["energy_wh"] = energy
            row["soc_fraction"] = energy/120
            row["raw_storage_j"] = (energy-36)*3600
        result = compare(context, rows)
        self.assertEqual("passed", result["comparison_status"])
        self.assertEqual(0, result["metrics"]["basilisk"]["generated_wh"])
        self.assertGreater(result["metrics"]["project_point_reference"]["generated_wh"], 0)
        generation_check = next(c for c in result["checks"] if c["name"] == "generation_outside_penumbra_w")
        self.assertFalse(generation_check["applicable"])
        self.assertIsNone(generation_check["passed"])
        self.assertTrue(any("counterfactual" in text for text in result["limitations"]))


if __name__ == "__main__":
    unittest.main()
