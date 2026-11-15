from pathlib import Path
from copy import deepcopy
import sys
import unittest

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_confirmation_adapter import normalized_execution, normalized_record, AdapterError, VARIANTS


def raw_record():
    phases = [{'phase_index': i} for i in range(1, 31)]
    sso = [{'case_id': variant + '-' + str(i), 'variant_id': variant, 'phase_index': i, 'year': 2024,
            'candidate_class': 'SSO_reference', 'folder': '/unchanged/server/cases/' + variant + str(i)}
           for variant in sorted(VARIANTS) for i in range(1, 31)]
    return {'source_case_id': 'combined', 'year': 2024, 'candidate_class': 'A', 'adoption_status': 'not_adopted',
            'phase30_cases': phases, 'SSO_phase_cases': sso, 'nominal': {'point_year_count': 35174}}


class ConfirmationSchemaAdapterTests(unittest.TestCase):
    def test_flat120_grouping_preserves_exact_recipe_values_and_source_A(self):
        raw = raw_record(); before = deepcopy(raw)
        result = normalized_record(raw, 'combined', 2024, 'B', {'path': 'raw.json', 'sha256': 'actual'})
        self.assertEqual(before, raw)
        self.assertEqual('A', result['candidate_class']); self.assertEqual('A', result['source_class'])
        self.assertEqual('B', result['reported_class']); self.assertEqual(4, len(result['SSO_phase_cases']))
        self.assertEqual(sorted(raw['SSO_phase_cases'], key=lambda x: x['case_id']),
                         sorted([r for group in result['SSO_phase_cases'].values() for r in group], key=lambda x: x['case_id']))

    def test_missing_SSO_recipe_is_rejected(self):
        raw = raw_record(); raw['SSO_phase_cases'].pop()
        with self.assertRaisesRegex(AdapterError, 'four actual'):
            normalized_record(raw, 'combined', 2024, 'B', {})

    def test_duplicate_SSO_recipe_is_rejected(self):
        raw = raw_record(); raw['SSO_phase_cases'][-1] = deepcopy(raw['SSO_phase_cases'][0])
        with self.assertRaisesRegex(AdapterError, 'duplicated'):
            normalized_record(raw, 'combined', 2024, 'B', {})

    def test_wrong_year_and_premature_adoption_are_rejected(self):
        raw = raw_record()
        with self.assertRaisesRegex(AdapterError, 'design/year'):
            normalized_record(raw, 'combined', 2025, 'B', {})
        raw['adoption_status'] = 'adopted'
        with self.assertRaisesRegex(AdapterError, 'adoption'):
            normalized_record(raw, 'combined', 2024, 'B', {})

    def test_wrong_SSO_year_cannot_be_hidden_by_schema_adapter(self):
        raw = raw_record(); raw['SSO_phase_cases'][0]['year'] = 2025
        with self.assertRaisesRegex(AdapterError, 'year/class'):
            normalized_record(raw, 'combined', 2024, 'B', {})

    def test_actual_execution_aliases_do_not_change_command_or_time(self):
        raw = {'status': 'completed', 'exit_code': 0, 'command': ['python', 'actual.py'],
               'started_at_utc': '2026-11-15T07:04:44Z', 'finalists_frozen_sha256_before_execution': 'frozen',
               'source_files': [{'path': 'orbit/actual.py', 'sha256': 'source'}]}
        result = normalized_execution(raw, 'frozen', {'path': 'actual.json', 'sha256': 'raw'})
        self.assertEqual(raw['command'], result['command']); self.assertEqual(raw['started_at_utc'], result['started_at_utc'])
        self.assertEqual('frozen', result['frozen_finalists_sha256']); self.assertEqual({'orbit/actual.py': 'source'}, result['source_hashes'])

    def test_execution_failure_and_wrong_frozen_source_are_rejected(self):
        raw = {'status': 'failed', 'exit_code': 1, 'finalists_frozen_sha256_before_execution': 'wrong'}
        with self.assertRaisesRegex(AdapterError, 'did not complete'):
            normalized_execution(raw, 'frozen', {})
        raw.update(status='completed', exit_code=0)
        with self.assertRaisesRegex(AdapterError, 'another finalist'):
            normalized_execution(raw, 'frozen', {})


if __name__ == '__main__':
    unittest.main()
