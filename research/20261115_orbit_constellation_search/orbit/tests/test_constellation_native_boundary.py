from pathlib import Path
from copy import deepcopy
import sys
import unittest

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_native_boundary import context_for_set, parent_j2_catalog


def row(identity, start, end, facility='f'):
    return {'window_id': identity, 'satellite_id': 's', 'facility_id': facility, 'start_s': start, 'end_s': end}


def analyze(rows, facilities=None):
    return context_for_set(rows, facilities or [{'facility_id': 'f'}], 10000.,
        run_id='unit-actual', site_set='unit', candidate_class='A_original', satellite_ids=['s', 'zero'])


class NativeBoundaryTests(unittest.TestCase):
    def test_empty_bands_certify_complete_counts_and_union_means(self):
        result = analyze([row('a', 2000., 2100.), row('b', 8000., 8100.)])
        for kind in ('passes', 'visits'):
            values = result['tiers']['any'][kind]
            self.assertEqual((2, 2), (values['true_full_group_count_lower'], values['true_full_group_count_upper']))
            self.assertEqual((100., 100.), (values['true_full_group_mean_visible_s_lower'], values['true_full_group_mean_visible_s_upper']))
        self.assertTrue(result['first1800_seconds_raw_empty'])
        self.assertTrue(result['last1800_seconds_raw_empty'])
        self.assertEqual(2, len(result['satellite_context']))

    def test_exact600s_pass_boundary_is_safe_but1800s_visit_and_point_context_is_not(self):
        result = analyze([row('a', 600., 700.), row('b', 9300., 9400.)])
        passes = result['tiers']['any']['passes']
        self.assertEqual((2, 2), (passes['true_full_group_count_lower'], passes['true_full_group_count_upper']))
        visits = result['tiers']['any']['visits']
        self.assertEqual((1, 2), (visits['true_full_group_count_lower'], visits['true_full_group_count_upper']))
        self.assertEqual({'lower': 1, 'upper': 2}, result['metric_count_bounds']['point_P'])
        self.assertIsNone(visits['true_full_group_mean_visible_s_upper'])

    def test_unknown_future_can_upgrade_half_tier_without_fake_access_rows(self):
        raw = [row('a', 9800., 9900.)]
        unchanged = deepcopy(raw)
        result = analyze(raw, [{'facility_id': name} for name in ('f', 'g', 'h', 'i')])
        bounds = result['metric_count_bounds']['50_percent_passes']
        self.assertEqual({'lower': 0, 'upper': 1}, bounds)
        self.assertEqual(0, result['tiers']['50_percent']['truncated_domain_pass_count'])
        self.assertIsNone(result['tiers']['50_percent']['passes']['true_full_group_mean_visible_s_upper'])
        self.assertEqual(unchanged, raw)

    def test_uncertain_left_group_is_optional_and_its_mean_is_bounded(self):
        result = analyze([row('a', 100., 110.), row('b', 3000., 3100.)])
        values = result['tiers']['any']['passes']
        self.assertEqual((1, 2), (values['true_full_group_count_lower'], values['true_full_group_count_upper']))
        self.assertEqual((55., 100.), (values['true_full_group_mean_visible_s_lower'], values['true_full_group_mean_visible_s_upper']))

    def test_overlapping_facilities_do_not_double_the_visible_mean(self):
        result = analyze([row('a', 2000., 2100., 'f'), row('b', 2000., 2100., 'g')],
                         [{'facility_id': 'f'}, {'facility_id': 'g'}])
        self.assertEqual(100., result['tiers']['any']['passes']['true_full_group_mean_visible_s_lower'])
        self.assertEqual(100., result['tiers']['any']['passes']['true_full_group_mean_visible_s_upper'])

    def test_zero_access_is_defined_zero_count_and_undefined_mean(self):
        result = analyze([])
        self.assertEqual({'lower': 0, 'upper': 0}, result['metric_count_bounds']['any_passes'])
        self.assertIsNone(result['tiers']['any']['passes']['true_full_group_mean_visible_s_lower'])
        self.assertIsNone(result['tiers']['any']['passes']['true_full_group_mean_visible_s_upper'])
        self.assertFalse(result['tiers']['any']['passes']['mean_visible_unconditionally_identified'])

    def test_j2_auxiliary_uses_real_parent_groups_without_appending_context(self):
        global_rows = [row('ga', 950., 1050.), row('gb', 1100., 1200.)]
        clipped = [dict(row('ca', 0., 50.), parent_window_id='ga'),
                   dict(row('cb', 100., 200.), parent_window_id='gb')]
        original = deepcopy(clipped)
        context = analyze(clipped)
        auxiliary = parent_j2_catalog(clipped, global_rows, [{'facility_id': 'f'}], context,
            offset_s=1000., source_horizon_s=20000., source_run_id='preserved-J2', source_sha256='real-raw-hash',
            site_set='unit', candidate_class='A_original')
        parent = auxiliary['pass_parents'][0]['global_parent_passes'][0]
        self.assertEqual(-50., parent['start_s_in_matched_scope'])
        self.assertTrue(parent['source_horizon_pass_context_complete'])
        self.assertEqual('real-raw-hash', parent['source_windows_sha256'])
        self.assertEqual(original, clipped)


if __name__ == '__main__':
    unittest.main()
