"""Synthetic confirmation tests. No original/candidate2024 outcomes are read."""
from pathlib import Path
from contextlib import contextmanager
from copy import deepcopy
from unittest.mock import Mock
import shutil,sys,unittest,uuid
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT/'tools'))
import constellation_confirm as confirm
import constellation_finalists as finalist

@contextmanager
def workspace():
    base=ORBIT/('confirmation_unit_temp_'+uuid.uuid4().hex);root=base/confirm.ROOT_NAME;root.mkdir(parents=True)
    try:yield root
    finally:
        if not base.resolve().is_relative_to(ORBIT.resolve()):raise RuntimeError('Unsafe unit cleanup')
        shutil.rmtree(base)

def value(case_id,count=200,passes=40):
    return {'case_id':case_id,'year':2025,'satellite_count':3,'nominal_altitude_m':500000.,'propagation_force_model':'j2',
            'point_year':float(count),'point_year_count':count,'pass_year':float(passes),'pass_year_count':passes}

def fixture():
    candidate=[value(f'synthetic-candidate-{i}') for i in range(30)]
    nominal=[{'variant_id':f'variant-{i}','measurement':value(f'synthetic-SSO-nominal-{i}',500 if i==0 else 100,50 if i==0 else 20)} for i in range(4)]
    banks={f'variant-{j}':[value(f'synthetic-SSO-{j}-phase-{i}',100 if j==i%4 else 50,20 if j==(i+1)%4 else 10) for i in range(30)] for j in range(4)}
    return candidate,nominal,banks

