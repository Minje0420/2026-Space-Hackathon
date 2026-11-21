import unittest

import numpy as np

from adcs.src.dynamics import Config
from adcs.src.sequence import run_pass
from orbit.src.model import AccessAnalysis
from space_one.common import ROOT, IntegrationError, read
from space_one.onboard_worker import (
    validate_decision_time,
    validate_observed_frames,
    validate_uplink_timing,
)
from space_one.orchestrator import validate_quantification_request, verify_quantification_schedule


class PlanTimingTests(unittest.TestCase):
    def test_orbit_windows_obey_the_same_angle_caps_as_scheduling(self):
        spec = read(ROOT / 'examples/space_one/plan_40s.json')
        mission = spec['mission']
        windows = AccessAnalysis({'mission': mission, 'parameters': spec['parameters']['orbit']}).windows()
        self.assertEqual(4, len(windows))
        self.assertTrue(all(w['off_nadir_max_deg'] <= mission['constraints']['off_nadir_max_deg'] for w in windows))
        self.assertTrue(all(w['sun_elevation_min_deg'] >= mission['constraints']['min_sun_elevation_deg'] for w in windows))

    def test_fixed_mode_cannot_shorten_quantification(self):
        with self.assertRaisesRegex(IntegrationError, 'requested_duration_s'):
            validate_quantification_request({'observation_mode': 'quantification', 'requested_duration_s': 20,
                                             'mode_durations_s': {'inspection': 1, 'quantification': 40}}, 40)

    def test_window_override_cannot_shorten_quantification(self):
        with self.assertRaisesRegex(IntegrationError, 'window-1'):
            validate_quantification_request({'window_parameters': {'window-1': {
                'mode': 'quantification', 'requested_duration_s': 20}}}, 40)

    def test_inspection_override_can_have_a_different_duration(self):
        validate_quantification_request({'window_parameters': {'window-1': {
            'mode': 'inspection', 'requested_duration_s': 1}}}, 40)

    def test_output_contract_allows_only_rounding_around_the_declared_duration(self):
        row = {'window_id': 'window-1', 'mode': 'quantification', 'start_s': 6747.711949936475,
               'end_s': 6787.711949936474}
        verify_quantification_schedule([row], 40)
        with self.assertRaises(IntegrationError):
            verify_quantification_schedule([dict(row, end_s=row['start_s'] + 20)], 40)


class OnboardTimingTests(unittest.TestCase):
    def setUp(self):
        self.target = {'facility_id': 'target', 'mode': 'quantification', 'frames': 3,
                       'frame_interval_s': 16, 'stare_s': 40}

    def test_missing_duration_and_frame_at_end_are_rejected(self):
        missing_duration = {key: value for key, value in self.target.items() if key != 'stare_s'}
        for invalid in (missing_duration, dict(self.target, frame_interval_s=20),
                        dict(self.target, frame_interval_s=0), dict(self.target, frame_interval_s=None)):
            with self.subTest(invalid=invalid), self.assertRaises(IntegrationError):
                validate_uplink_timing([invalid])

    def test_faster_cadence_still_captures_only_the_requested_frames(self):
        target = dict(self.target, frame_interval_s=10)
        validate_uplink_timing([target])
        case_path = ROOT / 'adcs/validation/basilisk/cases/proposal_500km/adcs_request.json'
        config = Config.from_parameters(read(case_path)['parameters'])

        def standby(_time):
            return np.array([1.0, 0.0, 0.0, 0.0]), np.zeros(3), np.zeros(3)

        targets = [dict(target, id='target', priority=1, window=(0, 100), reference=standby)]
        _, events, _ = run_pass(config, targets, standby, 0, 100, stare_s=40)
        event = next(e for e in events if e['event'] == 'observed')
        start = event['stare_start']
        self.assertEqual([start, start + 10, start + 20], event['frame_times'])
        report = {'observed': [{'facility_id': 'target', 'frame_times_s': event['frame_times'],
                                'stare_start_s': start, 'stare_end_s': event['stare_end']}]}
        validate_observed_frames(report, [target], 0)

    def test_decision_during_a_pass_is_rejected(self):
        windows = [{'facility_id': 'target', 'start_s': 1000}]
        validate_decision_time([self.target], windows, 910, 90)
        with self.assertRaises(IntegrationError):
            validate_decision_time([self.target], windows, 1010, 90)


if __name__ == '__main__':
    unittest.main()
