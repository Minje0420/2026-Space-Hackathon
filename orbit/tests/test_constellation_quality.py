"""Kinematic-vector checks and regression against the frozen quality helper."""
from pathlib import Path
import sys
import unittest
import numpy as np

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.constellation_quality import tracking_vectors,_derivative,requirements_rows,rate_guard,slew_rows
from tools.constellation_metrics import build_passes
from tools.proposal_quality import quality_rows,tracking_geometry


class ConstantRotation:
    def __call__(self,times):return np.broadcast_to(np.eye(3),np.asarray(times).shape+(3,3)).copy()
    def derivative(self):return lambda t:np.zeros(np.asarray(t).shape+(3,3))


def trajectory(sid,times):
    t=np.asarray(times);n=.0011;phase=n*(t-100);r=6878137.;inc=np.deg2rad(40)
    p=np.stack((r*np.cos(phase),r*np.sin(phase)*np.cos(inc),r*np.sin(phase)*np.sin(inc)),axis=-1)
    v=np.stack((-r*n*np.sin(phase),r*n*np.cos(phase)*np.cos(inc),r*n*np.cos(phase)*np.sin(inc)),axis=-1)
    return np.concatenate((p,v),axis=-1)


FAC=[{'facility_id':'a','name':'synthetic a','latitude_deg':0.,'longitude_deg':0.,'altitude_m':0.},
     {'facility_id':'b','name':'synthetic b','latitude_deg':1.,'longitude_deg':1.,'altitude_m':0.}]
REQUEST={'mission':{'duration_s':200.,'facilities':FAC}}
WINDOWS=[{'window_id':'a1','satellite_id':'s','facility_id':'a','start_s':70.,'end_s':130.},
         {'window_id':'b1','satellite_id':'s','facility_id':'b','start_s':75.,'end_s':125.}]


class ConstellationQualityTests(unittest.TestCase):
    def test_batch_quality_matches_frozen_original_helper(self):
        original=quality_rows(WINDOWS,REQUEST,trajectory,ConstantRotation())
        batch=requirements_rows(WINDOWS,REQUEST,trajectory,ConstantRotation(),include_acceleration=False)
        left={x['window_id']:x for x in original};right={x['window_id']:x for x in batch}
        self.assertEqual(set(left),set(right))
        for identity,row in left.items():
            for key,value in row.items():
                if isinstance(value,(int,float)):self.assertAlmostEqual(value,right[identity][key],places=9,msg=key)
                else:self.assertEqual(value,right[identity][key])

    def test_guard_refines_all_accesses_and_keeps_raw_limit_separate(self):
        original=quality_rows(WINDOWS,REQUEST,trajectory,ConstantRotation())
        result=rate_guard(WINDOWS,REQUEST,trajectory,ConstantRotation())
        self.assertAlmostEqual(max(r['peak_fixed_north_body_rate_deg_s'] for r in original),result['maximum_raw_fixed_north_deg_s'],places=9)
        self.assertEqual(2,result['access_count']);self.assertEqual(1,result['dwell_ge60_count'])
        self.assertEqual('not_assessed',rate_guard([],REQUEST,trajectory,ConstantRotation())['status'])

    def test_vector_norms_match_frozen_angular_rate_formulas(self):
        times=np.linspace(70,130,17);state=trajectory('s',times);rotation=ConstantRotation()(times)
        ground=np.array([6378137.,0.,0.]);zeros=np.zeros_like(rotation)
        vector=tracking_vectors(state,rotation,zeros,ground);reference=tracking_geometry(state,rotation,zeros,ground)
        np.testing.assert_allclose(np.linalg.norm(vector['fixed_north_omega_gcrs_rad_s'],axis=-1),reference['fixed_north_body_rate_rad_s'],rtol=1e-13,atol=1e-14)
        np.testing.assert_allclose(np.linalg.norm(vector['min_rotation_omega_gcrs_rad_s'],axis=-1),reference['min_rotation_body_rate_rad_s'],rtol=1e-13,atol=1e-14)

    def test_acceleration_is_vector_derivative_not_derivative_of_rate_magnitude(self):
        def vector(t):
            t=np.asarray(t);w=np.stack((np.sin(t),np.cos(t),np.zeros_like(t)),axis=-1)
            return {'fixed_north_omega_gcrs_rad_s':w,'min_rotation_omega_gcrs_rad_s':w}
        derivative=_derivative(vector,np.array([1.,2.,3.]),.001,0.,4.)
        magnitude=np.linalg.norm(derivative['fixed_north_omega_gcrs_rad_s'],axis=-1)
        np.testing.assert_allclose(magnitude,1.,rtol=2e-7)

    def test_slew_exposes_overlapping_windows_and_zero_time(self):
        passes=build_passes(WINDOWS,FAC)
        rows=slew_rows(passes,WINDOWS,REQUEST,trajectory,ConstantRotation())
        self.assertEqual(1,len(rows));r=rows[0]
        self.assertEqual(5,r['available_start_to_start_s'])
        self.assertEqual(-55,r['signed_full_window_end_to_start_gap_s']);self.assertEqual(55,r['full_window_overlap_s'])
        self.assertGreaterEqual(r['fixed_north_start_attitude_slew_deg']+1e-10,r['free_optical_roll_minimum_alignment_deg'])
        same=[WINDOWS[0],dict(WINDOWS[1],start_s=70.)]
        result=slew_rows(build_passes(same,FAC),same,REQUEST,trajectory,ConstantRotation())[0]
        self.assertIsNone(result['fixed_north_minimum_average_rate_deg_s'])

    def test_unknown_facility_fails_instead_of_silently_dropping_access(self):
        bad=[dict(WINDOWS[0],facility_id='unknown')]
        with self.assertRaisesRegex(ValueError,'facility'):rate_guard(bad,REQUEST,trajectory,ConstantRotation())


if __name__=='__main__':unittest.main()
