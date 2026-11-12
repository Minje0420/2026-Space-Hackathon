from pathlib import Path
import json
import shutil
import subprocess
import sys
import unittest
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import load_json
from _interface.validation import canonical_hash, file_hash
from _interface.errors import InterfaceError

class InterfaceSmokeTests(unittest.TestCase):
    def test_example_requests(self):
        for path in (ROOT/'examples').glob('request*.json'):
            load_inputs(load_json(path),path)

    def test_version_mismatch(self):
        path=ROOT/'examples/request.json'
        request=load_json(path)
        request['schema_version']='99.0.0'
        with self.assertRaises(InterfaceError):
            load_inputs(request,path)

    def test_input_hash_mission_and_run_mismatch(self):
        path=ROOT/'examples/model_cases/eval_strong.json'
        for field,value,code in (("sha256","0"*64,"INPUT_HASH_MISMATCH"),
                                 ("mission_sha256","0"*64,"MISSION_MISMATCH"),
                                 ("source_run_id","another-run","RUN_MISMATCH")):
            with self.subTest(field=field):
                request=load_json(path)
                request['inputs']['enhancement_grid'][field]=value
                with self.assertRaises(InterfaceError) as caught:
                    load_inputs(request,path)
                self.assertEqual(code,caught.exception.code)

    def test_model_execution_manifest_and_hashes(self):
        base=(ROOT/'outputs'/'_tests').resolve()
        target=base/uuid4().hex
        try:
            path=ROOT/'examples/model_cases/eval_strong.json'
            process=subprocess.run([sys.executable,'-X','utf8',str(ROOT/'run.py'),'--mode','model',
                '--input',str(path),'--output',str(target)],capture_output=True,text=True,encoding='utf-8',timeout=60)
            self.assertEqual(0,process.returncode,process.stderr)
            result=load_json(target/'result.json')
            request=load_json(path)
            self.assertEqual('implemented',result['implementation_status'])
            self.assertEqual('passed',result['validation']['interface'])
            self.assertEqual('not_assessed',result['validation']['science'])
            self.assertEqual(request['run_id'],result['run_id'])
            self.assertEqual(canonical_hash(request['mission']),result['mission_sha256'])
            self.assertEqual(canonical_hash(request['parameters']),result['parameters_sha256'])
            for ref in result['artifacts'].values():
                self.assertEqual(file_hash(target/ref['path']),ref['sha256'])
            summary=load_json(target/'detection_summary.json')
            self.assertEqual(1,summary['candidate_count'])
            self.assertEqual(1,summary['metrics']['iou'])
        finally:
            resolved=target.resolve()
            if not resolved.is_relative_to(base) or resolved==base:
                raise RuntimeError('Refusing cleanup outside module test outputs')
            if resolved.exists():
                shutil.rmtree(resolved)

    def test_fixture_execution(self):
        base=(ROOT/'outputs'/'_tests').resolve()
        if not base.is_relative_to(ROOT.resolve()):
            raise RuntimeError('Test output must remain inside the module')
        target=base/uuid4().hex
        try:
            process=subprocess.run([sys.executable,'-X','utf8',str(ROOT/'run.py'),'--mode','fixture','--output',str(target)],
                capture_output=True,text=True,encoding='utf-8',timeout=60)
            self.assertEqual(0,process.returncode,process.stderr)
            result=load_json(target/'result.json')
            self.assertEqual('fixture',result['mode'])
            self.assertEqual('not_assessed',result['validation']['science'])
        finally:
            resolved=target.resolve()
            if not resolved.is_relative_to(base) or resolved==base:
                raise RuntimeError('Refusing cleanup outside module test outputs')
            if resolved.exists():
                shutil.rmtree(resolved)

if __name__=='__main__':
    unittest.main()
