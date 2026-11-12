"""Regression checks for the v1.1 single-cost maneuver policy.

The 125 s gap and 20/200 s estimates reproduce the transition_order_probe in
.review/framework_validation/execution_evidence.json. Cases are defined here so
the test does not depend on that external review artifact or shared bundles.
"""

from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from interface_sdk.errors import InterfaceError
from interface_sdk.semantics import validate_relations


class ManeuverCostPolicyTests(unittest.TestCase):
    def setUp(self):
        # Only semantic inputs are needed: these tests intentionally call the
        # canonical validator directly and create no temporary directories.
        self.request = {"mission": {
            "duration_s": 1000,
            "satellites": [{"satellite_id": "sat-A"}, {"satellite_id": "sat-B"}],
            "facilities": [{"facility_id": "fixture-facility-001"},
                           {"facility_id": "fixture-facility-002"}],
        }}
        self.windows = [
            {"window_id": "window-A1", "satellite_id": "sat-A",
             "facility_id": "fixture-facility-001", "start_s": 100, "end_s": 220},
            {"window_id": "window-A2", "satellite_id": "sat-A",
             "facility_id": "fixture-facility-002", "start_s": 230, "end_s": 350},
        ]
        self.schedule = [
            {"observation_id": "obs-001", "satellite_id": "sat-A",
             "facility_id": "fixture-facility-001", "window_id": "window-A1",
             "start_s": 110, "end_s": 115},
            {"observation_id": "obs-002", "satellite_id": "sat-A",
             "facility_id": "fixture-facility-002", "window_id": "window-A2",
             "start_s": 240, "end_s": 245},
        ]
        self.near = {
            "transition_id": "sample-near-observation", "satellite_id": "sat-A",
            "from_window_id": "window-A1", "to_window_id": "window-A2",
            "reference_time_s": 115, "duration_s": 20, "energy_wh": 0.1,
            "peak_torque_nm": 0.01, "peak_momentum_nms": 0.03,
        }
        self.far = {**self.near, "transition_id": "sample-at-another-time",
                    "reference_time_s": 800, "duration_s": 200}

    def scenario(self, costs):
        return {"observation_windows": self.windows,
                "observation_schedule": self.schedule, "maneuver_estimates": costs}

    def test_probe_near_then_far_rejects_duplicate_costs(self):
        self.assertEqual(125, self.schedule[1]["start_s"] - self.schedule[0]["end_s"])
        with self.assertRaisesRegex(InterfaceError, "Duplicate maneuver cost"):
            validate_relations(self.request, self.scenario([self.near, self.far]))

    def test_probe_far_then_near_also_rejects_duplicate_costs(self):
        # Previously this order silently replaced the expensive row with 20 s.
        with self.assertRaisesRegex(InterfaceError, "Duplicate maneuver cost"):
            validate_relations(self.request, self.scenario([self.far, self.near]))

    def test_duplicates_are_rejected_without_windows_or_schedule(self):
        identical_cost = {**self.near, "transition_id": "same-cost-new-id"}
        for rows in ([self.near, self.far], [self.far, self.near],
                     [self.near, identical_cost]):
            with self.subTest(reference_times=[r["reference_time_s"] for r in rows]):
                with self.assertRaisesRegex(InterfaceError, "Duplicate maneuver cost"):
                    validate_relations(self.request, {"maneuver_estimates": rows})

    def test_one_20_second_cost_fits_the_125_second_gap(self):
        validate_relations(self.request, self.scenario([self.near]))

    def test_one_200_second_cost_exceeds_the_125_second_gap(self):
        # reference_time_s=800 does not exclude this constant cost from use.
        with self.assertRaisesRegex(InterfaceError, "Insufficient transition time"):
            validate_relations(self.request, self.scenario([self.far]))

    def test_transition_lookup_is_scoped_to_the_satellite(self):
        cost_a = self.near
        cost_b = {**self.far, "transition_id": "sat-B-same-window-labels",
                  "satellite_id": "sat-B"}
        # No observation_windows are supplied: the lookup must still retain
        # satellite identity instead of letting another satellite overwrite it.
        validate_relations(self.request, {"maneuver_estimates": [cost_a, cost_b],
                                         "observation_schedule": self.schedule})
        schedule_b = [{**row, "satellite_id": "sat-B"} for row in self.schedule]
        with self.assertRaisesRegex(InterfaceError, "Insufficient transition time"):
            validate_relations(self.request, {"maneuver_estimates": [cost_b, cost_a],
                                             "observation_schedule": schedule_b})

    def test_opposite_directions_are_distinct_cost_pairs(self):
        reverse = {**self.near, "transition_id": "reverse-direction",
                   "from_window_id": "window-A2", "to_window_id": "window-A1"}
        validate_relations(self.request, self.scenario([self.near, reverse]))


if __name__ == "__main__":
    unittest.main()
