"""Kinematic truth cases for descriptive, unfiltered stare quality."""
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.proposal_quality import (WGS84_A_M, overhead_pass_derivation,
                                    quality_rows, tracking_geometry)


class IdentityRotation:
    def __call__(self, seconds):
        shape=np.asarray(seconds).shape
        return np.broadcast_to(np.eye(3),shape+(3,3))
    def derivative(self):
        return lambda seconds:np.zeros(np.asarray(seconds).shape+(3,3))


class ProposalQualityTests(unittest.TestCase):
    def test_fixed_north_includes_roll_rate_around_latitude_circle(self):
        latitude=np.deg2rad(40.);azimuth_rate=.02;distance=500000.
        z=np.array([np.cos(latitude),0.,np.sin(latitude)])
        z_dot=np.array([0.,np.cos(latitude)*azimuth_rate,0.])
        position=np.array([7000000.,0.,0.])
        ground=position+distance*z
        state=np.r_[position,-distance*z_dot]
        result=tracking_geometry(state,np.eye(3),np.zeros((3,3)),ground)
        self.assertAlmostEqual(azimuth_rate*np.cos(latitude),result['los_rate_rad_s'],places=12)
        self.assertAlmostEqual(azimuth_rate,result['fixed_north_body_rate_rad_s'],places=12)
        self.assertAlmostEqual(result['los_rate_rad_s'],result['min_rotation_body_rate_rad_s'],places=12)

    def test_great_circle_fixed_north_rate_equals_los_rate(self):
        theta=np.deg2rad(30.);rate=.03;distance=500000.
        z=np.array([np.cos(theta),0.,np.sin(theta)])
        z_dot=rate*np.array([-np.sin(theta),0.,np.cos(theta)])
        position=np.array([7000000.,0.,0.]);ground=position+distance*z
        result=tracking_geometry(np.r_[position,-distance*z_dot],np.eye(3),np.zeros((3,3)),ground)
        self.assertAlmostEqual(rate,result['los_rate_rad_s'],places=12)
        self.assertAlmostEqual(rate,result['fixed_north_body_rate_rad_s'],places=12)

    def test_short_fast_window_is_reported_without_feasibility_filter(self):
        ground=np.array([WGS84_A_M,0.,0.]);distance=500000.;rate=np.deg2rad(2.)
        def trajectory(sid,seconds):
            phase=rate*np.asarray(seconds,dtype=float)
            z=np.stack((-np.cos(phase),-np.sin(phase),np.zeros_like(phase)),axis=-1)
            z_dot=rate*np.stack((np.sin(phase),-np.cos(phase),np.zeros_like(phase)),axis=-1)
            return np.concatenate((ground-distance*z,-distance*z_dot),axis=-1)
        request={'mission':{'facilities':[{'facility_id':'f','latitude_deg':0.,'longitude_deg':0.,'altitude_m':0.}]}}
        window={'window_id':'w','satellite_id':'s','facility_id':'f','start_s':0.,'end_s':10.}
        rows=quality_rows([window],request,trajectory,IdentityRotation())
        self.assertEqual(1,len(rows));row=rows[0]
        self.assertEqual(10.,row['dwell_s'])
        self.assertAlmostEqual(2.,row['peak_fixed_north_body_rate_deg_s'],places=8)
        self.assertAlmostEqual(2.3,row['peak_fixed_north_body_rate_safety_deg_s'],places=8)
        self.assertAlmostEqual(20.,row['angular_span_deg'],places=8)
        self.assertNotIn('feasible',row)

    def test_overhead_approximation_is_numerically_checked(self):
        result=overhead_pass_derivation()
        self.assertGreater(result['stationary_earth_maximum_dwell_s'],82.)
        self.assertLess(result['stationary_earth_maximum_dwell_s'],84.)
        self.assertGreater(result['rotating_earth_numerical_dwell_s'],86.)
        self.assertLess(result['rotating_earth_numerical_dwell_s'],89.)
        self.assertLess(abs(result['rotating_dwell_approximation_error_s']),.01)
        self.assertGreater(result['rotating_earth_numerical_peak_rate_deg_s'],.83)
        self.assertLess(result['rotating_earth_numerical_peak_rate_deg_s'],.84)
        self.assertLess(abs(result['rate_formula_numerical_difference_deg_s']),1e-7)


if __name__=='__main__':unittest.main()
