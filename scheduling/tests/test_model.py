"""Adversarial model tests and a small independent permutation oracle."""
from copy import deepcopy
from itertools import permutations
import json
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.errors import InterfaceError
from _interface.runtime import load_inputs
from _interface.semantics import validate_relations
from _interface.validation import load_json, validate_artifact
from src.audit import audit_schedule
from src.model import run_model


def make_case(specifications=(("w1", 100, 120), ("w2", 150, 170)), *, capacity=10.0):
    """Use mission metadata from the preserved example; create new synthetic rows."""
    request = load_json(ROOT / "examples/request.json")
    request["inputs"] = {}
    request["parameters"] = {
        "algorithm": "exact", "requested_duration_s": 10.0,
        "observation_mode": "inspection", "observation_extra_power_w": 360.0,
        "configuration_status": "synthetic test assumptions; not flight hardware",
    }
    template = deepcopy(request["mission"]["facilities"][0])
    request["mission"]["facilities"] = []
    windows, tracking = [], []
    for index, (wid, start, end) in enumerate(specifications):
        fid = f"synthetic-test-facility-{index}"
        facility = dict(template, facility_id=fid, name=f"Synthetic test facility {index}")
        request["mission"]["facilities"].append(facility)
        windows.append({"window_id": wid, "satellite_id": "sat-A", "facility_id": fid,
                        "start_s": start, "end_s": end, "off_nadir_max_deg": 20.0,
                        "sun_elevation_min_deg": 40.0, "cloud_fraction": 0.0})
        tracking.append({"window_id": wid, "max_tracking_s": end - start,
                         "pointing_error_rad": 0.001, "peak_rate_rad_s": 0.01,
                         "peak_torque_nm": 0.01, "peak_momentum_nms": 0.01})
    transitions = []
    for first, second in permutations(windows, 2):
        transitions.append({"transition_id": f"{first['window_id']}--{second['window_id']}",
                            "satellite_id": "sat-A", "from_window_id": first["window_id"],
                            "to_window_id": second["window_id"], "reference_time_s": 0.0,
                            "duration_s": 0.0, "energy_wh": 0.0,
                            "peak_torque_nm": 0.01, "peak_momentum_nms": 0.01})
    budget = [{"satellite_id": "sat-A", "time_s": t, "generation_w": 80.0,
               "baseline_load_w": 25.0, "soc_fraction": 0.8,
               "usable_energy_wh": capacity} for t in (0.0, 1000.0)]
    inputs = {"observation_windows": windows, "tracking_capability": tracking,
              "maneuver_estimates": transitions, "energy_budget": budget}
    return request, inputs


def selected(output):
    return {row["window_id"] for row in output["observation_schedule"]}


def oracle_reward(request, inputs):
    """Enumerate every subset/order without calling any planner helper.

    Test cases here use integer times, complete fixed requested observations and
    time-independent energy. Earliest feasible placement dominates delayed
    placement for a fixed order under these assumptions.
    """
    windows = inputs["observation_windows"]
    costs = {(r["from_window_id"], r["to_window_id"]): r
             for r in inputs["maneuver_estimates"]}
    capacity = min(r["usable_energy_wh"] for r in inputs["energy_budget"])
    rewards = {w["window_id"]: request["parameters"]["facility_priorities"][
        w["facility_id"]]["base_priority"] for w in windows}
    best = 0.0
    for size in range(1, len(windows) + 1):
        for order in permutations(windows, size):
            finish = 0.0
            spent = 0.0
            feasible = True
            for index, window in enumerate(order):
                duration = 10.0
                if index:
                    maneuver = costs.get((order[index - 1]["window_id"], window["window_id"]))
                    if maneuver is None:
                        feasible = False
                        break
                    finish += maneuver["duration_s"]
                    spent += maneuver["energy_wh"]
                finish = max(finish, window["start_s"]) + duration
                spent += 1.0
                if finish > window["end_s"] or spent > capacity:
                    feasible = False
                    break
            if feasible:
                best = max(best, sum(rewards[w["window_id"]] for w in order))
    return best


