from pathlib import Path
import sys
import unittest
import hashlib
import json
import shutil
import uuid
from unittest.mock import patch

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_native_finalists import SEASONS, SSO_NAMES, validate_scope, rebased_spec, validate_frozen_links, verify_reuse_folder, normalized_source_time_view
import tools.constellation_native_finalists as finalists


class FrozenFinalistNativeScopeTests(unittest.TestCase):
    def test_offset_alias_is_verified_and_original_force_record_stays_immutable(self):
        force = {'initial_state_source': {'source_epoch_utc': '2025-01-01T00:00:00Z', 'source_state_offset_s': 14774400.}}
        view, evidence = normalized_source_time_view(force, 14774400., '2025-01-01T00:00:00Z')
        self.assertEqual(14774400., view['initial_state_source']['offset_s'])
        self.assertNotIn('offset_s', force['initial_state_source'])
        self.assertEqual('source_state_offset_s', evidence['original_field'])

    def test_wrong_offset_or_parent_epoch_cannot_be_hidden_by_alias(self):
        force = {'initial_state_source': {'source_epoch_utc': '2025-01-01T00:00:00Z', 'source_state_offset_s': 14774400.}}
        for offset, epoch in [(14774401., '2025-01-01T00:00:00Z'), (14774400., '2024-01-01T00:00:00Z')]:
            with self.assertRaises(ValueError):
                normalized_source_time_view(force, offset, epoch)
        force['initial_state_source']['offset_s'] = 14774400.
        force['initial_state_source']['source_state_offset_s'] = 0.
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            normalized_source_time_view(force, 14774400., '2025-01-01T00:00:00Z')
        force['initial_state_source']['source_state_offset_s'] = float('nan')
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            normalized_source_time_view(force, 14774400., '2025-01-01T00:00:00Z')

    def test_main_definition_and_selection_hashes_are_independent_mandatory_links(self):
        method = {'selection_sha256': 'selected', 'main_definitions_sha256': 'defined'}
        validate_frozen_links(method, 'selected', 'defined')
        for selection, definitions in [('changed', 'defined'), ('selected', 'changed')]:
            with self.assertRaisesRegex(ValueError, 'definitions changed'):
                validate_frozen_links(method, selection, definitions)

    def fixture(self):
        selected = [{'case_id': 'selectedA', 'candidate_class': 'A', 'spec': {'architecture': {'altitude_m': 500000.}}},
                    {'case_id': 'selectedB', 'candidate_class': 'B', 'spec': {'architecture': {'altitude_m': 530000.}}}]
        rows = [{'selection_case_id': item['case_id'], 'season': season, 'altitude_m': item['spec']['architecture']['altitude_m']}
                for item in selected for season in SEASONS]
        rows += [{'selection_case_id': name, 'season': season, 'altitude_m': altitude}
                 for name in SSO_NAMES for season in SEASONS for altitude in (500000., 530000.)]
        return selected, rows

    def test_two_altitudes_keep_allfour_real_denominators_each_season(self):
        selected, rows = self.fixture()
        validate_scope(selected, rows)

    def test_one_missing530km_reference_is_not_replaced_by500km(self):
        selected, rows = self.fixture()
        del rows[-1]
        with self.assertRaisesRegex(ValueError, 'same-altitude'):
            validate_scope(selected, rows)

    def test_unfrozen_candidate_and_duplicate_are_rejected(self):
        selected, rows = self.fixture()
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            validate_scope(selected, rows+[rows[0]])
        rows[0] = dict(rows[0], selection_case_id='unselected_better_result')
        with self.assertRaisesRegex(ValueError, 'Unfrozen'):
            validate_scope(selected, rows)

    def test_future_class_cannot_enter_finalist_analysis(self):
        selected, rows = self.fixture()
        selected[0]['candidate_class'] = 'C_future'
        with self.assertRaisesRegex(ValueError, 'A/B'):
            validate_scope(selected, rows)

    def test_rebase_keeps_exact_parent_targets_and_digests(self):
        parent = Path(__file__).resolve().parents[3]
        old, new = parent/'analysis_requests/old.json', parent/'analysis_requests/new.json'
        spec = {key: {'path': '../evidence/'+key, 'sha256': 'fixed-'+key}
                for key in ('force_completed', 'export_folder', 'control_windows', 'control_request', 'control_receipt')}
        actual = rebased_spec(spec, old, new)
        for key in spec:
            self.assertEqual((old.parent/spec[key]['path']).resolve(), (new.parent/actual[key]['path']).resolve())
            self.assertEqual(spec[key]['sha256'], actual[key]['sha256'])
        self.assertEqual('../evidence/force_completed', spec['force_completed']['path'])


