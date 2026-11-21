"""Continuous window-start measure and boundary-day coverage are distinct."""
from collections import Counter
from pathlib import Path
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from proposal_cloud_continuous import continuous_coverage,full_calendar_trials

class ContinuousCloudTests(unittest.TestCase):
    def test_clipped_overlapping_and_empty_start_intervals(self):
        self.assertEqual(continuous_coverage([],0,20,width=7)['covered_window_start_seconds'],0)
        value=continuous_coverage([2,8,8,18,21],0,20,width=7)
        self.assertEqual(value['covered_window_start_seconds'],10)
        self.assertEqual(value['window_start_seconds'],13)
        with self.assertRaises(ValueError):continuous_coverage([0],0,7,width=7)

    def test_partial_dates_do_not_become_full_seven_day_trials(self):
        dates=[str(i) for i in range(10)]
        self.assertEqual(full_calendar_trials(dates,[False]+[True]*8+[False],Counter({'0':1,'8':1})),(1,2))
