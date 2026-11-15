from copy import deepcopy
from pathlib import Path
import sys,unittest
from unittest.mock import patch
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from constellation_guard_compute import upper_envelope
from constellation_score import preservation_guards,median_measurements,target_vector,improves
from constellation_case_engine import make_case,checked_write_root

def example():
    return dict(case_id='original',candidate_class='A_original',year=2025,point_year=2.,point_year_count=200,
        point_spring=2.,point_summer=2.,pass_year=3.,pass_year_count=300,days_one=354,days_two=291,
        longest_zero=3,mean_pass_visible_s=102.5,N8={'n1':2.,'n2':1.},dwell60_percent=68.,
        peak_fixed_raw_deg_s=2.1,altitude_min_m=490000.,altitude_max_m=510000.,altitude_status='passed',
        latency_status='exact',latency_median_s=100.,latency_p90_s=1000.,latency_max_s=2000.,half_pass_count=500,
        site_days_two=11368,m_01_pass_count=45,m_01_point_count=100,m_11_pass_count=41,m_11_point_count=90,
        m_12_pass_count=26,m_12_point_count=80)

class SearchGuardTests(unittest.TestCase):
    def test_no_case_path_can_escape_the_new_study(self):
        root=Path(__file__).resolve().parents[1]
        with self.assertRaises(RuntimeError):checked_write_root(root,root.parent/'old_protected_result')
        with self.assertRaises(ValueError):make_case(root,{'case_id':'../old','candidate_class':'A'})

    def test_small_inclination_change_cannot_be_called_classA(self):
        mission={'satellites':[{'satellite_id':f'sat-{i}','mass_kg':50,'altitude_m':500000.,'inclination_deg':38.,'raan_deg':i*120.,'argument_of_latitude_deg':0.} for i in range(3)],
            'constraints':{'off_nadir_max_deg':30.,'min_sun_elevation_deg':30.}}
        with patch('constellation_case_engine.frozen'),patch('constellation_case_engine.source_sites',return_value=({'K68_origin_lat0.0_lon0.0':[],'N8_sites':[]},{})),patch('constellation_case_engine.make_request',return_value={'mission':mission}):
            with self.assertRaises(ValueError):make_case(Path('.'),{'case_id':'wrong_A38','candidate_class':'A','architecture':{}})

    def test_all_preservation_boundary_inclusive_and_not_operational_certification(self):
        base=example();candidate=deepcopy(base)
        for key in ['point_year','point_spring','point_summer','pass_year']:candidate[key]*=.98
        candidate.update(days_one=350,days_two=287,longest_zero=4,mean_pass_visible_s=100.,dwell60_percent=66.,
                         peak_fixed_raw_deg_s=2.5,altitude_min_m=449999.,altitude_max_m=550001.)
        candidate['N8']={k:v*.95 for k,v in base['N8'].items()}
        result=preservation_guards(candidate,base,nominal_altitude_m=500000.)
        self.assertEqual(result['status'],'passed');self.assertEqual(result['lifetime_guard'],'pending_Stage3_25year_check')
        candidate['point_summer']-=1e-6
        self.assertIn('point_summer',preservation_guards(candidate,base,nominal_altitude_m=500000.)['failed'])

    def test_two_percentage_points_is_not_two_percent_relative(self):
        base=example();candidate=deepcopy(base);candidate['dwell60_percent']=66.5
        self.assertEqual(preservation_guards(candidate,base,nominal_altitude_m=500000.)['status'],'passed')
        candidate['dwell60_percent']=65.99
        self.assertIn('dwell60_percent',preservation_guards(candidate,base,nominal_altitude_m=500000.)['failed'])

    def test_phase_median_requires_exactly30_and_keeps_case_lineage(self):
        with self.assertRaises(ValueError):median_measurements([example()]*29)
        cases=[]
        for i in range(30):
            item=example();item.update(case_id=f'phase{i}',days_one=340+i);cases.append(item)
        result=median_measurements(cases)
        self.assertEqual(result['days_one'],354.5);self.assertEqual(len(result['phase_cases']),30)

    def test_best_sso_is_metric_specific_not_a_deliberately_weak_reference(self):
        candidate=example();a=example();a.update(case_id='SSO-a',point_year=1.,pass_year=1.5)
        b=example();b.update(case_id='SSO-b',point_year=.8,pass_year=2.)
        result=target_vector(candidate,[a,b])
        self.assertEqual(result['components']['ratio_point'],2.);self.assertEqual(result['components']['ratio_pass'],1.5)
        self.assertEqual(result['SSO_point_denominator']['case_id'],'SSO-a')
        self.assertEqual(result['SSO_pass_denominator']['case_id'],'SSO-b')

    def test_four_satellites_cannot_claim_T2_against_three_satellites(self):
        candidate=example();candidate.update(candidate_class='C_future',satellite_count=4)
        reference=example();reference['satellite_count']=3
        result=target_vector(candidate,[reference])
        self.assertIsNone(result['components']['ratio_point']);self.assertIsNone(result['components']['ratio_pass'])
        self.assertEqual(result['ratio_comparability'],'different_spacecraft_count_no_T2_claim')

    def test_envelope_finds_between_sample_violation_and_proves_safe_case(self):
        f=lambda t:.2-(np.asarray(t)-.5)**2
        bad=upper_envelope(f,[0,1],f(np.array([0,1])),.1,acceleration_bound=2)
        self.assertEqual(bad['status'],'definite_violation')
        good=upper_envelope(lambda t:np.asarray(t)**2,[0,1],[0,1],1.1,acceleration_bound=2)
        self.assertEqual(good['status'],'certified');self.assertGreaterEqual(good['bound'],1.)
        pending=upper_envelope(f,[0,1],f(np.array([0,1])),.1,acceleration_bound=2,max_levels=0)
        self.assertEqual(pending['status'],'undetermined');self.assertIsNone(pending['bound'])

    def test_numerical_noise_does_not_reset_search_stagnation(self):
        self.assertEqual(improves({'negative_latency_p90_s':-100.+.001},{'negative_latency_p90_s':-100.}),[])
        self.assertEqual(improves({'half_pass_count':501},{'half_pass_count':500}),['half_pass_count'])
