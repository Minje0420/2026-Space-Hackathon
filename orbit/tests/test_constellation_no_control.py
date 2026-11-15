from pathlib import Path
import json
import sys
import unittest

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from constellation_no_control import daily_intervals,first_crossing,g


class NoControlBoundaryTests(unittest.TestCase):
    def test_sub_microsecond_terminal_roundoff_keeps_last_daily_decision_without_padding(self):
        end=365*g.DAY-0.000003
        rows=daily_intervals(end)
        self.assertEqual(len(rows),365)
        self.assertEqual(rows[-1][2],end)
        self.assertLess(rows[-1][2],365*g.DAY)

    def test_missing_day_cannot_be_padded_into_full_year(self):
        self.assertEqual(len(daily_intervals(364*g.DAY)),364)
        self.assertEqual(daily_intervals(.5*g.DAY),[])

    def test_zero_crossing_and_censor_serialize_as_standard_json(self):
        observed=first_crossing(np.array([0.,30.]),np.array([0.,3.]),2.,lambda t:t/10.)
        censored=first_crossing(np.array([0.,30.]),np.array([0.,1.]),2.)
        self.assertAlmostEqual(observed['time_s'],20.)
        self.assertIsNone(censored['time_s'])
        self.assertEqual(censored['coverage_end_s'],30.)
        json.dumps({'observed':observed,'censored':censored},allow_nan=False)


if __name__=='__main__':unittest.main()
