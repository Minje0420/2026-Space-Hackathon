from pathlib import Path
import sys
import unittest

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_annual_native_refined import unique_actual_parent_run_ids


class RefinedAnnualIdentityTests(unittest.TestCase):
    def test_joint_external_run_is_counted_once_not_once_per_satellite(self):
        specs = [{'source_artifacts': {'actual_parent_runs': [
            {'actual_run_id': 'one-actual-joint-run', 'satellite_id': sid} for sid in ['A', 'B', 'C']],
            'upstream_original_coast_actual_run_ids': ['old-A', 'old-B', 'old-C']}}]
        self.assertEqual(['one-actual-joint-run'], unique_actual_parent_run_ids(specs))

    def test_each_force_case_preserves_its_distinct_actual_source_identity(self):
        specs = [{'source_artifacts': {'actual_parent_runs': [{'actual_run_id': 'actual-'+str(index)}]}}
                 for index in range(9)]
        self.assertEqual(9, len(unique_actual_parent_run_ids(specs)))
        self.assertEqual(['actual-'+str(index) for index in range(9)], unique_actual_parent_run_ids(specs[::-1]))


if __name__ == '__main__':
    unittest.main()
