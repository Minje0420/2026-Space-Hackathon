"""Physical invariants and failure cases, separate from protocol fixtures."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import (load_json, validate_artifact, canonical_hash)
from _interface.semantics import validate_relations
from _interface.errors import InterfaceError
from src.dynamics import (Config, State, simulate, step, initial_state,
    quat_from_rotvec, quat_rotate, quat_multiply, quat_conjugate, quat_log,
    angular_momentum_inertial, bus_power)
from src.geometry import Ephemeris, Reference, ground_position
from src.model import run_model
from scripts.generate_cases import MU, EARTH_A, orbit_rows, parameters, mission


def constant_reference(angle=0.0):
    q = quat_from_rotvec(np.array([0.0, angle, 0.0]))
    return lambda time: (q, np.zeros(3), np.zeros(3))


def tracking_reference(t):
    # Analytic nonconstant inertial rotation, distinct from stationary slews.
    angle = 0.01*t + 0.0001*t*t
    return (quat_from_rotvec(np.array([0., angle, 0.])),
            np.array([0., 0.01+0.0002*t, 0.]), np.array([0., 0.0002, 0.]))


class PhysicalInputTests(unittest.TestCase):
    def test_declared_initial_phase_matches_ephemeris(self):
        first=orbit_rows()[0]
        actual=np.rad2deg(np.arctan2(first['y_m'],first['x_m']))%360.
        self.assertAlmostEqual(actual,mission()['satellites'][0]['argument_of_latitude_deg'],places=12)

    def test_generated_hashes_and_schema(self):
        paths = sorted((ROOT/"examples/model_cases").glob("request_*.json"))
        self.assertGreaterEqual(len(paths), 5)
        for path in paths:
            request = load_json(path)
            load_inputs(request, path)
            self.assertTrue(request["run_id"].startswith("adcs-physical-"))
            self.assertEqual(canonical_hash(request["mission"]),
                             request["inputs"]["ephemeris"]["mission_sha256"])

    def test_circular_orbit_is_physical(self):
        rows = orbit_rows()
        r = np.array([[row[k] for k in ("x_m", "y_m", "z_m")] for row in rows])
        v = np.array([[row[k] for k in ("vx_m_s", "vy_m_s", "vz_m_s")] for row in rows])
        radius = EARTH_A+700000.0
        self.assertLess(np.max(np.abs(np.linalg.norm(r, axis=1)-radius)), 2e-8)
        self.assertLess(np.max(np.abs(np.sum(r*v, axis=1))), 3e-5)
        energy = np.sum(v*v, axis=1)/2 - MU/np.linalg.norm(r, axis=1)
        self.assertLess(np.ptp(energy), 1e-7)
        # Independent position finite difference verifies velocity signs/units.
        finite_difference = (r[2:] - r[:-2])/1.0
        self.assertLess(np.max(np.linalg.norm(finite_difference-v[1:-1], axis=1)), 0.001)

    def test_dense_ephemeris_required(self):
        rows = orbit_rows()
        with self.assertRaises(ValueError):
            Ephemeris([rows[0], rows[-1]], "sat-validation")
        eph = Ephemeris(rows, "sat-validation")
        with self.assertRaises(ValueError):
            eph.position(-0.1)

    def test_los_roll_and_earth_motion(self):
        path = ROOT/"examples/model_cases/request_nominal.json"
        req = load_json(path)
        _, inputs, _ = load_inputs(req, path)
        eph = Ephemeris(inputs["ephemeris"], "sat-validation")
        facility = req["mission"]["facilities"][0]
        ref = Reference(eph, facility, req["mission"], req["parameters"])
        q, w, _ = ref(180.)
        target = ground_position(facility, req["mission"]["epoch_utc"], 180.)
        los = target - eph.position(180.)
        los /= np.linalg.norm(los)
        np.testing.assert_allclose(quat_rotate(q, [0, 0, 1]), los, atol=1e-10)
        # Roll fixes +X at projected GCRS north, including the equator-of-date
        # tilt that a GMST-only ground approximation previously omitted.
        projected=np.array([0.,0.,1.])-los*los[2]
        projected/=np.linalg.norm(projected)
        np.testing.assert_allclose(quat_rotate(q, [1, 0, 0]), projected, atol=1e-10)
        self.assertGreater(np.linalg.norm(w), 0.005)
        self.assertGreater(np.linalg.norm(ground_position(facility, req["mission"]["epoch_utc"], 181.)-target), 400)
        self.assertTrue(ref.visible(140, 220, 30))


class QuaternionDynamicsTests(unittest.TestCase):
    def test_hamilton_active_rotation_and_double_cover(self):
        q = quat_from_rotvec(np.array([0., 0., np.pi/2]))
        np.testing.assert_allclose(quat_rotate(q, [1, 0, 0]), [0, 1, 0], atol=1e-14)
        np.testing.assert_allclose(quat_rotate(q, [1, 2, 3]),
                                   quat_rotate(-q, [1, 2, 3]), atol=1e-14)
        self.assertLess(np.linalg.norm(quat_log(quat_multiply(q, quat_conjugate(q)))), 1e-14)

    def test_torque_free_inertial_momentum_and_normalization(self):
        cfg = Config.from_parameters(parameters())
        state = State(quat_from_rotvec(np.array([.2, -.3, .1])),
                      np.array([.04, .02, -.03]), np.array([.02, -.01, .03, -.015]))
        initial_h = angular_momentum_inertial(cfg, state).copy()
        for _ in range(600):
            state = step(cfg, state, np.zeros(4), .05)
        self.assertLess(np.linalg.norm(angular_momentum_inertial(cfg, state)-initial_h), 2e-10)
        self.assertAlmostEqual(np.linalg.norm(state.q), 1., places=13)

    def test_stationary_slew_and_q_sign_same_control(self):
        cfg = Config.from_parameters(parameters())
        state = initial_state(cfg)
        first = simulate(cfg, constant_reference(np.deg2rad(5)), 0, 30, state)
        negative = State(-state.q, state.w.copy(), state.h.copy())
        second = simulate(cfg, constant_reference(np.deg2rad(5)), 0, 30, negative)
        self.assertLess(float(first["trace"]["attitude_error_rad"][-1]), .001)
        np.testing.assert_allclose(first["trace"]["u"], second["trace"]["u"], atol=1e-12)
        self.assertLess(np.max(np.abs(np.linalg.norm(first["trace"]["q"], axis=1)-1)), 1e-12)

    def test_moving_reference_feedforward_effect(self):
        cfg = Config.from_parameters(parameters())
        state = State(*[value.copy() for value in (tracking_reference(0)[0], tracking_reference(0)[1], np.zeros(4))])
        runs = {mode: simulate(cfg, tracking_reference, 0, 30, state, controller_mode=mode)
                for mode in ("pd", "rate_ff", "full_ff")}
        errors = {mode: float(np.max(run["trace"]["attitude_error_rad"])) for mode, run in runs.items()}
        self.assertLess(errors["rate_ff"], errors["pd"]*.25)
        self.assertLess(errors["full_ff"], errors["rate_ff"]*.5)

    def test_wheel_momentum_speed_and_torque_limits(self):
        p = parameters()
        p.update(wheel_momentum_limit_nms=.001, wheel_speed_limit_rad_s=10.)
        cfg = Config.from_parameters(p)
        run = simulate(cfg, constant_reference(.5), 0, 10, initial_state(cfg))
        trace = run["trace"]
        self.assertLessEqual(float(np.max(np.abs(trace["h"]))), .001+1e-10)
        self.assertLessEqual(float(np.max(np.abs(trace["u"]))), .05+1e-10)
        self.assertGreater(float(np.mean(trace["saturated"])), 0)
        self.assertGreater(float(trace["attitude_error_rad"][-1]), .1)

    def test_invalid_layout_and_initial_wheel_state_rejected(self):
        p = parameters()
        p["wheel_axes_body"] = [[1, 0, 0], [0, 1, 0], [1, 1, 0]]
        with self.assertRaises(ValueError):
            Config.from_parameters(p)
        p = parameters()
        p["initial_wheel_momentum_nms"] = [1, 0, 0, 0]
        with self.assertRaises(ValueError):
            Config.from_parameters(p)

    def test_wheel_bus_energy_uses_spin_speed_and_no_regeneration(self):
        p = parameters()
        p.update(torque_loss_w_per_nm2=0, speed_loss_w_per_rad_s2=0, motor_efficiency=.8)
        cfg = Config.from_parameters(p)
        u = np.array([.01, 0, 0, 0])
        h = np.array([.02, 0, 0, 0])
        self.assertAlmostEqual(float(bus_power(cfg, u, h)), 2.5, places=12)
        self.assertGreaterEqual(float(bus_power(cfg, -u, h)), 0)
        self.assertAlmostEqual(float(bus_power(cfg, -u, h)), 0, places=12)

    def test_nullspace_wheel_spin_costs_energy_with_body_at_rest(self):
        cfg = Config.from_parameters(parameters())
        # Alternating torques (+,-,+,-) on the 54.7 deg pyramid sum to zero body
        # torque, yet the wheel motors still do shaft work and consume bus power.
        u = .01*np.array([1., -1, 1, -1])
        state = State(np.array([1., 0, 0, 0]), np.zeros(3), .01*np.array([1., -1, 1, -1]))
        np.testing.assert_allclose(cfg.A@u, np.zeros(3), atol=1e-15)
        updated = step(cfg, state, u, .1)
        self.assertLess(np.linalg.norm(updated.w), 1e-14)
        self.assertGreater(bus_power(cfg, u, state.h), 4.)

    def test_timestep_convergence(self):
        cfg = Config.from_parameters(parameters())
        state = initial_state(cfg)
        coarse = simulate(cfg, constant_reference(.15), 0, 20, state, dt=.1)
        fine = simulate(cfg, constant_reference(.15), 0, 20, state, dt=.05)
        error = np.linalg.norm(quat_log(quat_multiply(coarse["trace"]["q"][-1],
                                      quat_conjugate(fine["trace"]["q"][-1]))))
        self.assertLess(error, 5e-4)
        self.assertLess(abs(coarse["summary"]["energy_wh"]-fine["summary"]["energy_wh"]), .002)


class SharedModelContractTests(unittest.TestCase):
    def test_short_window_real_model_outputs(self):
        path = ROOT/"examples/model_cases/request_short_windows.json"
        request = load_json(path)
        _, inputs, _ = load_inputs(request, path)
        outputs = run_model(request, inputs)
        self.assertEqual(set(outputs), {"maneuver_estimates", "tracking_capability"})
        for name, rows in outputs.items():
            self.assertIsInstance(rows, list)
            validate_artifact(rows, name)
        validate_relations(request, {**inputs, **outputs})
        for row in outputs["tracking_capability"]:
            self.assertLessEqual(row["max_tracking_s"], 2.)
        self.assertEqual(outputs["maneuver_estimates"], [])

    def test_pair_duplicate_is_rejected_even_at_distinct_reference_times(self):
        path = ROOT/"examples/model_cases/request_nominal.json"
        request = load_json(path)
        base = dict(transition_id="one", satellite_id="sat-validation",
                    from_window_id="window-A", to_window_id="window-B",
                    reference_time_s=150., duration_s=20., energy_wh=.1,
                    peak_torque_nm=.02, peak_momentum_nms=.1)
        other = {**base, "transition_id": "two", "reference_time_s": 180.}
        with self.assertRaises(InterfaceError):
            validate_relations(request, {"maneuver_estimates": [base, other]})


if __name__ == "__main__":
    unittest.main()


class PyramidLayoutTests(unittest.TestCase):
    def test_default_layout_is_proposal_pyramid(self):
        import math
        from src.dynamics import PYRAMID_WHEEL_AXES
        cfg = Config.from_parameters(parameters())
        np.testing.assert_allclose(cfg.A, np.array(PYRAMID_WHEEL_AXES).T, atol=1e-12)
        for k in range(4):
            self.assertAlmostEqual(math.degrees(math.acos(cfg.A[2, k])), 54.7356, places=3)
        np.testing.assert_allclose(cfg.A@cfg.A.T, 4/3*np.eye(3), atol=1e-12)
        for k in range(4):  # any single wheel failure keeps 3-axis control
            self.assertEqual(np.linalg.matrix_rank(np.delete(cfg.A, k, axis=1)), 3)
