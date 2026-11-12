"""Independent analytical and physical checks of the power reference model.

Orbit positions below come from a closed-form two-body circle, not the model's
interpolator. Energy expectations are evaluated directly in bus Wh.
"""
from copy import deepcopy
import json
import math
from pathlib import Path
import shutil
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from _interface.errors import InterfaceError
from _interface.runtime import load_inputs, run_module, write_artifact
from _interface.validation import (canonical_hash, contract_hash, file_hash,
                                   load_json, validate_artifact)
from src import model


def parameters(**changes):
    values = {
        "configuration_status": "independent synthetic test assumptions; not hardware",
        "solar_pointing_model": "ideal_sun_tracking",
        "attitude_power_coupling": "not_modelled",
        "maneuver_energy_basis": "incremental_bus_wh_above_baseline",
        "usable_energy_basis": "deliverable_bus_wh_above_soc_floor",
        "panel_area_m2": 0.24, "panel_efficiency": 0.28,
        "panel_degradation_factor": 0.85, "power_conversion_efficiency": 0.92,
        "solar_constant_w_m2": 1361,
        "battery_capacity_wh": 120, "initial_soc_fraction": 0.8,
        "charge_efficiency": 0.9, "discharge_efficiency": 0.9,
        "minimum_soc_fraction": 0.3, "maximum_soc_fraction": 0.95,
        "baseline_load_w": 25,
        "imaging_incremental_w": {"inspection": 35, "quantification": 55},
        "communication_incremental_w": 20, "communication_events": [],
        "initial_acquisition_energy_wh": 0.1,
        "initial_acquisition_duration_s": 15,
        "integration_step_s": 20, "eclipse_search_step_s": 10,
        "ephemeris_max_gap_s": 120,
    }
    values.update(changes)
    return values


def physical_request(duration=6000, operation="budget", **changes):
    request = deepcopy(load_json(ROOT / "examples/request.json"))
    request.update(run_id="independent-power-test-v1", operation=operation,
                   inputs={}, parameters=parameters(**changes))
    mission = request["mission"]
    mission["mission_id"] = "independent-power-two-body-test"
    mission["duration_s"] = duration
    mission["satellites"] = [dict(mission["satellites"][0], satellite_id="test-sat",
                                  inclination_deg=0, raan_deg=0)]
    mission["facilities"] = [dict(mission["facilities"][0], facility_id="test-target")]
    mission["assumptions"] = {"physics": "closed-form 500 km two-body circular orbit; synthetic"}
    radius = 6378137 + 500000
    rate = math.sqrt(3.986004418e14 / radius**3)
    times = [float(t) for t in range(0, math.ceil(duration), 30)] + [float(duration)]
    ephemeris = []
    for t in sorted(set(times)):
        angle = rate * t
        ephemeris.append({
            "satellite_id": "test-sat", "time_s": t, "frame": "GCRS",
            "x_m": radius * math.cos(angle), "y_m": radius * math.sin(angle), "z_m": 0,
            "vx_m_s": -radius * rate * math.sin(angle),
            "vy_m_s": radius * rate * math.cos(angle), "vz_m_s": 0,
        })
    inputs = {"ephemeris": ephemeris}
    if operation == "verify":
        inputs.update(observation_windows=[], maneuver_estimates=[], observation_schedule=[])
    return request, inputs


def add_observations(inputs):
    schedule = []
    windows = []
    for index, (start, end, mode) in enumerate(((600, 660, "inspection"),
                                                (900, 980, "quantification"))):
        window = f"test-window-{index}"
        schedule.append({"observation_id": f"test-observation-{index}",
                         "satellite_id": "test-sat", "facility_id": "test-target",
                         "window_id": window, "start_s": start, "end_s": end,
                         "mode": mode, "priority_score": 1})
        windows.append({"window_id": window, "satellite_id": "test-sat",
                        "facility_id": "test-target", "start_s": start, "end_s": end,
                        "off_nadir_max_deg": 0, "sun_elevation_min_deg": 45,
                        "cloud_fraction": 0})
    inputs["observation_schedule"] = schedule
    inputs["observation_windows"] = windows
    inputs["maneuver_estimates"] = [{
        "transition_id": "test-transition-0-1", "satellite_id": "test-sat",
        "from_window_id": "test-window-0", "to_window_id": "test-window-1",
        "reference_time_s": 100, "duration_s": 20, "energy_wh": 0.4,
        "peak_torque_nm": 0.01, "peak_momentum_nms": 0.02,
    }]