class ConfirmationTests(unittest.TestCase):
    def test_phase_specific_best_of4_not_nominal_substitution(self):
        candidate,nominal,banks=fixture();result=confirm.robust_SSO_metrics(candidate,nominal,banks)
        self.assertEqual(result['status'],'completed');self.assertEqual(len(result['paired_rows']),30)
        self.assertEqual(result['summaries']['point_year']['paired_ratio_median'],2.)
        self.assertEqual(result['summaries']['pass_year']['paired_ratio_median'],2.)
        self.assertEqual(result['paired_rows'][1]['metrics']['point_year']['denominator_variant'],'variant-1')
        self.assertEqual(result['paired_rows'][1]['metrics']['point_year']['fixed_nominal_winner_ratio'],4.)
        self.assertEqual(result['paired_rows'][0]['metrics']['point_year']['ratio_percent'],200.)
    def test_ratio_median_and_ratio_of_medians_kept_separate(self):
        candidate,nominal,banks=fixture()
        for i in range(30):
            count=1 if i<15 else 100;denominator=1 if i<15 else 200
            candidate[i].update(point_year=float(count),point_year_count=count)
            for rows in banks.values():rows[i].update(point_year=float(denominator),point_year_count=denominator)
        result=confirm.robust_SSO_metrics(candidate,nominal,banks)['summaries']['point_year']
        self.assertEqual(result['paired_ratio_median'],.75)
        self.assertAlmostEqual(result['ratio_of_count_medians'],50.5/100.5)
    def test_incomplete_SSO_bank_rejected(self):
        c,n,b=fixture();b['variant-0'].pop()
        with self.assertRaisesRegex(ValueError,'incomplete'):confirm.robust_SSO_metrics(c,n,b)
    def test_mismatched_year_count_altitude_and_force_rejected(self):
        for key,wrong in [('year',2024),('satellite_count',4),('nominal_altitude_m',510000.),('propagation_force_model','full_force')]:
            c,n,b=fixture();b['variant-0'][0][key]=wrong
            with self.assertRaises(ValueError):confirm.robust_SSO_metrics(c,n,b)
        c,n,b=fixture();n[0]['measurement']['nominal_altitude_m']=490000.
        with self.assertRaises(ValueError):confirm.robust_SSO_metrics(c,n,b)
    def test_zero_denominator_preserves_pending_no_infinite_claim(self):
        c,n,b=fixture()
        for rows in b.values():rows[0].update(point_year=0.,point_year_count=0)
        result=confirm.robust_SSO_metrics(c,n,b)
        self.assertEqual(result['status'],'pending');self.assertEqual(result['summaries']['point_year']['defined_pairs'],29)
        self.assertIsNone(result['summaries']['point_year']['paired_ratio_median'])
    def test_phase_order_uses_identity_and_one_based_index(self):
        values=[value(f'synthetic-{i}') for i in range(30)]
        cases=[{'case_id':f'synthetic-{i}','phase_index':i+1,'year':2025,'architecture':{'altitude_m':500000.}} for i in range(30)]
        result=confirm.ordered_phases(list(reversed(values)),list(reversed(cases)),2025)
        self.assertEqual(result['values'][0]['case_id'],'synthetic-0')
        cases[1]['phase_index']=1
        with self.assertRaises(ValueError):confirm.ordered_phases(values,cases,2025)
    def test_confirmation_cannot_open_outcomes_before_frozen_selection(self):
        with workspace() as root:
            runner=object.__new__(confirm.ConfirmationRunner);runner.root=root;runner.control=root/'control';runner.backend=Mock()
            with self.assertRaisesRegex(RuntimeError,'FINALISTS_FROZEN'):runner.gate()
            runner.backend.frozen.assert_not_called()
            with self.assertRaisesRegex(ValueError,'original/predecessor'):finalist.new_root(root/'methane_project'/confirm.ROOT_NAME)
            self.assertFalse((root/'methane_project'/confirm.ROOT_NAME/'control').exists())
    def test_selection_cannot_freeze_running_search(self):
        with workspace() as root:
            control=root/'control';control.mkdir()
            actual=next(p for p in [ORBIT,*ORBIT.parents] if p.name==confirm.ROOT_NAME)/'control'
            for name in ['FINALIST_SELECTION_METHOD.json','SELECTOR_METHOD_IMPLEMENTATION.json']:
                shutil.copyfile(actual/name,control/name)
            confirm.atomic(root,control/'SEARCH_STATE.json',{'status':'running','active':{'synthetic':True}})
            with self.assertRaisesRegex(RuntimeError,'not reached'):finalist.freeze_finalists(root)
            self.assertFalse((control/'FINALISTS_FROZEN_2025.json').exists())
    def test_chunk_execution_is_bounded_and_never_adds_search_rounds(self):
        with workspace() as root:
            runner=object.__new__(confirm.ConfirmationRunner);runner.root=root;runner.control=root/'control';runner.chunk_size=6;runner.completed=[];runner.active_keys=set()
            runner.stop_requested=lambda:False;runner.register=lambda case:None;chunk_sizes=[]
            runner.resource_gate=lambda cases:chunk_sizes.append(len(cases))
            def make_case(spec,year):return {'case_id':spec['case_id'],'physical_key':spec['case_id'],'folder':str(root/'cases'/spec['case_id']),'year':year}
            runner.backend=Mock();runner.backend.get_case.side_effect=make_case
            runner.backend.execute_chunk.side_effect=lambda specs,year,quality:[{'case':make_case(spec,year),'measurement':value(spec['case_id'])} for spec in specs]
            items=runner.run_cases([{'case_id':f'synthetic-case-{i}'} for i in range(10)],2025,False)
            self.assertEqual(chunk_sizes,[6,4]);self.assertEqual(len(items),10);self.assertFalse(runner.active_keys)
            self.assertEqual(confirm.load(root/'control/confirmation/PROGRESS.json')['search_rounds_added'],0)
    def test_only_phase_change_is_labelled_without_population_gain_claim(self):
        source={'candidate_class':'A_original','architecture':{'id':'original','altitude_m':500000.,'inclination_deg':40.,'raan_deg':[0.,120.,240.],'u_deg':[0.,0.,0.]}}
        candidate=deepcopy(source);candidate['candidate_class']='A';candidate['architecture']['u_deg']=[0.,120.,240.]
        self.assertTrue(confirm.phase_only_change(candidate,source));self.assertFalse(confirm.phase_only_change(source,source))
        candidate['candidate_class']='B';candidate['architecture']['inclination_deg']=39.75
        self.assertFalse(confirm.phase_only_change(candidate,source))
    def test_phase_sign_shares_keep_all30_and_undefined(self):
        c,n,_=fixture();baseline=[deepcopy(row) for row in c]
        for index,row in enumerate(c):row['half_pass_count']=101 if index<20 else 99
        for row in baseline:row['half_pass_count']=100
        report=confirm.phase_target_report(c,baseline);metric=report['summary']['half_pass_count']
        self.assertEqual((metric['gain_count'],metric['loss_count'],metric['all_phase_denominator']),(20,10,30))
        self.assertIn('population law',report['interpretation'])
    def test_prefix_proof_requires_actual_epoch_and_every_frozen_site(self):
        with workspace() as root:
            site_path=root/'research_sites/synthetic.json';confirm.atomic(root,site_path,{'sites':[{'facility_id':'f1'},{'facility_id':'f2'}]})
            lineage={'status':'passed','source_sha256':confirm.sha(ORBIT/'tools/constellation_bounds.py'),
                     'frozen_sites':[{'path':'research_sites/synthetic.json','sha256':confirm.sha(site_path)}],'years':[]}
            for year in [2025,2024]:
                epoch=f'{year}-01-01T00:00:00Z';start=f'{year-1}-12-31T15:00:00Z'
                proof={'year':year,'epoch_utc':epoch,'observer_interval_utc':[start,epoch],'status':'passed','continuous_upper_bound_max_deg':15.,
                       'sites':[{'facility_id':fid,'continuous_upper_bound_deg':15.,'no_sun_ge_30':True} for fid in ['f1','f2']]}
                path=root/f'proofs/synthetic{year}.json';confirm.atomic(root,path,proof)
                legacy=root/f'control/legacy{year}.json';confirm.atomic(root,legacy,{'ambiguous_legacy_label_preserved':True})
                record={'year':year,'site_count':2,'proof':{'path':str(path.relative_to(root)),'sha256':confirm.sha(path)},
                        'legacy':{'path':str(legacy.relative_to(root)),'sha256':confirm.sha(legacy),'untouched':True},
                        'primary_stage1':{'path':str(path.relative_to(root)),'sha256':confirm.sha(path)}}
                lineage['years'].append(record)
            target=root/'control/PREFIX_PROOF_LINEAGE_V1.json'
            def save_lineage():
                confirm.atomic(root,target,lineage);confirm.atomic(root,target.with_suffix('.sha256'),confirm.sha(target),text=True)
            save_lineage();self.assertEqual(confirm.verify_prefix_lineage(root)[2025]['site_count'],2)
            proof_path=root/lineage['years'][0]['proof']['path'];proof=confirm.load(proof_path);proof['year']=2024
            confirm.atomic(root,proof_path,proof);lineage['years'][0]['proof']['sha256']=confirm.sha(proof_path);lineage['years'][0]['primary_stage1']['sha256']=confirm.sha(proof_path);save_lineage()
            with self.assertRaisesRegex(ValueError,'year/epoch'):confirm.verify_prefix_lineage(root)
            proof['year']=2025;proof['sites'].pop();confirm.atomic(root,proof_path,proof);lineage['years'][0]['proof']['sha256']=confirm.sha(proof_path);lineage['years'][0]['primary_stage1']['sha256']=confirm.sha(proof_path);save_lineage()
            with self.assertRaisesRegex(ValueError,'site IDs'):confirm.verify_prefix_lineage(root)

if __name__=='__main__':unittest.main()
