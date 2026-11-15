from pathlib import Path
from copy import deepcopy
from types import SimpleNamespace
import hashlib
import json
import shutil
import sys
import unittest
import uuid

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools import constellation_report as frozen
from tools.constellation_report_publish import (classify_claims, merge_claims, compact_text, compact_guard_lines,
    read_source, publish, verify_detail_evidence, PublicationError, CRITICAL_ROLES, CLASS_LABELS)

STUDY = next(path for path in ORBIT.parents if path.name == '20261115_orbit_constellation_search')


def claim(identity, section='original', sentence='[공통] 명시한 범위의 시험 결과다.', klass='common'):
    return {'claim_id': identity, 'section': section, 'sentence': sentence, 'number': {}, 'run': 'synthetic-unit-fixture',
            'scope': 'unit test only', 'class': klass, 'source_class': klass, 'reported_class': klass,
            'status': 'supported_in_stated_scope', 'evidence': []}


def classification():
    return {'source_goal_sha256': 'old-goal', 'latest_observed_goal_sha256': 'new-goal',
        'search_rounds': [{'case_id': 'combined', 'source_class': 'A', 'reported_class': 'B'},
                          {'case_id': 'phase', 'source_class': 'A', 'reported_class': 'A'}],
        'original': {'case_id': 'original', 'source_class': 'A_original', 'reported_class': 'A_original'}}


def fixture():
    selected = ['combined', 'phase', 'altitude']
    claims, statements, main_ids, rows = [], [], [], []
    for section in frozen.SECTION_ORDER:
        if section == 'preservation':
            continue
        identity = 'problem_' + section if section in ['P1', 'P2', 'P3', 'P4', 'P5'] else 'main_' + section
        sentence = '[공통] 명시한 범위에서 대조했다.'
        claims.append(claim(identity, section, sentence)); statements.append({'claim_id': identity, 'scope_tags': []}); main_ids.append(identity)
    roles = {}
    text_by_role = {'classification_latest': '[Class B·제안서와 다름] 실행 분류는 계보로만 보존한다.',
        'valid_one_day_vs_annual_convergence': '[공통] 하루 동일 역학 대조와 연간 수렴 실패는 범위가 다르다.',
        'representation_failures': '[공통] 표현 검사 실패를 보존했다.',
        'annual_right_censor': '[공통] 연간 대기 시간의 우측 검열을 보존했다.'}
    for role in CRITICAL_ROLES:
        identity = 'critical_' + role
        claims.append(claim(identity, 'limitations', text_by_role.get(role, '[공통] 가정과 미검증 범위를 명시했다.')))
        statements.append({'claim_id': identity, 'scope_tags': list(frozen.DISCLOSURES) if role == CRITICAL_ROLES[0] else []})
        roles[role] = identity; main_ids.append(identity)
    for sid in selected:
        for metric in (*frozen.GUARDS, *frozen.N8):
            index = len(rows)
            klass = 'B' if sid in ['combined', 'altitude'] else 'A'
            rows.append({'source_case_id': sid, 'metric': metric, 'class': klass, 'label': metric,
                         'short_label': sid, 'unit': '단위', 'status': 'failed' if metric == 'point_year' else 'passed'})
            row = claim('guard_' + str(index), 'preservation', klass=klass)
            row['number'] = {'nominal': {'original': 10, 'candidate': 9, 'candidate_minus_original': -1},
                             'median30': {'original': 11, 'candidate': 10, 'candidate_minus_original': -1}}
            claims.append(row)
    typed = {'statements': statements, 'guard_comparisons': rows}
    publication = {'main_claim_ids': main_ids, 'critical_roles': roles, 'maximum_main_nonblank_lines': 120}
    return typed, publication, claims, selected