class AnalyticalBatteryTests(unittest.TestCase):
    def test_constant_surplus_closed_form(self):
        p = parameters()
        result = model.integrate_energy(60, 65, 25, 900, p)
        self.assertAlmostEqual(60 + (65 - 25) * 900 / 3600 * 0.9, result["energy_wh"], places=11)
        self.assertAlmostEqual(1, result["charge_loss_wh"], places=11)
        self.assertEqual(0, result["unserved_wh"])

    def test_constant_deficit_closed_form(self):
        result = model.integrate_energy(80, 10, 28, 1800, parameters())
        self.assertAlmostEqual(80 - (28 - 10) * 0.5 / 0.9, result["energy_wh"], places=11)
        self.assertAlmostEqual(1, result["discharge_loss_wh"], places=11)

    def test_night_hits_soc_floor_and_reports_unserved(self):
        p = parameters()
        result = model.integrate_energy(48, 0, 36, 3600, p)
        self.assertAlmostEqual(36, result["energy_wh"], places=11)
        self.assertAlmostEqual(36 - (48 - 36) * 0.9, result["unserved_wh"], places=11)
        self.assertAlmostEqual(1.2, result["discharge_loss_wh"], places=11)

    def test_charge_cap_reports_bus_curtailment(self):
        result = model.integrate_energy(110, 100, 20, 3600, parameters())
        self.assertAlmostEqual(114, result["energy_wh"], places=11)
        self.assertAlmostEqual(80 - 4 / 0.9, result["curtailed_wh"], places=11)
        self.assertAlmostEqual(4 / 0.9 - 4, result["charge_loss_wh"], places=11)

    def test_low_initial_soc_does_not_create_energy(self):
        result = model.integrate_energy(24, 0, 25, 3600, parameters())
        self.assertAlmostEqual(24, result["energy_wh"], places=11)
        self.assertAlmostEqual(25, result["unserved_wh"], places=11)

    def test_zero_net_load(self):
        result = model.integrate_energy(70, 25, 25, 987, parameters())
        self.assertAlmostEqual(70, result["energy_wh"], places=11)
        for key in ("unserved_wh", "curtailed_wh", "charge_loss_wh", "discharge_loss_wh"):
            self.assertEqual(0, result[key])

    def test_energy_balance_when_both_limits_are_active(self):
        energy = 60.0
        start = energy
        totals = {key: 0.0 for key in ("generated_wh", "load_wh", "unserved_wh",
                                     "curtailed_wh", "charge_loss_wh", "discharge_loss_wh")}
        for generation, load, duration in ((0, 50, 7200), (130, 10, 7200), (0, 20, 1800)):
            result = model.integrate_energy(energy, generation, load, duration, parameters())
            energy = result["energy_wh"]
            for key in totals:
                totals[key] += result[key]
        expected = (start + totals["generated_wh"] - totals["load_wh"] + totals["unserved_wh"]
                    - totals["curtailed_wh"] - totals["charge_loss_wh"] - totals["discharge_loss_wh"])
        self.assertAlmostEqual(expected, energy, places=10)

    def test_efficiency_and_capacity_sensitivity(self):
        p = parameters()
        inefficient = model.integrate_energy(80, 0, 20, 3600, dict(p, discharge_efficiency=0.8))
        efficient = model.integrate_energy(80, 0, 20, 3600, dict(p, discharge_efficiency=1))
        self.assertGreater(efficient["energy_wh"], inefficient["energy_wh"])
        small = model.integrate_energy(60, 0, 50, 3600, dict(p, battery_capacity_wh=100))
        large = model.integrate_energy(120, 0, 50, 3600, dict(p, battery_capacity_wh=200))
        self.assertGreater(small["unserved_wh"], large["unserved_wh"])


