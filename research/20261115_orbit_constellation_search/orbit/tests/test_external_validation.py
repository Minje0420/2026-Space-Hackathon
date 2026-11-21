"""Failure-path and provenance tests; no simulated output counts as GMAT science validation."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import shutil
from uuid import uuid4
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from validation.gmat.parser import parse_report,ReportTrajectory
from validation.gmat.runner import discover_executable,run_gmat,ExternalUnavailable,ExternalFailed
from validation.gmat.io import reference,write_json,digest,artifacts
from validation.gmat.generator import generate_script
from validation.gmat.physics import tai_mod_julian
from _interface.validation import load_json

COLS=['Sat.ElapsedSecs']+[f'Sat.EarthGCRS.{s}' for s in ['X','Y','Z','VX','VY','VZ']]


class ExternalValidationTests(unittest.TestCase):
    def setUp(self):
        base=ROOT/'outputs'/'_tests';base.mkdir(parents=True,exist_ok=True)
        self.directory=(base/('gmat_'+uuid4().hex)).resolve()
        if not self.directory.is_relative_to(ROOT.resolve()):raise RuntimeError('Unsafe test path')
        self.directory.mkdir()
        self.addCleanup(shutil.rmtree,self.directory)

    def report(self,body='0 6878 0 0 0 7.6 0\n5 6877 38 0 -0.04 7.6 0\n'):
        p=self.directory/'states.txt';p.write_text(' '.join(COLS)+'\n'+body,encoding='utf-8');return p

    def parse(self,path,**kwargs):
        return parse_report(path,columns=COLS,duration_s=5,sample_step_s=5,**kwargs)

    def test_missing_executable_is_blocked(self):
        with self.assertRaises(ExternalUnavailable):
            discover_executable({'executable':'nonexistent/GmatConsole.exe'},self.directory/'request.json')

    def test_external_nonzero_preserves_exit_and_logs(self):
        exe=self.directory/'GmatConsole.exe';exe.write_bytes(b'fake test stub')
        (self.directory/'gmat_startup_file.txt').write_text('# test')
        script=self.directory/'test.script';script.write_text('test')
        process=subprocess.CompletedProcess([],7,b'bad script',b'failure')
        with patch('validation.gmat.runner.subprocess.run',return_value=process):
            with self.assertRaises(ExternalFailed):run_gmat(exe,script,self.directory/'logs')
        evidence=json.loads((self.directory/'logs'/'execution.json').read_text())
        self.assertEqual(7,evidence['exit_code'])
        self.assertEqual(b'bad script',(self.directory/'logs'/'stdout.log').read_bytes())

    def test_missing_output(self):
        with self.assertRaises(FileNotFoundError):self.parse(self.directory/'absent.txt')

    def test_corrupt_ragged_output(self):
        with self.assertRaises(ValueError):self.parse(self.report('0 6878 0 0 0 7.6 0\n5 3 0\n'))

    def test_frame_mismatch(self):
        p=self.report();p.write_text(p.read_text().replace('EarthGCRS','EarthMJ2000Eq'))
        with self.assertRaises(ValueError):self.parse(p)
        with self.assertRaises(ValueError):self.parse(self.report(),frame='TEME')

    def test_unit_mismatch(self):
        with self.assertRaises(ValueError):self.parse(self.report(),units='m,m/s')
        with self.assertRaises(ValueError):self.parse(self.report('0 6878000 0 0 0 7600 0\n5 6877000 38000 0 -40 7600 0\n'))

    def test_missing_duplicate_nonfinite_times(self):
        for body in ['0 6878 0 0 0 7.6 0\n','0 6878 0 0 0 7.6 0\n0 6878 0 0 0 7.6 0\n',
                     '0 6878 0 0 0 7.6 0\n5 nan 0 0 0 7.6 0\n']:
            with self.subTest(body=body),self.assertRaises(ValueError):self.parse(self.report(body))

    def test_exact_repeated_header_and_actual_times(self):
        body='0 6878 0 0 0 7.6 0\n'+' '.join(COLS)+'\n5.0000001 6877 38 0 -0.04 7.6 0\n'
        times,y=self.parse(self.report(body))
        self.assertEqual(5.0000001,times[1]);self.assertEqual(6878000,y[0,0])
        trajectory=ReportTrajectory({'Sat':(times,y)})
        with self.assertRaises(ValueError):trajectory.state('Sat',6)

    def test_actual_adaptive_report_grid_is_retained(self):
        body=('0 6878 0 0 0 7.6 0\n'
              '1.25 6877.9 9.5 0 -0.01 7.6 0\n'
              '3.2 6877.5 24.32 0 -0.03 7.6 0\n'
              '5.0000001 6877 38 0 -0.04 7.6 0\n')
        path=self.report(body)
        times,states=self.parse(path,uniform_grid=False)
        self.assertEqual([0.,1.25,3.2,5.0000001],times.tolist())
        self.assertEqual(4,len(states))
        with self.assertRaises(ValueError):self.parse(path)

    def test_adaptive_report_missing_sample_exceeds_maximum_gap(self):
        path=self.report('0 6878 0 0 0 7.6 0\n5 6877 38 0 -0.04 7.6 0\n')
        with self.assertRaisesRegex(ValueError,'gap'):
            parse_report(path,columns=COLS,duration_s=5,sample_step_s=2.5,uniform_grid=False)

    def test_input_hash_cannot_be_skipped(self):
        p=self.directory/'input.json';p.write_text('{}')
        for ref in [{'path':p.name},{'path':p.name,'sha256':'0'*64}]:
            with self.assertRaises(ValueError):reference(self.directory/'case.json',ref)

    def test_reference_source_run_id_matches_referenced_request(self):
        base=ROOT/'examples/external_validation/01_two_body.json'
        case=load_json(base);ref=deepcopy(case['request'])
        original=reference(base,ref);producer=load_json(original)['run_id']
        self.assertNotEqual(case['run_id'],producer)
        ref['source_run_id']=producer
        self.assertEqual(original,reference(base,ref))
        for incorrect in ['WRONG-RUN',case['run_id']]:
            with self.subTest(source_run_id=incorrect),self.assertRaisesRegex(ValueError,'source_run_id mismatch'):
                reference(base,dict(ref,source_run_id=incorrect))

    def test_reference_rejects_invalid_source_run_id_types(self):
        base=ROOT/'examples/external_validation/01_two_body.json'
        ref=load_json(base)['request']
        for invalid in [None,'','   ',123,True,[],{}]:
            with self.subTest(source_run_id=invalid),self.assertRaisesRegex(ValueError,'source_run_id must'):
                reference(base,dict(ref,source_run_id=invalid))

    def test_reference_source_run_id_requires_target_run_id(self):
        target=self.directory/'target.json'
        for value in [{}, {'run_id':None}, {'run_id':''}, {'run_id':'  '}, {'run_id':123}, []]:
            write_json(target,value)
            ref={'path':target.name,'sha256':digest(target),'source_run_id':'claimed-run'}
            with self.subTest(target=value),self.assertRaisesRegex(ValueError,'target JSON.*run_id'):
                reference(self.directory/'case.json',ref)

    def test_reference_source_run_id_rejects_runless_criteria(self):
        base=ROOT/'examples/external_validation/01_two_body.json'
        case=load_json(base);ref=dict(case['criteria'],source_run_id=case['run_id'])
        with self.assertRaisesRegex(ValueError,'target JSON.*run_id'):
            reference(base,ref)

    def test_relative_references_and_all_case_sdk_validation(self):
        from _interface.runtime import load_inputs
        from _interface.validation import canonical_hash,contract_hash
        for p in (ROOT/'examples'/'external_validation').glob('[0-9][0-9]_*.json'):
            if p.stem.endswith('_model'):continue
            case=load_json(p);model=reference(p,case['request']);criteria=reference(p,case['criteria'])
            req=load_json(model);load_inputs(req,model)
            self.assertEqual(contract_hash(),case['expected']['contract_sha256'])
            self.assertEqual(canonical_hash(req['mission']),case['expected']['mission_sha256'])
            self.assertEqual('1.0',load_json(criteria)['validation_schema_version'])

    def test_generator_excludes_unmatched_forces_and_pins_axes(self):
        req=load_json(ROOT/'examples/external_validation/02_j2_probe_model.json')
        req=deepcopy(req);req['mission']['duration_s']=60
        meta=generate_script(req,self.directory/'generated',max_step_s=5,report_step_s=5)
        script=Path(meta['script_path']).read_text()
        for text in ['.Axes = ICRF','.DateFormat = TAIModJulian','Drag = None','SRP = Off',
                     'RelativisticCorrection = Off','Degree = 2','Order = 0','PointMasses = {}']:
            self.assertIn(text,script)
        self.assertFalse(meta['conventions']['j2_axis_models_identical'])

    def test_tai_mapping_crosses_leap_second_in_si_seconds(self):
        from decimal import Decimal
        a=Decimal(tai_mod_julian('2016-12-31T23:59:59Z'))
        b=Decimal(tai_mod_julian('2017-01-01T00:00:00Z'))
        self.assertAlmostEqual(2.,float((b-a)*86400),places=7)

    def stub_executable(self):
        exe=self.directory/'GmatConsole.exe';exe.write_bytes(b'failure-path unit-test stub, never executed')
        (self.directory/'gmat_startup_file.txt').write_text('# unit-test startup',encoding='utf-8')
        script=self.directory/'failure_path.script';script.write_text('# unit-test script',encoding='utf-8')
        return exe,script

    def test_timeout_is_failed_and_keeps_partial_logs(self):
        exe,script=self.stub_executable()
        error=subprocess.TimeoutExpired([str(exe)],1,output=b'partial output',stderr=b'partial stderr')
        with patch('validation.gmat.runner.subprocess.run',side_effect=error):
            with self.assertRaises(ExternalFailed):run_gmat(exe,script,self.directory/'timeout',timeout_s=1)
        record=load_json(self.directory/'timeout'/'execution.json')
        self.assertTrue(record['timed_out']);self.assertIsNone(record['exit_code'])
        self.assertEqual(b'partial output',(self.directory/'timeout'/'stdout.log').read_bytes())
        self.assertEqual(b'partial stderr',(self.directory/'timeout'/'stderr.log').read_bytes())

    def test_zero_exit_script_failure_is_not_success(self):
        exe,script=self.stub_executable()
        process=subprocess.CompletedProcess([],0,b'*** ERROR interpreting script',b'')
        with patch('validation.gmat.runner.subprocess.run',return_value=process):
            with self.assertRaises(ExternalFailed):run_gmat(exe,script,self.directory/'zero_exit_error')
        self.assertEqual(0,load_json(self.directory/'zero_exit_error'/'execution.json')['exit_code'])

    def test_launch_error_is_blocked_and_preserves_os_error(self):
        exe,script=self.stub_executable()
        with patch('validation.gmat.runner.subprocess.run',side_effect=PermissionError('unit-test access denied')):
            with self.assertRaises(ExternalUnavailable):run_gmat(exe,script,self.directory/'denied')
        record=load_json(self.directory/'denied'/'execution.json')
        self.assertIn('unit-test access denied',record['launch_error'])
        self.assertIsNone(record['exit_code'])

    def test_missing_startup_is_blocked_before_subprocess(self):
        exe,script=self.stub_executable()
        (self.directory/'gmat_startup_file.txt').unlink()
        with patch('validation.gmat.runner.subprocess.run') as run:
            with self.assertRaises(ExternalUnavailable):run_gmat(exe,script,self.directory/'no_startup')
        run.assert_not_called()

    def test_timestamp_shift_beyond_criteria_is_rejected(self):
        for body in ['0 6878 0 0 0 7.6 0\n5.00002 6877 38 0 -0.04 7.6 0\n',
                     '0.00002 6878 0 0 0 7.6 0\n5 6877 38 0 -0.04 7.6 0\n']:
            with self.subTest(body=body),self.assertRaises(ValueError):self.parse(self.report(body))

    def case_for_execute(self):
        source=ROOT/'examples/external_validation/01_two_body.json'
        case=deepcopy(load_json(source))
        # Keep correct hashes while making references relative to this request.
        for key in ['request','criteria']:
            original=reference(source,case[key]);local=self.directory/original.name
            shutil.copyfile(original,local);case[key]['path']=local.name
        case['gmat']['executable']='absent/GmatConsole.exe'
        path=self.directory/'external_case.json';write_json(path,case)
        return path,case

    def assert_artifact_integrity(self,output,summary):
        self.assertGreater(len(summary['artifacts']),0)
        seen=set()
        for artifact in summary['artifacts']:
            path=Path(artifact['path'])
            self.assertFalse(path.is_absolute());self.assertNotIn('..',path.parts)
            self.assertNotIn(path.as_posix(),seen);seen.add(path.as_posix())
            self.assertEqual(digest(output/path),artifact['sha256'])
        self.assertNotIn('validation_summary.json',seen)

    def test_cli_missing_executable_writes_complete_blocked_summary(self):
        from validate_external import execute
        path,case=self.case_for_execute();output=self.directory/'blocked'
        with patch('validate_external.run_gmat') as run:
            summary=execute(path,output)
        run.assert_not_called()
        for key in ['validation_schema_version','module','run_id','case_id','status','tool_versions',
                    'input_hashes','criteria','metrics','artifacts','limitations']:
            self.assertIn(key,summary)
        self.assertEqual('blocked',summary['status']);self.assertEqual(case['run_id'],summary['run_id'])
        self.assertEqual(case['case_id'],summary['case_id']);self.assertEqual('orbit',summary['module'])
        self.assertTrue(summary['protected_source_unchanged'])
        self.assertFalse(summary['metrics'].get('external_execution',False))
        self.assertEqual(digest(path),summary['input_hashes']['external_request_sha256'])
        self.assertEqual(summary,load_json(output/'validation_summary.json'))
        self.assert_artifact_integrity(output,summary)

    def test_cli_provenance_mismatch_fails_before_external_launch(self):
        from validate_external import execute
        for field in ['mission_sha256','parameters_sha256','contract_sha256','model_run_id','schema_version']:
            with self.subTest(field=field):
                path,case=self.case_for_execute();case['expected'][field]='incorrect provenance'
                write_json(path,case);output=self.directory/('mismatch_'+field)
                with patch('validate_external.discover_executable') as discover:
                    summary=execute(path,output)
                discover.assert_not_called();self.assertEqual('failed',summary['status'])
                self.assertIn('provenance mismatch',summary['error'])
                self.assertFalse(summary['metrics'].get('external_execution',False))
                self.assert_artifact_integrity(output,summary)

    def test_cli_corrupt_input_hash_fails_before_external_launch(self):
        from validate_external import execute
        path,case=self.case_for_execute();case['request']['sha256']='0'*64;write_json(path,case)
        with patch('validate_external.discover_executable') as discover:
            summary=execute(path,self.directory/'bad_hash')
        discover.assert_not_called();self.assertEqual('failed',summary['status'])
        self.assertIn('SHA256',summary['error'])

    def test_cli_bad_source_run_id_fails_before_external_launch(self):
        from validate_external import execute
        for key in ['request','criteria']:
            with self.subTest(reference=key):
                path,case=self.case_for_execute()
                case[key]['source_run_id']='WRONG-RUN';write_json(path,case)
                with patch('validate_external.discover_executable') as discover,patch('validate_external.run_gmat') as run:
                    summary=execute(path,self.directory/('bad_source_'+key))
                discover.assert_not_called();run.assert_not_called()
                self.assertEqual('failed',summary['status'])
                self.assertIn('source_run_id',summary['error'])
                self.assertFalse(summary['external_execution']['attempted'])
                self.assertEqual(0,summary['external_execution']['completed_runs'])
                self.assert_artifact_integrity(self.directory/('bad_source_'+key),summary)

    def test_cli_matching_source_run_id_preserves_distinct_case_run(self):
        from validate_external import execute
        path,case=self.case_for_execute()
        producer=load_json(path.parent/case['request']['path'])['run_id']
        self.assertNotEqual(case['run_id'],producer)
        case['request']['source_run_id']=producer;write_json(path,case)
        with patch('validate_external.run_gmat') as run:
            summary=execute(path,self.directory/'matching_source')
        run.assert_not_called()
        # The deliberately absent executable is reached after valid lineage.
        self.assertEqual('blocked',summary['status'])
        self.assertEqual(case['run_id'],summary['run_id'])
        self.assertEqual(producer,summary['input_hashes']['model_run_id'])
        self.assertIn('executable missing',summary['error'])

    def test_cli_never_reuses_output_even_when_empty(self):
        from validate_external import execute
        path,case=self.case_for_execute();output=self.directory/'existing';output.mkdir()
        with patch('validate_external.discover_executable') as discover:
            with self.assertRaises(FileExistsError):execute(path,output)
        discover.assert_not_called();self.assertEqual([],list(output.iterdir()))


if __name__=='__main__':unittest.main()
