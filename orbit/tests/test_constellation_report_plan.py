from pathlib import Path
from copy import deepcopy
import sys
import unittest

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.constellation_report_plan import (optional_scope_partition, require_main_plan, descriptor,
    local_path, CRITICAL_ROLES, IC_CLAIM, PlanError)


def fixture():
    statements = [{'claim_id': IC_CLAIM, 'text_template': '계절 계산은 연초 궤적에서 분기했다. 추가 힘 누적 계산과 구분한다.'}]
    roles = {}
    for role in CRITICAL_ROLES:
        identity = 'main_' + role
        roles[role] = identity
        statements.append({'claim_id': identity, 'text_template': '실제 근거 범위의 문장이다.'})
    plan = {'main_claim_ids': [row['claim_id'] for row in statements] + ['problem_' + key for key in ['P1', 'P2', 'P3', 'P4', 'P5']],
            'required_extra_main_claim_ids': [IC_CLAIM], 'critical_roles': roles}
    return plan, statements


class VersionedReportPlanTests(unittest.TestCase):
    def test_optional_cloud_extension_does_not_weaken_other_requirements(self):
        old = [{'id': 'holdout2024', 'status': 'pending'},
               {'id': 'cloud_holdout2024_and_SSO', 'status': 'pending'},
               {'id': 'finalist_no_control_annual_access', 'status': 'not_run'}]
        required, optional = optional_scope_partition(old)
        self.assertEqual(['holdout2024', 'finalist_no_control_annual_access'], [row['id'] for row in required])
        self.assertEqual('optional_not_run', optional[0]['status'])
        self.assertEqual('pending', old[1]['status'])

    def test_current_branch_disclosure_and_all_ten_roles_are_accepted(self):
        plan, statements = fixture()
        self.assertTrue(require_main_plan(plan, statements))

    def test_branch_disclosure_cannot_be_hidden_in_details(self):
        plan, statements = fixture(); plan['main_claim_ids'].remove(IC_CLAIM)
        with self.assertRaisesRegex(PlanError, 'relegated'):
            require_main_plan(plan, statements)

    def test_same_epoch_claim_cannot_replace_seasonal_branch_scope(self):
        plan, statements = fixture(); statements[0]['text_template'] = '계절 계산의 정확도를 확인했다.'
        with self.assertRaisesRegex(PlanError, 'accumulated'):
            require_main_plan(plan, statements)

    def test_one_missing_critical_role_is_rejected(self):
        plan, statements = fixture(); plan['critical_roles'].pop(next(iter(CRITICAL_ROLES)))
        with self.assertRaisesRegex(PlanError, 'ten critical'):
            require_main_plan(plan, statements)

    def test_problem_verdict_cannot_be_omitted(self):
        plan, statements = fixture(); plan['main_claim_ids'].remove('problem_P5')
        with self.assertRaisesRegex(PlanError, 'Every problem'):
            require_main_plan(plan, statements)

    def test_duplicate_or_unknown_main_identity_is_rejected(self):
        plan, statements = fixture(); plan['main_claim_ids'].append(IC_CLAIM)
        with self.assertRaisesRegex(PlanError, 'Duplicate main'):
            require_main_plan(plan, statements)
        plan, statements = fixture(); plan['main_claim_ids'].append('invented_value')
        with self.assertRaisesRegex(PlanError, 'actual typed'):
            require_main_plan(plan, statements)

    def test_publication_descriptors_preserve_exact_strict_shape(self):
        result = descriptor({'path': 'real.json', 'sha256': 'actual', 'read_scope': '2025'})
        self.assertEqual({'path': 'real.json', 'sha256': 'actual'}, result)

    def test_source_path_cannot_escape_new_root(self):
        root = ORBIT
        with self.assertRaisesRegex(PlanError, 'escapes'):
            local_path(root, '../../outside.json')


if __name__ == '__main__':
    unittest.main()
