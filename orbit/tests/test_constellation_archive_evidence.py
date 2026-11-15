from pathlib import Path
import hashlib,json,shutil,sys,unittest,uuid
ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT/'tools'))
import constellation_archive_evidence as ae
import constellation_raw_archive as raw
import constellation_completion_audit as ca

class ArchiveEvidenceTests(unittest.TestCase):
    def setUp(self):
        actual=next(p for p in [ORBIT,*ORBIT.parents]if p.name=='20261115_orbit_constellation_search');self.sandbox=actual/'control/archive_evidence_unit_sandboxes'/uuid.uuid4().hex
        self.root=self.sandbox/actual.name;self.root.mkdir(parents=True);self.source=self.root/'cases/raw';self.source.mkdir(parents=True)
        (self.source/'values.json').write_text('{"count":2}\n');(self.source/'daily.csv').write_text('day,count\n1,2\n')
        self.descriptor=self.root/'archives/one.json';raw.pack(self.root,list(self.source.iterdir()),self.root/'archives/one.tgz',self.descriptor,scope='synthetic unit transport only')
        self.receipt=self.root/'control/verification.json';self.receipt.parent.mkdir();raw.verify(self.root,self.descriptor,output=self.receipt)
        self.refs=[{'path':'control/verification.json','sha256':raw.sha(self.receipt)}]
    def tearDown(self):
        actual=next(p for p in [ORBIT,*ORBIT.parents]if p.name=='20261115_orbit_constellation_search');target=self.sandbox.resolve();self.assertTrue(target.is_relative_to(actual.resolve()));shutil.rmtree(target)
    def remove_source(self):
        for p in self.source.iterdir():p.unlink()
    def test_archived_member_is_never_reported_as_extracted_file(self):
        self.remove_source();store=ae.ArchiveEvidence(self.root,self.refs);proof=store.locate('cases/raw/values.json');self.assertEqual(proof['storage'],'archive_member');self.assertFalse(proof['extracted']);self.assertFalse((self.source/'values.json').exists())
    def test_existing_actual_file_remains_extracted_storage(self):
        proof=ae.ArchiveEvidence(self.root,self.refs).locate('cases/raw/daily.csv');self.assertTrue(proof['extracted']);self.assertEqual(proof['storage'],'extracted_file')
    def test_final_numeric_json_must_really_be_extracted(self):
        self.remove_source();store=ae.ArchiveEvidence(self.root,self.refs)
        with self.assertRaises(ae.ArchiveEvidencePending):store.require_extracted_json('cases/raw/values.json')
    def test_archive_file_corruption_invalidates_past_receipt(self):
        with (self.root/'archives/one.tgz').open('ab')as f:f.write(b'corrupt')
        with self.assertRaises(ae.ArchiveEvidenceError):ae.ArchiveEvidence(self.root,self.refs)
    def test_sidecar_corruption_is_detected(self):
        d=json.loads(self.descriptor.read_text());(self.root/d['manifest_gzip']).write_bytes(b'bad')
        with self.assertRaises(ae.ArchiveEvidenceError):ae.ArchiveEvidence(self.root,self.refs)
    def test_wrong_science_source_hash_not_accepted(self):
        self.remove_source();store=ae.ArchiveEvidence(self.root,self.refs)
        with self.assertRaises(ae.ArchiveEvidenceError):store.locate('cases/raw/daily.csv','a'*64)
    def test_member_count_receipt_cannot_be_falsely_inflated(self):
        d=json.loads(self.receipt.read_text());d['verified_members']+=1;self.receipt.write_text(json.dumps(d));self.refs[0]['sha256']=raw.sha(self.receipt)
        with self.assertRaises(ae.ArchiveEvidenceError):ae.ArchiveEvidence(self.root,self.refs)
    def test_actual_alias_requires_exact_original_bytes(self):
        self.remove_source();p=self.root/'selected/values.json';p.parent.mkdir();p.write_text('{"count":2}\n');store=ae.ArchiveEvidence(self.root,self.refs,{'cases/raw/values.json':{'path':'selected/values.json','sha256':raw.sha(p)}})
        self.assertEqual(store.require_extracted_json('cases/raw/values.json'),{'count':2})
    def test_archive_csv_is_actually_streamed_not_assumed_to_exist(self):
        self.remove_source();store=ae.ArchiveEvidence(self.root,self.refs);klass=ae.storage_aware_audit_class(ca.Audit);audit=klass(self.root,archive_storage=store);self.assertEqual(audit.csv(self.source/'daily.csv'),[{'day':'1','count':'2'}]);self.assertFalse((self.source/'daily.csv').exists())
    def test_missing_member_stays_pending_in_completion_audit(self):
        store=ae.ArchiveEvidence(self.root,self.refs);klass=ae.storage_aware_audit_class(ca.Audit);audit=klass(self.root,archive_storage=store)
        audit.check('missing','missing',lambda:audit.artifacts([{'path':'cases/missing.csv','sha256':'f'*64}]))
        self.assertEqual(audit.checks[0]['status'],'pending')
    def test_archived_transport_does_not_claim_scientific_reanalysis(self):
        self.remove_source();store=ae.ArchiveEvidence(self.root,self.refs);value=store.artifacts([{'path':'cases/raw/daily.csv','sha256':store.members['cases/raw/daily.csv']['sha256']}]);self.assertFalse(value['scientific_reanalysis_on_PC']);self.assertEqual(value['archived_not_extracted'],1)
    def actual_server_fixture(self):
        # Reuse only the synthetic CSV fixture; perform the real strict parser
        # before exporting a certificate. No production GMAT is executed.
        from test_constellation_completion_audit import AuditTests
        helper=AuditTests();helper.root=self.root;folder=helper.case();audit=ca.Audit(self.root);audit.gmat_case(folder,60)
        certificate=self.root/'control/gmat_certificate.json';ae.export_gmat_cases(audit,certificate)
        descriptor=self.root/'archives/gmat.json';raw.pack(self.root,list(folder.iterdir()),self.root/'archives/gmat.tgz',descriptor,scope='synthetic actual parser output only')
        receipt=self.root/'control/gmat_verify.json';raw.verify(self.root,descriptor,output=receipt);self.refs.append({'path':receipt.relative_to(self.root).as_posix(),'sha256':raw.sha(receipt)})
        (folder/'states_1.txt').unlink();(folder/'terminal_1.txt').unlink()
        return folder,{'path':'control/gmat_certificate.json','sha256':raw.sha(certificate)}
    def test_actual_server_parse_and_exact_archive_are_explicit_scopes(self):
        folder,certificate=self.actual_server_fixture();store=ae.ArchiveEvidence(self.root,self.refs);klass=ae.storage_aware_audit_class(ca.Audit);audit=klass(self.root,archive_storage=store,server_gmat_certificate=certificate)
        value=audit.gmat_case(folder,60);self.assertEqual(value['raw_numerical_validation_location'],'server');self.assertFalse(value['local_raw_numerical_reanalysis']);self.assertFalse((folder/'states_1.txt').exists());self.assertTrue(any(not p['extracted']for p in value['returned_evidence_storage']))
    def test_no_certificate_cannot_invent_an_unperformed_PC_raw_parse(self):
        folder,certificate=self.actual_server_fixture();store=ae.ArchiveEvidence(self.root,self.refs);klass=ae.storage_aware_audit_class(ca.Audit)
        with self.assertRaises(ca.PendingEvidence):klass(self.root,archive_storage=store).gmat_case(folder,60)
    def test_server_certificate_horizon_must_meet_requested_duration(self):
        folder,certificate=self.actual_server_fixture();store=ae.ArchiveEvidence(self.root,self.refs);klass=ae.storage_aware_audit_class(ca.Audit)
        with self.assertRaisesRegex(ae.ArchiveEvidenceError,'horizon'):klass(self.root,archive_storage=store,server_gmat_certificate=certificate).gmat_case(folder,90)
    def test_no_numerical_cache_cannot_export_success_certificate(self):
        with self.assertRaises(ae.ArchiveEvidencePending):ae.export_gmat_cases(ca.Audit(self.root),self.root/'control/invalid_certificate.json')
    def test_actual_server_parse_without_returned_raw_remains_pending(self):
        folder,certificate=self.actual_server_fixture();store=ae.ArchiveEvidence(self.root,self.refs[:1]);klass=ae.storage_aware_audit_class(ca.Audit);audit=klass(self.root,archive_storage=store,server_gmat_certificate=certificate)
        audit.check('S40','actual raw transport still missing',lambda:audit.gmat_case(folder,60));self.assertEqual(audit.checks[0]['status'],'pending')
if __name__=='__main__':unittest.main()
