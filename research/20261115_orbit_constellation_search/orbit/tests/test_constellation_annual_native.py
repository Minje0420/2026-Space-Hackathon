from pathlib import Path
import sys
import unittest

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_annual_native import DAY, yearly_statistics


FACILITY = [{'facility_id': 'f', 'name': 'synthetic'}]


class AnnualNativeTests(unittest.TestCase):
    def test_annual_counts_use_kst2025_and_nominal365_days(self):
        windows = [dict(window_id='inside', satellite_id='s', facility_id='f', start_s=100000., end_s=100100.),
            dict(window_id='next_KST_year', satellite_id='s', facility_id='f', start_s=365*DAY-1000., end_s=365*DAY-900.)]
        result, raw = yearly_statistics(windows, FACILITY, 365*DAY-3e-7,
            run_id='logical-only', site_set='test', known_prefix=[(-32400., 0.)])
        self.assertEqual(1, result['point']['year']['aggregate']['p_count_total'])
        self.assertEqual(365., result['point']['year']['period']['normalization_days'])
        self.assertEqual(1/365., result['nominal_365day_rates']['any']['passes']['per_day'])
        self.assertEqual(365, result['point']['year']['aggregate']['calendar_dates_per_site'])
        self.assertTrue(raw['point_daily'])

    def test_native_first365_latency_censoring_is_not_hidden_by_j2_lookahead(self):
        windows = [dict(window_id='early', satellite_id='s', facility_id='f', start_s=100000., end_s=100100.)]
        result, _ = yearly_statistics(windows, FACILITY, 365*DAY,
            run_id='logical-only', site_set='test', known_prefix=[(-32400., 0.)])
        latency = result['constellation']['year']['latency']['pooled_equal_site_uniform_time']
        self.assertEqual('right_censored', latency['status'])
        self.assertIsNone(latency['maximum_s'])
        self.assertEqual(365*DAY, result['constellation']['year']['latency']['known_horizon_s'])
        self.assertEqual(-32400., result['constellation']['year']['latency']['arrival_start_s'])

    def test_missing_first9h_solar_proof_blocks_complete_kst_latency(self):
        with self.assertRaisesRegex(ValueError, 'prefix'):
            yearly_statistics([], FACILITY, 365*DAY, run_id='logical', site_set='test', known_prefix=[])

    def test_months_spring_and_summer_have_distinct_periods_and_no_fake_days(self):
        result, rows = yearly_statistics([], FACILITY, 365*DAY,
            run_id='logical', site_set='test', known_prefix=[(-32400., 0.)])
        self.assertEqual(90., result['point']['spring']['period']['normalization_days'])
        self.assertEqual(90., result['point']['summer']['period']['normalization_days'])
        self.assertEqual(91, result['point']['summer']['aggregate']['calendar_dates_per_site'])
        self.assertEqual(89, result['point']['summer']['aggregate']['full_24h_days_per_site'])
        self.assertEqual(31., result['constellation']['m_01']['period']['normalization_days'])
        self.assertEqual({'year', 'spring', 'summer'}|{f'm_{month:02d}' for month in range(1, 13)},
                         {row['period'] for row in rows['point_daily']})


if __name__ == '__main__':
    unittest.main()
