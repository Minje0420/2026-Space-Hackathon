from pathlib import Path
from copy import deepcopy
import json
import shutil
import sys
import unittest
import uuid

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_annual_candidate_access import validate_spec, validate_export, validate_diagnostic, inside, sha, DURATION

STUDY = next(path for path in ORBIT.parents if path.name == '20261115_orbit_constellation_search')


class CandidateAnnualProtocolTests(unittest.TestCase):
    def setUp(self):
        self.folder = STUDY / 'control/candidate_annual_unit_fixtures' / uuid.uuid4().hex
        self.folder.mkdir(parents=True)
        self.cid = 'search_a_combined_abbb1e1395cf'
        sats = [{'satellite_id': 'sat-' + x, 'altitude_m': 500000., 'inclination_deg': 40.,
                 'raan_deg': node, 'argument_of_latitude_deg': 90., 'mass_kg': 50.}
                for x, node in zip('ABC', [0, 115, 245])]
        self.mission = {'epoch_utc': '2025-01-01T00:00:00Z', 'satellites': sats,
                        'constraints': {'off_nadir_max_deg': 30., 'min_sun_elevation_deg': 30.}, 'facilities': []}
        self.selected = {self.cid: {'candidate_class': 'A'}}
        self.reporting = {self.cid: {'reported_class': 'B'}}
        design = self.write('DESIGN.json', {'mission': self.mission})
        request = self.write('request.json', {'run_id': 'constellation-' + self.cid, 'mission': self.mission})
        window = self.folder / 'windows.csv'; window.write_text('satellite_id,start_s,end_s\n', encoding='utf8')
        receipt = self.write('GEOMETRY_COMPLETED.json', {'run_id': 'constellation-' + self.cid, 'case_id': self.cid,
                    'request_sha256': sha(request), 'windows_sha256': sha(window)})
        self.parents = [{'satellite_id': 'sat-' + x, 'actual_run_id': 'actual-' + x} for x in 'ABC']
        source = {'actual_parent_runs': self.parents, 'aggregation_kind': 'Three actual native single satellite sources',
                  'force_model': {'mass_kg': 50., 'station_keeping': False, 'drag_area_m2': .25, 'f107': 150.}}
        export = self.folder / 'export'; export.mkdir()
        parts = []
        for sid in ['sat-A', 'sat-B', 'sat-C']:
            p = export / (sid + '.npy'); p.write_bytes(('synthetic protocol test bytes-' + sid).encode())
            parts.append({'satellite_id': sid, 'state_sha256': sha(p)})
        metadata = {'duration_s': DURATION, 'epoch_utc': self.mission['epoch_utc'],
                    'satellites': ['sat-A', 'sat-B', 'sat-C'], 'parts': parts, 'source_artifacts': source}
        meta = self.write('export/metadata.json', metadata)
        validation = self.write('export/INTERPOLATION_VALIDATION.json', {'status': 'passed', 'metadata_sha256': sha(meta),
            'criteria': {'maximum_position_error_m': 1., 'maximum_velocity_error_m_s': .001}, 'source_artifacts': source})
        self.spec = {'candidate_id': self.cid, 'candidate_class': 'A', 'source_class': 'A', 'reported_class': 'B',
            'area_m2': .25, 'flux_sfu': 150., 'design': self.record(design), 'control_request': self.record(request),
            'control_windows': self.record(window), 'control_receipt': self.record(receipt), 'export_folder': 'export',
            'metadata_sha256': sha(meta), 'validation_sha256': sha(validation), 'source_artifacts': source}

    def tearDown(self):
        target = self.folder.resolve()
        assert target.is_relative_to((STUDY / 'control/candidate_annual_unit_fixtures').resolve())
        shutil.rmtree(target)

    def write(self, path, document):
        p = self.folder / path
        p.write_text(json.dumps(document, sort_keys=True), encoding='utf8')
        return p

    def record(self, path):
        return {'path': str(path.relative_to(self.folder)), 'sha256': sha(path)}

    def check(self, spec=None):
        return validate_spec(self.folder, self.spec if spec is None else spec, self.selected, self.reporting)

    def change_validation(self, **changes):
        p = self.folder / 'export/INTERPOLATION_VALIDATION.json'
        d = json.loads(p.read_text()); d.update(changes)
        self.write('export/INTERPOLATION_VALIDATION.json', d)
        self.spec['validation_sha256'] = sha(p)

    def change_metadata(self, **changes):
        p = self.folder / 'export/metadata.json'
        d = json.loads(p.read_text()); d.update(changes)
        self.write('export/metadata.json', d)
        self.spec['metadata_sha256'] = sha(p)
        self.change_validation(metadata_sha256=sha(p))

    def test_raw_A_and_reported_B_are_both_preserved(self):
        self.assertEqual(500000., self.check()['nominal_altitude_m'])
        self.assertEqual('A', self.spec['candidate_class'])
        self.assertEqual('B', self.spec['reported_class'])

    def test_530km_finalist_is_not_compared_to_500km_control(self):
        for name in ['DESIGN.json', 'request.json']:
            d = json.loads((self.folder / name).read_text())
            for sat in d['mission']['satellites']:
                sat['altitude_m'] = 530000.
            self.write(name, d)
        self.spec['design'] = self.record(self.folder / 'DESIGN.json')
        self.spec['control_request'] = self.record(self.folder / 'request.json')
        d = json.loads((self.folder / 'GEOMETRY_COMPLETED.json').read_text())
        d['request_sha256'] = self.spec['control_request']['sha256']
        self.spec['control_receipt'] = self.record(self.write('GEOMETRY_COMPLETED.json', d))
        self.assertEqual(530000., self.check()['nominal_altitude_m'])
        d = json.loads((self.folder / 'request.json').read_text())
        d['mission']['satellites'][0]['altitude_m'] = 500000.
        self.spec['control_request'] = self.record(self.write('request.json', d))
        receipt = json.loads((self.folder / 'GEOMETRY_COMPLETED.json').read_text())
        receipt['request_sha256'] = self.spec['control_request']['sha256']
        self.spec['control_receipt'] = self.record(self.write('GEOMETRY_COMPLETED.json', receipt))
        with self.assertRaisesRegex(ValueError, 'initial elements'):
            self.check()

    def test_failed_representation_is_rejected(self):
        self.change_validation(status='failed')
        with self.assertRaisesRegex(ValueError, 'fixed-gate'):
            self.check()

    def test_partial_horizon_is_rejected_even_with_passed_label(self):
        self.change_metadata(duration_s=DURATION - 1.)
        with self.assertRaisesRegex(ValueError, 'first365'):
            self.check()

    def test_relaxed_representation_criteria_are_rejected(self):
        self.change_validation(criteria={'maximum_position_error_m': 2., 'maximum_velocity_error_m_s': .001})
        with self.assertRaisesRegex(ValueError, 'criteria'):
            self.check()

    def test_corrupt_or_missing_native_array_is_rejected(self):
        (self.folder / 'export/sat-A.npy').write_bytes(b'corrupted')
        with self.assertRaisesRegex(ValueError, 'corrupted'):
            self.check()
        (self.folder / 'export/sat-A.npy').unlink()
        with self.assertRaisesRegex(ValueError, 'missing'):
            self.check()

    def test_source_run_id_mismatch_is_rejected(self):
        p = self.folder / 'GEOMETRY_COMPLETED.json'
        d = json.loads(p.read_text()); d['run_id'] = 'wrong-run'
        self.spec['control_receipt'] = self.record(self.write('GEOMETRY_COMPLETED.json', d))
        with self.assertRaisesRegex(ValueError, 'source_run_id'):
            self.check()

    def test_source_class_cannot_be_rewritten_to_latest_label(self):
        changed = deepcopy(self.spec); changed['source_class'] = 'B'
        with self.assertRaisesRegex(ValueError, 'source_class'):
            self.check(changed)

    def test_unselected_candidate_is_rejected(self):
        changed = deepcopy(self.spec); changed['candidate_id'] = 'not-selected'
        with self.assertRaisesRegex(ValueError, 'immutable finalist'):
            self.check(changed)

    def test_duplicate_actual_parent_ids_are_rejected(self):
        self.spec['source_artifacts']['actual_parent_runs'][1]['actual_run_id'] = 'actual-A'
        self.change_metadata(source_artifacts=self.spec['source_artifacts'])
        self.change_validation(source_artifacts=self.spec['source_artifacts'])
        with self.assertRaisesRegex(ValueError, 'distinct actual'):
            self.check()

    def test_diagnostic_failure_cannot_enter_access(self):
        self.spec['status'] = 'partial'
        with self.assertRaisesRegex(ValueError, 'partial diagnostic'):
            self.check()

    def test_input_path_cannot_escape_new_root(self):
        with self.assertRaisesRegex(ValueError, 'escapes'):
            inside(self.folder, '../outside.json')

    def joint(self):
        failed = self.write('old_failed_EXPORT_RESULT.json', {'status': 'failed', 'candidate_id': self.cid,
                            'area_m2': .25, 'flux_sfu': 150.})
        source = deepcopy(self.spec['source_artifacts'])
        source.update(source_kind='fresh_joint_native15s', superseded_source=self.record(failed),
                      actual_parent_runs=[{'actual_run_id': 'one-actual-joint-run', 'actual_case_id': 'new-native15-attempt',
                                           'satellite_ids': ['sat-A', 'sat-B', 'sat-C']}])
        self.spec['source_artifacts'] = source
        self.change_metadata(source_artifacts=source)
        self.change_validation(source_artifacts=source)

    def test_joint_nominal_replacement_is_one_real_execution(self):
        self.joint()
        checked = self.check()
        self.assertEqual(1, len(checked['metadata']['source_artifacts']['actual_parent_runs']))
        self.assertEqual(3, len(checked['metadata']['parts']))

    def test_joint_cannot_replace_an_unapproved_non_nominal_condition(self):
        self.joint(); self.spec['flux_sfu'] = 200.
        with self.assertRaisesRegex(ValueError, 'nominal force'):
            self.check()

    def test_joint_parent_must_cover_all_satellites(self):
        self.joint()
        self.spec['source_artifacts']['actual_parent_runs'][0]['satellite_ids'].pop()
        self.change_metadata(source_artifacts=self.spec['source_artifacts'])
        self.change_validation(source_artifacts=self.spec['source_artifacts'])
        with self.assertRaisesRegex(ValueError, 'all three'):
            self.check()

    def test_joint_preserves_failed_same_design_parent(self):
        self.joint()
        changed = self.write('old_failed_EXPORT_RESULT.json', {'status': 'passed', 'candidate_id': self.cid,
                            'area_m2': .25, 'flux_sfu': 150.})
        self.spec['source_artifacts']['superseded_source'] = self.record(changed)
        self.change_metadata(source_artifacts=self.spec['source_artifacts'])
        self.change_validation(source_artifacts=self.spec['source_artifacts'])
        with self.assertRaisesRegex(ValueError, 'same nominal failed'):
            self.check()

    def diagnostic(self):
        rows = []
        for area in [.15, .25, .5]:
            for flux in [100., 150., 200.]:
                row = deepcopy(self.spec)
                row.update(area_m2=area, flux_sfu=flux, status='failed')
                rows.append(row)
        rows[0]['status'] = 'passed'
        return {'status': 'completed_with_failures', 'records': rows, 'qualified': [deepcopy(rows[0])]}

    def test_partial_grid_cannot_claim_completed_diagnostics(self):
        diagnostic = self.diagnostic(); diagnostic['records'].pop()
        with self.assertRaisesRegex(ValueError, 'complete fixed nine-force'):
            validate_diagnostic(diagnostic, self.selected)

    def test_failed_case_cannot_be_inserted_as_qualified(self):
        diagnostic = self.diagnostic(); diagnostic['qualified'].append(deepcopy(diagnostic['records'][1]))
        with self.assertRaisesRegex(ValueError, 'failed diagnostic record'):
            validate_diagnostic(diagnostic, self.selected)

    def test_passed_case_cannot_be_omitted_by_favorable_subset(self):
        diagnostic = self.diagnostic(); diagnostic['qualified'] = []
        with self.assertRaisesRegex(ValueError, 'no favorable-case omission'):
            validate_diagnostic(diagnostic, self.selected)

    def test_completed_grid_with_one_qualified_is_explicit_subset(self):
        qualified, planned = validate_diagnostic(self.diagnostic(), self.selected)
        self.assertEqual(1, len(qualified)); self.assertEqual(9, len(planned))


if __name__ == '__main__':
    unittest.main()
