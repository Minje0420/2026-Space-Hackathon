from pathlib import Path
from copy import deepcopy
import sys,unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
import constellation_phase_pairing as pairing

def rows():
    base={'case_id':'synthetic','point_year':100.,'point_spring':100.,'point_summer':100.,'pass_year':100.,
          'N8':{'syntheticN8':100.},'days_one':300.,'days_two':200.,'dwell60_percent':70.,'longest_zero':5.}
    return [deepcopy(base) for i in range(30)]

class MatchedPairingTests(unittest.TestCase):
    def test_identical30_pass_with_all_numerators(self):
        result=pairing.evaluate_paired_guards(rows(),rows())
        self.assertEqual(result['status'],'passed');self.assertEqual(len(result['paired_rows']),30)
        self.assertTrue(all(c['defined_pairs']==30 for c in result['checks']))
        self.assertEqual(result['paired_rows'][0]['inputs']['point_year'],{'candidate':100.,'original':100.})
    def test_ratio_of_medians_can_pass_while_matched_median_fails(self):
        original,candidate=rows(),rows()
        for i in range(30):
            #16 ratios=.97 and14ratios=2; different original scales reorder
            # the absolute medians: candidate97/original50=1.94 nevertheless.
            original[i]['point_year']=1. if i<8 else 100. if i<16 else 50.
            candidate[i]['point_year']=.97 if i<8 else 97. if i<16 else 100.
        self.assertGreaterEqual(__import__('statistics').median(r['point_year'] for r in candidate)/__import__('statistics').median(r['point_year'] for r in original),.98)
        self.assertEqual(pairing.evaluate_paired_guards(candidate,original)['status'],'failed')
    def test_day_and_percentage_point_differences(self):
        candidate=rows()
        for row in candidate:row['days_two']=195.;row['dwell60_percent']=67.9;row['longest_zero']=7.
        result=pairing.evaluate_paired_guards(candidate,rows())
        self.assertEqual(result['status'],'failed')
        self.assertEqual(len(result['failed']),3)
    def test_missing_or_zero_denominator_not_dropped(self):
        original=rows();original[0]['N8']['syntheticN8']=0.
        result=pairing.evaluate_paired_guards(rows(),original)
        self.assertEqual(result['status'],'pending')
        self.assertEqual(next(c for c in result['checks'] if 'N8:' in c['guard'])['defined_pairs'],29)
    def test_both_predeclared_gates_required(self):
        matched=pairing.evaluate_paired_guards(rows(),rows())
        self.assertEqual(pairing.combine_guards({'status':'failed','checks':[]},matched)['status'],'failed')
        self.assertEqual(pairing.combine_guards({'status':'passed','checks':[]},matched)['status'],'passed')
        with self.assertRaises(ValueError):pairing.evaluate_paired_guards(rows()[:29],rows())
    def test_criteria_cannot_be_adjusted(self):
        criteria=deepcopy(pairing.CRITERIA);criteria['ratio_minimum']['point_year']=.5
        with self.assertRaises(ValueError):pairing.evaluate_paired_guards(rows(),rows(),criteria)

if __name__=='__main__':unittest.main()
