"""Proposal pp.17-19 scheduling features (all opt-in; defaults unchanged)."""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.errors import InterfaceError
from src.cloud_inputs import window_cloud_from_grid
from src.audit import audit_schedule
from src.model import run_model

_spec = importlib.util.spec_from_file_location("sched_test_model", Path(__file__).with_name("test_model.py"))
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)
make_case, selected = _helpers.make_case, _helpers.selected


def rows(output):
    return {r["window_id"]: r for r in output["observation_schedule"]}


def reasons(output):
    return {d["window_id"]: d["reason"] for d in output["scheduling_decisions"]["decisions"]}


class PrioritySlewTests(unittest.TestCase):
    def test_highest_priority_in_pass_first_then_shortest_slew(self):
        # Three overlapping windows in one pass; only two fit.
        request, inputs = make_case((("a", 0, 40), ("b", 0, 40), ("c", 0, 40)), capacity=100)
        request["parameters"].update(algorithm="priority_slew", requested_duration_s=15, observation_extra_power_w=1)
        f = [x["facility_id"] for x in request["mission"]["facilities"]]
        request["parameters"]["facility_priorities"] = {f[0]: {"base_priority": 1}, f[1]: {"base_priority": 5},
                                                        f[2]: {"base_priority": 3}}
        for t in inputs["maneuver_estimates"]:
            t["duration_s"] = 5.0
        out = run_model(request, inputs)
        order = [r["window_id"] for r in sorted(out["observation_schedule"], key=lambda r: r["start_s"])]
        self.assertEqual(["b", "c"], order)
        self.assertIn("priority_slew", reasons(out)["b"])

    def test_tie_goes_to_shorter_slew(self):
        request, inputs = make_case((("a", 0, 100), ("b", 0, 100), ("c", 0, 100)), capacity=100)
        request["parameters"].update(algorithm="priority_slew", requested_duration_s=10, observation_extra_power_w=1)
        f = [x["facility_id"] for x in request["mission"]["facilities"]]
        request["parameters"]["facility_priorities"] = {f[0]: {"base_priority": 9}, f[1]: {"base_priority": 1},
                                                        f[2]: {"base_priority": 1}}
        for t in inputs["maneuver_estimates"]:
            t["duration_s"] = 30.0 if t["to_window_id"] == "b" else 5.0
        out = run_model(request, inputs)
        order = [r["window_id"] for r in sorted(out["observation_schedule"], key=lambda r: r["start_s"])]
        self.assertEqual(["a", "c", "b"], order)


class ModeTests(unittest.TestCase):
    def setUp(self):
        self.request, self.inputs = make_case((("leak", 0, 200), ("routine", 300, 500), ("short", 600, 650)),
                                              capacity=100)
        p = self.request["parameters"]
        for k in ("requested_duration_s", "observation_mode"):
            p.pop(k)
        p.update(mode_policy="auto", observation_extra_power_w=20)
        f = [x["facility_id"] for x in self.request["mission"]["facilities"]]
        p["facility_priorities"] = {f[0]: {"leak_suspected": True}, f[2]: {"leak_suspected": True}}

    def test_leak_gets_80s_quantification_routine_gets_5s_inspection(self):
        out = rows(run_model(self.request, self.inputs))
        self.assertEqual("quantification", out["leak"]["mode"])
        self.assertAlmostEqual(80, out["leak"]["end_s"] - out["leak"]["start_s"])
        self.assertEqual("inspection", out["routine"]["mode"])
        self.assertAlmostEqual(5, out["routine"]["end_s"] - out["routine"]["start_s"])

    def test_window_too_short_for_quantification_falls_back_to_inspection(self):
        out = run_model(self.request, self.inputs)
        self.assertEqual("inspection", rows(out)["short"]["mode"])
        self.assertIn("shorter_than_quantification", reasons(out)["short"])

    def test_independent_audit_accepts_auto_modes(self):
        out = run_model(self.request, self.inputs)
        self.assertEqual([], audit_schedule(self.request, self.inputs, out["observation_schedule"])["violations"])

    def test_low_energy_day_uses_inspection(self):
        self.request["parameters"]["low_energy_threshold_wh"] = 1000
        out = run_model(self.request, self.inputs)
        self.assertEqual("inspection", rows(out)["leak"]["mode"])
        self.assertIn("low_energy_day", reasons(out)["leak"])

    def test_explicit_window_override_still_wins(self):
        self.request["parameters"]["window_parameters"] = {"routine": {"mode": "quantification"}}
        self.assertEqual(80, round(rows(run_model(self.request, self.inputs))["routine"]["end_s"]
                                   - rows(run_model(self.request, self.inputs))["routine"]["start_s"]))


