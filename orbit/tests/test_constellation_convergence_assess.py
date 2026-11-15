"""Numerical regression checks for the additional read-only convergence assessor."""
from pathlib import Path
import sys
import unittest

import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from constellation_convergence_assess import compare_samples


def states(t):
    # Cubic physical trajectory and its exact derivative are represented exactly
    # by the frozen position+velocity polynomial, apart from floating point.
    p = np.column_stack((2 + 3*t + t*t, 4 - t, 10 + t*t*t*.001))
    v = np.column_stack((3 + 2*t, -np.ones_like(t), .003*t*t))
    return np.column_stack((p, v))


class ConvergenceAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.tc = np.arange(0.0, 61.0, 7.5)
        self.tf = np.arange(0.0, 61.0, 3.75)

    def test_exact_polynomial_passes_with_true_step_labels(self):
        result = compare_samples({"A": (self.tc, states(self.tc))},
                                 {"A": (self.tf, states(self.tf))}, 7.5, 3.75)
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["satellites"]["A"]["coarser_step_s"], 7.5)
        self.assertLess(result["satellites"]["A"]["velocity_max_m_s"], 1e-9)

    def test_velocity_failure_is_not_hidden_by_small_position_error(self):
        perturbed = states(self.tc)
        perturbed[1:, 3] += .002
        result = compare_samples({"A": (self.tc, perturbed)},
                                 {"A": (self.tf, states(self.tf))}, 7.5, 3.75)
        self.assertEqual(result["status"], "not_converged")
        self.assertGreater(result["satellites"]["A"]["velocity_max_m_s"], .001)

    def test_initial_state_and_order_mismatch_are_rejected(self):
        wrong = states(self.tf)
        wrong[0, 0] += 1
        with self.assertRaises(ValueError):
            compare_samples({"A": (self.tc, states(self.tc))}, {"A": (self.tf, wrong)}, 7.5, 3.75)
        with self.assertRaises(ValueError):
            compare_samples({"A": (self.tc, states(self.tc))}, {"A": (self.tf, states(self.tf))}, 3.75, 7.5)


if __name__ == "__main__":
    unittest.main()
