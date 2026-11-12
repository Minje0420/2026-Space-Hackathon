"""Frame regression independent of the other discipline's implementation."""
from pathlib import Path
import sys
import unittest

import numpy as np
from astropy import units as u
from astropy.coordinates import GCRS, ITRS, EarthLocation, CartesianRepresentation
from astropy.time import Time, TimeDelta

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.frames import FrameContext
from src.geometry import ground_position, Reference, Ephemeris
from scripts.generate_cases import orbit_rows, mission, parameters


class FrameRegressionTests(unittest.TestCase):
    def setUp(self):
        self.epoch='2025-06-21T00:00:00Z'
        self.facility={'facility_id':'syn36','latitude_deg':36.,'longitude_deg':127.,'altitude_m':0.}

    def test_ground_position_matches_direct_astropy_gcrs(self):
        seconds=np.array([0.,123.45,6721.433670824474,86399.])
        times=Time(self.epoch,scale='utc')+TimeDelta(seconds,format='sec')
        loc=EarthLocation.from_geodetic(127*u.deg,36*u.deg,0*u.m,ellipsoid='WGS84')
        itrs=ITRS(CartesianRepresentation(*loc.geocentric),obstime=times)
        expected=np.moveaxis(itrs.transform_to(GCRS(obstime=times)).cartesian.xyz.to_value(u.m),0,-1)
        np.testing.assert_allclose(ground_position(self.facility,self.epoch,seconds),expected,atol=1e-6,rtol=0)

    def test_ground_interpolation_accuracy_and_rotation_inverse(self):
        frames=FrameContext(self.epoch)
        spline=frames.ground_spline(self.facility,0.,86400.)
        seconds=np.r_[.1,10.,30.,86370.,86399.,np.random.default_rng(20261112).uniform(0,86400,100)]
        exact=frames.ground_gcrs(self.facility,seconds)
        self.assertLess(np.max(np.linalg.norm(spline(seconds)-exact,axis=1)),0.001)
        rotation=frames.rotation(seconds)
        reproduced=np.einsum('nij,nj->ni',rotation,exact)
        np.testing.assert_allclose(reproduced,np.broadcast_to(frames.ground_itrs(self.facility),exact.shape),atol=1e-7)

    def test_endpoint_policy_exposed_and_legacy_gmst_rejected(self):
        frames=FrameContext('2026-11-12T00:00:00Z')
        frames.rotation([0.,86400.])
        meta=frames.metadata()
        self.assertTrue(meta['eop_endpoint_approximation_used'])
        self.assertIn(-2,meta['iers_status_codes_used'])
        self.assertEqual(len(meta['iers_bundled_file_sha256']),64)
        p=parameters();p['earth_rotation_model']='gmst_z_only'
        with self.assertRaisesRegex(ValueError,'legacy gmst_z_only'):
            Reference(Ephemeris(orbit_rows(),'sat-validation'),mission()['facilities'][0],mission(),p)

    def test_reported_orbit_window_starts_at_thirty_degrees(self):
        # Fixed incident state from the accepted independent review, not an
        # import or run-time dependency on another discipline's implementation.
        position=np.array([2690774.16797432,4838661.785561141,4072167.1215494587])
        target=ground_position(self.facility,self.epoch,6721.433670824474)
        los=target-position
        off=np.rad2deg(np.arccos(np.dot(los,-position)/(np.linalg.norm(los)*np.linalg.norm(position))))
        self.assertAlmostEqual(off,30.,places=6)

    def test_reference_time_range_and_vector_ephemeris(self):
        eph=Ephemeris(orbit_rows(),'sat-validation')
        times=np.array([130.,145.125,200.])
        np.testing.assert_allclose(eph.position(times),np.stack([eph.position(float(t)) for t in times]),atol=1e-9)
        ref=Reference(eph,mission()['facilities'][0],mission(),parameters(),time_range=(129.,231.))
        self.assertLess(len(ref.t),1100)
        self.assertTrue(ref.visible(130.,210.,30.))
        with self.assertRaisesRegex(ValueError,'Reference extrapolation'):
            ref(128.)

    def test_short_span_remains_cubic(self):
        frames=FrameContext(self.epoch)
        for duration in [1.,30.,60.,120.]:
            with self.subTest(duration=duration):
                sample=np.linspace(0.,duration,21)
                spline=frames.ground_spline(self.facility,0.,duration)
                exact=frames.ground_gcrs(self.facility,sample)
                self.assertLess(np.max(np.linalg.norm(spline(sample)-exact,axis=1)),.001)


if __name__=='__main__':
    unittest.main()