class ExistingSSOManifestCompletenessTests(unittest.TestCase):
    def setUp(self):
        study = next(path for path in ORBIT.parents if path.name == '20261115_orbit_constellation_search')
        self.scratch = study/'scratch'
        self.scratch.mkdir(exist_ok=True)
        self.folder = self.scratch/('test_native_reuse_'+uuid.uuid4().hex)
        self.folder.mkdir()
        self.source = self.folder/'original_case'
        self.source.mkdir()
        (self.source/'CASE_ANALYSIS_COMPLETED.json').write_bytes(b'{"status":"passed"}\n')
        (self.source/'native_windows.csv').write_bytes(b'id,start,end\nw1,0,10\n')
        self.marker_sha = hashlib.sha256((self.source/'CASE_ANALYSIS_COMPLETED.json').read_bytes()).hexdigest()
        self.summary = self.folder/'SUMMARY.json'
        artifacts = [{'path': p.relative_to(self.folder).as_posix(), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
                     for p in sorted(self.source.iterdir())]
        self.summary.write_text(json.dumps({'artifacts': artifacts}), encoding='utf-8')

    def tearDown(self):
        resolved = self.folder.resolve()
        if resolved.parent != self.scratch.resolve() or not resolved.name.startswith('test_native_reuse_'):
            raise ValueError('Unsafe synthetic fixture cleanup')
        shutil.rmtree(resolved)

    def test_complete_unchanged_original_artifacts_can_be_reused(self):
        verify_reuse_folder(self.source, self.summary, self.marker_sha)

    def test_data_view_calls_original_verifier_and_restores_it_even_on_failure(self):
        parent = self.folder/'parent_request.json'
        parent.write_text(json.dumps({'mission': {'epoch_utc': '2025-01-01T00:00:00Z'}}), encoding='utf-8')
        spec = {'control_request': {'path': parent.name, 'sha256': hashlib.sha256(parent.read_bytes()).hexdigest()}}
        force = {'mission': {'epoch_utc': '2025-06-21T00:00:00Z'}, 'run_id': 'real-source',
                 'initial_state_source': {'source_epoch_utc': '2025-01-01T00:00:00Z', 'source_state_offset_s': 14774400.}}
        calls = []
        def original(path, expected):
            calls.append((path, expected))
            return force, {}, {}, {}, {'original_validation': True}
        with patch.object(finalists, 'verify_force_case', original), patch.object(finalists.native_analysis, 'verify_force_case', original):
            with self.assertRaisesRegex(RuntimeError, 'simulated downstream failure'):
                with finalists.source_time_compatibility(self.folder/'analysis.json', spec) as evidence:
                    view, _, _, _, proof = finalists.native_analysis.verify_force_case('actual.json', 'actualhash')
                    self.assertEqual(14774400., view['initial_state_source']['offset_s'])
                    self.assertTrue(proof['original_validation'])
                    self.assertEqual(1, len(evidence))
                    raise RuntimeError('simulated downstream failure')
            self.assertIs(finalists.native_analysis.verify_force_case, original)
        self.assertEqual([('actual.json', 'actualhash')], calls)
        self.assertNotIn('offset_s', force['initial_state_source'])

    def test_missing_csv_is_rejected_even_when_completion_marker_exists(self):
        (self.source/'native_windows.csv').unlink()
        with self.assertRaisesRegex(ValueError, 'missing'):
            verify_reuse_folder(self.source, self.summary, self.marker_sha)

    def test_damaged_csv_or_unmanifested_extra_is_rejected(self):
        path = self.source/'native_windows.csv'
        path.write_bytes(b'damaged')
        with self.assertRaisesRegex(ValueError, 'artifact changed'):
            verify_reuse_folder(self.source, self.summary, self.marker_sha)
        path.write_bytes(b'id,start,end\nw1,0,10\n')
        (self.source/'unexpected.csv').write_bytes(b'unmanifested')
        with self.assertRaisesRegex(ValueError, 'unexpected'):
            verify_reuse_folder(self.source, self.summary, self.marker_sha)


if __name__ == '__main__':
    unittest.main()
