"""Versioned actual-only publication preparation; never writes a final report.

Adds the reviewed seasonal-initial-state disclosure and separates optional
cloud extensions. Current preparation remains pending until explicit final
readiness, reviewed decisions,2024 sources and all physical evidence arrive.
The frozen Builder and17-test compact publisher are imported unchanged.
"""
from pathlib import Path
from copy import deepcopy
from datetime import datetime, timezone
import argparse
import ast
import hashlib
import importlib.util
import json
import re

ORBIT = Path(__file__).resolve().parents[1]
ROOT_NAME = '20261115_orbit_constellation_search'
BUILDER_SHA = '356dd1daeb2572cd264cba016bd907f7ecd48c88f09442aa690a211800e81011'
PUBLISHER_SHA = '311199da23c732513cb1217f5d25f7a134cbc460d93e580b43da287d827c941f'
IC_CLAIM = 'main_fullforce_initial_state_branch'
CRITICAL_ROLES = {'original_point_vs_region', 'classification_latest', 'valid_one_day_vs_annual_convergence',
    'representation_failures', 'annual_right_censor', 'S32_status', 'phase_holding_limit',
    'synthetic_clouds', 'representative_EOL', 'adoption_status'}


class PlanError(ValueError):
    pass


def require(value, message):
    if not value:
        raise PlanError(message)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def load(path):
    return json.loads(Path(path).read_text('utf8'))


def local_path(root, value):
    text = str(value).replace('\\', '/')
    if text.startswith('/') or re.match(r'^[A-Za-z]:/', text):
        marker = ROOT_NAME + '/'
        require(marker in text, 'Only the isolated root may supply report evidence')
        text = text.split(marker, 1)[1]
    path = root / text
    require(path.resolve().is_relative_to(root.resolve()), 'Report input escapes the isolated root')
    for node in [path, *path.parents]:
        if node == root:
            break
        require(not node.is_symlink() and not getattr(node, 'is_junction', lambda: False)(), 'Linked report input forbidden')
    return path


def source(root, value, scope='2025'):
    path = local_path(root, value)
    require(path.is_file(), 'Actual report source absent: ' + str(value))
    return {'path': path.relative_to(root).as_posix(), 'sha256': sha(path), 'read_scope': scope}


def checked_source(root, record, scope='2025'):
    actual = source(root, record['path'], scope)
    require(actual['sha256'] == record['sha256'], 'Explicit completion source SHA differs')
    return actual


def descriptor(record):
    return {key: record[key] for key in ['path', 'sha256']}


def save(root, value, document):
    path = local_path(root, value); path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf8') as stream:
        json.dump(document, stream, ensure_ascii=False, indent=2, allow_nan=False); stream.write('\n')
    return {'path': path.relative_to(root).as_posix(), 'sha256': sha(path)}


def ref(key, pointer):
    return {'source': key, 'pointer': pointer}


def scalar(key, pointer, unit=''):
    return {'format': 'scalar', 'value': ref(key, pointer), 'unit': unit}


def text(key, pointer):
    return {'format': 'text', 'value': ref(key, pointer)}


def ratio(key, numerator, denominator, unit='회', denominator_source=None):
    return {'format': 'ratio', 'numerator': ref(key, numerator),
            'denominator': ref(denominator_source or key, denominator), 'unit': unit, 'multiplier': False}


