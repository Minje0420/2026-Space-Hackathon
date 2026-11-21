"""Numerical/physical checks independent of the interface fixture tests."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.validate_dynamics import scientific_report


class DynamicsScienceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = scientific_report(duration_s=12000.,reference_step_s=4.)

    def test_two_body_period(self):
        result = self.report["two_body"]
        self.assertGreater(result["period_s"],5600)
        self.assertLess(result["period_s"],5800)
        self.assertLess(result["period_closure_position_m"],0.05)
        self.assertLess(result["period_closure_velocity_m_s"],1e-4)

    def test_two_body_conservation(self):
        result = self.report["two_body"]
        self.assertLess(result["energy_relative_range"],1e-8)
        self.assertLess(result["angular_momentum_vector_relative_max"],1e-8)

    def test_j2_energy_and_axial_momentum(self):
        result = self.report["j2"]
        self.assertLess(result["total_energy_relative_range"],1e-8)
        self.assertLess(result["axial_angular_momentum_relative_range"],1e-8)
        self.assertGreater(result["j2_minus_two_body_final_position_m"],1000)

    def test_j2_secular_node_regression(self):
        result = self.report["j2"]
        self.assertLess(result["fitted_raan_rate_deg_day"],0)
        # First-order secular theory omits osculating short-period terms.
        self.assertLess(result["raan_rate_relative_difference"],0.04)

    def test_independent_rk4_step_halving(self):
        result = self.report["independent_rk4"]
        self.assertLess(result["fine_vs_dop853_position_m"],0.1)
        self.assertLess(result["fine_vs_dop853_velocity_m_s"],1e-3)
        self.assertLess(result["step_halving_position_difference_m"],1.0)

    def test_frames_against_astropy(self):
        result = self.report["frames"]
        self.assertLess(result["astropy_gcrs_itrs_max_position_difference_m"],1e-5)
        self.assertLess(result["rotation_orthogonality_max"],1e-12)
        self.assertLess(result["wgs84_ground_difference_m"],1e-6)
        self.assertAlmostEqual(result["ground_normal_norm"],1.,places=12)


if __name__=="__main__":
    unittest.main()
