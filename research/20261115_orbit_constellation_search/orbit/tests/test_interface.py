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
