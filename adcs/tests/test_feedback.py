"""Regress the independently observed rate-goal admission failure."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import load_json, validate_artifact
from src.model import analyze, settling_time
from src.dynamics import Config, State, simulate, quat_from_rotvec


def load_case(path):
    request=load_json(path)
    return request,load_inputs(request,path)[1]


class AcceptedFeedbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rate_request,cls.rate_inputs=load_case(ROOT/'examples/feedback_cases/request_rate_exceeded.json')
        cls.rate_output,cls.rate_diagnostics,_=analyze(cls.rate_request,cls.rate_inputs)
        cls.nominal_request,cls.nominal_inputs=load_case(ROOT/'examples/model_cases/request_nominal.json')
        cls.nominal_output,cls.nominal_diagnostics,_=analyze(cls.nominal_request,cls.nominal_inputs)

    def test_actual_500km_rate_excess_is_not_shared_as_80s_admission(self):
        out=self.rate_output
        self.assertEqual(set(out),{'maneuver_estimates','tracking_capability'})
        for name,rows in out.items():
            validate_artifact(rows,name)
        capability=out['tracking_capability'][0]
        diagnostic=self.rate_diagnostics['tracking'][0]
        self.assertTrue(diagnostic['physical_tracking_pass'])
        self.assertFalse(diagnostic['tracking_rate_target_pass'])
        self.assertFalse(diagnostic['full_window_pass'])
        self.assertGreater(capability['peak_rate_rad_s'],np.deg2rad(.8))
        self.assertEqual(capability['max_tracking_s'],0.)

    def test_nominal_700km_tracking_and_transition_are_preserved(self):
        self.assertEqual([row['max_tracking_s'] for row in self.nominal_output['tracking_capability']],[80.,80.])
        self.assertTrue(all(row['tracking_rate_target_pass'] for row in self.nominal_diagnostics['tracking']))
        costs=self.nominal_output['maneuver_estimates']
        self.assertEqual(len(costs),1)
        self.assertAlmostEqual(costs[0]['duration_s'],18.155,places=3)

    def test_rate_goal_qualification_does_not_change_physical_ability(self):
        request=deepcopy(self.rate_request)
        request['mission']['constraints']['stare_peak_rate_target_deg_s']=1.3
        out,diagnostics,_=analyze(request,self.rate_inputs)
        self.assertTrue(diagnostics['tracking'][0]['physical_tracking_pass'])
        self.assertTrue(diagnostics['tracking'][0]['tracking_rate_target_pass'])
        self.assertEqual(out['tracking_capability'][0]['max_tracking_s'],80.)
        self.assertAlmostEqual(out['tracking_capability'][0]['peak_rate_rad_s'],
                               self.rate_output['tracking_capability'][0]['peak_rate_rad_s'],places=12)

    def test_tracking_goal_does_not_cap_static_slew_rate(self):
        p=self.nominal_request['parameters']
        config=Config.from_parameters(p)
        q=quat_from_rotvec(np.array([0.,np.deg2rad(8),0.]))
        reference=lambda t:(q,np.zeros(3),np.zeros(3))
        state=State(np.array([1.,0.,0.,0.]),np.zeros(3),config.h0.copy())
        trial=simulate(config,reference,0.,20.,state)
        self.assertGreater(trial['summary']['peak_rate_rad_s'],np.deg2rad(.8))
        self.assertLessEqual(settling_time(trial['trace'],p),20.)


if __name__=='__main__':
    unittest.main()
