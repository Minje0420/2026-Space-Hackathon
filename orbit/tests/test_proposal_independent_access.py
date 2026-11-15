"""Analytic edge cases for the separately implemented access geometry."""
from pathlib import Path
import sys
import unittest

import numpy as np
from astropy.utils import iers

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.proposal_independent_access import (WGS84_A_M, WGS84_B_M,
    _find_intervals, access_geometry, astropy_rotation, compare_window_sets,
    observer_sun_altitude, wgs84_ground)


class IndependentGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        iers.conf.auto_download = False
        iers.conf.auto_max_age = None

    def test_wgs84_equator_and_pole(self):
        origin = {'latitude_deg':0.,'longitude_deg':0.,'altitude_m':0.}
        np.testing.assert_allclose(wgs84_ground(origin),[WGS84_A_M,0.,0.],atol=1e-8)
        north = dict(origin,latitude_deg=90.)
        np.testing.assert_allclose(wgs84_ground(north),[0.,0.,WGS84_B_M],atol=1e-8)

    def test_nadir_clear_and_far_side_earth_occultation(self):
        pos=np.array([WGS84_A_M+500000.,0.,0.])
        ground=np.array([WGS84_A_M,0.,0.])
        margin,off,clear=access_geometry(pos,ground,90.,30.,30.)
        self.assertGreater(margin,0);self.assertAlmostEqual(off,0.);self.assertTrue(clear)
        margin,off,clear=access_geometry(pos,-ground,90.,30.,30.)
        self.assertLess(margin,0);self.assertFalse(clear)

    def test_off_nadir_cone_and_night_are_separate_constraints(self):
        pos=np.array([WGS84_A_M+500000.,0.,0.])
        def target(angle):
            angle=np.deg2rad(angle)
            return WGS84_A_M*np.array([np.cos(angle),np.sin(angle),0.])
        inside=access_geometry(pos,target(2.),90.,30.,30.)
        outside=access_geometry(pos,target(3.),90.,30.,30.)
        self.assertGreater(inside[0],0);self.assertLess(inside[1],30);self.assertTrue(inside[2])
        self.assertLess(outside[0],0);self.assertGreater(outside[1],30);self.assertTrue(outside[2])
        night=access_geometry(pos,target(0.),-1.,30.,30.)
        self.assertLess(night[0],0);self.assertTrue(night[2])

    def test_hidden_grazing_pass_is_recovered(self):
        grid=np.array([0.,60.,120.])
        f=lambda t:1.-(t-30.)**2/25.
        intervals=_find_intervals(grid,np.array([f(t) for t in grid]),f,.001)
        self.assertEqual(1,len(intervals))
        np.testing.assert_allclose(intervals[0],[25.,35.],atol=.001)

    def test_time_boundary_zero_opportunity_and_tangent(self):
        grid=np.array([0.,60.,120.])
        f=lambda t:30.-t
        intervals=_find_intervals(grid,np.array([f(t) for t in grid]),f,.001)
        np.testing.assert_allclose(intervals,[[0.,30.]],atol=.001)
        self.assertEqual([],_find_intervals(grid,-np.ones(3),lambda t:-1.,.001))
        f=lambda t:-(t-30.)**2
        self.assertEqual([],_find_intervals(grid,np.array([f(t) for t in grid]),f,.001))

    def test_public_transform_is_rotation(self):
        rotations=astropy_rotation('2025-06-21T00:00:00Z',[0.,3600.,86400.])
        np.testing.assert_allclose(rotations@np.swapaxes(rotations,-1,-2),np.broadcast_to(np.eye(3),(3,3,3)),atol=1e-12)
        np.testing.assert_allclose(np.linalg.det(rotations),1.,atol=1e-12)

    def test_observer_sun_day_and_night_no_refraction(self):
        facility={'latitude_deg':36.,'longitude_deg':127.,'altitude_m':0.}
        values=observer_sun_altitude('2025-06-21T00:00:00Z',[3*3600.,15*3600.],facility)
        self.assertGreater(values[0],60.)
        self.assertLess(values[1],0.)

    def test_window_mismatches_retain_all_evidence(self):
        row={'satellite_id':'s1','facility_id':'f1','start_s':1.,'end_s':3.}
        report=compare_window_sets([row],[])
        self.assertEqual('failed',report['status'])
        self.assertEqual([row],report['mismatches'][0]['reference_windows'])
        report=compare_window_sets([row],[dict(row,start_s=2.1)])
        self.assertEqual('failed',report['status'])
        self.assertGreater(report['maximum_boundary_difference_s'],1.)


if __name__=='__main__':unittest.main()
