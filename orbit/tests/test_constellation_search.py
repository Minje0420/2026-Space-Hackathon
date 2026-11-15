"""Synthetic controller checks. No orbit, guard or GMAT production is run."""
from pathlib import Path
from copy import deepcopy
from contextlib import contextmanager
import json,shutil,sys,unittest,uuid
from unittest.mock import patch
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT/'tools'))
import constellation_search as search
import constellation_proposals as proposal

@contextmanager
def workspace():
    base=ORBIT/('search_unit_temp_'+uuid.uuid4().hex);root=base/search.ROOT_NAME
    root.mkdir(parents=True)
    try:yield root
    finally:
        if not base.resolve().is_relative_to(ORBIT.resolve()):raise RuntimeError('Unsafe test cleanup')
        shutil.rmtree(base)

def definitions():return {'fixed':{'satellites':3,'mass_kg_each':50,'off_nadir_max_deg':30,'sun_elevation_min_deg':30},'phase_seed':20261114}

def value(case_id='synthetic-original',kind='A_original',gain=0):
    values={'case_id':case_id,'candidate_class':kind,'year':2025,'satellite_count':3,'point_year':2.+gain/100.,
            'point_year_count':46000+gain,'pass_year':3.+gain/100.,'pass_year_count':1095+gain,
            'point_spring':2.,'point_summer':2.,'site_days_two':10000+gain,'days_one':354,'days_two':291,'longest_zero':5,
            'mean_pass_visible_s':103.,'half_pass_count':500+gain,'latency_median_s':100.-gain,'latency_p90_s':200.-gain,
            'latency_max_s':1000.,'latency_status':'exact','N8':{'synthetic-site':2.},'dwell60_percent':70.,'peak_fixed_raw_deg_s':2.,
            'altitude_min_m':490000.,'altitude_max_m':510000.,'altitude_status':'passed'}
    for month in [1,11,12]:values[f'm_{month:02d}_pass_count']=30+gain;values[f'm_{month:02d}_point_count']=600+gain
    return values

def controller(root,*,nominal_guard='passed',phase_guard='passed',kind='A',gain=1):
    c=object.__new__(search.SearchController);c.root=root;c.control=root/'control';c.control.mkdir();c.defs=definitions()
    c.source_hashes={'synthetic':'source'};c.reference_hashes={'synthetic':'reference'};c.state_path=c.control/'SEARCH_STATE.json'
    c.pairing_method_sha256='synthetic-unit-test'
    c.baseline=value();c.baseline_median=value();c.SSO=[value(f'synthetic-sso-{i}','SSO_reference') for i in range(4)]
    c.phase_reference={'measurements':[value(f'synthetic-baseline-phase-{i}') for i in range(30)]}
    c.phase_offsets=[[float(i),float(i+1),float(i+2)] for i in range(30)]
    c.state={'status':'not_completed','history':[],'archive':[],'active':None,'no_improvement_streak':0,
             'best_nominal':search.target_vector(c.baseline,c.SSO)['components'],
             'best_median30':search.median_target(c.baseline_median,c.SSO)['components'],'confirmations':{'synthetic':'pending'}}
    c.calls=[]
    def run(specs):
        c.calls.append(deepcopy(specs))
        return [{'case':{'case_id':s['case_id']},'measurement':value(s['case_id'],s['candidate_class'],gain)} for s in specs]
    c.run_measured=run;c.references_for_altitude=lambda alt:c.SSO;c.history_for_proposer=lambda:[]
    c.round_proofs=lambda nominal,phases,SSO=():[]
    return c

def fake_spec(kind='A'):
    spec=proposal._spec(kind=kind);spec.update(case_id='synthetic-candidate',hypothesis='Class '+kind+': synthetic unit test only',parent_case_id='synthetic-original')
    return spec

def guard(status):return {'status':status,'checks':[],'failed':[],'pending':[]}