class SchedulingModelTests(unittest.TestCase):
    def assert_audited(self, request, inputs, output):
        self.assertEqual({"observation_schedule", "scheduling_decisions"}, set(output))
        for name, value in output.items():
            validate_artifact(value, name)
        validate_relations(request, {**inputs, **output})
        audit = audit_schedule(request, inputs, output["observation_schedule"])
        self.assertEqual([], audit["violations"], json.dumps(audit, indent=2))
        self.assertIsNone(audit["metrics"]["physically_successful_observation_count"])

    def test_complete_outputs_no_mutation_and_independent_audit(self):
        request, inputs = make_case()
        before = deepcopy((request, inputs))
        output = run_model(request, inputs)
        self.assertEqual({"w1", "w2"}, selected(output))
        self.assertEqual(before, (request, inputs))
        self.assert_audited(request, inputs, output)
        self.assertEqual(2, len(output["scheduling_decisions"]["decisions"]))

    def test_requested_duration_is_never_silently_shortened(self):
        request, inputs = make_case((("too-short", 100, 109), ("untrackable", 150, 190)))
        inputs["tracking_capability"][1]["max_tracking_s"] = 9
        output = run_model(request, inputs)
        self.assertEqual(set(), selected(output))
        self.assertTrue(all(d["reason"] for d in output["scheduling_decisions"]["decisions"]))

    def test_missing_and_zero_tracking_excluded(self):
        request, inputs = make_case()
        inputs["tracking_capability"] = [dict(inputs["tracking_capability"][0], max_tracking_s=0)]
        self.assertEqual(set(), selected(run_model(request, inputs)))

    def test_missing_direction_cannot_be_replaced_with_zero_or_reverse_cost(self):
        request, inputs = make_case()
        inputs["maneuver_estimates"] = [r for r in inputs["maneuver_estimates"]
                                         if r["from_window_id"] == "w2"]
        output = run_model(request, inputs)
        self.assertEqual(1, len(selected(output)))
        reasons = " ".join(d["reason"] for d in output["scheduling_decisions"]["decisions"])
        self.assertTrue("transition" in reasons.lower() or "maneuver" in reasons.lower())
        self.assert_audited(request, inputs, output)

    def test_maneuver_and_additional_settling_delay_second_start(self):
        request, inputs = make_case((("w1", 100, 110), ("w2", 111, 150)))
        request["parameters"]["extra_settling_s"] = 3
        for row in inputs["maneuver_estimates"]:
            row["duration_s"] = 20
        output = run_model(request, inputs)
        self.assertEqual({"w1", "w2"}, selected(output))
        rows = sorted(output["observation_schedule"], key=lambda r: r["start_s"])
        self.assertGreaterEqual(rows[1]["start_s"] - rows[0]["end_s"], 23)
        self.assert_audited(request, inputs, output)

    def test_overlapping_satellites_are_independent(self):
        request, inputs = make_case((("w1", 100, 110), ("w2", 100, 110)))
        inputs["observation_windows"][1]["satellite_id"] = "sat-B"
        inputs["maneuver_estimates"] = []
        inputs["energy_budget"] += [dict(row, satellite_id="sat-B")
                                     for row in list(inputs["energy_budget"])]
        output = run_model(request, inputs)
        self.assertEqual(2, len(selected(output)))
        self.assert_audited(request, inputs, output)

    def test_snapshot_energy_never_added_and_sampling_density_invariant(self):
        request, inputs = make_case(capacity=0.9)
        self.assertEqual(set(), selected(run_model(request, inputs)))
        inputs["energy_budget"] += [dict(inputs["energy_budget"][0], time_s=t)
                                     for t in range(1, 1000, 20)]
        self.assertEqual(set(), selected(run_model(request, inputs)))

    def test_full_budget_minimum_even_if_low_sample_after_observations(self):
        request, inputs = make_case(capacity=100)
        inputs["energy_budget"][-1]["usable_energy_wh"] = 0.5
        self.assertEqual(set(), selected(run_model(request, inputs)))

    def test_observation_and_maneuver_extra_energy_both_charged_once(self):
        request, inputs = make_case(capacity=2.2)
        for row in inputs["maneuver_estimates"]:
            row["energy_wh"] = 0.4
        output = run_model(request, inputs)
        self.assertEqual(1, len(selected(output)))
        self.assert_audited(request, inputs, output)

    def test_baseline_and_generation_not_recharged_or_recredited(self):
        request, inputs = make_case(capacity=2.01)
        original = run_model(request, inputs)
        for row in inputs["energy_budget"]:
            row["baseline_load_w"] = 1000000
            row["generation_w"] = 0
            row["soc_fraction"] = 0.01
        changed = run_model(request, inputs)
        self.assertEqual(original, changed)
        self.assertEqual(2, len(selected(changed)))

    def test_budget_coverage_is_required(self):
        request, inputs = make_case()
        inputs["energy_budget"][0]["time_s"] = 200
        self.assertEqual(set(), selected(run_model(request, inputs)))

    def test_reference_time_never_changes_pair_selection_or_schedule(self):
        request, inputs = make_case()
        original = run_model(request, inputs)
        for index, row in enumerate(inputs["maneuver_estimates"]):
            row["reference_time_s"] = 900 + index
        self.assertEqual(original, run_model(request, inputs))

    def test_duplicate_pair_cost_refused_even_at_different_reference_time(self):
        request, inputs = make_case()
        duplicate = dict(inputs["maneuver_estimates"][0], transition_id="duplicate", reference_time_s=999)
        inputs["maneuver_estimates"].append(duplicate)
        with self.assertRaises(InterfaceError):
            run_model(request, inputs)

    def test_power_feedback_alias_loads_as_artifact_type(self):
        path = ROOT / "examples/request.json"
        _, inputs, _ = load_inputs(load_json(path), path)
        self.assertIn("power_assessment", inputs)
        self.assertNotIn("power_feedback", inputs)
        request, case = make_case()
        case["power_assessment"] = {"feasible": False, "requires_replan": True,
                                    "violations": [{"satellite_id": "sat-A", "time_s": 100,
                                                    "code": "SOC", "message": "synthetic failure"}],
                                    "note": "Synthetic power failure."}
        output = run_model(request, case)
        self.assertEqual(set(), selected(output))
        self.assertTrue(all(d["decision"] == "deferred"
                            for d in output["scheduling_decisions"]["decisions"]))

    def test_unscoped_failing_feedback_blocks_all(self):
        request, inputs = make_case()
        inputs["power_assessment"] = {"feasible": False, "requires_replan": False,
                                      "violations": [], "note": "Unscoped failure."}
        self.assertEqual(set(), selected(run_model(request, inputs)))

    def test_unknown_satellite_in_failing_feedback_is_conservative(self):
        request, inputs = make_case()
        inputs["power_assessment"] = {"feasible": False, "requires_replan": True,
                                      "violations": [{"satellite_id": "unknown-sat", "time_s": 100,
                                                      "code": "SOC", "message": "bad reference"}],
                                      "note": "Unknown satellite must not bypass failure."}
        try:
            output = run_model(request, inputs)
        except InterfaceError:
            return
        self.assertEqual(set(), selected(output))

    def test_window_mode_duration_and_power_are_parameterized(self):
        request, inputs = make_case((("w1", 100, 140),), capacity=0.5)
        request["parameters"]["window_parameters"] = {
            "w1": {"mode": "quantification", "requested_duration_s": 20,
                   "observation_extra_power_w": 72}}
        output = run_model(request, inputs)
        row = output["observation_schedule"][0]
        self.assertEqual("quantification", row["mode"])
        self.assertEqual(20, row["end_s"] - row["start_s"])
        self.assert_audited(request, inputs, output)

    def test_cloud_failed_unavailable_and_elapsed_windows(self):
        request, inputs = make_case((("cloud", 100, 120), ("failed", 140, 160),
                                     ("unavailable", 180, 200), ("elapsed", 220, 240),
                                     ("future", 300, 320)))
        inputs["observation_windows"][0]["cloud_fraction"] = 0.9
        request["parameters"].update(failed_window_ids=["failed"],
                                     unavailable_window_ids=["unavailable"], replan_time_s=250)
        output = run_model(request, inputs)
        self.assertEqual({"future"}, selected(output))
        self.assert_audited(request, inputs, output)

    def test_replan_can_use_unelapsed_remainder_of_active_window(self):
        request, inputs = make_case((("active", 100, 120),))
        request["parameters"]["replan_time_s"] = 105
        output = run_model(request, inputs)
        self.assertEqual({"active"}, selected(output))
        row = output["observation_schedule"][0]
        self.assertEqual((105, 115), (row["start_s"], row["end_s"]))
        self.assert_audited(request, inputs, output)

    def test_mission_geometry_and_illumination_limits_remain_hard_constraints(self):
        request, inputs = make_case()
        inputs["observation_windows"][0]["off_nadir_max_deg"] = 31
        inputs["observation_windows"][1]["sun_elevation_min_deg"] = 29
        self.assertEqual(set(), selected(run_model(request, inputs)))

    def test_urgent_priority_changes_choice_without_relaxing_constraints(self):
        request, inputs = make_case((("routine", 100, 110), ("urgent", 100, 110)))
        urgent = inputs["observation_windows"][1]["facility_id"]
        request["parameters"]["facility_priorities"] = {urgent: {"repair_confirmation": True}}
        output = run_model(request, inputs)
        self.assertEqual({"urgent"}, selected(output))
        self.assert_audited(request, inputs, output)

    def test_algorithms_are_deterministic_and_obey_same_constraints(self):
        request, inputs = make_case()
        for algorithm in ("fixed_order", "greedy", "transition_aware", "exact"):
            with self.subTest(algorithm=algorithm):
                request["parameters"]["algorithm"] = algorithm
                output = run_model(request, inputs)
                self.assertEqual(output, run_model(request, inputs))
                shuffled = deepcopy(inputs)
                for rows in shuffled.values():
                    if isinstance(rows, list):
                        rows.reverse()
                reordered = run_model(request, shuffled)
                self.assertEqual(output["observation_schedule"], reordered["observation_schedule"])
                self.assert_audited(request, inputs, output)

    def test_exact_matches_independent_exhaustive_oracle(self):
        for seed in range(8):
            with self.subTest(seed=seed):
                rng = random.Random(seed)
                specifications = [(f"w{i}", start := rng.randrange(20, 110), start + rng.randrange(10, 60))
                                  for i in range(5)]
                request, inputs = make_case(specifications, capacity=rng.choice((2.4, 3.5, 5.2)))
                request["parameters"]["facility_priorities"] = {
                    row["facility_id"]: {"base_priority": rng.randrange(1, 12)}
                    for row in inputs["observation_windows"]}
                inputs["maneuver_estimates"] = [row for row in inputs["maneuver_estimates"]
                                                 if rng.random() > 0.2]
                for row in inputs["maneuver_estimates"]:
                    row["duration_s"] = rng.randrange(0, 12)
                    row["energy_wh"] = rng.choice((0, 0.1, 0.3))
                output = run_model(request, inputs)
                self.assertEqual(oracle_reward(request, inputs),
                                 sum(row["priority_score"] for row in output["observation_schedule"]))
                self.assert_audited(request, inputs, output)

    def test_priority_arithmetic_risk_age_repair_and_weights(self):
        request, inputs = make_case((("w1", 200, 250),))
        fid = inputs["observation_windows"][0]["facility_id"]
        request["parameters"].update(
            replan_time_s=200, age_scale_s=500,
            priority_weights={"base": 2, "risk": 3, "age": 4, "repair": 7},
            facility_priorities={fid: {"base_priority": 1.5, "risk_score": 2,
                                       "last_observed_s": -800, "repair_confirmation": True}})
        output = run_model(request, inputs)
        # Age=(200-(-800))/500=2; reward=2*1.5+3*2+4*2+7=24.
        self.assertEqual(24, output["observation_schedule"][0]["priority_score"])
        self.assert_audited(request, inputs, output)

    def test_missing_priority_evidence_is_labeled_synthetic(self):
        request, inputs = make_case((("w1", 100, 140),))
        del request["parameters"]["observation_extra_power_w"]
        del request["parameters"]["observation_mode"]
        output = run_model(request, inputs)
        self.assertEqual(1, output["observation_schedule"][0]["priority_score"])
        reason = output["scheduling_decisions"]["decisions"][0]["reason"]
        self.assertIn("synthetic_defaults", reason)
        self.assertIn("synthetic_observation_extra_power_w=20", reason)
        self.assertIn("initial_acquisition_unassessed", reason)
        self.assertIn("candidate_requires_power_verify", reason)

    def test_invalid_parameters_are_explicit_errors(self):
        invalid = [
            {"requested_duration_s": 0}, {"requested_duration_s": True},
            {"requested_duration_s": float("nan")}, {"observation_extra_power_w": -1},
            {"observation_mode": "undefined"}, {"algorithm": "nearest_reference_time"},
            {"age_scale_s": 0}, {"max_cloud_fraction": 1.1},
            {"replan_time_s": -1}, {"energy_reserve_wh": -1},
            {"beam_width": 1.5}, {"max_search_nodes": 0},
            {"priority_weights": {"risk": -1}}, {"priority_weights": {"unknown": 1}},
            {"failed_window_ids": ["unknown-window"]},
            {"window_parameters": {"unknown-window": {"mode": "inspection"}}},
            {"window_parameters": {"w1": {"unknown-field": 1}}},
        ]
        for update in invalid:
            with self.subTest(update=update):
                request, inputs = make_case()
                request["parameters"].update(update)
                with self.assertRaises(InterfaceError):
                    run_model(request, inputs)

    def test_future_last_observation_is_not_valid_priority_evidence(self):
        request, inputs = make_case((("w1", 200, 250),))
        fid = inputs["observation_windows"][0]["facility_id"]
        request["parameters"].update(replan_time_s=200,
                                     facility_priorities={fid: {"last_observed_s": 201}})
        with self.assertRaises(InterfaceError):
            run_model(request, inputs)

    def test_exact_search_limit_raises_without_claiming_optimality(self):
        request, inputs = make_case()
        request["parameters"]["max_search_nodes"] = 1
        with self.assertRaises(InterfaceError) as caught:
            run_model(request, inputs)
        self.assertEqual("SCHEDULING_SEARCH_LIMIT", caught.exception.code)

    def test_beam_search_limit_is_disclosed_on_candidate(self):
        request, inputs = make_case()
        request["parameters"].update(algorithm="transition_aware", max_search_nodes=1)
        output = run_model(request, inputs)
        # The cap applies to beam expansions; the feasible baseline incumbent
        # remains available even when only one beam extension was attempted.
        self.assertEqual({"w1", "w2"}, selected(output))
        reason = next(d["reason"] for d in output["scheduling_decisions"]["decisions"]
                      if d["decision"] == "selected")
        self.assertIn("node_limit_reached", reason)
        self.assertIn("optimality_not_claimed", reason)
        self.assertIn("nodes=1", reason)
        self.assertIn("baseline_guard=fixed_order,greedy", reason)
        self.assertIn("retained_strategy=fixed_order", reason)
        self.assert_audited(request, inputs, output)

    def test_beam_guard_retains_greedy_when_search_cap_misses_late_high_reward(self):
        request, inputs = make_case(capacity=1.1)
        request["parameters"].update(algorithm="transition_aware", max_search_nodes=1,
                                     facility_priorities={inputs["observation_windows"][1]["facility_id"]:
                                                          {"base_priority": 9}})
        output = run_model(request, inputs)
        self.assertEqual({"w2"}, selected(output))
        reason = next(d["reason"] for d in output["scheduling_decisions"]["decisions"]
                      if d["decision"] == "selected")
        self.assertIn("retained_strategy=greedy", reason)
        self.assertIn("node_limit_reached", reason)
        self.assert_audited(request, inputs, output)

    def test_beam_can_improve_both_baseline_incumbents(self):
        request, inputs = make_case((("long", 10, 80), ("short1", 20, 30), ("short2", 40, 50)))
        request["parameters"].update(
            window_parameters={"long": {"requested_duration_s": 60}},
            facility_priorities={window["facility_id"]: {"base_priority": 9 if window["window_id"] == "long" else 8}
                                 for window in inputs["observation_windows"]})
        for algorithm in ("fixed_order", "greedy"):
            request["parameters"]["algorithm"] = algorithm
            baseline = run_model(request, inputs)
            self.assertEqual(9, sum(row["priority_score"] for row in baseline["observation_schedule"]))
        request["parameters"]["algorithm"] = "transition_aware"
        output = run_model(request, inputs)
        self.assertEqual({"short1", "short2"}, selected(output))
        self.assertEqual(16, sum(row["priority_score"] for row in output["observation_schedule"]))
        reasons = [d["reason"] for d in output["scheduling_decisions"]["decisions"]
                   if d["decision"] == "selected"]
        self.assertTrue(all("retained_strategy=beam_search" in reason for reason in reasons))
        self.assert_audited(request, inputs, output)

    def test_default_beam_guard_never_loses_to_baselines_on_seeded_cases(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                rng = random.Random(1000 + seed)
                specifications = [(f"w{i}", start := rng.randrange(20, 130), start + rng.randrange(10, 70))
                                  for i in range(6)]
                request, inputs = make_case(specifications, capacity=rng.choice((2.4, 3.5, 5.2)))
                request["parameters"].update(
                    beam_width=1, max_search_nodes=4,
                    facility_priorities={window["facility_id"]: {"base_priority": rng.randrange(1, 12)}
                                         for window in inputs["observation_windows"]})
                inputs["maneuver_estimates"] = [row for row in inputs["maneuver_estimates"]
                                                 if rng.random() > 0.25]
                for row in inputs["maneuver_estimates"]:
                    row["duration_s"] = rng.randrange(0, 12)
                    row["energy_wh"] = rng.choice((0, 0.1, 0.3))
                baseline_rewards = []
                for algorithm in ("fixed_order", "greedy"):
                    request["parameters"]["algorithm"] = algorithm
                    baseline = run_model(request, inputs)
                    self.assert_audited(request, inputs, baseline)
                    baseline_rewards.append(sum(row["priority_score"] for row in baseline["observation_schedule"]))
                del request["parameters"]["algorithm"]
                output = run_model(request, inputs)
                reward = sum(row["priority_score"] for row in output["observation_schedule"])
                self.assertGreaterEqual(reward, max(baseline_rewards))
                self.assert_audited(request, inputs, output)

    def test_default_beam_guard_recovers_stress_120_window_baseline_reward(self):
        path = ROOT / "synthetic/stress_120_windows/request.json"
        request = load_json(path)
        _, inputs, _ = load_inputs(request, path)
        rewards = {}
        for algorithm in ("fixed_order", "greedy"):
            request["parameters"]["algorithm"] = algorithm
            baseline = run_model(request, inputs)
            self.assert_audited(request, inputs, baseline)
            rewards[algorithm] = sum(row["priority_score"] for row in baseline["observation_schedule"])
        self.assertAlmostEqual(342.675, rewards["fixed_order"], places=9)
        self.assertAlmostEqual(113.347, rewards["greedy"], places=9)
        del request["parameters"]["algorithm"]
        output = run_model(request, inputs)
        self.assert_audited(request, inputs, output)
        reward = sum(row["priority_score"] for row in output["observation_schedule"])
        self.assertGreaterEqual(reward, max(rewards.values()))
        self.assertGreaterEqual(reward, 342.675)

    def test_exact_window_count_bound_is_explicit(self):
        request, inputs = make_case(tuple((f"w{i}", 20 * i + 10, 20 * i + 20) for i in range(10)))
        with self.assertRaises(InterfaceError):
            run_model(request, inputs)

    def test_energy_reserve_reduces_capacity_once(self):
        request, inputs = make_case(capacity=2.1)
        request["parameters"]["energy_reserve_wh"] = 0.2
        output = run_model(request, inputs)
        self.assertEqual(1, len(selected(output)))
        self.assert_audited(request, inputs, output)

    def test_decimal_duration_does_not_exceed_tracking_after_serialization(self):
        request, inputs = make_case((("decimal", 0.1, 1.0),))
        request["parameters"]["requested_duration_s"] = 0.2
        inputs["tracking_capability"][0]["max_tracking_s"] = 0.2
        output = run_model(request, inputs)
        self.assertEqual({"decimal"}, selected(output))
        row = output["observation_schedule"][0]
        actual = row["end_s"] - row["start_s"]
        self.assertLessEqual(actual, 0.2)
        self.assertAlmostEqual(0.2, actual, delta=1e-8)
        self.assert_audited(request, inputs, output)

    def test_decimal_transition_gap_satisfies_strict_shared_interface(self):
        request, inputs = make_case((("a", 0.0, 1.0), ("b", 0.4, 2.0)))
        request["parameters"]["requested_duration_s"] = 0.4
        for row in inputs["maneuver_estimates"]:
            row["duration_s"] = 0.1
        output = run_model(request, inputs)
        self.assertEqual({"a", "b"}, selected(output))
        first, second = sorted(output["observation_schedule"], key=lambda row: row["start_s"])
        self.assertGreaterEqual(second["start_s"] - first["end_s"], 0.1)
        for row in (first, second):
            self.assertAlmostEqual(0.4, row["end_s"] - row["start_s"], delta=1e-8)
        self.assert_audited(request, inputs, output)

    def test_decimal_observation_can_fit_exact_window_endpoint(self):
        request, inputs = make_case((("endpoint", 0.3, 0.9),))
        request["parameters"]["requested_duration_s"] = 0.6
        inputs["tracking_capability"][0]["max_tracking_s"] = 0.6
        output = run_model(request, inputs)
        self.assertEqual({"endpoint"}, selected(output))
        row = output["observation_schedule"][0]
        self.assertLessEqual(row["end_s"], 0.9)
        self.assertAlmostEqual(0.6, row["end_s"] - row["start_s"], delta=1e-8)
        self.assert_audited(request, inputs, output)

    def test_unrepresentable_tiny_duration_is_excluded_with_reason(self):
        request, inputs = make_case((("unrepresentable", 80000.0, 80010.0),))
        request["parameters"]["requested_duration_s"] = 1e-20
        inputs["tracking_capability"][0]["max_tracking_s"] = 1e-20
        inputs["energy_budget"][-1]["time_s"] = 86400.0
        output = run_model(request, inputs)
        self.assertEqual(set(), selected(output))
        reason = output["scheduling_decisions"]["decisions"][0]["reason"].lower()
        self.assertTrue("numeric" in reason or "resolution" in reason or "represent" in reason)
        self.assert_audited(request, inputs, output)


class IndependentAuditTests(unittest.TestCase):
    def test_detects_containment_overlap_missing_maneuver_and_energy(self):
        request, inputs = make_case(capacity=0.5)
        inputs["maneuver_estimates"] = []
        schedule = [{"observation_id": "o1", "satellite_id": "sat-A",
                     "facility_id": inputs["observation_windows"][0]["facility_id"],
                     "window_id": "w1", "start_s": 99, "end_s": 109,
                     "mode": "inspection", "priority_score": 1},
                    {"observation_id": "o2", "satellite_id": "sat-A",
                     "facility_id": inputs["observation_windows"][1]["facility_id"],
                     "window_id": "w2", "start_s": 105, "end_s": 115,
                     "mode": "inspection", "priority_score": 1}]
        codes = {v["code"] for v in audit_schedule(request, inputs, schedule)["violations"]}
        self.assertTrue({"OUTSIDE_WINDOW", "OVERLAP", "MISSING_MANEUVER", "ENERGY_CAPACITY"} <= codes)

    def test_energy_metric_uses_extra_energy_only(self):
        request, inputs = make_case()
        rows = []
        for i, window in enumerate(inputs["observation_windows"]):
            rows.append({"observation_id": f"o{i}", "satellite_id": "sat-A",
                         "facility_id": window["facility_id"], "window_id": window["window_id"],
                         "start_s": window["start_s"], "end_s": window["start_s"] + 10,
                         "mode": "inspection", "priority_score": 1})
        inputs["maneuver_estimates"][0]["energy_wh"] = 0.25
        result = audit_schedule(request, inputs, rows)
        self.assertEqual([], result["violations"])
        self.assertAlmostEqual(2.25, result["metrics"]["energy_by_satellite_wh"]["sat-A"])
        self.assertEqual(10, result["metrics"]["resource_capacity_by_satellite_wh"]["sat-A"])

    def test_priority_metric_recomputed_even_if_output_score_is_inflated(self):
        request, inputs = make_case((("w1", 100, 140),))
        window = inputs["observation_windows"][0]
        schedule = [{"observation_id": "o1", "satellite_id": "sat-A",
                     "facility_id": window["facility_id"], "window_id": "w1",
                     "start_s": 100, "end_s": 110, "mode": "inspection", "priority_score": 999}]
        result = audit_schedule(request, inputs, schedule)
        self.assertIn("PRIORITY_SCORE", {v["code"] for v in result["violations"]})
        self.assertEqual(1, result["metrics"]["weighted_reward"])
        self.assertEqual(999, result["metrics"]["reported_weighted_reward"])

    def test_independently_detects_geometry_and_illumination_violations(self):
        request, inputs = make_case((("w1", 100, 140),))
        window = inputs["observation_windows"][0]
        window.update(off_nadir_max_deg=31, sun_elevation_min_deg=29)
        schedule = [{"observation_id": "o1", "satellite_id": "sat-A",
                     "facility_id": window["facility_id"], "window_id": "w1",
                     "start_s": 100, "end_s": 110, "mode": "inspection", "priority_score": 1}]
        result = audit_schedule(request, inputs, schedule)
        self.assertTrue({"OFF_NADIR_LIMIT", "SUN_ELEVATION_LIMIT"}
                        <= {v["code"] for v in result["violations"]})


if __name__ == "__main__":
    unittest.main()
