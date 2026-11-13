"""Adapter preparation tests; none is evidence of an executed Basilisk plant.

The analytic trajectory below is the explicitly labelled local comparator.
The unavailable-runtime test deliberately mocks a missing dependency.  Output
serialization uses synthetic samples in an ephemeral directory only.
"""
from copy import deepcopy
from contextlib import contextmanager
import csv
import json
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from src.dynamics import (Config,State,quat_from_rotvec,quat_log,quat_multiply,
                          quat_conjugate)
from validation.basilisk.artifacts import (export_attitude,scenario_attitude_metadata,
                                         sha,write_json)
from validation.basilisk.comparison import simulate_causal,compare_traces
from validation.basilisk.runner import read_request,execute

CASES=ROOT/'validation/basilisk/cases'
CRITERIA=ROOT/'validation/basilisk/criteria.json'


@contextmanager
def scoped_output(prefix):
    # tempfile's private 0700 directories are not writable under this managed
    # Windows profile. Use the same module-owned, UUID naming policy as the
    # existing protocol tests, with an explicit cleanup boundary check.
    base=(ROOT/'outputs/_tests').resolve()
    base.mkdir(parents=True,exist_ok=True)
    folder=base/(prefix+uuid4().hex)
    folder.mkdir()
    try:
        yield folder
    finally:
        resolved=folder.resolve()
        if not resolved.is_relative_to(base) or resolved==base:
            raise RuntimeError('Refusing test cleanup outside module outputs')
        shutil.rmtree(resolved)


def local_analytic_case():
    """Sphere with H=0: rate and attitude have independent exact solutions."""
    config=Config.from_parameters({'inertia_diagonal_kg_m2':[2.,2.,2.]})
    torque=np.array([.003,-.002,.001,-.001])
    h0=.2*torque
    w0=-(config.A@h0)/2.
    state=State(np.array([1.,0.,0.,0.]),w0,h0)
    reference=lambda t:(np.array([1.,0.,0.,0.]),np.zeros(3),np.zeros(3))
    result=simulate_causal(config,reference,0.,2.,state,.01,.1,prescribed_torque=torque)
    return config,torque,state,result