class SearchControllerTests(unittest.TestCase):
    def test_phase_offsets_add_to_nominal_and_existing_perturbation(self):
        spec=fake_spec();spec['architecture']['u_deg']=[10.,20.,30.];spec['perturbation']={'phase_offsets_deg':[1.,2.,3.]}
        result=search.phase_spec(spec,[100.,200.,300.],0)
        self.assertEqual(result['architecture']['u_deg'],[10.,20.,30.])
        self.assertEqual(result['perturbation']['phase_offsets_deg'],[101.,202.,303.])
        self.assertEqual(spec['perturbation']['phase_offsets_deg'],[1.,2.,3.])
        self.assertEqual(result['role'],'paired_phase_guard_not_search_round')
    def test_explicit_phase_override_also_gets_matched_offset(self):
        spec=fake_spec();spec['per_satellite_overrides']=[{'argument_of_latitude_deg':350.}]
        result=search.phase_spec(spec,[20.,30.,40.],1)
        self.assertEqual(result['per_satellite_overrides'][0]['argument_of_latitude_deg'],10.)
    def test_unpaired_medianSSO_ratio_not_claimed(self):
        result=search.median_target(value(),[value('sso','SSO_reference')])
        self.assertIsNone(result['components']['ratio_point']);self.assertIsNone(result['components']['ratio_pass'])
        self.assertIn('pending',result['robust_T2_status'])
    def test_stop_requires_25_and8_and_complete_coverage(self):
        for rounds,streak,complete,expected in [(24,9,True,False),(25,7,True,False),(58,8,False,False),(58,8,True,True)]:
            self.assertEqual(search.stopping({'history':[None]*rounds,'no_improvement_streak':streak},{'complete':complete}),expected)
    def test_scientific_nominal_rejection_skips_all_phase_runs(self):
        with workspace() as root:
            c=controller(root)
            with patch.object(search,'next_proposal',return_value=fake_spec()),patch.object(search,'preservation_guards',return_value=guard('failed')):
                result=c.step()
            self.assertEqual([len(x) for x in c.calls],[1]);self.assertEqual(len(c.state['history']),1)
            self.assertEqual(result['guard']['median30']['status'],'not_run');self.assertEqual(c.state['no_improvement_streak'],1)
            self.assertFalse(c.state['archive'])
    def test_passed_A_runs_exact30_and_keeps_provisional_only(self):
        with workspace() as root:
            c=controller(root)
            with patch.object(search,'next_proposal',return_value=fake_spec()),patch.object(search,'preservation_guards',return_value=guard('passed')):
                result=c.step()
            self.assertEqual([len(x) for x in c.calls],[1,30]);self.assertTrue(result['primary_archive_eligible'])
            self.assertEqual(c.state['no_improvement_streak'],0);self.assertEqual(result['adoption_status'],'not_adopted')
            self.assertEqual(len(c.state['archive']),1);self.assertIn('pending',result['robust_T2_status'])
    def test_future_diagnostic_cannot_reset_or_enter_archive(self):
        with workspace() as root:
            c=controller(root,gain=10);c.state['no_improvement_streak']=7
            with patch.object(search,'next_proposal',return_value=fake_spec('C_future')),patch.object(search,'preservation_guards',return_value=guard('passed')):
                result=c.step()
            self.assertEqual([len(x) for x in c.calls],[1]);self.assertFalse(result['primary_archive_eligible'])
            self.assertEqual(c.state['no_improvement_streak'],8);self.assertFalse(c.state['archive'])
    def test_pending_guard_is_not_a_completed_round(self):
        with workspace() as root:
            c=controller(root)
            with patch.object(search,'next_proposal',return_value=fake_spec()),patch.object(search,'preservation_guards',return_value=guard('pending')):
                with self.assertRaisesRegex(RuntimeError,'not a completed'):c.step()
            self.assertFalse(c.state['history']);self.assertEqual(c.state['no_improvement_streak'],0)
            self.assertIsNotNone(c.state['active'])
    def test_runtime_failure_retains_attempt_without_counting(self):
        with workspace() as root:
            c=controller(root);c.run_measured=lambda specs:(_ for _ in ()).throw(OSError('synthetic disk failure'))
            with patch.object(search,'next_proposal',return_value=fake_spec()):
                try:c.step()
                except OSError as exc:c.record_failure(exc)
            self.assertFalse(c.state['history']);self.assertEqual(c.state['no_improvement_streak'],0)
            self.assertEqual(c.state['status'],'not_completed_failed')
            self.assertEqual(len(list((c.control/'search_rounds/0001/attempts').glob('*.json'))),1)
    def test_completed_result_replays_without_duplicate_execution(self):
        with workspace() as root:
            c=controller(root);before=deepcopy(c.state)
            with patch.object(search,'next_proposal',return_value=fake_spec()),patch.object(search,'preservation_guards',return_value=guard('failed')):c.step()
            intention=search.load(c.control/'search_rounds/0001/INTENTION.json')
            c.state=before;c.state['active']=intention;c.calls=[]
            c.step();self.assertFalse(c.calls);self.assertEqual(len(c.state['history']),1)
    def test_existing_immutable_output_difference_rejected(self):
        with workspace() as root:
            path=root/'control/immutable.json';search.exact(root,path,{'x':1})
            with self.assertRaises(ValueError):search.exact(root,path,{'x':2})
    def test_root_escape_rejected(self):
        with workspace() as root:
            with self.assertRaises(ValueError):search.safe(root,root.parent/'escape.json')
    def test_lock_matching_pid_and_ghost_are_explicit(self):
        with workspace() as root:
            with patch.object(search,'process_identity',return_value='synthetic-identity'):
                with search.controller_lock(root):
                    with self.assertRaisesRegex(RuntimeError,'active'):
                        with search.controller_lock(root):pass
            self.assertFalse((root/'control/search_controller.lock').exists())
            search.atomic(root,root/'control/search_controller.lock',{'pid':999999,'host':search.socket.gethostname(),'process_started_identity':'dead'})
            with patch.object(search,'process_identity',side_effect=lambda pid:'self' if pid==search.os.getpid() else None):
                with self.assertRaisesRegex(RuntimeError,'Stale'):
                    with search.controller_lock(root):pass
            self.assertTrue((root/'control/search_controller.lock').exists())
    def test_missing_reference_dryrun_is_not_completed(self):
        with workspace() as root:
            c=object.__new__(search.SearchController);c.root=root;c.control=root/'control';c.control.mkdir()
            result=c.wait_references(dry_run=True)
            self.assertEqual(result['status'],'not_completed');self.assertEqual(len(result['missing']),2)
    def test_latency_improvement_must_exceed_point01_seconds(self):
        self.assertEqual(search.improves({'negative_latency_median_s':-99.995},{'negative_latency_median_s':-100.}),[])
        self.assertTrue(search.improves({'negative_latency_median_s':-99.98},{'negative_latency_median_s':-100.}))
    def test_regenerated_metadata_registry_updates_preserving_old_generation(self):
        with workspace() as root:
            c=controller(root);c.cache_records={};c.round_cases={};c.previous='/read_only_predecessor';c.workers=1
            folder=root/'cases/synthetic';cache=root/'cache/trajectories/physicalkey';request=root/'requests/synthetic.json'
            case=dict(fake_spec(),case_id='synthetic',folder=str(folder),physical_key='physicalkey',request_path=str(request))
            search.atomic(root,request,{'synthetic':True})
            metadata={'parts':[{'satellite_id':'sat-A','state_sha256':'same-state-bytes'}],'elapsed_s':1.}
            search.atomic(root,cache/'metadata.json',metadata);original_metadata_sha=search.sha(cache/'metadata.json')
            marker={'physics_cache':str(cache),'cache_metadata_sha256':original_metadata_sha,'state_array_sha256':{'sat-A':'same-state-bytes'}}
            search.atomic(root,folder/'GEOMETRY_COMPLETED.json',marker);marker_sha=search.sha(folder/'GEOMETRY_COMPLETED.json')
            c.register(case)
            metadata['elapsed_s']=2.;search.atomic(root,cache/'metadata.json',metadata);new_sha=search.sha(cache/'metadata.json')
            c.register(case);record=c.cache_records['physicalkey']
            self.assertEqual(record['cache_metadata_sha256'],new_sha)
            self.assertEqual(record['generation_history'][0]['metadata_sha256'],original_metadata_sha)
            self.assertEqual(search.sha(folder/'GEOMETRY_COMPLETED.json'),marker_sha)
            metadata['parts'][0]['state_sha256']='different-state-bytes';search.atomic(root,cache/'metadata.json',metadata)
            with self.assertRaisesRegex(RuntimeError,'states differ'):c.register(case)
            (cache/'metadata.json').unlink();c.register(case)  # evicted arrays do not invalidate raw results
            self.assertEqual(record['cache_metadata_sha256'],new_sha)
    def test_SSO_raw_dependencies_are_proved_and_corruption_rejected(self):
        with workspace() as root:
            c=controller(root)
            def make_case(case_id,with_guard):
                folder=root/'cases'/case_id;request=root/'requests'/(case_id+'.json')
                search.atomic(root,request,{'synthetic':case_id});search.atomic(root,folder/'summary.json',{'synthetic':case_id})
                search.atomic(root,folder/'windows.csv','window_id,start_s,end_s\nsynthetic,0,1\n',text=True)
                marker={'request_sha256':search.sha(request),'summary_sha256':search.sha(folder/'summary.json'),'windows_sha256':search.sha(folder/'windows.csv')}
                search.atomic(root,folder/'GEOMETRY_COMPLETED.json',marker)
                if with_guard:
                    search.atomic(root,folder/'quality_guards.json',{'synthetic':1});search.atomic(root,folder/'altitude_guards.json',{'synthetic':1})
                    search.atomic(root,folder/'KINEMATIC_GUARDS_COMPLETED.json',{'quality_sha256':search.sha(folder/'quality_guards.json'),'altitude_sha256':search.sha(folder/'altitude_guards.json')})
                return {'case_id':case_id,'folder':str(folder),'request_path':str(request)}
            numerator=make_case('synthetic-numerator',True);SSO=make_case('synthetic-SSO',False)
            proof=search.SearchController.round_proofs(c,{'case':numerator},[],[SSO])
            self.assertTrue(any(row['path']=='cases/synthetic-SSO/windows.csv' for row in proof))
            search.atomic(root,Path(SSO['folder'])/'windows.csv','corrupted\n',text=True)
            with self.assertRaisesRegex(RuntimeError,'SSO dependency'):search.SearchController.round_proofs(c,{'case':numerator},[],[SSO])
    def test_unknown_Pareto_dimensions_never_dominate_known_values(self):
        self.assertFalse(search.dominates({'winter':2,'latency':None},{'winter':1,'latency':100}))
        self.assertFalse(search.dominates({'winter':2},{'winter':1,'latency':100}))
        self.assertFalse(search.dominates({'winter':2,'latency':None},{'winter':1,'latency':None}))
        self.assertTrue(search.dominates({'winter':2,'median30:ratio_point':None},{'winter':1,'median30:ratio_point':None}))
    def test_short_or_corrupt_previous_cache_never_exempts_reservation(self):
        with workspace() as root:
            cache=root/'synthetic_readonly_previous';case={'duration_days':444,'request':{'mission':{'epoch_utc':'2025-01-01T00:00:00Z','satellites':[{'satellite_id':'s'}]}}}
            search.atomic(root,cache/'s.npy','synthetic states',text=True)
            meta={'epoch_utc':'2025-01-01T00:00:00Z','duration_s':365*86400.,'satellites':['s'],'parts':[{'satellite_id':'s','state_sha256':search.sha(cache/'s.npy')}]}
            search.atomic(root,cache/'metadata.json',meta);self.assertFalse(search.cache_can_serve(cache,case))
            meta['duration_s']=444*86400.;search.atomic(root,cache/'metadata.json',meta);self.assertTrue(search.cache_can_serve(cache,case))
            search.atomic(root,cache/'s.npy','corrupt',text=True);self.assertFalse(search.cache_can_serve(cache,case))
            meta['epoch_utc']='2024-01-01T00:00:00Z';search.atomic(root,cache/'metadata.json',meta);self.assertFalse(search.cache_can_serve(cache,case))

if __name__=='__main__':unittest.main()