def scope_review(root):
    """Only cloud2025K63/N8 is mandatory; seasonal GMAT is a J2-state branch."""
    goal = root / 'control/GOAL.md'
    current = root / 'control/GOAL_POSTFREEZE_READ_V1.md'
    excerpts = []
    for path in [goal, current]:
        lines = path.read_text('utf8').splitlines()
        index = next(i for i, line in enumerate(lines) if '- Clouds with the proposal' in line)
        excerpt = '\n'.join(lines[index:index + 2])
        require('2024' not in excerpt and 'sun-synchronous' not in excerpt and 'SSO' not in excerpt,
                'Cloud optional correction conflicts with actual goal text')
        excerpts.append({'path': path.relative_to(root).as_posix(), 'sha256': sha(path), 'start_line': index + 1, 'excerpt': excerpt})
    audit_path = ORBIT / 'tools/constellation_completion_audit.py'
    audit_text = audit_path.read_text('utf8')
    tree = ast.parse(audit_text)
    function = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == 'clouds')
    audit_excerpt = ast.get_source_segment(audit_text, function)
    require("(2025,'K68_origin_lat0.0_lon0.0'),(2025,'N8_sites')" in audit_excerpt,
            'Frozen cloud audit no longer matches this scope correction')
    return {'status': 'accepted_scope_corrections_no_science_gate_change', 'goal_cloud_excerpts': excerpts,
        'frozen_S42': {'path': audit_path.relative_to(root).as_posix(), 'sha256': sha(audit_path),
                      'start_line': function.lineno, 'required_scopes': [[2025, 'K68_origin_lat0.0_lon0.0'], [2025, 'N8_sites']]},
        'cloud2024_and_SSO': {'status': 'optional_not_run', 'reason': 'Neither goal cloud bullet nor frozen S42 requires these extra comparison scopes.'},
        'physics_criteria_or_executions_changed': False}


def seasonal_sources(root):
    records = []
    original = load(root / 'stage4/original_and_SSO500/PROPAGATION_SUMMARY.json')
    require(original['status'] == 'passed' and len(original['cases']) == 10, 'Actual original seasonal sources incomplete')
    paths = [local_path(root, row['case_id']).parent / 'FORCE_CASE_COMPLETED.json' for row in original['cases']]
    manifest = load(root / 'control/FINALIST_STAGE4_FORCE_MANIFEST.json')
    require(manifest['status'] == 'passed' and len(manifest['cases']) == 14, 'Actual finalist seasonal sources incomplete')
    for row in manifest['cases']:
        path = local_path(root, row['force_completed_path'])
        require(sha(path) == row['force_completed_sha256'], 'Actual seasonal source hash changed')
        paths.append(path)
    require(len({path.resolve() for path in paths}) == 24, 'Seasonal source reuse must not inflate actual executions')
    for path in paths:
        record = load(path); parent = record['initial_state_source']
        offset = parent.get('source_state_offset_s', parent.get('offset_s'))
        require(record['status'] == 'passed' and offset in {14774400., 30585600.}, 'Seasonal branch time differs')
        require(parent['source_request_sha256'], 'Seasonal branch request identity is absent')
        if 'source_state_sha256' in parent:
            require(len(parent['source_state_sha256']) == 3, 'Seasonal cached state identity is absent')
        else:
            require(parent.get('mode') == 'fresh_J2_two_epoch_recalculation_after_cache_eviction'
                    and parent['propagator_metadata']['force_model'] == 'j2',
                    'Recalculated seasonal state is not the declared continuous Jan1 J2 branch')
        if 'seasonal_state_artifact_path' in parent:
            state_path = local_path(root, parent['seasonal_state_artifact_path'])
            require(state_path.is_file() and sha(state_path) == parent['seasonal_state_artifact_sha256'],
                    'Seasonal Cartesian-state artifact changed')
        records.append({'path': path.relative_to(root).as_posix(), 'sha256': sha(path), 'run_id': record['run_id'],
            'architecture': record['architecture'], 'season': record['season'], 'source_state_offset_s': offset,
            'initial_state_source': parent})
    return {'status': 'actual_metadata_and_frozen_source_scope_verified', 'actual_unique_cases': len(records), 'records': records,
        'interpretation': 'Fullforce seasonal90day runs branch from that season state of a continuous Jan1 J2 trajectory; not a Jan1 fullforce accumulated history.',
        'scope': 'Metadata and unchanged producer-code check; not a new propagation or reread of every trajectory array.'}


