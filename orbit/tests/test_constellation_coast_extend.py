import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import constellation_coast_extend as model


class CoastContinuationIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name);self.folder=self.root/'first_year';self.folder.mkdir()
        self.y=[6878137.,0.,0.,0.,6000.,4500.]
        request={'mission':{'epoch_utc':'2025-01-01T00:00:00Z','duration_s':365*model.g.DAY,
                            'satellites':[{'satellite_id':'sat-A'}]},'configuration':{'area_m2':.25,'flux_sfu':150}}
        self.save('request.json',request);self.save('configuration.json',{'fixture':'only parsed-output loader is mocked'})
        (self.folder/'propagate.script').write_text('A preserved actual-script integrity fixture\n')
        self.save('execution.json',{'exit_code':0,'script_sha256':model.g.sha256(self.folder/'propagate.script')})
        self.case={'run_id':'actual-parent-run','status':'passed','epoch_utc':'2025-01-01T00:00:00Z',
                   'request_sha256':model.g.sha256(self.folder/'request.json'),
                   'configuration_sha256':model.g.sha256(self.folder/'configuration.json'),
                   'terminal_states':{'sat-A':{'elapsed_s':365*model.g.DAY,'state_gcrs_m_m_s':self.y}}}
        self.save('CASE_COMPLETED.json',self.case)
        limit=float((model.g.Time('2050-01-01T00:00:00Z',scale='utc').tai-model.g.Time('2025-01-01T00:00:00Z',scale='utc').tai).to_value('sec'))
        self.job={'root':str(self.root),'source_case':str(self.folder/'CASE_COMPLETED.json'),
                  'source_case_sha256':model.g.sha256(self.folder/'CASE_COMPLETED.json'),'source_run_id':'actual-parent-run',
                  'original_epoch_utc':'2025-01-01T00:00:00Z','censor_epoch_utc':'2050-01-01T00:00:00Z',
                  'original_limit_s':limit,'satellite_id':'sat-A','area_m2':.25,'flux_sfu':150}

    def save(self,name,value):
        (self.folder/name).write_text(json.dumps(value))

    def parsed(self):
        return {'sat-A':(np.array([0.,365*model.g.DAY]),np.array([self.y,self.y]))},{}

    def test_continuation_keeps_original_censor_not_additional25years(self):
        with patch.object(model.g,'parse_case',return_value=self.parsed()):
            mission,states,elapsed=model.continuation_input(self.job)
        self.assertAlmostEqual(elapsed+mission['duration_s'],self.job['original_limit_s'],places=3)
        self.assertAlmostEqual(elapsed,365*model.g.DAY)
        self.assertTrue(mission['epoch_utc'].startswith('2026-01-01'))
        self.assertEqual(states['sat-A'],self.y)

    def test_wrong_source_run_id_is_rejected_before_output_reuse(self):
        self.job['source_run_id']='unrelated-run'
        with self.assertRaisesRegex(ValueError,'source_run_id'):
            model.continuation_input(self.job)

    def test_wrong_original_epoch_is_rejected(self):
        self.job['original_epoch_utc']='2025-06-21T00:00:00Z'
        with self.assertRaisesRegex(ValueError,'epoch'):
            model.continuation_input(self.job)

    def test_changed_space_weather_is_rejected(self):
        self.job['flux_sfu']=100
        with self.assertRaisesRegex(ValueError,'forces'):
            model.continuation_input(self.job)

    def test_terminal_json_cannot_substitute_different_parsed_state(self):
        parsed=self.parsed();parsed[0]['sat-A'][1][-1,0]+=1.
        with patch.object(model.g,'parse_case',return_value=parsed):
            with self.assertRaisesRegex(ValueError,'actual parsed'):
                model.continuation_input(self.job)

    def test_explicitly_disabled_native_output_is_not_required_for_compression(self):
        meta={'native_dense_limit_s':0,'native_reports':{'sat-A':str(self.root/'absent.txt')}}
        with patch.object(model,'compress_native',side_effect=AssertionError('Must not request nonexistent disabled output')):
            result=model.compress_continuation_native(self.root,meta,{})
        self.assertEqual(result['status'],'not_applicable')

    def test_enabled_missing_native_output_still_uses_strict_compressor(self):
        meta={'native_dense_limit_s':model.g.DAY,'native_reports':{'sat-A':str(self.root/'absent.txt')}}
        with patch.object(model,'compress_native',side_effect=FileNotFoundError('Missing required native output')):
            with self.assertRaises(FileNotFoundError):model.compress_continuation_native(self.root,meta,{})


if __name__=='__main__':unittest.main()
