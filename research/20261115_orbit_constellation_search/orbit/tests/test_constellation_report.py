"""Synthetic tests only; no selection, propagation, or holdout outcome reads."""
from pathlib import Path
from copy import deepcopy
import hashlib,json,shutil,sys,unittest,uuid
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT/'tools'))
import constellation_report as cr

class ReportTests(unittest.TestCase):
    def setUp(self):
        actual=next(p for p in [ORBIT,*ORBIT.parents] if p.name==cr.ROOT_NAME);self.sandbox=actual/'control/report_unit_sandboxes'/uuid.uuid4().hex
        self.root=self.sandbox/cr.ROOT_NAME;self.root.mkdir(parents=True)
        self.config={'sources':{},'statements':[],'problem_conclusions':{},'guard_comparisons':[]}
        self.add_source('values',{'count':1043,'days':365,'sso':469,'zero':0,'a':10,'b':9,'ok':False,'verdict':'not_solved_tested_scope','text':'범위를 구분했다.'})
    def tearDown(self):
        target=self.sandbox.resolve();self.assertTrue(target.is_relative_to(next(p for p in [ORBIT,*ORBIT.parents] if p.name==cr.ROOT_NAME).resolve()));shutil.rmtree(target)
    def add_source(self,key,value,scope='2025'):
        p=self.root/(key+'.json');p.write_text(json.dumps(value,ensure_ascii=False),encoding='utf8');self.config['sources'][key]={'path':p.name,'sha256':cr.sha(p),'read_scope':scope};return p
    def ref(self,key,pointer):return {'source':key,'pointer':pointer}
    def statement(self,section='original'):
        return {'claim_id':'one','section':section,'class':'A_original','run':'synthetic-test','scope':'단위시험 가상 자료','status':'test_only',
            'text_template':'연간 통과는 {n}이다.','values':{'n':{'format':'scalar','value':self.ref('values','/count'),'unit':'회'}}}
    def readiness(self):
        frozen={'selection_year':2025,'holdout_used_for_selection':False,'never_read2024_outcomes':True,'selected':[],'original_spec':{'case_id':'original'}}
        p=self.add_source('frozen',frozen);p.with_suffix('.sha256').write_text(cr.sha(p)+' '+p.name)
        self.config['frozen_finalists_source']='frozen';self.config['audit_design_keys']={'original':'original'}
        required=cr.SCIENCE_COMMON|{k+':original' for k in cr.SCIENCE_DESIGN}
        self.add_source('readiness',{'status':'pending','checks':[{'id':key,'status':'passed'}for key in sorted(required)]+[{'id':'O00','status':'pending'}]});self.config['science_readiness_source']='readiness'
    def test_ratio_has_counts_percent_and_multiplier(self):
        text=cr.render_ratio(cr.ratio_record(1043,469),'회');self.assertIn('1,043회/469회',text);self.assertIn('%',text);self.assertIn('2.224배',text)
    def test_zero_denominator_remains_undefined(self):
        r=cr.ratio_record(2,0);self.assertIsNone(r['ratio']);self.assertIn('미정',cr.render_ratio(r));self.assertNotIn('inf',cr.render_ratio(r))
    def test_uncited_numeric_literal_rejected(self):
        with self.assertRaisesRegex(cr.ReportError,'Uncited numeric'):cr.validate_template('연간 통과는 1043회다.',{})
    def test_derived_ratio_uses_actual_source_pointers(self):
        b=cr.Builder(self.root,self.config);text,value,_=b.typed({'format':'ratio','numerator':self.ref('values','/count'),'denominator':self.ref('values','/sso')});self.assertAlmostEqual(value['ratio'],1043/469);self.assertIn('222.388%',text)
    def test_hash_changed_source_rejected(self):
        (self.root/'values.json').write_text('{}')
        with self.assertRaisesRegex(cr.ReportError,'SHA changed'):cr.Builder(self.root,self.config).source('values')
    def test_2024_source_not_opened_before_frozen_2025_gate(self):
        self.config['sources']['secret']={'path':'not-even-created.json','sha256':'f'*64,'read_scope':'2024_outcome'}
        with self.assertRaisesRegex(cr.PendingSource,'Holdout outcome'):cr.Builder(self.root,self.config).source('secret')
    def test_pending_draft_never_has_final_completion_status(self):
        self.config['statements']=[self.statement()];r=cr.Builder(self.root,self.config).assemble('draft');self.assertEqual(r['claims']['status'],'draft_not_goal_complete');self.assertIn('초안',r['report']);self.assertIn('Class A',r['report'])
    def test_missing_pointer_is_pending_in_draft(self):
        row=self.statement();row['values']['n']['value']['pointer']='/absent';self.config['statements']=[row];r=cr.Builder(self.root,self.config).assemble('draft');self.assertTrue(r['claims']['pending'])
    def test_final_requires_actual_science_evidence(self):
        with self.assertRaises(cr.PendingSource):cr.Builder(self.root,self.config).assemble('final')
    def test_science_gate_avoids_report_completion_cycle(self):
        self.readiness();r=cr.Builder(self.root,self.config).science_readiness();self.assertEqual(r['status'],'passed_science_only');self.assertIn('not_goal_complete',r['scope'])
    def test_actual_mandatory_execution_pending_blocks_final(self):
        self.readiness();d=json.loads((self.root/'readiness.json').read_text());d['checks'][0]['status']='pending';self.add_source('readiness',d)
        with self.assertRaises(cr.PendingSource):cr.Builder(self.root,self.config).science_readiness()
    def test_target_miss_is_allowed_if_all_actual_science_checks_pass(self):
        self.readiness();self.assertEqual(cr.Builder(self.root,self.config).science_readiness()['status'],'passed_science_only')
    def test_class_B_cannot_be_presented_as_original(self):
        with self.assertRaises(cr.ReportError):cr.lint_sentence('제안서 원안으로 확정했다.','B')
    def test_shared_geometry_cannot_be_independent(self):
        with self.assertRaises(cr.ReportError):cr.lint_sentence('독립 관측 기하를 검증했다.','A_original',['shared_geometry'])
    def test_global_impossibility_or_daily_guarantee_rejected(self):
        for text in ['전국 실제 시설을 하루 두 번 관측한다고 보장한다.','전역 불가능을 증명했다.']:
            with self.assertRaises(cr.ReportError):cr.lint_sentence(text,'common')
    def test_markdown_table_payload_rejected(self):
        with self.assertRaises(cr.ReportError):cr.lint_sentence('| 항목 | 값 |','common')
    def test_loss_is_printed_with_sign(self):
        b=cr.Builder(self.root,self.config);text,_,_=b.typed({'format':'difference','original':self.ref('values','/a'),'candidate':self.ref('values','/b'),'unit':'회'});self.assertIn('-1.000회',text)
    def test_base_claim_preserved_exactly_and_evidence_checked(self):
        original={'claim_id':'original','sentence':'기준 원자료를 보존했다.','number':{'count':1043},'run':'test','scope':'test','class':'A_original','status':'test_only','evidence':[{'path':'values.json','sha256':self.config['sources']['values']['sha256']}]}
        self.add_source('base',{'claims':[original]});b=cr.Builder(self.root,self.config);b.merge_base('base');self.assertEqual(b.claims,[original])
    def test_solved_cannot_be_claimed_with_false_criterion(self):
        self.add_source('verdict',{'status':'solved'});self.config['problem_conclusions']['P1']={'outcome':'solved','verdict_source':self.ref('verdict','/status'),'requires_true':[self.ref('values','/ok')],'reason_template':'기준을 확인했다.','class':'common','run':'test','scope':'test'}
        with self.assertRaisesRegex(cr.ReportError,'Solved claim'):cr.Builder(self.root,self.config).problems(True)
    def test_json_pointer_escape_is_exact(self):self.assertEqual(cr.pointer({'a/b':{'x~y':2}},'/a~1b/x~0y'),2)
    def test_metadata_cannot_escape_new_root(self):
        with self.assertRaises(cr.ReportError):cr.Builder(self.root,self.config).path('../previous/REPORT_KO.md')
    def full_config(self):
        self.readiness();rows=[]
        for section in cr.SECTION_ORDER:
            row=self.statement(section);row['claim_id']='section_'+section;row['scope_tags']=sorted(cr.DISCLOSURES) if section=='limitations' else [];rows.append(row)
        self.config['statements']=rows
        for key in ['P1','P2','P3','P4','P5']:
            self.config['problem_conclusions'][key]={'outcome':'not_solved_tested_scope','verdict_source':self.ref('values','/verdict'),'reason_template':'유한한 시험 결과만 기록했다.','class':'common','run':'synthetic-test','scope':'unit-test-only'}
        for metric in [*cr.GUARDS,*cr.N8]:
            self.config['guard_comparisons'].append({'source_case_id':'original','metric':metric,'label':'보존 지표','class':'A_original','scope':'unit-test-only','run':'synthetic-test','status':'test_only',
                'physical':{'original':self.ref('values','/a'),'candidate':self.ref('values','/b')}})
    def test_ready_science_with_unmet_targets_can_assemble_final(self):
        self.full_config();result=cr.Builder(self.root,self.config).assemble('final');self.assertIn('시험한 범위에서 해결하지 못함',result['report']);self.assertEqual(result['readiness']['status'],'passed_science_only');self.assertEqual(result['claims']['status'],'assembled_science_only_not_goal_complete')
    def test_final_cannot_omit_required_scientific_disclosure(self):
        self.full_config();next(r for r in self.config['statements'] if r['section']=='limitations')['scope_tags'].remove('phase_population_invariance')
        with self.assertRaisesRegex(cr.ReportError,'scientific scope disclosures'):cr.Builder(self.root,self.config).assemble('final')
if __name__=='__main__':unittest.main()