def require_main_plan(plan, statements):
    ids = [row['claim_id'] for row in statements]
    known = set(ids) | {'problem_' + key for key in ['P1', 'P2', 'P3', 'P4', 'P5']}
    require(len(ids) == len(set(ids)), 'Duplicate prepared statement ID')
    require(len(plan['main_claim_ids']) == len(set(plan['main_claim_ids'])), 'Duplicate main selection')
    require(set(plan['main_claim_ids']) <= known, 'Main statement has no actual typed preparation')
    require(IC_CLAIM in plan['main_claim_ids'] and IC_CLAIM in plan['required_extra_main_claim_ids'],
            'Seasonal J2-branch disclosure cannot be relegated to details')
    by_id = {row['claim_id']: row for row in statements}
    scope_sentence = by_id[IC_CLAIM]['text_template']
    require('연초' in scope_sentence and '분기' in scope_sentence and '추가 힘' in scope_sentence,
            'Seasonal branch and accumulated fullforce history must be distinguished')
    require(set(plan['critical_roles']) == CRITICAL_ROLES, 'All ten critical roles must remain explicit')
    require(set(plan['critical_roles'].values()) <= set(plan['main_claim_ids']), 'Critical main scope disclosure omitted')
    require({'problem_' + key for key in ['P1', 'P2', 'P3', 'P4', 'P5']} <= set(plan['main_claim_ids']), 'Every problem needs a visible final verdict')
    return True


def optional_scope_partition(pending):
    optional = [deepcopy(row) for row in pending if row['id'] == 'cloud_holdout2024_and_SSO']
    required = [deepcopy(row) for row in pending if row['id'] != 'cloud_holdout2024_and_SSO']
    for row in optional:
        row.update(status='optional_not_run', scope='Optional extra cloud2024/SSO study; outside the goal cloud requirement and frozen S42 mandatory2025K63/N8 scopes.')
    return required, optional


