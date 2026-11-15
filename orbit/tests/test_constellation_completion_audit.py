"""Synthetic evidence corruption/completion tests. Never run production science."""
from pathlib import Path
from copy import deepcopy
import gzip,hashlib,json,shutil,sys,unittest,uuid
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT/'tools'))
import constellation_completion_audit as ca

class AuditTests(unittest.TestCase):
    def setUp(self):
        actual=next(p for p in [ORBIT,*ORBIT.parents] if p.name==ca.NAME)
        self.sandbox=actual/'control'/'completion_audit_unit_sandboxes'/uuid.uuid4().hex
        self.root=self.sandbox/ca.NAME;self.root.mkdir(parents=True);self.audit=ca.Audit(self.root)
    def tearDown(self):
        resolved=self.sandbox.resolve();self.assertTrue(resolved.is_relative_to(next(p for p in [ORBIT,*ORBIT.parents] if p.name==ca.NAME).resolve()))
        shutil.rmtree(resolved)
    def save(self,path,value):
        p=self.root/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value,allow_nan=False),encoding='utf-8');return p
    def case(self):
        f=self.root/'stage4/test/attempt_001';f.mkdir(parents=True)
        native=['Probe1.ElapsedSecs',*[f'Probe1.EarthGCRS.{k}' for k in ['X','Y','Z','VX','VY','VZ']],'Probe1.TotalMass']
        terminal=native[:-1]+['Probe1.Earth.Altitude','Probe1.TotalMass']
        (f/'states_1.txt').write_text(' '.join(native)+'\n0 7000 0 0 0 7.5 0 50\n30 7000 225 0 0 7.5 0 50\n60 7000 450 0 0 7.5 0 50\n')
        (f/'terminal_1.txt').write_text(' '.join(terminal)+'\n60 7000 450 0 0 7.5 0 500 50\n')
        (f/'propagate.script').write_text('Create Spacecraft Probe1;\n')
        epoch='2025-06-21T00:00:00Z';run='actual-test';case_id='stage4/test/attempt_001'
        q={'run_id':run,'case_id':case_id,'mission':{'epoch_utc':epoch}}
        config={'run_id':run,'case_id':case_id,'epoch_utc':epoch,'duration_s':60,'max_step_s':30,'output_mode':'native','report_frame':'EarthGCRS','report_units':'km,km/s',
            'native_reports':{'sat-A':'states_1.txt'},'native_columns':{'sat-A':native},'terminal_reports':{'sat-A':{'path':'terminal_1.txt','columns':terminal}}}
        execution={'exit_code':0,'command':['/scoped/GmatConsole-R2026a','--run','propagate.script'],'script_sha256':ca.sha(f/'propagate.script'),'executable_sha256':'a'*64}
        for name,d in [('request.json',q),('configuration.json',config),('execution.json',execution)]:self.save(str(f.relative_to(self.root)/name),d)
        marker={'status':'passed','run_id':run,'case_id':case_id,'epoch_utc':epoch,'execution':execution,'request_sha256':ca.sha(f/'request.json'),'request_canonical_sha256':ca.canonical(q),
            'configuration_sha256':ca.sha(f/'configuration.json'),'terminal_states':{'sat-A':{'elapsed_s':60,'state_gcrs_m_m_s':[7e6,450000,0,0,7500,0]}},
            'raw_outputs':[{'path':name,'sha256':ca.sha(f/name)} for name in ['states_1.txt','terminal_1.txt']]}
        self.save(str(f.relative_to(self.root)/'CASE_COMPLETED.json'),marker);return f
    def rehash_raw(self,folder):
        d=json.loads((folder/'CASE_COMPLETED.json').read_text())
        for row in d['raw_outputs']:
            if (folder/row['path']).is_file():row['sha256']=ca.sha(folder/row['path'])
        self.save(str(folder.relative_to(self.root)/'CASE_COMPLETED.json'),d)
    def test_target_miss_with_complete_actual_execution_is_allowed(self):
        self.assertTrue(ca.execution_complete({'status':'failed','execution_status':'passed','cases':[{}]},expected_cases=1)['execution_complete'])
    def test_pending_actual_execution_not_allowed(self):
        with self.assertRaises(ca.PendingEvidence):ca.execution_complete({'status':'pending'})
    def test_scientific_failure_without_actual_execution_record_is_not_accepted(self):
        with self.assertRaises(ca.InvalidEvidence):ca.execution_complete({'status':'failed'})
    def test_missing_hashed_evidence_is_pending(self):
        self.audit.check('x','missing',lambda:self.audit.ref({'path':'missing.json','sha256':'f'*64}))
        self.assertEqual(ca.completion_status(self.audit.checks)['status'],'pending')
    def test_corrupt_hashed_evidence_is_failed(self):
        p=self.save('one.json',{'v':1});ref={'path':'one.json','sha256':ca.sha(p)};p.write_text('{}')
        self.audit.check('x','corrupt',lambda:self.audit.ref(ref));self.assertEqual(ca.completion_status(self.audit.checks)['status'],'failed')
    def test_corrupt_json_is_failed(self):
        (self.root/'bad.json').write_text('{bad')
        with self.assertRaises(ca.InvalidEvidence):self.audit.json('bad.json')
    def test_pending_mandatory_prevents_completion(self):
        x=ca.completion_status([{'status':'passed'},{'status':'pending'}]);self.assertFalse(x['completion_eligible'])
    def test_optional_pending_does_not_invent_mandatory_work(self):
        self.assertTrue(ca.completion_status([{'status':'passed'},{'status':'pending','mandatory':False}])['completion_eligible'])
    def test_locator_cannot_escape_new_root(self):
        with self.assertRaises(ca.InvalidEvidence):self.audit.path('../old/output.json')
    def test_2024_not_opened_without_frozen_2025_gate(self):
        self.audit.index={'confirmation':{'summary':{'path':'2024_secret.json','sha256':'0'*64}}}
        with self.assertRaises(ca.PendingEvidence):self.audit.confirmation()
        self.assertFalse((self.root/'2024_secret.json').exists())
    def test_actual_native_output_is_accepted(self):
        f=self.case();self.assertEqual(self.audit.gmat_case(f,60)['execution_exit_code'],0)
    def test_script_generation_without_actual_raw_is_pending(self):
        f=self.case();(f/'states_1.txt').unlink()
        with self.assertRaises(ca.PendingEvidence):self.audit.gmat_case(f,60)
    def test_raw_km_m_mismatch_is_rejected_even_with_updated_hash(self):
        f=self.case();p=f/'terminal_1.txt';p.write_text(p.read_text().replace('60 7000','60 7000000'));self.rehash_raw(f)
        with self.assertRaisesRegex(ca.InvalidEvidence,'km/m'):self.audit.gmat_case(f,60)
    def test_native_time_gap_is_rejected(self):
        f=self.case();p=f/'states_1.txt';p.write_text('\n'.join(x for x in p.read_text().splitlines() if not x.startswith('30 '))+'\n');self.rehash_raw(f)
        with self.assertRaisesRegex(ca.InvalidEvidence,'gap exceeds'):self.audit.gmat_case(f,60)
    def test_failed_external_command_is_rejected(self):
        f=self.case();d=json.loads((f/'execution.json').read_text());d['exit_code']=1;self.save(str(f.relative_to(self.root)/'execution.json'),d)
        with self.assertRaisesRegex(ca.InvalidEvidence,'execution failed'):self.audit.gmat_case(f,60)
    def test_mismatched_actual_source_run_id_is_rejected(self):
        f=self.case();d=json.loads((f/'CASE_COMPLETED.json').read_text());d['run_id']='wrong';self.save(str(f.relative_to(self.root)/'CASE_COMPLETED.json'),d)
        with self.assertRaisesRegex(ca.InvalidEvidence,'run_id lineage'):self.audit.gmat_case(f,60)
    def test_exact_gzip_raw_preserves_evidence(self):
        f=self.case();p=f/'states_1.txt';data=p.read_bytes();z=p.with_suffix('.txt.gz');z.write_bytes(gzip.compress(data));p.unlink()
        self.save(str(f.relative_to(self.root)/'RAW_COMPRESSION.json'),{'files':[{'raw_path':'states_1.txt','raw_sha256':hashlib.sha256(data).hexdigest(),'gzip_path':z.name,'gzip_sha256':ca.sha(z)}]})
        self.assertEqual(self.audit.gmat_case(f,60)['status'],'passed')
    def test_new_unsupported_schema_remains_pending(self):
        with self.assertRaises(ca.PendingEvidence):ca.need({},'actual_days_per_scenario')
if __name__=='__main__':unittest.main()