class PhysicalPowerTests(unittest.TestCase):
    def test_solar_distance_seasons_and_equatorial_frame(self):
        january = model.solar_vector("2026-01-03T00:00:00Z", 0)
        july = model.solar_vector("2026-07-04T00:00:00Z", 0)
        january_distance = math.sqrt(sum(value * value for value in january))
        july_distance = math.sqrt(sum(value * value for value in july))
        # Independent physical ranges, deliberately wider than ephemeris accuracy.
        self.assertTrue(146e9 < january_distance < 148e9)
        self.assertTrue(151e9 < july_distance < 153e9)
        self.assertGreater(july_distance, january_distance)
        self.assertGreater(model.solar_vector("2026-06-21T00:00:00Z", 0)[2], 0)
        self.assertLess(model.solar_vector("2026-12-21T00:00:00Z", 0)[2], 0)

    def test_budget_contract_and_snapshot_energy_definition(self):
        request, inputs = physical_request()
        original = deepcopy(request)
        result = model.run_model(request, inputs)
        self.assertEqual({"energy_budget"}, set(result))
        validate_artifact(result["energy_budget"], "energy_budget")
        self.assertEqual(original, request, "model must not mutate the hashed configuration")
        p = request["parameters"]
        for row in result["energy_budget"]:
            expected = max(0, row["soc_fraction"] - p["minimum_soc_fraction"]) * p["battery_capacity_wh"] * p["discharge_efficiency"]
            self.assertAlmostEqual(expected, row["usable_energy_wh"], places=9)

    def test_eclipse_generates_day_and_night(self):
        request, inputs = physical_request()
        result = model.simulate(request, inputs)
        rows = result["trace"]
        self.assertTrue(any(row["generation_w"] == 0 for row in rows))
        self.assertTrue(any(row["generation_w"] > 60 for row in rows))
        # Over a full revolution both shadow entry and exit must occur.
        illuminated = [row["generation_w"] > 0 for row in rows if row["dt_s"] > 0]
        self.assertGreaterEqual(sum(a != b for a, b in zip(illuminated, illuminated[1:])), 2)
        diag = result["diagnostics"]["test-sat"]
        self.assertAlmostEqual(0, diag["energy_balance_residual_wh"], places=8)

    def test_one_orbit_eclipse_duration_against_closed_form_geometry(self):
        earth_radius = 6378137.0
        radius = earth_radius + 500000
        period = 2 * math.pi * math.sqrt(radius**3 / 3.986004418e14)
        request, inputs = physical_request(period)
        result = model.simulate(request, inputs)
        actual = sum(row["dt_s"] for row in result["trace"] if not row["illuminated"])
        sun = model.solar_vector(request["mission"]["epoch_utc"], period / 2)
        sun_radius = math.sqrt(sum(value * value for value in sun))
        cos_beta = math.hypot(sun[0], sun[1]) / sun_radius
        # A circular orbit and fixed, distant point Sun have a closed form shadow
        # arc. The numerical model adds finite solar distance and daily Sun drift.
        half_arc = math.acos(math.sqrt(1 - (earth_radius / radius)**2) / cos_beta)
        expected = period * half_arc / math.pi
        self.assertAlmostEqual(expected, actual, delta=2.0)

    def test_no_schedule_verify_matches_baseline_budget(self):
        budget_request, inputs = physical_request()
        verify_request = deepcopy(budget_request)
        verify_request["operation"] = "verify"
        verify_inputs = dict(inputs, observation_windows=[], observation_schedule=[], maneuver_estimates=[])
        budget = model.run_model(budget_request, inputs)["energy_budget"]
        verify = model.run_model(verify_request, verify_inputs)
        self.assertEqual({"power_timeline", "power_assessment"}, set(verify))
        for name, value in verify.items():
            validate_artifact(value, name)
        b = {row["time_s"]: row for row in budget}
        v = {row["time_s"]: row for row in verify["power_timeline"]}
        self.assertEqual(set(b), set(v))
        for time in b:
            self.assertAlmostEqual(b[time]["soc_fraction"], v[time]["soc_fraction"], places=10)

    def test_imaging_and_maneuver_energy_are_incremental(self):
        request, inputs = physical_request(1800, "verify", battery_capacity_wh=1000)
        add_observations(inputs)
        result = model.simulate(request, inputs)
        diag = result["diagnostics"]["test-sat"]
        self.assertAlmostEqual(25 * 1800 / 3600, diag["baseline_wh"], places=9)
        self.assertAlmostEqual((35 * 60 + 55 * 80) / 3600, diag["imaging_wh"], places=9)
        self.assertAlmostEqual(0.4 + 0.1, diag["maneuver_wh"], places=9)
        self.assertAlmostEqual(diag["baseline_wh"] + diag["imaging_wh"] + diag["maneuver_wh"],
                               diag["load_wh"], places=8)
        # reference_time_s describes an estimate and must not move its load event.
        changed = deepcopy(inputs)
        changed["maneuver_estimates"][0]["reference_time_s"] = 1700
        changed_result = model.simulate(request, changed)
        self.assertEqual(result["outputs"], changed_result["outputs"])

    def test_communication_load_and_overlapping_events_add(self):
        events = [{"satellite_id": "test-sat", "start_s": 200, "end_s": 500},
                  {"satellite_id": "test-sat", "start_s": 400, "end_s": 600}]
        request, inputs = physical_request(900, "verify", communication_events=events)
        diag = model.simulate(request, inputs)["diagnostics"]["test-sat"]
        self.assertAlmostEqual(20 * 500 / 3600, diag["communication_wh"], places=9)

    def test_low_soc_and_energy_shortage_require_replan(self):
        request, inputs = physical_request(6000, "verify", initial_soc_fraction=0.2)
        result = model.run_model(request, inputs)
        assessment = result["power_assessment"]
        self.assertFalse(assessment["feasible"])
        self.assertTrue(assessment["requires_replan"])
        self.assertTrue(assessment["violations"])
        self.assertGreater(sum(row["unserved_energy_wh"] for row in result["power_timeline"]), 0)

    def test_assumed_bus_load_limit_is_reported(self):
        request, inputs = physical_request(1800, "verify", max_bus_load_w=50)
        add_observations(inputs)
        assessment = model.run_model(request, inputs)["power_assessment"]
        self.assertFalse(assessment["feasible"])
        self.assertTrue(assessment["requires_replan"])
        self.assertTrue(assessment["violations"])

    def test_time_step_convergence_across_eclipse_and_load_events(self):
        results = []
        for step in (80, 20, 5):
            request, inputs = physical_request(6000, "verify", integration_step_s=step,
                                              eclipse_search_step_s=step)
            add_observations(inputs)
            results.append(model.simulate(request, inputs)["diagnostics"]["test-sat"])
        for key in ("generated_wh", "final_energy_wh", "load_wh", "unserved_wh"):
            self.assertLess(abs(results[0][key] - results[2][key]), 0.02, key)
            self.assertLess(abs(results[1][key] - results[2][key]), 0.005, key)

    def test_short_fixture_cannot_be_extrapolated_to_24_hours(self):
        request, inputs = physical_request(6000)
        request["mission"]["duration_s"] = 86400
        with self.assertRaises(InterfaceError):
            model.run_model(request, inputs)

    def test_large_ephemeris_gap_is_rejected(self):
        request, inputs = physical_request(600)
        inputs["ephemeris"] = [inputs["ephemeris"][0], inputs["ephemeris"][-1]]
        with self.assertRaises(InterfaceError):
            model.run_model(request, inputs)

    def test_missing_policy_and_invalid_numeric_inputs_are_rejected(self):
        request, inputs = physical_request(600)
        bad_values = [("charge_efficiency", 0), ("discharge_efficiency", 1.01),
                      ("battery_capacity_wh", 0), ("baseline_load_w", float("nan")),
                      ("integration_step_s", -1)]
        for key, value in bad_values:
            with self.subTest(parameter=key):
                broken = deepcopy(request)
                broken["parameters"][key] = value
                with self.assertRaises(InterfaceError):
                    model.run_model(broken, inputs)
        broken = deepcopy(request)
        del broken["parameters"]["attitude_power_coupling"]
        with self.assertRaises(InterfaceError):
            model.run_model(broken, inputs)

    def test_malformed_communication_events_are_input_errors(self):
        request, inputs = physical_request(600)
        for events in ("not-a-list", [{}], ["not-an-event"], [{"satellite_id": [], "start_s": 0, "end_s": 1}]):
            with self.subTest(events=events):
                broken = deepcopy(request)
                broken["parameters"]["communication_events"] = events
                with self.assertRaises(InterfaceError) as caught:
                    model.run_model(broken, inputs)
                self.assertEqual("MODEL_INPUT_INVALID", caught.exception.code)


