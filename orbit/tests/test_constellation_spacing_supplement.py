from pathlib import Path
from copy import deepcopy
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from constellation_spacing_supplement import spacing_corner_specs,CORNERS

class SpacingTests(unittest.TestCase):
    def source(self,nodes=(0,120,240)):
        source={'case_id':'frozen_2025','candidate_class':'A'}
        request={'mission':{'epoch_utc':'2025-01-01T00:00:00Z','constraints':{'off_nadir_max_deg':30,'min_sun_elevation_deg':30},'satellites':[{'mass_kg':50,'altitude_m':500000,'inclination_deg':40,'raan_deg':node,'argument_of_latitude_deg':i*70} for i,node in enumerate(nodes)]}}
        return source,request
    def test_six_true_corners_all_three_gap_changes_within_five(self):
        source,request=self.source();rows=spacing_corner_specs(source,request);self.assertEqual(len(rows),6)
        self.assertEqual([tuple(r['spacing_supplement']['node_offsets_deg']) for r in rows],list(CORNERS))
        for row in rows:self.assertEqual(max(abs(v) for v in row['spacing_supplement']['circular_gap_deviations_deg']),5)
    def test_nodes_near360_keep_unwrapped_gap_semantics(self):
        rows=spacing_corner_specs(*self.source((350,110,230)));self.assertTrue(all(sum(r['spacing_supplement']['circular_gap_deviations_deg'])==0 for r in rows))
    def test_input_unchanged_and_no_claim_of_continuum_robustness(self):
        source,request=self.source();old=deepcopy(request);rows=spacing_corner_specs(source,request);self.assertEqual(request,old)
        for row in rows:self.assertFalse(row['adoptable']);self.assertFalse(row['spacing_supplement']['interior_continuum_robustness_proved']);self.assertEqual(row['spacing_supplement']['search_rounds_added'],0)
    def test_zero_gap_ambiguity_rejected(self):
        with self.assertRaises(ValueError):spacing_corner_specs(*self.source((0,3,240)))
    def test_relaxed_solar_or_wrong_holdout_year_rejected(self):
        source,request=self.source();request['mission']['constraints']['min_sun_elevation_deg']=25
        with self.assertRaises(ValueError):spacing_corner_specs(source,request)
        source,request=self.source();request['mission']['epoch_utc']='2024-01-01T00:00:00Z'
        with self.assertRaises(ValueError):spacing_corner_specs(source,request)
if __name__=='__main__':unittest.main()