class ExternalAdapterPreparationTests(unittest.TestCase):
    def test_local_prescribed_torque_matches_analytic_momentum_and_reaction(self):
        config,torque,state,result=local_analytic_case()
        self.assertIn('not external dynamics',result['backend'])
        tr=result['trace']; t=tr['time_s']
        expected_h=state.h+t[:,None]*torque
        expected_w=state.w-t[:,None]*(config.A@torque)/2.
        np.testing.assert_allclose(tr['h'],expected_h,rtol=0,atol=2e-14)
        np.testing.assert_allclose(tr['w'],expected_w,rtol=0,atol=2e-14)
        # With H=0 the body rotation axis is constant because h0 is parallel u.
        expected_q=quat_from_rotvec(2.*state.w-(config.A@torque))
        difference=quat_log(quat_multiply(quat_conjugate(expected_q),tr['q'][-1]))
        self.assertLess(np.linalg.norm(difference),1e-11)
        total=tr['w']@config.J.T+tr['h']@config.A.T
        self.assertLess(np.max(np.linalg.norm(total,axis=1)),1e-13)

    def test_synthetic_comparator_accepts_quaternion_double_cover_not_bad_times(self):
        _,_,_,result=local_analytic_case()
        baseline=result['trace']; candidate=deepcopy(baseline)
        candidate['q']=-candidate['q']
        criteria=json.loads(CRITERIA.read_text(encoding='utf8'))['matched_causal']
        comparison=compare_traces(candidate,baseline,criteria)
        self.assertTrue(comparison['passed'])
        self.assertLess(comparison['metrics']['attitude_difference_rad'],1e-14)
        candidate['time_s']=candidate['time_s']+.01
        with self.assertRaisesRegex(ValueError,'same control sampling'):
            compare_traces(candidate,baseline,criteria)

    def test_frozen_v4_exact_observations_and_scientific_inputs_are_preserved(self):
        request,adcs,inputs,criteria,hashes=read_request(CASES/'v4_650km.json')
        directory=CASES/'v4_650km'
        frozen=json.loads((directory/'frozen_adcs_request.json').read_text(encoding='utf8'))
        replay=json.loads((directory/'frozen_selected_replay.json').read_text(encoding='utf8'))
        provenance=json.loads((directory/'provenance.json').read_text(encoding='utf8'))
        self.assertEqual(adcs['mission'],frozen['mission'])
        self.assertEqual(adcs['parameters'],frozen['parameters'])
        self.assertEqual(adcs['run_id'],frozen['run_id'])
        self.assertEqual(len(request['scenarios']),4)
        expected={item['observation_id']:item for item in replay['observations']}
        for scenario in request['scenarios']:
            original=expected[scenario['observation_id']]
            for key in ('window_id','satellite_id','start_s','end_s'):
                self.assertEqual(scenario[key],original[key])
            self.assertEqual(scenario['end_s']-scenario['start_s'],105.)
            self.assertEqual(original['duration_s'],105.)
        for name,ref in adcs['inputs'].items():
            actual=directory/ref['path']
            source=provenance['input_files'][name]
            self.assertEqual(sha(actual),source['source_sha256'])
            self.assertEqual(sha(actual),source['local_sha256'])
            self.assertEqual(sha(actual),hashes['input:'+name])
        self.assertTrue(criteria['fixed_before_external_execution'])
        self.assertEqual(len(inputs['observation_windows']),4)

    def test_synthetic_attitude_export_has_exact_schema_and_file_hash(self):
        with scoped_output('external_schema_') as folder:
            self.assertTrue(folder.is_relative_to(ROOT))
            trace={'time_s':np.array([100.,100.1]),
                   'q':np.array([[1.,0.,0.,0.],[1.,0.,0.,0.]]),
                   'w':np.array([[0.,0.,0.],[0.,0.,0.]])}
            inputs={'validation_request':'a'*64,'input:ephemeris':'b'*64}
            export_attitude(folder,trace,{'epoch_utc':'2025-06-21T00:00:00Z'},
                            'unit-synthetic',inputs,'unit-serialization-only')
            with (folder/'attitude_trace.csv').open(encoding='utf8',newline='') as f:
                rows=list(csv.reader(f))
            self.assertEqual(rows[0],['time_s','q_w','q_x','q_y','q_z',
                'omega_x_rad_s','omega_y_rad_s','omega_z_rad_s'])
            self.assertEqual(len(rows),3)
            metadata=json.loads((folder/'attitude_trace_metadata.json').read_text(encoding='utf8'))
            self.assertEqual(metadata['schema_version'],'1.0')
            self.assertEqual(metadata['quaternion_convention'],'Hamilton_wxyz_body_to_GCRS')
            self.assertEqual(metadata['angular_rate_unit'],'rad/s')
            self.assertEqual(metadata['time_unit'],'s')
            self.assertEqual(metadata['input_hashes'],inputs)
            self.assertEqual(metadata['file_hashes']['attitude_trace.csv'],sha(folder/'attitude_trace.csv'))
            self.assertFalse(metadata['continuous_operation_validated'])
            self.assertFalse((folder/'result.json').exists())

    def test_attitude_entry_metadata_distinguishes_tracking_and_prescribed_states(self):
        # These are metadata-only checks; none executes the external plant.
        q=quat_from_rotvec([.2,-.1,.3])
        state=State(q,np.array([.01,-.02,.03]),np.array([.001,-.002,.003,-.004]))
        expected={'quaternion_wxyz':q.tolist(),
                  'body_rate_rad_s':state.w.tolist(),
                  'absolute_wheel_momentum_nms':state.h.tolist()}
        cases={
            'tracking':('acquired','reference'),
            'transition':('source','destination'),
            'static':('initial','closed'),
            'coast':('initial','free'),
            'constant_torque':('prescribed','torque'),
        }
        for kind,required_terms in cases.items():
            with self.subTest(scenario_type=kind):
                scenario={'type':kind,'window_id':'destination-window',
                          'source_window_id':'source-window'}
                metadata=scenario_attitude_metadata(scenario,state)
                self.assertEqual(metadata['scenario_type'],kind)
                self.assertEqual(metadata['initial_state'],expected)
                entry=metadata['entry_assumption'].lower()
                for term in required_terms:
                    self.assertIn(term,entry)
                if kind in ('coast','static','constant_torque'):
                    self.assertNotIn('pre-acquired',entry)
                if kind=='transition':
                    self.assertIn('source-window',entry)
                    self.assertIn('destination-window',entry)
                self.assertIsInstance(metadata['limitations'],list)
                self.assertTrue(metadata['limitations'])
                self.assertTrue(all(isinstance(item,str) and item
                                    for item in metadata['limitations']))

    def test_attitude_metadata_preserves_numeric_csv_and_declares_body_rate_frame(self):
        with scoped_output('external_metadata_') as folder:
            q=quat_from_rotvec([.2,-.1,.3])
            state=State(q,np.array([.01,-.02,.03]),np.array([.001,-.002,.003,-.004]))
            trace={'time_s':np.array([4.5,4.6]),
                   'q':np.array([state.q,-state.q]),
                   'w':np.array([state.w,[-.02,.04,.01]]),
                   'h':np.array([state.h,state.h])}
            mission={'epoch_utc':'2026-11-13T00:00:00Z'}
            inputs={'validation_request':'c'*64}
            export_attitude(folder,trace,mission,'unit-synthetic',inputs)
            original_csv=(folder/'attitude_trace.csv').read_bytes()
            default=json.loads((folder/'attitude_trace_metadata.json').read_text(encoding='utf8'))
            self.assertNotIn('pre-acquired',default['entry_assumption'].lower())
            self.assertIsInstance(default['limitations'],list)
            self.assertTrue(default['limitations'])
            details=scenario_attitude_metadata({'type':'coast'},state)
            export_attitude(folder,trace,mission,'unit-synthetic',inputs,**details)
            self.assertEqual((folder/'attitude_trace.csv').read_bytes(),original_csv)
            metadata=json.loads((folder/'attitude_trace_metadata.json').read_text(encoding='utf8'))
            self.assertEqual(metadata['angular_rate_frame'],'body')
            self.assertEqual(metadata['angular_rate_reference_frame'],'GCRS')
            self.assertEqual(metadata['angular_rate_definition'],
                'omega_BN_B: angular velocity of body relative to GCRS, expressed in body coordinates')
            self.assertEqual(metadata['initial_state'],details['initial_state'])
            self.assertEqual(metadata['entry_assumption'],details['entry_assumption'])
            self.assertEqual(metadata['limitations'],details['limitations'])
            self.assertEqual(metadata['file_hashes']['attitude_trace.csv'],sha(folder/'attitude_trace.csv'))
            self.assertFalse(metadata['continuous_operation_validated'])
            with (folder/'attitude_trace.csv').open(encoding='utf8',newline='') as stream:
                rows=list(csv.DictReader(stream))
            # Nonzero body-frame rates and the signed Hamilton quaternion pass
            # through exactly, with no inertial-frame conversion or sign flip.
            for row,expected_q,expected_w in zip(rows,trace['q'],trace['w']):
                np.testing.assert_array_equal([float(row['q_'+axis]) for axis in 'wxyz'],expected_q)
                np.testing.assert_array_equal([float(row['omega_'+axis+'_rad_s']) for axis in 'xyz'],expected_w)

    def test_mock_missing_runtime_stays_blocked_without_external_trace_or_handoff(self):
        with scoped_output('external_blocked_') as folder:
            self.assertTrue(folder.is_relative_to(ROOT))
            request={'validation_schema_version':'1.0','module':'adcs',
                'run_id':'unit_mock_missing_runtime','case_id':'unit_blocked',
                'adcs_request':str(CASES/'original_500km/adcs_request.json'),
                'criteria':str(CRITERIA),'settings':{'plant_step_s':.01,'control_step_s':.1},
                'scenarios':[{'type':'coast','case_id':'unit_coast_only',
                              'start_s':0.,'end_s':.2}]}
            path=folder/'request.json'; write_json(path,request)
            with (patch('validation.basilisk.runner.runtime_metadata',
                       side_effect=ImportError('mock missing dependency; unit status test only')),
                 patch('validation.basilisk.runner.run_plant') as plant,
                 patch('validation.basilisk.runner.export_attitude') as handoff):
                summary=execute(path,folder/'output')
            plant.assert_not_called(); handoff.assert_not_called()
            self.assertEqual(summary['status'],'blocked')
            self.assertFalse(summary['external_runtime_executed'])
            self.assertEqual(summary['metrics']['externally_executed'],0)
            self.assertEqual(summary['scenarios'][0]['status'],'blocked')
            self.assertIsNone(summary['scenarios'][0]['external_metrics'])
            self.assertEqual(list((folder/'output').rglob('attitude_trace*.csv')),[])
            self.assertEqual(list((folder/'output').rglob('basilisk_*.csv')),[])
            # A summary cannot truthfully embed its own final file hash. Only
            # completed, separate artifacts belong in the checksum manifest.
            self.assertNotIn('validation_summary.json',summary['artifacts'])
            saved=json.loads((folder/'output/validation_summary.json').read_text(encoding='utf8'))
            self.assertEqual(saved['artifacts'],summary['artifacts'])
            self.assertTrue(summary['artifacts'])
            output=(folder/'output').resolve()
            for relative,record in summary['artifacts'].items():
                with self.subTest(artifact=relative):
                    artifact=(output/relative).resolve()
                    self.assertTrue(artifact.is_relative_to(output))
                    self.assertTrue(artifact.is_file())
                    self.assertEqual(record['sha256'],sha(artifact))
                    self.assertEqual(record['bytes'],artifact.stat().st_size)


if __name__=='__main__':
    unittest.main()
