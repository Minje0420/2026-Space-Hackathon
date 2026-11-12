from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_interfaces import WorkspaceTempDirectory
from interface_sdk.errors import InterfaceError
from interface_sdk.runtime import load_inputs, run_module, write_json
from interface_sdk.validation import (canonical_hash, load_json, read_artifact, validate_artifact, validate_json)
from run_pipeline import check_power_parameters, verify_result


class RevisionIntegrationTests(unittest.TestCase):
    def test_previous_version_is_explicitly_rejected(self):
        path = ROOT / 'orbit/examples/request.json'
        request = load_json(path)
        self.assertEqual('1.1.0', request['schema_version'])
        request['schema_version'] = '1.0.0'
        with self.assertRaises(InterfaceError) as caught:
            load_inputs(request, path)
        self.assertEqual('VERSION_MISMATCH', caught.exception.code)

    def test_metadata_rejects_geographic_crs(self):
        grid = load_json(ROOT / 'methane/examples/input/grid_metadata.json')
        grid['crs'] = 'EPSG:4326'
        with self.assertRaises(InterfaceError):
            validate_artifact(grid, 'grid_metadata')

    def test_grid_conventions_are_required_by_exported_schema(self):
        grid = load_json(ROOT / 'methane/examples/input/grid_metadata.json')
        for key in ['grid_layout', 'origin_reference', 'row_direction', 'column_direction']:
            changed = deepcopy(grid)
            del changed[key]
            with self.subTest(key=key), self.assertRaises(InterfaceError):
                validate_json(changed, 'grid_metadata.schema.json')

    def test_duplicate_pair_is_rejected_at_artifact_boundary(self):
        path = ROOT / 'adcs/examples/fixtures/analyze/maneuver_estimates.csv'
        first = read_artifact(path, 'maneuver_estimates')[0]
        second = {**first, 'transition_id': 'other-time', 'reference_time_s': 800, 'duration_s': 200}
        for data in ([first, second], [second, first]):
            with self.assertRaises(InterfaceError):
                validate_artifact(data, 'maneuver_estimates')

    def test_budget_verify_settings_must_match(self):
        parameters = load_json(ROOT / 'power/examples/request.json')['parameters']
        check_power_parameters(parameters, deepcopy(parameters))
        changed = {**parameters, 'battery_capacity_wh': parameters['battery_capacity_wh'] + 1}
        with self.assertRaises(InterfaceError) as caught:
            check_power_parameters(parameters, changed)
        self.assertEqual('POWER_CONFIGURATION_MISMATCH', caught.exception.code)

    def test_power_request_requires_explicit_assumptions(self):
        path = ROOT / 'power/examples/request.json'
        request = load_json(path)
        del request['parameters']['solar_pointing_model']
        with self.assertRaises(InterfaceError) as caught:
            load_inputs(request, path)
        self.assertEqual('POWER_POLICY_INVALID', caught.exception.code)

    def test_results_preserve_parameters_and_reject_tampering(self):
        path = ROOT / 'power/examples/request.json'
        request = load_json(path)
        with WorkspaceTempDirectory() as temp:
            output = Path(temp) / 'power'
            result = run_module('power', ROOT / 'power', path, output, 'fixture', None)
            self.assertEqual(request['parameters'], result['parameters'])
            self.assertEqual(canonical_hash(request['parameters']), result['parameters_sha256'])
            verify_result(output / 'result.json', request['run_id'], request['mission'], 'fixture', 'power', 'budget')
            result['parameters']['battery_capacity_wh'] += 1
            write_json(output / 'result.json', result)
            with self.assertRaises(InterfaceError) as caught:
                verify_result(output / 'result.json', request['run_id'], request['mission'], 'fixture', 'power', 'budget')
            self.assertEqual('PARAMETERS_MISMATCH', caught.exception.code)


if __name__ == '__main__':
    unittest.main()
