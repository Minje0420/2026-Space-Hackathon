"""New interval/latency definitions; existing physics and90tests stay unchanged."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.constellation_metrics import (analyze_constellation,build_passes,build_visits,
                                         latency_statistics,point_opportunity_starts,union_intervals)


def facilities(n):return [{'facility_id':f'f{i}','name':f'synthetic{i}'} for i in range(n)]
def window(start,end,site=0,sat='s1',identity=None):
    return {'start_s':start,'end_s':end,'facility_id':f'f{site}','satellite_id':sat,
            'window_id':identity or f'{sat}:{site}:{start}:{end}'}


class ConstellationMetricTests(unittest.TestCase):
    def test_pass_gap_is_strict_and_visible_time_is_union_not_span(self):
        rows=build_passes([window(0,10),window(610,620)],facilities(1))
        self.assertEqual(2,len(rows))
        rows=build_passes([window(0,10),window(609.999,620)],facilities(1))
        self.assertEqual(1,len(rows))
        self.assertAlmostEqual(20.001,rows[0]['visible_time_s'])
        self.assertEqual(620,rows[0]['span_s'])

    def test_overlap_and_nested_intervals_are_not_double_counted(self):
        self.assertEqual([[0.,30.]],union_intervals([(0,20),(5,10),(19,30)]))
        row=build_passes([window(0,20),window(5,10,1),window(19,30,2)],facilities(3))[0]
        self.assertEqual(30,row['visible_time_s'])
        self.assertEqual(3,row['unique_site_count'])

    def test_unique_site_tiers_use_ceil_and_do_not_count_duplicate_sites(self):
        rows=[window(0,20,i) for i in range(31)]+[window(10,15,0)]
        p=build_passes(rows,facilities(63))[0]
        self.assertEqual(31,p['unique_site_count']);self.assertTrue(p['tier_25_percent'])
        self.assertFalse(p['tier_50_percent'])
        p=build_passes(rows+[window(0,20,31)],facilities(63))[0]
        self.assertTrue(p['tier_50_percent']);self.assertFalse(p['tier_75_percent'])

    def test_visits_use_start_gaps_transitively_and_keep_tiers_separate(self):
        rows=[window(0,10,sat='a'),window(1799,1809,sat='b'),window(3598,3608,sat='c')]
        passes=build_passes(rows,facilities(4))
        self.assertEqual(1,len(build_visits(passes)))
        self.assertEqual(3,build_visits(passes)[0]['pass_count'])
        self.assertEqual([],build_visits(passes,'50_percent'))
        strict=build_passes([window(0,10,sat='a'),window(1800,1810,sat='b')],facilities(1))
        self.assertEqual(2,len(build_visits(strict)))

    def test_exact_uniform_latency_weights_time_instead_of_opportunities(self):
        x=latency_statistics([0,2,10],0,10,available_end_s=20)
        self.assertEqual('exact',x['status'])
        self.assertAlmostEqual(3,x['median_s']);self.assertAlmostEqual(7,x['p90_s'])
        self.assertAlmostEqual(8,x['maximum_s']);self.assertAlmostEqual(3.4,x['mean_s'])

    def test_site_P_starts_match_unchanged_prior_metric(self):
        from tools.proposal_metrics import merge_accesses
        rows=[window(0,10),window(1809.999,1820,sat='s2'),window(3620,3630)]
        expected=[g['start_s'] for g in merge_accesses(rows,'P')]
        self.assertEqual(expected,point_opportunity_starts(list(reversed(rows)),'f0'))

    def test_latency_uses_forward_lookahead_and_active_access_waits_to_next_start(self):
        x=latency_statistics([5,20],0,10,available_end_s=30)
        self.assertAlmostEqual(5,x['median_s']);self.assertAlmostEqual(14,x['p90_s'])
        self.assertAlmostEqual(15,x['maximum_s'])

    def test_censoring_preserves_identifiable_median_but_not_unbounded_tail(self):
        x=latency_statistics([5],0,10,available_end_s=20)
        self.assertEqual(50,x['right_censored_percent']);self.assertEqual(5,x['median_s'])
        self.assertIsNone(x['p90_s']);self.assertEqual(14,x['p90_s_bounds']['lower'])
        self.assertIsNone(x['p90_s_bounds']['upper']);self.assertIsNone(x['maximum_s'])

    def test_missing_all_opportunities_is_censored_not_zero_latency(self):
        x=latency_statistics([],0,10,available_end_s=20)
        self.assertEqual(100,x['right_censored_percent']);self.assertIsNone(x['median_s'])
        self.assertEqual(15,x['median_s_bounds']['lower']);self.assertIsNone(x['maximum_s'])

    def test_kst_midnight_and_four_or_more_bin(self):
        rows=[window(t,t+5,sat=str(i)) for i,t in enumerate([53999,54000,55000,56000,57000])]
        data=analyze_constellation(rows,facilities(1),'2025-01-01T00:00:00Z',0,2*86400,
                                   available_end_s=3*86400,include_months=False)
        daily=[r for r in data['daily_rows'] if r['kind']=='pass' and r['tier']=='any']
        self.assertEqual([1,4,0],[r['count'] for r in daily])
        hist=data['statistics']['period']['tiers']['any']['passes']['daily_histogram']
        self.assertEqual(1,hist['4']['count'])

    def test_unpropagated_prefix_requires_independent_no_access_evidence(self):
        with self.assertRaisesRegex(ValueError,'Unpropagated'):
            analyze_constellation([],facilities(1),'2025-01-01T00:00:00Z',0,365*86400,
                                  calendar_year=2025,available_end_s=444*86400,include_months=False)
        x=analyze_constellation([],facilities(1),'2025-01-01T00:00:00Z',0,365*86400,
                               calendar_year=2025,available_end_s=444*86400,
                               known_no_access_intervals=[(-32400,0)],include_months=False)
        self.assertEqual(-32400,x['statistics']['year']['latency']['arrival_start_s'])
        self.assertEqual(365,x['statistics']['year']['tiers']['any']['passes']['daily_histogram']['0']['count'])


if __name__=='__main__':unittest.main()
