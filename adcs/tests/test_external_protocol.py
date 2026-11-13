"""Exercise external-runner preparation and failure reporting without Basilisk.

Frozen trace comparisons and deliberate perturbations test the comparison
machinery only; this module never claims an external dynamics execution.
"""
from contextlib import contextmanager
from copy import deepcopy
import json
import io
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.dynamics import Config, quat_from_rotvec, quat_multiply
from validation.basilisk.artifacts import read_trace, sha, write_json, write_trace
from validation.basilisk.comparison import compare_traces
from validation.basilisk.runner import read_request
from validation.basilisk.runner import execute
from validate_external import main as external_cli_main

CASES = ROOT / 'validation/basilisk/cases'
CRITERIA = ROOT / 'validation/basilisk/criteria.json'


@contextmanager
def module_owned_output(prefix):
    base = (ROOT / 'outputs/_tests').resolve()
    base.mkdir(parents=True, exist_ok=True)
    output = base / (prefix + uuid4().hex)
    output.mkdir()
    try:
        yield output
    finally:
        resolved = output.resolve()
        if not resolved.is_relative_to(base) or resolved == base:
            raise RuntimeError('Refusing cleanup outside ADCS test outputs')
        shutil.rmtree(resolved)


def synthetic_trace():
    return {'time_s': np.array([12., 12.1, 12.2]),
        'q': np.array([[1., 0., 0., 0.], [1., 0., 0., 0.], [1., 0., 0., 0.]]),
        'w': np.array([[.01, .02, .03], [.02, .03, .04], [.03, .04, .05]]),
        'h': np.array([[.001, .002, .003, .004], [.002, .003, .004, .005], [.003, .004, .005, .006]]),
        'u': np.array([[.001, -.001, .002, -.002]] * 3),
        'attitude_error_rad': np.array([0., 0., 0.]),
        'saturated': np.array([False, True, False])}


