"""Protocol checks for actual coast source qualification, not orbit physics."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import constellation_annual_candidate_diagnostics as d


def mission(altitude=530000.):
    return {'epoch_utc': '2025-01-01T00:00:00Z',
        'satellites': [{'satellite_id': str(i), 'mass_kg': 50., 'altitude_m': altitude} for i in range(3)],
        'constraints': {'off_nadir_max_deg': 30., 'min_sun_elevation_deg': 30.}}


class CandidateDiagnosticProtocol(unittest.TestCase):
    def setUp(self):
        self.design = {'mission': mission()}
        self.control = {'mission': deepcopy(self.design['mission'])}
        self.model = {'kind': 'full', 'mass_kg': 50., 'drag_area_m2': .25,
            'f107': 150., 'station_keeping': False, 'third_bodies': ['Sun', 'Moon']}

    def test_530km_candidate_is_preserved(self):
        d.validate_design(self.design, self.control)

    def test_actual_parent_elements_must_match(self):
        self.control['mission']['satellites'][0]['altitude_m'] = 500000.
        with self.assertRaises(ValueError): d.validate_design(self.design, self.control)

    def test_mass_cannot_be_adjusted(self):
        self.design['mission']['satellites'][0]['mass_kg'] = 45.
        self.control = deepcopy(self.design)
        with self.assertRaises(ValueError): d.validate_design(self.design, self.control)

    def test_epoch_is_frozen(self):
        self.design['mission']['epoch_utc'] = '2025-06-21T00:00:00Z'
        with self.assertRaises(ValueError): d.validate_design(self.design, self.control)

    def test_sun_threshold_cannot_be_relaxed(self):
        self.design['mission']['constraints']['min_sun_elevation_deg'] = 20.
        with self.assertRaises(ValueError): d.validate_design(self.design, self.control)

    def test_pointing_threshold_cannot_be_relaxed(self):
        self.design['mission']['constraints']['off_nadir_max_deg'] = 40.
        with self.assertRaises(ValueError): d.validate_design(self.design, self.control)

    def test_three_identical_actual_force_models(self):
        d.validate_models([deepcopy(self.model) for _ in range(3)], .25, 150.)

    def test_one_different_force_model_is_rejected(self):
        models = [deepcopy(self.model) for _ in range(3)]
        models[2]['third_bodies'] = []
        with self.assertRaises(ValueError): d.validate_models(models, .25, 150.)

    def test_station_keeping_cannot_be_hidden(self):
        self.model['station_keeping'] = True
        with self.assertRaises(ValueError): d.validate_models([self.model]*3, .25, 150.)

    def test_flux_grid_mismatch_is_rejected(self):
        with self.assertRaises(ValueError): d.validate_models([self.model]*3, .25, 100.)

    def test_execution_alone_is_not_qualification(self):
        self.assertFalse(d.qualified_record({'source_validation_status': 'passed', 'export_status': 'failed'}))
        self.assertFalse(d.qualified_record({'source_validation_status': 'failed', 'export_status': 'passed'}))
        self.assertFalse(d.qualified_record({'source_validation_status': 'passed', 'export_status': 'failed_incomplete_native_horizon'}))
        self.assertTrue(d.qualified_record({'source_validation_status': 'passed', 'export_status': 'passed'}))

    def test_missing_frozen_helper_fingerprint_is_rejected(self):
        with self.assertRaises(ValueError): d.verify_helpers({'frozen_helpers_sha256': {}})

    def test_changed_frozen_helper_is_rejected(self):
        method = {'frozen_helpers_sha256': {name: 'expected' for name in d.HELPERS}}
        with patch.object(d, 'sha', return_value='changed'):
            with self.assertRaises(ValueError): d.verify_helpers(method)


if __name__ == '__main__': unittest.main()
