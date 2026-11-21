from pathlib import Path
from copy import deepcopy
import shutil
import sys
import unittest
from unittest.mock import patch
import uuid

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_native_analysis import (DAY, SITE_SETS, SSO_NAMES, TIERS, canonical,
    force_matched_comparisons, matched_model_comparisons, run_case, save, sha,
    slice_j2_control, summarize, verify_force_case)


def fixture_statistics(point=10, passes=10, half=10):
    point_rows = [{'p_dwell_opportunity_counts': {tier: point for tier in ('40', '60', '70', '80')},
                   'u_dwell_opportunity_counts': {tier: point for tier in ('40', '60', '70', '80')}}]
    return {'point': {'aggregate': {'p_count_total': point, 'u_count_total': point}, 'per_site': point_rows},
        'nominal_90day_rates': {tier: {kind: {'count': half if tier == '50_percent' else passes}
            for kind in ('passes', 'visits')} for tier in TIERS}}


def fixture_case(name, point, passes, half):
    return {'architecture': name, 'case_id': name, 'candidate_class': 'SSO_reference' if name in SSO_NAMES else 'A_original',
        'season': '2025-06-21', 'altitude_nominal_m': 500000, 'force_model_sha256': 'same-forces',
        'site_ids': {site_set: ['one'] for site_set in SITE_SETS},
        'statistics': {site_set: fixture_statistics(point, passes, half) for site_set in SITE_SETS}}


class NativeAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.root = next(parent for parent in ORBIT.parents if parent.name == '20261115_orbit_constellation_search')
        self.folder = self.root/'scratch'/('native-analysis-test-'+uuid.uuid4().hex)
        self.folder.mkdir(parents=True)

    def tearDown(self):
        self.assertTrue(self.folder.resolve().is_relative_to(self.root/'scratch'))
        shutil.rmtree(self.folder)

    def test_j2_slice_retains_global_parent_and_exactly_matched_censor_flags(self):
        raw = [{'window_id': 'cross-left', 'satellite_id': 's', 'facility_id': 'f', 'start_s': 90., 'end_s': 110.},
               {'window_id': 'cross-right', 'satellite_id': 's', 'facility_id': 'f', 'start_s': 180., 'end_s': 220.},
               {'window_id': 'outside', 'satellite_id': 's', 'facility_id': 'f', 'start_s': 200., 'end_s': 240.}]
        rows = slice_j2_control(raw, 100., 100., source_run_id='actual-source', input_sha256='raw-hash', scope_id='summer')
        self.assertEqual(2, len(rows))
        self.assertEqual((0., 10.), (rows[0]['start_s'], rows[0]['end_s']))
        self.assertTrue(rows[0]['left_boundary_censored'])
        self.assertEqual((80., 100.), (rows[1]['start_s'], rows[1]['end_s']))
        self.assertTrue(rows[1]['right_boundary_censored'])
        self.assertEqual('cross-left', rows[0]['parent_window_id'])
        self.assertEqual('raw-hash', rows[0]['parent_input_sha256'])
        self.assertEqual(90., raw[0]['start_s'])

    def test_nominal90day_normalization_does_not_relabel_actual_endpoint(self):
        end = 90*DAY-3e-7
        windows = [{'window_id': 'w', 'satellite_id': 's', 'facility_id': 'f', 'start_s': 3600., 'end_s': 3700.}]
        sites = [{'facility_id': 'f', 'name': 'synthetic'}]
        result, rows = summarize(windows, sites, '2025-06-21T00:00:00Z', end,
            run_id='actual-run', site_set='test', candidate_class='A_original')
        self.assertEqual(end, result['coverage']['actual_end_s'])
        self.assertGreater(result['coverage']['unpropagated_nominal_tail_s'], 0)
        self.assertEqual(90., result['point']['period']['normalization_days'])
        self.assertEqual(1/90., result['nominal_90day_rates']['any']['passes']['per_day'])
        self.assertEqual(91, result['coverage']['calendar_dates'])
        self.assertEqual(89, result['coverage']['full_24h_days'])
        self.assertEqual(2, len(result['coverage']['partial_kst_dates']))
        latency = result['constellation']['period']['latency']['pooled_equal_site_uniform_time']
        self.assertEqual('right_censored', latency['status'])
        self.assertIsNone(latency['maximum_s'])
        self.assertTrue(rows['daily'])

    def test_best_sso_is_metric_specific_and_publishes_all_four_raw_counts(self):
        references = [fixture_case(name, 10+index, 20-index, 30 if index == 2 else 5)
                      for index, name in enumerate(sorted(SSO_NAMES))]
        candidate = fixture_case('original', 30, 40, 60)
        rows = force_matched_comparisons([candidate]+references)
        records = {row['metric']: row for row in rows if row['site_set'] == SITE_SETS[0]}
        self.assertEqual(sorted(SSO_NAMES)[3], records['point_P']['best_SSO_architecture'])
        self.assertEqual(sorted(SSO_NAMES)[0], records['any_passes']['best_SSO_architecture'])
        self.assertEqual(sorted(SSO_NAMES)[2], records['50_percent_passes']['best_SSO_architecture'])
        self.assertEqual(4, len(records['point_P']['all_four_SSO_counts']))
        self.assertEqual(200., records['50_percent_passes']['candidate_over_best_SSO_percent'])

    def test_missing_or_different_force_reference_blocks_general_sso_ratio(self):
        references = [fixture_case(name, 10, 20, 30) for name in sorted(SSO_NAMES)]
        references[0]['force_model_sha256'] = 'another-force-model'
        with self.assertRaisesRegex(ValueError, 'All four'):
            force_matched_comparisons([fixture_case('original', 30, 40, 60)]+references)

    def test_zero_sso_denominator_is_null_not_infinity_or_success(self):
        rows = force_matched_comparisons([fixture_case('original', 1, 1, 1)]+
            [fixture_case(name, 0, 0, 0) for name in sorted(SSO_NAMES)])
        self.assertTrue(all(row['candidate_over_best_SSO'] is None for row in rows))
        self.assertTrue(all(row['candidate_over_best_SSO_percent'] is None for row in rows))

    def test_matched_force_difference_is_an_explicit_count_pair(self):
        rows = {row['metric']: row for row in matched_model_comparisons(
            fixture_statistics(12, 20, 10), fixture_statistics(10, 25, 8), 1)}
        self.assertEqual((12, 10, 2, 120.), tuple(rows['point_P'][key] for key in
            ('actual_GMAT_count', 'matched_J2_count', 'count_difference_GMAT_minus_J2', 'GMAT_over_J2_percent')))

    def test_actual_force_source_run_id_mismatch_is_rejected(self):
        attempt = self.folder/'attempt'; attempt.mkdir()
        request = {'mission': {}, 'initial_states': {}, 'configuration': {}, 'case_id': 'actual-case'}
        request['run_id'] = 'constellation-'+canonical(request)[:24]
        save(attempt/'request.json', request)
        save(attempt/'configuration.json', {'case_id': 'actual-case', 'run_id': request['run_id']})
        save(attempt/'CASE_COMPLETED.json', {'case_id': 'actual-case', 'run_id': 'wrong-run'})
        save(attempt/'execution.json', {})
        force = {'status': 'passed', 'artifacts': [], 'case_id': 'actual-case', 'run_id': request['run_id'],
            'configuration_path': 'attempt/configuration.json', 'execution_path': 'attempt/execution.json'}
        path = self.folder/'FORCE_CASE_COMPLETED.json'; save(path, force)
        with self.assertRaisesRegex(ValueError, 'run_id'):
            verify_force_case(path, sha(path))

    def test_failed_interpolation_never_calls_frozen_access_function(self):
        export = self.folder/'export'; export.mkdir()
        save(export/'metadata.json', {})
        save(export/'INTERPOLATION_VALIDATION.json', {'status': 'failed'})
        request = self.folder/'analysis_request.json'
        spec = {'force_completed': {'path': 'FORCE.json', 'sha256': 'unused'},
            'export_folder': {'path': 'export', 'metadata_sha256': sha(export/'metadata.json'),
                             'validation_sha256': sha(export/'INTERPOLATION_VALIDATION.json')}}
        destination = self.folder/'should-not-exist'
        with patch('tools.constellation_native_analysis.verify_force_case', return_value=({}, {}, {}, {}, {})), \
             patch('tools.constellation_native_analysis.access_job') as access:
            with self.assertRaisesRegex(ValueError, 'must PASS'):
                run_case(self.root, request, spec, destination, 1)
            access.assert_not_called()
        self.assertFalse(destination.exists())


if __name__ == '__main__':
    unittest.main()