class CloudWheelStarTrackerTests(unittest.TestCase):
    def case(self):
        request, inputs = make_case((("w1", 100, 140), ("w2", 150, 190)), capacity=100)
        request["parameters"]["observation_extra_power_w"] = 1
        return request, inputs

    def test_lookahead_cloud_drops_target(self):
        request, inputs = self.case()
        request["parameters"]["lookahead_cloud_fraction"] = {"w1": 0.9}
        out = run_model(request, inputs)
        self.assertEqual({"w2"}, selected(out))
        self.assertIn("lookahead_cloud_limit", reasons(out)["w1"])

    def test_pre_pass_cloud_overrides_window_estimate_and_lookahead_wins(self):
        request, inputs = self.case()
        request["parameters"]["pre_pass_cloud_fraction"] = {"w1": 0.8, "w2": 0.8}
        request["parameters"]["lookahead_cloud_fraction"] = {"w2": 0.1}
        out = run_model(request, inputs)
        self.assertEqual({"w2"}, selected(out))
        self.assertIn("GK2A", reasons(out)["w1"])

    def test_star_tracker_blocked_window_and_transition(self):
        request, inputs = self.case()
        request["parameters"]["star_tracker_blocked_windows"] = ["w1"]
        out = run_model(request, inputs)
        self.assertIn("star_tracker_sun_exclusion", reasons(out)["w1"])
        request, inputs = self.case()
        request["parameters"]["star_tracker_blocked_transitions"] = [["sat-A", "w1", "w2"]]
        self.assertEqual(1, len(run_model(request, inputs)["observation_schedule"]))

    def test_wheel_momentum_limit(self):
        request, inputs = self.case()
        inputs["tracking_capability"][0]["peak_momentum_nms"] = 0.04
        request["parameters"].update(wheel_momentum_limit_nms=0.05, wheel_initial_momentum_nms={"sat-A": 0.02})
        out = run_model(request, inputs)
        self.assertIn("wheel_momentum_limit", reasons(out)["w1"])
        self.assertEqual({"w2"}, selected(out))

    def test_invalid_options_rejected(self):
        for bad in ({"mode_policy": "sometimes"}, {"lookahead_cloud_fraction": {"nope": .1}},
                    {"star_tracker_blocked_transitions": [["sat-A", "w1"]]},
                    {"wheel_initial_momentum_nms": {"sat-Z": 0}}, {"algorithm": "magic"}):
            request, inputs = self.case()
            request["parameters"].update(bad)
            with self.subTest(bad=bad), self.assertRaises(InterfaceError):
                run_model(request, inputs)


class CloudGridAdapterTests(unittest.TestCase):
    def test_latest_then_nearest_cell(self):
        facilities = [{"facility_id": "f", "latitude_deg": 36.0, "longitude_deg": 127.0}]
        windows = [{"window_id": "w", "facility_id": "f", "start_s": 1000}]
        grid = [
            {"time_s": 0, "latitude_deg": 36.0, "longitude_deg": 127.0, "cloud_fraction": 0.9},
            {"time_s": 900, "latitude_deg": 36.05, "longitude_deg": 127.0, "cloud_fraction": 0.2},
            {"time_s": 900, "latitude_deg": 36.5, "longitude_deg": 127.0, "cloud_fraction": 0.7},
            {"time_s": 1100, "latitude_deg": 36.0, "longitude_deg": 127.0, "cloud_fraction": 0.0},
        ]
        self.assertEqual({"w": 0.2}, window_cloud_from_grid(grid, facilities, windows))
        self.assertEqual({}, window_cloud_from_grid(grid[2:3], facilities, windows))


class ComponentSpecTests(unittest.TestCase):
    """Component spec 2026-11-15: 500 km, tracking cap 1.1 deg/s, RW-0.06 wheels."""

    def test_rate_cap_uses_safety_factor(self):
        request, inputs = make_case((("ok", 0, 50), ("fast", 100, 150)), capacity=100)
        request["parameters"].update(algorithm="priority_slew", tracking_rate_limit_deg_s=1.1,
                                     observation_extra_power_w=1)
        # 500 km nadir need 0.83 deg/s (0.956 with x1.15) -> inside 1.1; 0.98 deg/s x1.15 = 1.13 -> out.
        rates = {"ok": 0.0145, "fast": 0.0171}
        for t in inputs["tracking_capability"]:
            t["peak_rate_rad_s"] = rates[t["window_id"]]
        out = run_model(request, inputs)
        self.assertEqual({"ok"}, selected(out))
        self.assertIn("tracking_rate_limit", reasons(out)["fast"])

    def test_old_0p8_cap_rejects_500km_stare(self):
        request, inputs = make_case((("ok", 0, 50),), capacity=100)
        request["parameters"].update(tracking_rate_limit_deg_s=0.8, observation_extra_power_w=1)
        inputs["tracking_capability"][0]["peak_rate_rad_s"] = 0.0145
        self.assertEqual(set(), selected(run_model(request, inputs)))

    def test_rw006_momentum_accepts_tracking_peak(self):
        request, inputs = make_case((("w", 0, 50),), capacity=100)
        request["parameters"].update(wheel_momentum_limit_nms=0.12, observation_extra_power_w=1)
        inputs["tracking_capability"][0]["peak_momentum_nms"] = 0.058  # 3 kg m^2 x 0.0192 rad/s
        self.assertEqual({"w"}, selected(run_model(request, inputs)))
        request["parameters"]["wheel_momentum_limit_nms"] = 0.05
        self.assertEqual(set(), selected(run_model(request, inputs)))

    def test_slew_retimed_for_wheel_torque(self):
        request, inputs = make_case((("a", 0, 30), ("b", 0, 100)), capacity=100)
        request["parameters"].update(algorithm="priority_slew", requested_duration_s=10,
                                     observation_extra_power_w=1, wheel_torque_limit_nm=0.02)
        f = [x["facility_id"] for x in request["mission"]["facilities"]]
        request["parameters"]["facility_priorities"] = {f[0]: {"base_priority": 5}, f[1]: {"base_priority": 1}}
        for t in inputs["maneuver_estimates"]:
            t.update(duration_s=18.2, peak_torque_nm=0.028)
        out = run_model(request, inputs)
        r = rows(out)
        gap = r["b"]["start_s"] - r["a"]["end_s"]
        self.assertGreaterEqual(gap, 18.2 * (0.028 / 0.02) ** 0.5 - 1e-9)  # 21.5 s
        self.assertIn("slew_retimed_for_wheel_torque=18.2->21.5s", reasons(out)["b"])
        self.assertEqual([], audit_schedule(request, inputs, out["observation_schedule"])["violations"])


if __name__ == "__main__":
    unittest.main()
