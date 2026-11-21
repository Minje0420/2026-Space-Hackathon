from pathlib import Path
from copy import deepcopy
import hashlib,json,shutil,sys,unittest,uuid
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT/'tools'))
import constellation_spacing_run as sr

class SpacingRunnerTests(unittest.TestCase):
    def test_original_and_only_frozen_finalists(self):
        frozen={'original_spec':{'case_id':'original','candidate_class':'A_original'},'selected':[{'spec':{'case_id':'fixed_A','candidate_class':'A'}},{'spec':{'case_id':'fixed_B','candidate_class':'B'}}]}
        values=sr.source_specs(frozen);self.assertEqual([r['case_id']for r in values],['original','fixed_A','fixed_B']);values[0]['case_id']='change';self.assertEqual(frozen['original_spec']['case_id'],'original')
    def test_duplicate_physical_identity_label_not_counted_twice(self):
        with self.assertRaises(ValueError):sr.source_specs({'original_spec':{'case_id':'original','candidate_class':'A_original'},'selected':[{'spec':{'case_id':'original','candidate_class':'A'}}]})
    def test_future_class_c_not_run_as_finalist(self):
        with self.assertRaises(ValueError):sr.source_specs({'original_spec':{'case_id':'original','candidate_class':'A_original'},'selected':[{'spec':{'case_id':'C','candidate_class':'C_future'}}]})
    def test_original_and_previous_roots_cannot_be_writable_hosts(self):
        with self.assertRaises(ValueError):sr.check_root('C:/SPACE/methane_project')
        with self.assertRaises(ValueError):sr.check_root('C:/SPACE/AI_server_runs/20261114_orbit_proposal_check')
    def test_immutable_results_cannot_be_relabelled(self):
        actual=next(p for p in [ORBIT,*ORBIT.parents]if p.name==sr.NAME);folder=actual/'control/spacing_runner_unit_sandboxes'/uuid.uuid4().hex;folder.mkdir(parents=True)
        try:
            p=folder/'proof.json';sr.save(p,{'run_id':'one'});before=p.read_bytes();sr.save(p,{'run_id':'one'})
            with self.assertRaises(ValueError):sr.save(p,{'run_id':'two'})
            self.assertEqual(before,p.read_bytes())
        finally:
            target=folder.resolve();self.assertTrue(target.is_relative_to(actual.resolve()));shutil.rmtree(target)
if __name__=='__main__':unittest.main()
