import gzip
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT / 'tools'))
import constellation_gmat as model


class ConstellationGmatTests(unittest.TestCase):
    def peak_state(self):
        radius = 6878137.
        inc = np.deg2rad(40.)
        return np.array([0., radius * np.cos(inc), radius * np.sin(inc),
                         -np.sqrt(model.MU / radius), 0., 0.])

    def test_plane_correction_preserves_energy_and_hits_node(self):
        initial = self.peak_state()
        final = initial.copy()
        final[3:] += model.plane_velocity_correction(initial, .5)
        self.assertLess(abs(np.dot(final[3:], final[3:]) - np.dot(initial[3:], initial[3:])), 1e-7)
        self.assertLess(abs(float(model.angle_error_deg(model.state_diagnostics(final)[1], .5))), 1e-10)
        self.assertLess(abs(np.dot(final[:3], final[3:]) - np.dot(initial[:3], initial[3:])), 1e-5)

    def test_equatorial_node_is_not_a_plane_correction_site(self):
        with self.assertRaises(ValueError):
            model.plane_velocity_correction(np.array([6878137., 0., 0., 0., 7000., 3000.]), 0.)

    def test_energy_correction_changes_semimajor_axis(self):
        initial = self.peak_state()
        final = initial.copy()
        final[3:] += model.energy_velocity_correction(initial, 2000.)
        self.assertAlmostEqual(float(model.state_diagnostics(final)[0] - model.state_diagnostics(initial)[0]), 2000., places=6)

    def test_fuel_is_a_separate_five_year_rocket_budget(self):
        fuel = model.propellant_budget(100.)
        self.assertGreater(fuel['60'], fuel['220'])
        self.assertGreater(fuel['220'], fuel['1000'])
        self.assertTrue(all(0 < value < 50 for value in fuel.values()))
        self.assertEqual(model.propellant_budget(0.), {'60': 0., '220': 0., '1000': 0.})
        with self.assertRaises(ValueError):
            model.propellant_budget(-1.)

    def test_sparse_trajectory_rejects_extrapolation(self):
        t = np.arange(20) * 60.
        n = np.sqrt(model.MU / 6878137. ** 3)
        p = np.c_[6878137. * np.cos(n*t), 6878137. * np.sin(n*t), np.zeros(len(t))]
        v = np.c_[-6878137.*n*np.sin(n*t), 6878137.*n*np.cos(n*t), np.zeros(len(t))]
        trajectory = model.SparseTrajectory(t, np.c_[p, v])
        query = np.arange(0., t[-1], 17.)
        exact = np.c_[6878137.*np.cos(n*query), 6878137.*np.sin(n*query), np.zeros(len(query))]
        self.assertLess(np.max(np.linalg.norm(trajectory.state(query)[:, :3] - exact, axis=1)), .01)
        with self.assertRaises(ValueError):
            trajectory.state(t[-1] + 1.)

    def test_native_parser_accepts_lossless_gzip_and_rejects_wrong_mass(self):
        columns = ['Probe1.ElapsedSecs'] + ['Probe1.EarthGCRS.'+x for x in ['X','Y','Z','VX','VY','VZ']] + ['Probe1.TotalMass']
        text = ' '.join(columns) + '\n0 6878.137 0 0 0 7.6 0 50\n30 6878.137 1 0 0 7.6 0 50\n'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'states.txt'
            with gzip.open(str(path) + '.gz', 'wt') as stream:
                stream.write(text)
            t, y = model.parse_native(path, columns, 30., expected_initial=np.array([6878137.,0,0,0,7600.,0]))
            self.assertEqual(len(t), 2)
            self.assertEqual(y[0, 0], 6878137.)
            path.write_text(text.replace(' 50\n', ' 49\n'))
            with self.assertRaises(ValueError):
                model.parse_native(path, columns, 30., expected_initial=np.array([6878137.,0,0,0,7600.,0]))

    def test_oem_wrong_reference_frame_is_rejected(self):
        text = 'META_START\nCENTER_NAME = Sun\nREF_FRAME = ICRF\nTIME_SYSTEM = UTC\nMETA_STOP\n'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'bad.oem'
            path.write_text(text)
            with self.assertRaises(ValueError):
                model.parse_oem(path, '2025-01-01T00:00:00Z', expected_initial=np.zeros(6))

    def test_parent_source_run_id_mismatch_is_rejected_before_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            parent = root / 'parent.json'
            parent.write_text(json.dumps({'run_id': 'actual-parent', 'terminal_states': {}}))
            declaration = {'source_case_path': str(parent), 'source_case_sha256': model.sha256(parent),
                           'source_run_id': 'wrong-parent'}
            with patch.object(model, 'verify_gates', return_value=root), patch.dict(os.environ):
                with self.assertRaisesRegex(ValueError, 'source_run_id'):
                    model.run_case(root, {}, {}, root / 'new-case', parent=declaration)
            self.assertFalse((root / 'new-case').exists())


if __name__ == '__main__':
    unittest.main()
