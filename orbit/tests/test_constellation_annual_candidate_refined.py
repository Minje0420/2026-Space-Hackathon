from pathlib import Path
from copy import deepcopy
import sys,unittest
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import constellation_annual_candidate_refined as d


class FreshJointSourceProtocol(unittest.TestCase):
    def setUp(self):
        sats=[{'satellite_id':x,'mass_kg':50.,'altitude_m':530000.}for x in ['A','B','C']]
        self.design={'mission':{'epoch_utc':'2025-01-01T00:00:00Z','satellites':sats,
            'constraints':{'off_nadir_max_deg':30.,'min_sun_elevation_deg':30.}},
            'initial_states':{x:[1.,2.,3.,4.,5.,6.]for x in ['A','B','C']}}
        self.spec={'candidate_id':'frozen530'};self.force={'architecture':'frozen530'}
        self.request={'mission':deepcopy(self.design['mission'])}
        self.meta={'output_mode':'native','stop_mode':'duration','max_step_s':15.,'epoch_utc':'2025-01-01T00:00:00Z',
            'force_model':{'kind':'full','mass_kg':50.,'drag_area_m2':.25,'f107':150.,'station_keeping':False},
            'expected_post_burn_states':deepcopy(self.design['initial_states'])}
        self.reports={sid:(np.array([0.,d.YEAR]),np.zeros((2,6)))for sid in self.design['initial_states']}

    def check(self):d.validate_joint_source(self.spec,self.force,self.request,self.meta,self.reports,self.design)
    def test_actual_530km_nominal_joint_source_allowed(self):self.check()
    def test_daily_output_cannot_feed_observations(self):
        self.meta['output_mode']='daily_terminal'
        with self.assertRaises(ValueError):self.check()
    def test_reentry_terminal_cannot_masquerade_as_365d(self):
        self.meta['stop_mode']='reentry'
        with self.assertRaises(ValueError):self.check()
    def test_max30_cannot_masquerade_as_fresh15(self):
        self.meta['max_step_s']=30.
        with self.assertRaises(ValueError):self.check()
    def test_missing_satellite_rejected(self):
        self.reports.pop('C')
        with self.assertRaises(ValueError):self.check()
    def test_partial_year_never_padded(self):
        self.reports['B'][0][-1]-=100.
        with self.assertRaises(ValueError):self.check()
    def test_nonzero_epoch_offset_rejected(self):
        self.reports['A'][0][0]=1.
        with self.assertRaises(ValueError):self.check()
    def test_changed_cartesian_initial_state_rejected(self):
        self.meta['expected_post_burn_states']['A'][0]+=1.
        with self.assertRaises(ValueError):self.check()
    def test_changed_architecture_rejected(self):
        self.force['architecture']='another_candidate'
        with self.assertRaises(ValueError):self.check()
    def test_non_nominal_flux_rejected(self):
        self.meta['force_model']['f107']=100.
        with self.assertRaises(ValueError):self.check()
    def test_thrust_cannot_be_hidden(self):
        self.meta['force_model']['station_keeping']=True
        with self.assertRaises(ValueError):self.check()


if __name__=='__main__':unittest.main()
