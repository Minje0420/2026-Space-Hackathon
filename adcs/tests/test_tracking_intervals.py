"""Explicit interval location and actual mission-qualified tracking semantics."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.dynamics import Config,quat_from_rotvec
from src.model import analyze,analyze_qualified_intervals
from src.qualification import (sampled_intervals,candidate_tracking_intervals,
                               validate_tracking_interval,qualified_tracking_intervals)
from _interface.runtime import load_inputs
from _interface.validation import load_json
from scripts.generate_cases import parameters,mission


class SpinReference:
    roll_reference='analytic_test_reference'
    frames=SimpleNamespace(metadata=lambda:{'scope':'Analytic unit-test attitude reference, not an orbital geometry case'})

    def __init__(self,rate=.01):
        self.rate=rate

    def __call__(self,t):
        return (quat_from_rotvec(np.array([self.rate*t,0.,0.])),
                np.array([self.rate,0.,0.]),np.zeros(3))

    @staticmethod
    def visible(start,end,maximum):
        return True


class HillReference(SpinReference):
    """Analytic body-X rotation: feasible edges separated by a fast center."""
    def __call__(self,t):
        frequency=2*np.pi/180.
        phase=frequency*(t-90.)
        rate=.01+.005*np.cos(phase)
        angle=.01*t+.005/frequency*(np.sin(phase)-np.sin(-90*frequency))
        alpha=-.005*frequency*np.sin(phase)
        return (quat_from_rotvec(np.array([angle,0.,0.])),
                np.array([rate,0.,0.]),np.array([alpha,0.,0.]))


class IntervalBoundaryTests(unittest.TestCase):
    def test_crossings_interpolate_and_trim_internal_edges(self):
        pieces=sampled_intervals([0.,1.,2.,3.],[-1.,1.,1.,-1.],.1)
        np.testing.assert_allclose(pieces,[(.6,2.4)],atol=1e-14)

    def test_disconnected_fragments_are_not_an_80_second_interval(self):
        pieces=sampled_intervals([0.,50.,60.,70.,80.,130.],[1.,1.,-1.,-1.,1.,1.])
        self.assertEqual(2,len(pieces))
        self.assertGreater(sum(b-a for a,b in pieces),80.)
        self.assertTrue(all(b-a<80. for a,b in pieces))

    def test_tangency_and_all_rejected_have_no_duration(self):
        self.assertEqual([],sampled_intervals([0.,1.,2.],[-1.,0.,-1.]))
        self.assertEqual([],sampled_intervals([0.,1.,2.],[-1.,-1.,-1.]))

    def test_input_boundaries_are_preserved(self):
        self.assertEqual([(5.,85.)],sampled_intervals([5.,45.,85.],[1.,1.,1.],.1))

    def test_invalid_grid_or_disabled_margin_rejected(self):
        with self.assertRaises(ValueError):
            sampled_intervals([0.,0.],[1.,1.])
        with self.assertRaises(ValueError):
            candidate_tracking_intervals(SpinReference(),0.,1.,.02,.9,.1)
        with self.assertRaises(ValueError):
            candidate_tracking_intervals(SpinReference(),0.,1.,.02,1.15,.2)


class LocalTrackingValidationTests(unittest.TestCase):
    def setUp(self):
        self.parameters=parameters()
        self.parameters['integration_step_s']=.1
        self.mission=mission()
        self.mission['duration_s']=180.
        self.mission['constraints']['stare_peak_rate_target_deg_s']=.8
        self.mission['constraints']['stare_duration_target_s']=80.
        self.config=Config.from_parameters(self.parameters)

    def test_actual_80_second_tracking_pass_keeps_safety_margin(self):
        record=validate_tracking_interval(self.config,SpinReference(.01),0.,80.,
                                         self.mission,self.parameters)
        self.assertTrue(record['passed'])
        self.assertEqual(80.,record['duration_s'])
        self.assertLess(record['peak_rate_rad_s'],np.deg2rad(.8))
        self.assertAlmostEqual(.0115,record['peak_rate_rad_s'],places=11)
        self.assertEqual(0.,record['validated_entry_start_s'])

    def test_rate_overrun_and_wheel_headroom_are_not_hidden(self):
        fast=validate_tracking_interval(self.config,SpinReference(.013),0.,5.,
                                       self.mission,self.parameters)
        self.assertFalse(fast['passed'])
        self.assertFalse(fast['tracking_rate_target_pass'])
        p=deepcopy(self.parameters)
        p['initial_wheel_momentum_nms']=[.39]*4
        headroom=validate_tracking_interval(Config.from_parameters(p),SpinReference(.001),
                                            0.,5.,self.mission,p)
        self.assertFalse(headroom['passed'])
        self.assertFalse(headroom['wheel_headroom_pass'])

    def test_local_api_rejects_unsupported_boresight_in_both_modes(self):
        p=deepcopy(self.parameters)
        p['boresight_body']=[1.,0.,0.]
        request={'operation':'analyze','mission':self.mission,'parameters':p}
        inputs={'ephemeris':[],'observation_windows':[]}
        for validate in (False,True):
            with self.subTest(validate_dynamics=validate):
                with patch('src.model._reference_map') as references:
                    with self.assertRaisesRegex(ValueError,'boresight_body'):
                        analyze_qualified_intervals(request,inputs,validate_dynamics=validate)
                    references.assert_not_called()

    def test_direct_local_helpers_reject_unsupported_boresight(self):
        p=deepcopy(self.parameters)
        p['boresight_body']=[1.,0.,0.]
        config=Config.from_parameters(p)
        reference=SpinReference()
        with self.assertRaisesRegex(ValueError,'boresight_body'):
            validate_tracking_interval(config,reference,0.,80.,self.mission,p)
        window={'window_id':'parent','satellite_id':'sat-validation','facility_id':'target-A',
                'start_s':0.,'end_s':80.,'off_nadir_max_deg':30.}
        for validate in (False,True):
            with self.subTest(validate_dynamics=validate):
                with self.assertRaisesRegex(ValueError,'boresight_body'):
                    qualified_tracking_intervals(config,reference,window,self.mission,p,
                                                 validate_dynamics=validate)

    def test_real_parent_window_limit_cannot_be_replaced_by_mission_limit(self):
        path=ROOT/'examples/model_cases/request_nominal.json'
        request=load_json(path)
        inputs=load_inputs(request,path)[1]
        baseline=analyze_qualified_intervals(request,inputs)
        self.assertEqual([80.,80.],
                         [r['maximum_validated_continuous_duration_s'] for r in baseline['windows']])
        self.assertTrue(all(r['same_satellite_target_duration_pass'] for r in baseline['windows']))
        limited=deepcopy(inputs)
        for window in limited['observation_windows']:
            window['off_nadir_max_deg']=1.
        self.assertEqual(30.,request['mission']['constraints']['off_nadir_max_deg'])
        result=analyze_qualified_intervals(request,limited)
        for window in result['windows']:
            self.assertEqual([],window['validated_intervals'])
            self.assertEqual(0.,window['maximum_validated_continuous_duration_s'])
            self.assertFalse(window['same_satellite_target_duration_pass'])
            self.assertTrue(window['rejected_candidates'])
            self.assertTrue(all(not item['geometry_pass'] for item in window['rejected_candidates']))

    def test_local_fragments_do_not_make_default_contract_window_pass(self):
        reference=HillReference()
        request={'operation':'analyze','mission':self.mission,'parameters':self.parameters}
        window={'window_id':'parent','satellite_id':'sat-validation','facility_id':'target-A',
                'start_s':0.,'end_s':180.,'off_nadir_max_deg':30.,
                'sun_elevation_min_deg':40.,'cloud_fraction':0.}
        inputs={'ephemeris':[],'observation_windows':[window]}
        with patch('src.model._reference_map',return_value={('sat-validation','target-A'):reference}):
            contract,diagnostics,_=analyze(request,inputs)
            local=analyze_qualified_intervals(request,inputs)
        self.assertEqual(0.,contract['tracking_capability'][0]['max_tracking_s'])
        self.assertFalse(diagnostics['tracking'][0]['tracking_rate_target_pass'])
        pieces=local['windows'][0]['validated_intervals']
        self.assertEqual(2,len(pieces))
        self.assertGreater(sum(p['duration_s'] for p in pieces),80.)
        self.assertTrue(all(p['duration_s']<80. for p in pieces))
        self.assertFalse(local['windows'][0]['same_satellite_target_duration_pass'])
        self.assertIn('No duration-only export',local['windows'][0]['contract_export'])


if __name__=='__main__':
    unittest.main()