class ExternalProtocolPreparationTests(unittest.TestCase):
    def test_empty_scenarios_and_unsafe_or_duplicate_ids_are_rejected_before_input_execution(self):
        template = {'validation_schema_version': '1.0', 'module': 'adcs',
            'run_id': 'unit_protocol', 'case_id': 'unit_protocol',
            'adcs_request': 'deliberately_missing.json', 'criteria': str(CRITERIA),
            'settings': {'plant_step_s': .01, 'control_step_s': .1}}
        with module_owned_output('external_invalid_request_') as output:
            for scenarios, expected in (([], 'At least one'),
                    ([{'case_id': 'same'}, {'case_id': 'same'}], 'Duplicate'),
                    ([{'case_id': 'Same'}, {'case_id': 'same'}], 'Duplicate'),
                    ([{'case_id': '.'}], 'Unsafe'),
                    ([{'case_id': '..'}], 'Unsafe')):
                with self.subTest(scenarios=scenarios):
                    request = dict(template, scenarios=scenarios)
                    path = output / 'request.json'
                    write_json(path, request)
                    with (patch('validation.basilisk.runner.load_inputs') as inputs,
                          patch('validation.basilisk.runner.run_plant') as plant):
                        with self.assertRaisesRegex(ValueError, expected):
                            read_request(path)
                    inputs.assert_not_called()
                    plant.assert_not_called()

    def test_readonly_interface_output_is_rejected_before_any_directory_creation(self):
        # Even if the guard regresses, mocking mkdir/write_text prevents any
        # actual write to the forbidden interface tree during this unit test.
        forbidden = ROOT / '_interface' / ('forbidden_unit_' + uuid4().hex)
        self.assertFalse(forbidden.exists())
        with (patch.object(Path, 'mkdir', side_effect=AssertionError('Forbidden mkdir attempted')) as mkdir,
              patch.object(Path, 'write_text', side_effect=AssertionError('Forbidden write attempted')) as write,
              patch('validation.basilisk.runner.read_request') as load):
            with self.assertRaisesRegex(ValueError, 'read-only _interface'):
                execute(CASES / 'basic_suite.json', forbidden)
            load.assert_not_called()
            mkdir.assert_not_called()
            write.assert_not_called()
        argv = ['validate_external.py', '--input', str(CASES / 'basic_suite.json'),
                '--output', str(forbidden)]
        stderr = io.StringIO()
        with (patch('sys.argv', argv), patch('sys.stderr', stderr),
              patch('validate_external.subprocess.run', return_value=SimpleNamespace(returncode=1)),
              patch.object(Path, 'mkdir', side_effect=AssertionError('Forbidden mkdir attempted')) as mkdir,
              patch.object(Path, 'write_text', side_effect=AssertionError('Forbidden write attempted')) as write):
            status = external_cli_main()
            mkdir.assert_not_called()
            write.assert_not_called()
        self.assertEqual(status, 1)
        failure = json.loads(stderr.getvalue())
        self.assertEqual(failure['status'], 'failed')
        self.assertFalse(failure['external_runtime_executed'])
        self.assertTrue(any('read-only _interface' in item for item in failure['limitations']))
        self.assertFalse(forbidden.exists())

    def test_malformed_json_cli_returns_failed_summary_in_new_adcs_output(self):
        with module_owned_output('external_malformed_cli_') as output:
            path = output / 'malformed_request.json'
            path.write_text('{"module": "adcs", "scenarios": [', encoding='utf8')
            destination = output / 'new_validation_output'
            self.assertFalse(destination.exists())
            command = [sys.executable, '-B', '-X', 'utf8', str(ROOT / 'validate_external.py'),
                       '--input', str(path), '--output', str(destination)]
            completed = subprocess.run(command, cwd=ROOT, capture_output=True,
                                       text=True, encoding='utf8', timeout=45)
            self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
            summary = json.loads((destination / 'validation_summary.json').read_text(encoding='utf8'))
            self.assertEqual(summary['validation_schema_version'], '1.0')
            self.assertEqual(summary['module'], 'adcs')
            self.assertEqual(summary['status'], 'failed')
            self.assertFalse(summary['external_runtime_executed'])
            self.assertTrue(any('JSON' in str(item) for item in summary['limitations']))
            self.assertFalse((destination / 'result.json').exists())
            self.assertEqual(list(destination.rglob('basilisk_*.csv')), [])
            self.assertEqual(list(destination.rglob('attitude_trace*.csv')), [])

    def test_read_trace_accepts_frozen_and_raw_writer_formats_with_physical_speed(self):
        config = Config.from_parameters(json.loads(
            (CASES / 'v4_650km/adcs_request.json').read_text(encoding='utf8'))['parameters'])
        frozen_path = CASES / 'v4_650km/frozen_observation_001_trace.csv'
        frozen = read_trace(frozen_path, config)
        self.assertEqual(frozen['q'].shape, (1051, 4))
        self.assertEqual(frozen['w'].shape, (1051, 3))
        self.assertEqual(frozen['h'].shape, (1051, 4))
        self.assertEqual(frozen['u'].shape, (1051, 4))
        self.assertEqual(frozen['time_s'][0], 6941.592197151401)
        self.assertEqual(frozen['time_s'][-1], 7046.592197151401)
        np.testing.assert_array_equal(frozen['h'][0], np.zeros(4))
        self.assertGreater(np.linalg.norm(frozen['u'][0]), 1e-4)
        np.testing.assert_allclose(frozen['wheel_speed_rad_s'],
            frozen['h'] / config.Js - frozen['w'] @ config.A, rtol=0, atol=1e-14)
        # At acquisition h=0 while the body rotates: physical relative speed
        # is nonzero, so simply returning h/Js would fail this assertion.
        self.assertGreater(np.linalg.norm(frozen['wheel_speed_rad_s'][0]), .005)
        with module_owned_output('external_trace_formats_') as output:
            original = synthetic_trace()
            path = output / 'raw.csv'
            write_trace(path, original)
            loaded = read_trace(path, config)
            for key, expected in original.items():
                with self.subTest(field=key):
                    np.testing.assert_array_equal(loaded[key], expected)
            np.testing.assert_allclose(loaded['wheel_speed_rad_s'],
                original['h'] / config.Js - original['w'] @ config.A, rtol=0, atol=1e-14)
            # Re-serializing a complete frozen trace also retains its state.
            write_trace(path, frozen)
            again = read_trace(path, config)
            for key in ('time_s', 'q', 'w', 'h', 'u', 'wheel_speed_rad_s'):
                np.testing.assert_array_equal(again[key], frozen[key])

    def test_read_trace_rejects_nonfinite_and_nonincreasing_samples(self):
        with module_owned_output('external_bad_trace_') as output:
            path = output / 'trace.csv'
            for key, value in (('time_s', np.nan), ('q', np.inf),
                               ('w', -np.inf), ('h', np.nan), ('u', np.inf)):
                with self.subTest(field=key, value=value):
                    trace = synthetic_trace()
                    if key == 'time_s':
                        trace[key][1] = value
                    else:
                        trace[key][1, 0] = value
                    write_trace(path, trace)
                    with self.assertRaisesRegex(ValueError, 'Nonfinite'):
                        read_trace(path)
            for times in ([12., 11.9, 12.2], [12., 12., 12.2]):
                with self.subTest(times=times):
                    trace = synthetic_trace()
                    trace['time_s'] = np.array(times)
                    write_trace(path, trace)
                    with self.assertRaisesRegex(ValueError, 'increase strictly'):
                        read_trace(path)

    def test_frozen_comparison_detects_each_deliberate_above_tolerance_change(self):
        path = CASES / 'v4_650km/frozen_observation_001_trace.csv'
        original_hash = sha(path)
        config = Config.from_parameters(json.loads(
            (CASES / 'v4_650km/adcs_request.json').read_text(encoding='utf8'))['parameters'])
        baseline = read_trace(path, config)
        criteria = json.loads(CRITERIA.read_text(encoding='utf8'))['matched_causal']
        self.assertTrue(compare_traces(baseline, baseline, criteria)['passed'])
        checks = [('q', 'attitude_difference_rad'),
                  ('w', 'body_rate_difference_rad_s'),
                  ('h', 'wheel_momentum_difference_nms'),
                  ('u', 'wheel_torque_difference_nm'),
                  ('wheel_speed_rad_s', 'relative_wheel_speed_difference_rad_s')]
        middle = len(baseline['time_s']) // 2
        for field, metric in checks:
            with self.subTest(field=field, metric=metric):
                changed = deepcopy(baseline)
                perturbation = 2. * criteria[metric]
                if field == 'q':
                    changed['q'][middle] = quat_multiply(changed['q'][middle],
                        quat_from_rotvec([perturbation, 0., 0.]))
                else:
                    changed[field][middle, 0] += perturbation
                comparison = compare_traces(changed, baseline, criteria)
                self.assertFalse(comparison['passed'])
                self.assertFalse(comparison['checks'][metric])
                self.assertAlmostEqual(comparison['metrics'][metric], perturbation, delta=1e-12)
                for other, passed in comparison['checks'].items():
                    if other != metric:
                        self.assertTrue(passed, other)
        self.assertEqual(sha(path), original_hash)


if __name__ == '__main__':
    unittest.main()
