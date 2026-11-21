from pathlib import Path
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from constellation_spacing_review import compare_components
class ReviewTests(unittest.TestCase):
    def test_parent_decline_does_not_mean_original_advantage_disappeared(self):
        value=compare_components({'x':10},{'x':14},{'x':12});self.assertEqual(value['parent_nominal_drop_components'],['x']);self.assertEqual(value['lost_original_relative_advantage_components'],[])
    def test_original_relative_advantage_really_lost(self):self.assertEqual(compare_components({'x':10},{'x':14},{'x':10})['lost_original_relative_advantage_components'],['x'])
    def test_advantage_never_present_is_not_newly_lost(self):self.assertEqual(compare_components({'x':10},{'x':9},{'x':8})['lost_original_relative_advantage_components'],[])
    def test_unknown_not_replaced_with_zero(self):
        value=compare_components({'x':10},{'x':14},{'x':None});self.assertEqual(value['unidentified_components'],['x']);self.assertEqual(value['lost_original_relative_advantage_components'],[])
    def test_latency_exact_existing_tie_tolerance(self):
        value=compare_components({'negative_latency_median_s':-100},{'negative_latency_median_s':-90},{'negative_latency_median_s':-99.995});self.assertEqual(value['lost_original_relative_advantage_components'],['negative_latency_median_s'])
if __name__=='__main__':unittest.main()