class ModelManifestTests(unittest.TestCase):
    def test_actual_model_manifest_keeps_science_status_and_hashes(self):
        base = ROOT / "outputs" / "_tests"
        if not base.resolve().is_relative_to(ROOT.resolve()):
            raise RuntimeError("Test output must remain inside power")
        base.mkdir(parents=True, exist_ok=True)
        root = base / f"model-{uuid4().hex}"
        root.mkdir()
        try:
            if not root.resolve().is_relative_to(base.resolve()):
                raise RuntimeError("Refusing cleanup outside module test outputs")
            request, inputs = physical_request(600, "verify")
            for artifact_type, rows in inputs.items():
                path = root / f"{artifact_type}.csv"
                write_artifact(path, artifact_type, rows)
                request["inputs"][artifact_type] = {
                    "path": path.name, "artifact_type": artifact_type, "source_kind": "synthetic",
                    "sha256": file_hash(path), "mission_sha256": canonical_hash(request["mission"]),
                    "contract_sha256": contract_hash(), "source_run_id": request["run_id"],
                }
            request_path = root / "request.json"
            request_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            result = run_module("power", ROOT, request_path, root / "new-result", "model", model.run_model)
            self.assertEqual("implemented", result["implementation_status"])
            self.assertEqual("passed", result["validation"]["interface"])
            self.assertEqual("not_assessed", result["validation"]["science"])
            self.assertEqual(canonical_hash(request["parameters"]), result["parameters_sha256"])
            self.assertEqual(request["parameters"], result["parameters"])
            self.assertEqual(request["inputs"]["ephemeris"]["sha256"], result["inputs"][0]["sha256"])
        finally:
            resolved = root.resolve()
            if not resolved.is_relative_to(base.resolve()) or resolved == base.resolve():
                raise RuntimeError("Refusing cleanup outside module test outputs")
            if resolved.exists():
                shutil.rmtree(resolved)


if __name__ == "__main__":
    unittest.main()