def prepare(root, version='v4', completion_index=None, require_ready=False):
    root = Path(root).resolve()
    require(root.name == ROOT_NAME and re.fullmatch(r'v[0-9]+', version), 'Fresh versioned preparation under the new root required')
    require(sha(ORBIT / 'tools/constellation_report.py') == BUILDER_SHA and sha(ORBIT / 'tools/constellation_report_publish.py') == PUBLISHER_SHA,
            'Frozen Builder or17-test publisher changed')
    frozen_path = root / 'control/FINALISTS_FROZEN_2025.json'
    require(sha(frozen_path) == frozen_path.with_suffix('.sha256').read_text().split()[0], 'Frozen selection changed')
    frozen = load(frozen_path)
    config = deepcopy(load(root / 'control/report_input_final_preparation_v3.json'))
    index = {} if completion_index is None else load(local_path(root, completion_index))
    science = None
    science_ref = None
    if index.get('science_readiness'):
        science_ref = checked_source(root, index['science_readiness'])
        science = load(root / science_ref['path'])
    design_keys = config['audit_design_keys']
    checks = {} if science is None else {row['id']: row for row in science['checks']}
    engineering_ready = all(checks.get(code + ':' + value, {}).get('status') == 'passed'
                            for value in design_keys.values() for code in ['S30', 'S31'])
    nominal_access_ready = all(checks.get('S32:' + value, {}).get('status') == 'passed' for value in design_keys.values())
    report_sources = {
        'one_day_historical': 'inputs/historical_gmat_day_review_v1/review_verdict.json',
        'fixed_convergence': 'stage3/original/continuous_convergence_nominal/FIXED_SEQUENCE_ASSESSMENT.json',
        'maintenance_failure530': 'inputs/maintenance_failure_snapshot_v1/MAINTENANCE_COMPLETED.json',
        'frozen_definitions': 'control/CONSTELLATION_DEFINITIONS.json',
        'upkeep_method': 'control/UPKEEP_METHOD.json',
    }
    for key, path in report_sources.items():
        config['sources'][key] = source(root, path)
    fixed, historic, failure = [load(root / report_sources[key]) for key in ['fixed_convergence', 'one_day_historical', 'maintenance_failure530']]
    require(fixed['status'] == 'not_converged' and failure['execution_status'] == 'passed' and failure['geometric_450_550km_pass'] is False,
            'Reviewed current numerical/engineering result differs')
    scope = scope_review(root); scope['seasonal_initial_conditions'] = seasonal_sources(root)
    scope_ref = save(root, f'control/REPORT_SCOPE_CORRECTIONS_{version}.json', scope)
    config['sources']['scope_corrections'] = source(root, scope_ref['path'])
    config['mandatory_pending'], config['optional_not_run'] = optional_scope_partition(config['mandatory_pending'])
    config['mandatory_pending'] = [row for row in config['mandatory_pending'] if row['id'] != 'convergence_final']
    config['completed_failed_diagnostics'] = [{'id': 'annual_numerical_convergence', 'status': 'not_converged',
        'source': config['sources']['fixed_convergence'], 'scope': 'Execution/actual raw audit completed; fixed numerical1m/.001 criterion failed, not a precision certification.'}]
    facts = {'status': 'current_actual_sources_not_goal_complete',
        'one_day_maximum_case_index': next(i for i, row in enumerate(historic['comparison']) if row['case_id'] == '03_original_500km'),
        'last_convergence_maximum_satellite': max(fixed['satellites'], key=lambda sid: fixed['satellites'][sid]['position_max_m']),
        'S32_status': 'completed_actual_nominal365_access' if nominal_access_ready else 'pending_actual_nominal365_access',
        'S32_status_ko': '명목 조건의 실제 연간 관측 성과 대조를 완료' if nominal_access_ready else '실제 연간 관측창과 성과 대조가 대기 중',
        'S32_readiness_source': None if science_ref is None else descriptor(science_ref),
        'other_finalist_adoption_status': 'pending_remaining_confirmation_and_physical_evidence',
        'B530_adoption_status': 'not_acceptable_under_required_height_guard',
        'S32_scope': 'Nine-condition engineering crossing analysis plus nominal365day observation comparison per finalist; remaining24coast30 access conditions not_run retained.',
    }
    facts_ref = save(root, f'control/REPORT_CURRENT_FACTS_{version}.json', facts)
    config['sources']['current_report_facts'] = source(root, facts_ref['path'])

    def add(identity, section, sentence, values=None, klass='common', sid=None, tags=(), evidence=()):
        source_class = klass
        if sid is not None:
            row = next(item for item in frozen['selected'] if item['case_id'] == sid)
            source_class = row['candidate_class']
        config['statements'].append({'claim_id': identity, 'section': section, 'class': klass,
            'source_class': source_class, 'reported_class': klass, **({'source_case_id': sid} if sid else {}),
            'run': sid or 'reviewed_actual_sources_' + version,
            'scope': '확인된 실제 실행 범위·합성 또는 근사 지점·현재 남은 확인은 별도 대기',
            'status': 'supported_in_stated_scope', 'text_template': sentence, 'values': values or {},
            'scope_tags': list(tags), 'evidence_sources': list(evidence)})

    add('main_original_counting', 'original',
        '원안의 연간 군집 통과 수는 {passes}이고 지점 기회 수는 {points}이다. 서로 다른 집계 단위를 하루 기회로 혼용하지 않는다.',
        {'passes': scalar('selection', '/baseline/nominal/pass_year_count', '회'),
         'points': scalar('selection', '/baseline/nominal/point_year_count', '회')}, evidence=('base',))
    add(IC_CLAIM, 'fullforce',
        '계절별 전체 힘 모델 계산은 연초부터 연속 전파한 단순 중력 궤적의 해당 계절 상태에서 분기했다. 연초부터 추가 힘을 누적한 궤적과 구분한다.',
        tags=('free_fullforce', 'free_j2', 'shared_geometry'), evidence=('scope_corrections',))
    i, sid = facts['one_day_maximum_case_index'], facts['last_convergence_maximum_satellite']
    add('main_numerical_scope', 'fullforce',
        '과거 동일 단순 역학의 하루 대조 최대 위치 차이는 {day}였다. 현재 연간 전체 힘 수렴의 마지막 비교 최대 위치·속도 차이는 {annual}, {velocity}로 고정 기준에서 실패했다. 서로 다른 검증 범위다.',
        {'day': scalar('one_day_historical', f'/comparison/{i}/position_max_m', 'm'),
         'annual': scalar('fixed_convergence', f'/satellites/{sid}/position_max_m', 'm'),
         'velocity': scalar('fixed_convergence', f'/satellites/{sid}/velocity_max_m_s', 'm/s')},
        tags=('diagnostic_failed',), evidence=('fixed_convergence', 'one_day_historical'))
    add('main_representation_failures', 'fullforce',
        '연간 무추력 관측 분석의 표현 검사 통과 비중은 {qualified}다. 실패 조건 {failed}는 관측 분석에 넣지 않았다. 이전의 성긴 자료 실패 비중 {old}도 보존했다.',
        {'qualified': ratio('inventory', '/annual/analyzed_cases', '/annual/planned_cases', '조건'),
         'failed': text('native15_representation', '/failed_cases'),
         'old': ratio('inventory', '/annual/old_native30_failed_cases', '/annual/planned_cases', '조건')},
        tags=('native30_coarse_failed', 'native15_actual_separate', 'diagnostic_failed'), evidence=('annual',))
    add('main_annual_censor', 'fullforce',
        '연간 전체 힘 자료 뒤의 미래 궤도는 만들지 않았다. 대기 시간의 우측 검열과 경계 밖 통과 맥락의 미식별 범위를 보존했다.',
        tags=('native15_actual_separate',), evidence=('annual',))
    add('main_S32_status', 'unrun',
        '후보별 무제어 연간 관측 성과는 현재 {status} 상태다. 공학적 최초 조건 위반과 실제 관측 성과의 완료 기간 대조를 구분한다.',
        {'status': text('current_report_facts', '/S32_status_ko')}, evidence=('current_report_facts',))
    add('main_wet_fuel_scope', 'upkeep',
        '연간 유지제어 전파는 {mass}의 일정 질량을 썼다. {years}년 연료는 초기 습윤 질량에 연간 속도변화의 누적량을 넣은 이상 로켓식 환산이다. 장기 질량 감소를 실제 전파한 결과가 아니다.',
        {'mass': scalar('upkeep_method', '/maintenance/fuel/initial_wet_mass_kg', 'kg'),
         'years': scalar('upkeep_method', '/maintenance/fuel/mission_years', '년')},
        tags=('wet50_five_year_ideal', 'controlled_budget'), evidence=('maintenance_original',))
    add('main_B530_height_failure', 'finalists',
        '높이를 바꾼 이 후보의 실제 유지제어는 실행했지만 높이 조건에서 탈락했다. 해당 조건의 위성별 최대 고도 중 확인된 값은 {b}, {c}다. 운용 채택 근거로 제시하지 않는다.',
        {'b': scalar('maintenance_failure530', '/WGS84_refined_height/sat-B/max_m', 'm'),
         'c': scalar('maintenance_failure530', '/WGS84_refined_height/sat-C/max_m', 'm')},
        klass='B', sid='search_b_altitude_ffb052c89fff', evidence=('classification',))
    add('main_adoption_status', 'unproven',
        '알려진 수용 조건 위반은 탈락으로 남기고 다른 후보의 미완료 확인은 대기로 남긴다. 데이터 전달 성공을 운용 채택으로 바꾸지 않는다.',
        evidence=('current_report_facts', 'maintenance_failure530'))
    add('main_proven', 'proven',
        '명시한 궤적에서 군집 통과와 지점 기회를 구분했고 실제 외부 전파·별도 관측 기하·원시 자료의 범위별 대조를 수행했다.',
        evidence=('native', 'independent', 'selection'))
    add('main_unproven', 'unproven',
        '실제 시설 성과, 실제 기상, 촬영·검출 성공과 자세 하드웨어의 운용 능력은 이 연구에서 입증하지 않았다.',
        evidence=('independent', 'cloud_original', 'adcs_original'))
    # Include optional actual illumination reference only in its own scope.
    optional = load(root / 'control/SUN_OPTIONAL_REPORT_INPUT_FRAGMENT_V1.json')
    config['sources'].update(optional['sources']); config['statements'].extend(optional['statements'])
    for row in config['statements']:
        if row['claim_id'] == 'cloud_interpretation':
            row['text_template'] += ' 독립 기회 가정과 날짜 연속 가정을 구분해 계산했다.'
            row.setdefault('evidence_sources', []).append('cloud_finalists')
        if row['claim_id'] == 'annual_convergence_scope':
            row['text_template'] = '출력 표현 검사와 연간 궤도 수치 수렴은 별도다. 실제 고정된 마지막 단계까지 비교했고 수치 수렴 실패를 보존했다.'
            row.setdefault('evidence_sources', []).append('fixed_convergence')
        if row['claim_id'] == 'pending_actual_scope':
            row['text_template'] = '완료한 실행, 실패한 기준, 미완료된 확인을 구분한다. 개별 단계의 현재 상태는 실제 원문과 대기 목록에 연결한다.'
            row.setdefault('evidence_sources', []).append('current_report_facts')

    guards = load(root / 'control/GUARD_COMPARISONS_2025_PREPARATION_V1.json')
    labels = load(root / 'control/GUARD_DISPLAY_LABELS_KO_V1.json')['N8_labels']
    config['guard_comparisons'] = deepcopy(guards['guard_comparisons'])
    for row in config['guard_comparisons']:
        if row['metric'] in labels:
            row['label'] = labels[row['metric']]
    guard_inventory = [{'source_case_id': row['source_case_id'], 'metric': row['metric'], 'status': 'actual_values_prepared'} for row in config['guard_comparisons']]
    for selected in frozen['selected']:
        guard_inventory.append({'source_case_id': selected['case_id'], 'metric': 'lifetime25', 'status': 'pending_actual_coast_terminal_or_censor', 'numeric_placeholder': None})

    provisional = {
        'P1': ('improved', '겨울 일부 군집·지점 지표는 개선했지만 모든 월·모든 지표를 해결한 것은 아니다.'),
        'P2': ('not_solved_tested_scope', '현재 확인된 연간 명목·짝별 지점 및 통과 배수 조건을 함께 충족한 후보는 없다.'),
        'P3': ('improved', '지점·날짜와 대기 지표의 수치 개선은 있지만 공학 조건 위반과 다른 연도 확인을 분리해야 한다.'),
        'P4': ('improved', '엄격 통과 수의 수치 개선은 있으나 모든 물리 조건을 통과한 채택안으로 확정하지 않았다.'),
        'P5': ('improved', '실제 유지제어 예산과 수명을 분석했고 수용 조건 위반도 확인했다. 남은 물리 계산을 기다린다.'),
    }
    decision_doc = {'status': 'provisional2025_only_not_final_decisions', 'problems': {key: {
        'outcome': 'pending' if key != 'P2' else value[0], 'provisional_2025_outcome': value[0],
        'reason': value[1], 'final_confirmation_pending': True} for key, value in provisional.items()}}
    decisions_ref = save(root, f'control/REPORT_PROBLEM_DECISIONS_{version}.json', decision_doc)
    config['sources']['problem_decisions'] = source(root, decisions_ref['path'])
    config['problem_conclusions'] = {key: {'outcome': value['outcome'], 'verdict_source': ref('problem_decisions', '/problems/' + key + '/outcome'),
        'reason_template': value['reason'], 'values': {}, 'class': 'common', 'run': 'actual2025_preparation_only',
        'scope': '현재 이천이십오년 시험 범위의 잠정 판정·최종 다른 연도와 물리 확인 대기'} for key, value in decision_doc['problems'].items()}
    config['science_readiness_source'] = None
    # Final artifacts are supplied explicitly. A non-null2024 reference is read
    # only after the immutable2025 selection check above; no new selection runs.
    explicit_pending = []
    if not engineering_ready:
        explicit_pending.append('full_Stage3_upkeep_and_coast_sources')
    if not nominal_access_ready:
        explicit_pending.append('nominal_S32_finalists_actual365_access')
    for key, record in index.get('additional_sources', {}).items():
        config['sources'][key] = checked_source(root, record, record.get('read_scope', '2025'))
    if index.get('complete_guard_comparisons'):
        record = checked_source(root, index['complete_guard_comparisons'])
        data = load(root / record['path']); config['guard_comparisons'] = data['guard_comparisons']
        config['sources'].update(data.get('sources', {}))
        guard_inventory = [{'source_case_id': row['source_case_id'], 'metric': row['metric'], 'status': 'actual_values_prepared'} for row in config['guard_comparisons']]
    else:
        explicit_pending.append('actual_lifetime25_guard_rows3')
    required_ids = [frozen['original_spec']['case_id'], *[row['case_id'] for row in frozen['selected']]]
    holdout = index.get('confirmation2024', {})
    for case in required_ids:
        if not holdout.get(case):
            explicit_pending.append('confirmation2024:' + case)
        else:
            record = checked_source(root, holdout[case], '2024_outcome')
            data = load(root / record['path'])
            require(data['year'] == 2024 and data['source_case_id'] == case and data['robust_SSO']['status'] == 'completed', 'Final holdout source incomplete')
            config['sources']['final2024_' + case] = record
    if index.get('final_problem_decisions'):
        record = checked_source(root, index['final_problem_decisions'])
        data = load(root / record['path']); require(data['status'] == 'final_reviewed', 'Final problem decisions are not reviewed')
        config['sources']['final_problem_decisions'] = record
        for key in ['P1', 'P2', 'P3', 'P4', 'P5']:
            row = deepcopy(data['problems'][key]); require(row['outcome'] in {'solved', 'improved', 'not_solved_tested_scope'}, 'Final outcome is pending or overclaims impossibility')
            row.update(verdict_source=ref('final_problem_decisions', '/problems/' + key + '/outcome'))
            config['problem_conclusions'][key] = row
    else:
        explicit_pending.append('final_reviewed_problem_decisions')
    config['statements'].extend(index.get('additional_statements', []))
    replacements = index.get('replacement_statements', {})
    for identity, replacement in replacements.items():
        require(identity == replacement['claim_id'], 'Replacement statement ID differs')
        matches = [i for i, row in enumerate(config['statements']) if row['claim_id'] == identity]
        require(len(matches) == 1, 'Only one existing typed report statement may be explicitly replaced')
        config['statements'][matches[0]] = deepcopy(replacement)
    if science_ref is not None:
        config['sources']['final_science_readiness'] = science_ref
        if not explicit_pending:
            config['science_readiness_source'] = 'final_science_readiness'
    else:
        explicit_pending.append('science_only_actual_readiness')

    main_ids = ['main_original_counting', 'report_original_pass_rate', 'report_original_visible', 'report_original_daily',
        'report_original_strict', 'report_original_latency', 'report_original_ratio', 'report_original_capacity',
        'report_solar_zero', 'report_loose_bound_month_12', 'sun_optional_annual_25', 'sun_optional_annual_20',
        'actual_search_execution', 'actual_search_C_scope', 'latest_goal_classification_link',
        *['problem_' + key for key in ['P1', 'P2', 'P3', 'P4', 'P5']],
        *[row['case_id'] + '_architecture' for row in frozen['selected']], 'combined_latest_classB_departure', 'main_B530_height_failure',
        'original_upkeep_complete', 'original_upkeep_delta_v', 'main_wet_fuel_scope', 'original_lifetime_execution', 'original_lifetime_maximum',
        'adcs_original_K68_origin_lat0.0_lon0.0', 'actual_native_runs', IC_CLAIM, 'native_shared_geometry_limit',
        'main_numerical_scope', 'main_representation_failures', 'main_annual_censor', 'annual_original_A0.25_F150',
        'actual_independent_total', 'cloud_original_K63_scenario_0', 'cloud_interpretation', 'cloud_frozen_transition_limit',
        'main_proven', 'main_unproven', 'main_adoption_status', 'phase_population_limit',
        'coordinate_element_diagnostic', 'independent_backend_limit', 'main_S32_status']
    roles = {'original_point_vs_region': 'main_original_counting', 'classification_latest': 'combined_latest_classB_departure',
        'valid_one_day_vs_annual_convergence': 'main_numerical_scope', 'representation_failures': 'main_representation_failures',
        'annual_right_censor': 'main_annual_censor', 'S32_status': 'main_S32_status', 'phase_holding_limit': 'phase_population_limit',
        'synthetic_clouds': 'cloud_interpretation', 'representative_EOL': 'original_lifetime_maximum', 'adoption_status': 'main_adoption_status'}
    plan = {'plan_status': 'pending_actual_final_sources' if explicit_pending else 'eligible_for_full_in_memory_validation',
        'classification_source': descriptor(config['sources']['classification']), 'frozen_builder_sha256': BUILDER_SHA,
        'detail_claim_sources': [descriptor(source(root, 'report_fragments/CLAIMS_FINAL_PREPARATION_v2.json')),
                                descriptor(source(root, 'report_fragments/CLAIMS_CONFIRMATION_2025_V1.json'))],
        'main_claim_ids': main_ids, 'critical_roles': roles, 'required_extra_main_claim_ids': [IC_CLAIM],
        'maximum_main_nonblank_lines': 120, 'mandatory_pending': explicit_pending,
        'optional_not_run': config['optional_not_run'], 'guard_inventory63': guard_inventory,
        'reporting_policy': 'Every reported B sentence states proposal departure; source A is historical execution lineage only.'}
    require_main_plan(plan, config['statements'])
    require(len(guard_inventory) == 63, 'The plan must list all63 guard slots without invented numeric values')
    config['scope'] = 'Versioned actual-only final publication preparation; incomplete final inputs remain pending.'
    config['created_at_utc'] = datetime.now(timezone.utc).isoformat()
    input_ref = save(root, f'control/report_input_final_preparation_{version}.json', config)
    plan['extended_report_input'] = input_ref
    plan_ref = save(root, f'control/REPORT_PUBLICATION_PLAN_{version}.json', plan)
    validation = {'status': 'pending', 'scope': 'preparation/science readiness only, not complete-goal audit or publication',
        'input': input_ref, 'publication_plan': plan_ref, 'scope_correction': scope_ref, 'main_claims_selected': len(main_ids),
        'expected_main_nonblank_lines_before_optional_extra_claims': 4 + 20 + len(main_ids) + 21,
        'guard_slots': 63, 'numeric_guard_rows_ready': len(config['guard_comparisons']), 'critical_roles': roles,
        'required_extra_main_claim_ids': [IC_CLAIM], 'mandatory_pending': explicit_pending, 'optional_not_run': config['optional_not_run'],
        'frozen_Builder_and_publisher_unchanged': True, 'final_REPORT_written': False, 'source_selection_or_physics_modified': False}
    if not explicit_pending:
        spec = importlib.util.spec_from_file_location('report_publisher_unchanged', ORBIT / 'tools/constellation_report_publish.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        try:
            result = module.prepare(root, plan)
            validation.update(status='ready_to_publish_science_only', actual_main_nonblank_lines=result['main_nonblank_lines'])
        except Exception as error:
            validation.update(status='failed_in_memory_final_validation', error=str(error))
    readiness_ref = save(root, f'control/REPORT_PREPARATION_READINESS_{version}.json', validation)
    return {'status': validation['status'], 'readiness': readiness_ref, 'input': input_ref, 'plan': plan_ref,
            'final_REPORT_written': False, 'exit_code': 0 if not require_ready or validation['status'] == 'ready_to_publish_science_only' else 2}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True); parser.add_argument('--version', default='v4')
    parser.add_argument('--completion-index'); parser.add_argument('--require-ready', action='store_true')
    args = parser.parse_args()
    result = prepare(args.root, args.version, args.completion_index, args.require_ready)
    print(json.dumps(result)); raise SystemExit(result['exit_code'])
