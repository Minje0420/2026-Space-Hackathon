"""Definition-level edge cases for proposal opportunity and cloud statistics."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.proposal_metrics import analyze_period,merge_accesses,simulate_clouds

EPOCH='2025-01-01T00:00:00Z'
DAY=86400.
FAC=[{'facility_id':'a','name':'synthetic a'}]


def window(start,end,fid='a',sat='sat-A'):
    return {'facility_id':fid,'satellite_id':sat,'window_id':f'{fid}:{sat}:{start}',
            'start_s':start,'end_s':end}


class ProposalMetricTests(unittest.TestCase):
    def test_proposal_gap_is_strict_and_union_includes_touching(self):
        self.assertEqual(2,len(merge_accesses([window(0,10),window(1810,1820)],'P')))
        self.assertEqual(1,len(merge_accesses([window(0,10),window(1809.999,1820)],'P')))
        self.assertEqual(1,len(merge_accesses([window(0,10),window(10,20)],'U')))
        self.assertEqual(2,len(merge_accesses([window(0,10),window(10.001,20)],'U')))

    def test_merge_precedes_period_start_filter(self):
        result=analyze_period([window(0,10),window(100,110)],FAC,EPOCH,50,200)
        self.assertEqual(0,result['per_site'][0]['p_count'])
        self.assertEqual(1,result['per_site'][0]['u_count'])

    def test_merged_span_is_not_same_satellite_stare_dwell(self):
        result=analyze_period([window(0,10),window(100,110)],FAC,EPOCH,0,200)
        row=result['per_site'][0]
        self.assertEqual(1,row['p_count'])
        self.assertEqual(0,row['p_dwell_opportunity_counts']['40'])
        self.assertEqual(0,row['p_dwell_opportunities_per_day']['80'])

    def test_korean_calendar_year_has_365_dates_and_excludes_next_year(self):
        result=analyze_period([window(1,61),window(365*DAY-61,365*DAY-1)],FAC,EPOCH,0,365*DAY,local_calendar_year=2025)
        self.assertEqual(365,len(result['daily_rows']))
        self.assertEqual(15.,result['daily_rows'][0]['covered_hours'])
        self.assertEqual(8751.,result['aggregate']['covered_hours_per_site'])
        self.assertEqual(1,result['per_site'][0]['p_count'])
        self.assertEqual(1,result['per_site'][0]['p_starts_excluded_by_calendar_year'])
        self.assertEqual(365,result['per_site'][0]['p_days_at_least_one']['denominator'])

    def test_ninety_day_utc_period_exposes_partial_local_days(self):
        result=analyze_period([],FAC,EPOCH,0,90*DAY)
        self.assertEqual(90.,result['period']['normalization_days'])
        self.assertEqual(91,result['aggregate']['calendar_dates_per_site'])
        self.assertEqual(89,result['aggregate']['full_24h_days_per_site'])
        self.assertEqual([15.,9.],[r['covered_hours'] for r in result['aggregate']['partial_kst_dates']])
        self.assertEqual(2160.,result['aggregate']['covered_hours_per_site'])
        self.assertEqual(91,result['per_site'][0]['p_daily_hist_all_dates']['0']['count'])
        self.assertEqual(89,result['per_site'][0]['p_daily_hist_full_days']['0']['count'])

    def test_empty_access_has_full_censored_gap_not_zero(self):
        result=analyze_period([],FAC,EPOCH,0,90*DAY)
        row=result['per_site'][0]
        self.assertEqual(0,row['p_count'])
        self.assertIsNone(row['p_gaps']['max_internal_gap_h'])
        self.assertEqual(2160.,row['p_gaps']['max_gap_with_censored_edges_h'])

    def test_cloud_seed_is_independent_of_site_iteration_order(self):
        facilities=FAC+[{'facility_id':'b','name':'synthetic b'}]
        windows=[window(i*DAY+5*3600,i*DAY+5*3600+70,fid) for fid in ['a','b'] for i in range(20)]
        a=simulate_clouds(windows,facilities,EPOCH,0,20*DAY,local_calendar_year=None,repetitions=2)
        b=simulate_clouds(list(reversed(windows)),list(reversed(facilities)),EPOCH,0,20*DAY,local_calendar_year=None,repetitions=2)
        key=lambda row:(row['facility_id'],row['model'],row['clear_probability_assumption'],row['mean_cloudy_run_days'] or 0,row['repetition'])
        self.assertEqual(sorted(a['repetition_rows'],key=key),sorted(b['repetition_rows'],key=key))

    def test_annual_cloud_trials_have_359_windows_per_rep(self):
        result=simulate_clouds([],FAC,EPOCH,0,365*DAY,probabilities=(.3,),repetitions=20,cloudy_run_lengths=())
        self.assertEqual(359,result['metadata']['rolling_7day_windows_per_repetition'])
        summary=result['per_site_summaries'][0]
        seven=summary['probability_at_least_one_clear_in_7day_window']
        self.assertEqual(0,seven['count']);self.assertEqual(7180,seven['denominator'])
        self.assertEqual(0.,seven['percent'])
        self.assertIsNone(summary['median_longest_internal_clear_gap_h'])
        self.assertEqual(365*24,summary['median_longest_censored_clear_gap_h'])

    def test_invalid_markov_stationarity_parameters_rejected(self):
        with self.assertRaises(ValueError):
            simulate_clouds([],FAC,EPOCH,0,10*DAY,probabilities=(.1,),cloudy_run_lengths=(1,))


if __name__=='__main__':unittest.main()
