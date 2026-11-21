from pathlib import Path
from copy import deepcopy
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import constellation_validation_evidence as e

def catalog():
    rows=[]
    for name in ['self',*sorted(e.SSO)]:
        for season in ['2025-06-21','2025-12-21']:
            key=name+'_'+season
            rows.append({'architecture':name,'season':season,'altitude_nominal_m':500000.,'run_id':key,'case_id':key,
                'force_model_sha256':'same','status':'passed','shared_geometry':True,'independent_geometry':False,
                'statistics':{x:{}for x in e.SETS},'matched_J2_statistics':{x:{}for x in e.SETS}})
    return {'status':'passed','cases':rows}

class CompletedEvidenceSelection(unittest.TestCase):
    def test_exact_self_and_allfour_two_seasons(self):self.assertEqual(len(e.select_native_cases(catalog(),'self',500000.)),10)
    def test_other_altitude_is_not_samealt_reference(self):
        d=catalog();other=deepcopy(d['cases'][2]);other['altitude_nominal_m']=530000.;d['cases'].append(other)
        self.assertEqual(len(e.select_native_cases(d,'self',500000.)),10)
    def test_missing_oneSSO_cannot_be_called_ten(self):
        d=catalog();d['cases'].pop()
        with self.assertRaises(ValueError):e.select_native_cases(d,'self',500000.)
    def test_duplicate_actual_run_rejected(self):
        d=catalog();d['cases'][-1]['run_id']=d['cases'][0]['run_id']
        with self.assertRaises(ValueError):e.select_native_cases(d,'self',500000.)
    def test_different_force_model_rejected(self):
        d=catalog();d['cases'][-1]['force_model_sha256']='another'
        with self.assertRaises(ValueError):e.select_native_cases(d,'self',500000.)
    def test_shared_geometry_must_not_be_labelled_independent(self):
        d=catalog();d['cases'][0]['independent_geometry']=True
        with self.assertRaises(ValueError):e.select_native_cases(d,'self',500000.)
    def test_failed_execution_not_normalized_as_passed(self):
        d=catalog();d['cases'][0]['status']='failed'
        with self.assertRaises(ValueError):e.select_native_cases(d,'self',500000.)
    def comparisons(self):
        d=catalog();d['force_matched_comparisons']=[{'candidate_case_id':'self_'+season,
            'all_four_SSO_counts':dict(zip(sorted(e.SSO),[1,2,3,4])),'candidate_count':8,'best_SSO_count':4,'candidate_over_best_SSO':2.}
            for season in ['2025-06-21','2025-12-21']]
        return d
    def test_both_seasons_and_strongest_four(self):
        d=self.comparisons();self.assertEqual(len(e.selected_comparisons(d,d['cases'],'self')),2)
    def test_weaker_denominator_rejected(self):
        d=self.comparisons();d['force_matched_comparisons'][0]['best_SSO_count']=3
        with self.assertRaises(ValueError):e.selected_comparisons(d,d['cases'],'self')
    def test_ratio_must_equal_actual_count_pair(self):
        d=self.comparisons();d['force_matched_comparisons'][0]['candidate_over_best_SSO']=2.5
        with self.assertRaises(ValueError):e.selected_comparisons(d,d['cases'],'self')
    def test_missing_winter_comparison_rejected(self):
        d=self.comparisons();d['force_matched_comparisons'].pop()
        with self.assertRaises(ValueError):e.selected_comparisons(d,d['cases'],'self')

if __name__=='__main__':unittest.main()