class CompactPublicationTests(unittest.TestCase):
    def test_latest_B_class_always_discloses_proposal_departure(self):
        raw = claim('combined_result', klass='A', sentence='[Class A] 계절 수치다. [Class A] 채택은 대기다.')
        raw['run'] = 'combined'
        result = classify_claims([raw], {}, classification())[0]
        self.assertEqual('A', result['source_class']); self.assertEqual('B', result['reported_class'])
        self.assertEqual(2, result['sentence'].count('[Class B·제안서와 다름]'))
        self.assertEqual('A', raw['class'])

    def test_exact120_phase_candidate_remains_A(self):
        raw = claim('phase_result', klass='A', sentence='[Class A] 위상 후보 수치다.')
        result = classify_claims([raw], {}, classification())[0]
        self.assertEqual('A', result['class']); self.assertNotIn('Class B', result['sentence'])

    def test_true_gap_trial_is_B_with_separate_original_parent(self):
        raw = claim('true_gap_nominal_corners_original', klass='A_original', sentence='[Class A·원안] 간격 교란 결과다.')
        result = classify_claims([raw], {}, classification())[0]
        self.assertEqual('A_original', result['parent_source_class'])
        self.assertEqual('A', result['source_class']); self.assertEqual('B', result['class'])

    def test_guard_derives_source_class_from_typed_parent_case(self):
        raw = claim('guard_0', klass='B', sentence='[Class B·규격 변경] 실제 가드다.')
        result = classify_claims([raw], {'guard_comparisons': [{'source_case_id': 'combined'}]}, classification())[0]
        self.assertEqual('A', result['source_class']); self.assertEqual('B', result['reported_class'])

    def test_conflicting_detail_numbers_cannot_replace_primary(self):
        left = claim('same'); right = deepcopy(left); right['number'] = {'different': 1}
        with self.assertRaisesRegex(PublicationError, 'changed result'):
            merge_claims([left], [right])

    def test_identical_detail_claim_is_deduplicated(self):
        left = claim('same')
        self.assertEqual([left], merge_claims([left], [deepcopy(left)]))

    def test_compact_report_preserves21metrics_and_failed_values(self):
        typed, publication, claims, selected = fixture()
        report, count = compact_text({}, typed, publication, claims, frozen, selected)
        self.assertLessEqual(count, 120)
        self.assertEqual(21, report.count(' — '))
        self.assertIn('판정 미충족', report)
        self.assertIn('원안 10단위 → 후보 9단위', report)
        self.assertIn('[Class B·제안서와 다름]', report)
        self.assertNotIn('|', report)

    def test_missing_problem_verdict_is_rejected(self):
        typed, publication, claims, selected = fixture(); publication['main_claim_ids'].remove('problem_P1')
        with self.assertRaisesRegex(PublicationError, 'P1-P5'):
            compact_text({}, typed, publication, claims, frozen, selected)

    def test_critical_failure_cannot_be_hidden_only_in_details(self):
        typed, publication, claims, selected = fixture()
        publication['main_claim_ids'].remove(publication['critical_roles']['representation_failures'])
        with self.assertRaisesRegex(PublicationError, 'hidden'):
            compact_text({}, typed, publication, claims, frozen, selected)

    def test_annual_failure_cannot_be_replaced_with_broad_pass(self):
        typed, publication, claims, selected = fixture()
        identity = publication['critical_roles']['valid_one_day_vs_annual_convergence']
        next(row for row in claims if row['claim_id'] == identity)['sentence'] = '[공통] 정확도는 통과했다.'
        with self.assertRaisesRegex(PublicationError, 'failed annual'):
            compact_text({}, typed, publication, claims, frozen, selected)

    def test_right_censor_disclosure_cannot_be_omitted(self):
        typed, publication, claims, selected = fixture()
        identity = publication['critical_roles']['annual_right_censor']
        next(row for row in claims if row['claim_id'] == identity)['sentence'] = '[공통] 대기 값은 정확하다.'
        with self.assertRaisesRegex(PublicationError, 'censoring'):
            compact_text({}, typed, publication, claims, frozen, selected)

    def test_guard_missing_one_metric_is_rejected(self):
        typed, publication, claims, selected = fixture(); typed['guard_comparisons'].pop()
        with self.assertRaisesRegex(PublicationError, 'all21'):
            compact_text({}, typed, publication, claims, frozen, selected)

    def test_scope_disclosures_must_also_appear_in_main(self):
        typed, publication, claims, selected = fixture()
        for row in typed['statements']:
            row['scope_tags'] = []
        with self.assertRaisesRegex(PublicationError, 'scope disclosure'):
            compact_text({}, typed, publication, claims, frozen, selected)

    def test_unknown_main_claim_is_rejected(self):
        typed, publication, claims, selected = fixture(); publication['main_claim_ids'].append('not-real')
        with self.assertRaisesRegex(PublicationError, 'source missing'):
            compact_text({}, typed, publication, claims, frozen, selected)

    def test_table_or_multiline_payload_is_rejected(self):
        typed, publication, claims, selected = fixture(); claims[0]['sentence'] = '[공통] | 표 | 값 |'
        with self.assertRaisesRegex(PublicationError, 'single-line'):
            compact_text({}, typed, publication, claims, frozen, selected)

    def test_changed_source_and_existing_report_are_rejected(self):
        folder = STUDY / 'control/publication_unit_fixtures' / uuid.uuid4().hex / '20261115_orbit_constellation_search'
        folder.mkdir(parents=True)
        try:
            (folder / 'source.json').write_text('{"real":1}', encoding='utf8')
            with self.assertRaisesRegex(PublicationError, 'changed'):
                read_source(folder, {'path': 'source.json', 'sha256': '0' * 64})
            (folder / 'REPORT_KO.md').write_text('protected existing report', encoding='utf8')
            (folder / 'publication.json').write_text('{}', encoding='utf8')
            with self.assertRaisesRegex(PublicationError, 'overwrite'):
                publish(folder, 'publication.json')
            self.assertEqual('protected existing report', (folder / 'REPORT_KO.md').read_text())
        finally:
            target = folder.parent.resolve()
            self.assertTrue(target.is_relative_to((STUDY / 'control/publication_unit_fixtures').resolve()))
            shutil.rmtree(target)

    def test_extra_detail_claim_cannot_hide_missing_or_corrupt_evidence(self):
        folder = STUDY / 'control/publication_unit_fixtures' / uuid.uuid4().hex
        folder.mkdir(parents=True)
        try:
            p = folder / 'actual.json'; p.write_text('{"actual":1}', encoding='utf8')
            row = claim('detail')
            row['evidence'] = [{'path': 'actual.json', 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}]
            builder = SimpleNamespace(path=lambda name: folder / name)
            self.assertEqual(1, verify_detail_evidence([row], builder))
            p.write_text('{"actual":2}', encoding='utf8')
            with self.assertRaisesRegex(PublicationError, 'missing or changed'):
                verify_detail_evidence([row], builder)
            p.unlink()
            with self.assertRaisesRegex(PublicationError, 'missing or changed'):
                verify_detail_evidence([row], builder)
        finally:
            target = folder.resolve()
            self.assertTrue(target.is_relative_to((STUDY / 'control/publication_unit_fixtures').resolve()))
            shutil.rmtree(target)


if __name__ == '__main__':
    unittest.main()
