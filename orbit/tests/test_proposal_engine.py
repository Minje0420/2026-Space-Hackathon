"""Checks of the accelerated implementation against the unchanged model."""
import unittest
import sys
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tools'))
from proposal_engine import fast_windows,StudyPropagator
from src.model import continuous_windows
from src.dynamics import Propagator


class ProposalEngineTests(unittest.TestCase):
    def test_fast_event_search_matches_original_crossings(self):
        times=np.arange(0.,601.,60.)
        for function in [lambda t:np.sin(t/37.)-.2,lambda t:.1-((t-27.)/17.)**2,
                         lambda t:1.-((t-3.)/20.)**2,lambda t:1.-((t-598.)/20.)**2]:
            margins=np.array([function(t) for t in times])
            expected=continuous_windows(times,margins,function,.001)
            observed=fast_windows(times,margins,function,.001,screen=False)
            self.assertEqual(len(expected),len(observed))
            np.testing.assert_allclose(expected,observed,atol=.001)

    def test_unchanged_scalar_j2_integration(self):
        mission={'epoch_utc':'2025-06-21T00:00:00Z','duration_s':86400.,'satellites':[
            {'satellite_id':'sat-A','altitude_m':500000.,'inclination_deg':40.,'raan_deg':120.,'argument_of_latitude_deg':37.}]}
        times=np.arange(0.,86400.+1,300.)
        old=Propagator(mission).state('sat-A',times);new=StudyPropagator(mission).state('sat-A',times)
        self.assertLess(float(np.max(np.linalg.norm(new[:,:3]-old[:,:3],axis=1))),.1)
        self.assertLess(float(np.max(np.linalg.norm(new[:,3:]-old[:,3:],axis=1))),.001)


if __name__=='__main__':unittest.main()
