"""Stage4 provenance and boundary-pairing checks; no fabricated GMAT truth."""
from pathlib import Path
import json
import shutil
import sys
import unittest
from unittest.mock import patch
import uuid

import numpy as np

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_independent_access import (ReadOnlyTrajectory, canonical_hash,
    clip_windows, independent_job, legacy_reference_bridge, save, sha, validate_inputs)


class IndependentAccessTests(unittest.TestCase):
    def setUp(self):
        self.study = next(parent for parent in ORBIT.parents if parent.name == '20261115_orbit_constellation_search')
        self.folder = self.study / 'scratch' / ('independent-tests-' + uuid.uuid4().hex)
        self.folder.mkdir(parents=True)
        self.cache = self.folder / 'cache'
        self.cache.mkdir()
        self.states = np.zeros((6, 6))
        self.states[:, 0] = np.arange(6) * 20
        self.states[:, 3] = 1.0
        np.save(self.cache / 's.npy', self.states)
        self.state_sha = sha(self.cache / 's.npy')
        self.meta = {'epoch_utc': '2025-01-01T00:00:00Z', 'duration_s': 100.,
            'cache_step_s': 20., 'satellites': ['s'],
            'parts': [{'satellite_id': 's', 'state_sha256': self.state_sha}]}
        save(self.cache / 'metadata.json', self.meta)
        self.windows = self.folder / 'windows.csv'
        self.windows.write_text('window_id,satellite_id,facility_id,start_s,end_s\nw,s,f,20,40\n')
        self.request = {'run_id': 'r', 'mission': {'epoch_utc': self.meta['epoch_utc'],
            'duration_s': 100., 'satellites': [{'satellite_id': 's'}]}}
        self.case = {'case_id': 'c', 'candidate_class': 'A_original'}
        self.marker = {'case_id': 'c', 'run_id': 'r', 'candidate_class': 'A_original',
            'mission_sha256': canonical_hash(self.request['mission']), 'definitions_sha256': 'frozen',
            'windows_sha256': sha(self.windows), 'state_array_sha256': {'s': self.state_sha}}

    def tearDown(self):
        resolved = self.folder.resolve()
        self.assertTrue(resolved.is_relative_to(self.study.resolve() / 'scratch'))
        shutil.rmtree(resolved)

    def validate(self):
        return validate_inputs(self.case, self.request, self.marker, self.windows, self.cache, 'frozen')

    def test_source_run_id_mismatch_is_rejected(self):
        self.marker['run_id'] = 'another-run'
        with self.assertRaisesRegex(ValueError, 'run_id'):
            self.validate()

    def test_missing_lineage_is_not_silently_accepted_for_new_candidates(self):
        with self.assertRaisesRegex(ValueError, 'explicit original'):
            legacy_reference_bridge(self.case, self.request, {}, self.cache)

    def test_partial_native_lineage_is_not_treated_as_legacy(self):
        original = dict(self.case, case_id='reference_inc40_2025')
        with self.assertRaisesRegex(ValueError, 'explicit original'):
            legacy_reference_bridge(original, self.request, {'run_id': 'r', 'cache_origin': 'read_only_predecessor'}, self.cache)

    def test_window_and_state_mutation_are_rejected(self):
        self.windows.write_text(self.windows.read_text() + 'changed')
        with self.assertRaisesRegex(ValueError, 'window hash'):
            self.validate()
        self.marker['windows_sha256'] = sha(self.windows)
        self.states[1, 0] += 1
        np.save(self.cache / 's.npy', self.states)
        with self.assertRaisesRegex(ValueError, 'state bytes'):
            self.validate()

    def test_epoch_and_satellite_identity_mismatch_are_rejected(self):
        self.meta['epoch_utc'] = '2025-01-02T00:00:00Z'
        save(self.cache / 'metadata.json', self.meta)
        with self.assertRaisesRegex(ValueError, 'epoch'):
            self.validate()
        self.meta['epoch_utc'] = self.request['mission']['epoch_utc']
        self.meta['satellites'] = ['other']
        save(self.cache / 'metadata.json', self.meta)
        with self.assertRaisesRegex(ValueError, 'satellite'):
            self.validate()

    def test_regenerated_metadata_may_only_reuse_identical_state_bytes(self):
        self.meta['regenerated_elapsed_s'] = 123
        save(self.cache / 'metadata.json', self.meta)
        _, hashes = self.validate()
        self.assertEqual({'s': self.state_sha}, hashes)

    def test_saved_state_interpolant_retains_velocity_and_forbids_extrapolation(self):
        trajectory = ReadOnlyTrajectory(self.cache)
        values = trajectory.state('s', np.array([0., 7.5, 59.25, 100.]))
        np.testing.assert_allclose(values[:, 0], [0., 7.5, 59.25, 100.], atol=1e-12)
        np.testing.assert_allclose(values[:, 3], 1., atol=1e-12)
        with self.assertRaisesRegex(ValueError, 'extrapolation'):
            trajectory.state('s', [-1., 0.])
        trajectory.close()

    def test_clipped_interval_preserves_parent_and_source_hash(self):
        rows = [{'window_id': 'a', 'satellite_id': 's', 'facility_id': 'f', 'start_s': 5., 'end_s': 25.},
                {'window_id': 'outside', 'satellite_id': 's', 'facility_id': 'f', 'start_s': 25., 'end_s': 30.}]
        clipped = clip_windows(rows, 10., 25., source_run_id='r', source_sha256='digest', scope_id='summer')
        self.assertEqual(1, len(clipped))
        self.assertEqual('a', clipped[0]['parent_window_id'])
        self.assertEqual('digest', clipped[0]['parent_input_sha256'])
        self.assertEqual((10., 25.), (clipped[0]['start_s'], clipped[0]['end_s']))
        self.assertEqual(5., rows[0]['start_s'])

    def test_failed_window_count_is_retained_and_never_reported_as_passed(self):
        job = {'trajectory_folder': str(self.cache), 'start_s': 0., 'end_s': 100.,
            'case_id': 'c', 'scope_id': 'summer__f', 'source_run_id': 'r',
            'candidate_class': 'A_original', 'epoch_utc': self.meta['epoch_utc'],
            'facility': {'facility_id': 'f'}, 'constraints': {}, 'reference': [
                {'window_id': 'w', 'satellite_id': 's', 'facility_id': 'f', 'start_s': 20., 'end_s': 40.}],
            'windows_sha256': 'digest', 'output': str(self.folder / 'result'),
            'role': 'primary_previous_scope', 'season': '2025-06-21', 'site_set': 'N8_sites'}
        with patch('tools.constellation_independent_access.independent_windows', return_value=([], {})), \
             patch('tools.constellation_independent_access.geometry_probes', return_value=[]):
            result = independent_job(job)
        self.assertEqual('failed', result['status'])
        self.assertEqual((1, 0), (result['reference_count'], result['independent_count']))
        comparison = json.loads((Path(job['output']) / 'comparison.json').read_text())
        self.assertEqual('count_mismatch', comparison['mismatches'][0]['reason'])
        self.assertEqual('w', comparison['mismatches'][0]['reference_windows'][0]['window_id'])


if __name__ == '__main__':
    unittest.main()
