"""Compact final publication around the unchanged evidence-bound Builder.

The Builder's final science-only checks run first, in memory. All resulting
claims and detailed Korean text are preserved. Only presentation is condensed:
explicit main_claim_ids and21 guard-metric groups. This module runs no science,
selects no candidate and never rewrites an existing report.
"""
from pathlib import Path
from copy import deepcopy
from datetime import datetime, timezone
from collections import defaultdict
import argparse
import hashlib
import importlib.util
import json
import re

ORBIT = Path(__file__).resolve().parents[1]
ROOT_NAME = '20261115_orbit_constellation_search'
CRITICAL_ROLES = ('original_point_vs_region', 'classification_latest',
    'valid_one_day_vs_annual_convergence', 'representation_failures', 'annual_right_censor',
    'S32_status', 'phase_holding_limit', 'synthetic_clouds', 'representative_EOL', 'adoption_status')
CLASS_LABELS = {'A_original': 'Class A·원안', 'A': 'Class A', 'B': 'Class B·제안서와 다름',
    'C_future': 'Class C·향후 구조 변경', 'SSO_reference': 'SSO 비교군',
    'common': '공통', 'historical_reference_outside_search': '검색 범위 밖 비교군'}


class PublicationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise PublicationError(message)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def read_source(root, reference):
    require(set(reference) == {'path', 'sha256'}, 'Publication sources need an exact path/SHA')
    root = Path(root).resolve()
    path = root / reference['path']
    require(not Path(reference['path']).is_absolute() and path.resolve().is_relative_to(root), 'Publication source escapes the new root')
    for node in [path, *path.parents]:
        if node == root:
            break
        require(not node.is_symlink() and not getattr(node, 'is_junction', lambda: False)(), 'Linked publication source forbidden')
    require(path.is_file() and sha(path) == reference['sha256'], 'Publication source missing or changed')
    try:
        return json.loads(path.read_text('utf8'))
    except (ValueError, UnicodeError) as error:
        raise PublicationError('Publication source is corrupt') from error


def classify_claims(claims, typed_input, classification):
    """Latest report labels overlay, retaining immutable source-class lineage."""
    statements = {row['claim_id']: row for row in typed_input.get('statements', [])}
    all_rows = classification['search_rounds'] + [classification['original']]
    by_id = {row['case_id']: row for row in all_rows}
    output = []
    for original in claims:
        row = deepcopy(original)
        statement = statements.get(row['claim_id'], {})
        source_class = statement.get('source_class', row.get('source_class', row['class']))
        cid = statement.get('source_case_id', row.get('source_case_id'))
        if row['claim_id'].startswith('guard_'):
            try:
                guard = typed_input['guard_comparisons'][int(row['claim_id'].removeprefix('guard_'))]
            except (ValueError, KeyError, IndexError) as error:
                raise PublicationError('Guard claim has no typed comparison source') from error
            cid = guard['source_case_id']
        if cid is None:
            combined_text = row['claim_id'] + ' ' + str(row['run'])
            cid = next((key for key in by_id if key in combined_text), None)
        reported = statement.get('reported_class', row.get('reported_class', row['class']))
        if cid in by_id:
            source_class = by_id[cid]['source_class']
            reported = by_id[cid]['reported_class']
        if row['claim_id'].startswith('true_gap_nominal_corners_'):
            row['parent_reported_class'] = reported
            row['parent_source_class'] = source_class
            # Every corner deliberately changes the parent spacing. The raw
            # experiment class was A at500/40, B at530/40 under the old goal.
            source_class = 'A' if source_class in {'A_original', 'A'} else source_class
            reported = 'B'
        require(source_class in CLASS_LABELS and reported in CLASS_LABELS, 'Known source/reported class required')
        old_label = re.escape(row['sentence'].split(']', 1)[0] + ']') if row['sentence'].startswith('[') else None
        sentence = row['sentence']
        if old_label:
            sentence = re.sub(old_label, '[' + CLASS_LABELS[reported] + ']', sentence)
        else:
            sentence = '[' + CLASS_LABELS[reported] + '] ' + sentence
        if reported == 'B':
            # Each sentence, including supplementary fragments, states the
            # proposal departure. A raw A label is provenance, not permission.
            sentence = sentence.replace('[Class B·규격 변경]', '[Class B·제안서와 다름]')
            require('제안서와 다름' in sentence, 'Every Class B claim must disclose departure')
        row.update(sentence=sentence, source_class=source_class, reported_class=reported, **{'class': reported})
        if cid is not None:
            row['source_case_id'] = cid
        row['reporting_classification'] = {'source_goal_sha256': classification['source_goal_sha256'],
            'latest_goal_sha256': classification['latest_observed_goal_sha256'], 'raw_files_untouched': True}
        output.append(row)
    return output


def merge_claims(primary, additional):
    result = list(primary)
    by_id = {row['claim_id']: row for row in result}
    require(len(by_id) == len(result), 'Duplicate primary claim IDs')
    for row in additional:
        if row['claim_id'] in by_id:
            old = by_id[row['claim_id']]
            for key in ['number', 'run', 'scope', 'class']:
                require(row[key] == old[key], 'Conflicting detail claim would hide a changed result')
        else:
            by_id[row['claim_id']] = row
            result.append(row)
    return result


def verify_detail_evidence(claims, builder):
    """Additional numerical claims still need actual unchanged evidence files."""
    verified = {}
    required = {'claim_id', 'sentence', 'number', 'run', 'scope', 'class', 'status', 'evidence'}
    for row in claims:
        require(required <= set(row) and row['evidence'], 'Detailed claim lacks its explicit evidence')
        for item in row['evidence']:
            path = builder.path(item['path'])
            if path in verified:
                require(verified[path] == item['sha256'], 'Conflicting SHA for one detailed evidence path')
                continue
            require(path.is_file() and sha(path) == item['sha256'], 'Detailed numerical evidence is missing or changed')
            verified[path] = item['sha256']
    return len(verified)


def compact_guard_lines(guard_rows, claims, selected_ids, module):
    by_id = {row['claim_id']: row for row in claims}
    groups = defaultdict(list)
    seen = set()
    for index, row in enumerate(guard_rows):
        require(row['source_case_id'] in selected_ids, 'Unexpected non-finalist guard comparison')
        key = (row['source_case_id'], row['metric'])
        require(key not in seen, 'Duplicate guard comparison row')
        seen.add(key)
        groups[row['metric']].append((row, by_id['guard_' + str(index)]))
    metrics = (*module.GUARDS, *module.N8)
    for sid in selected_ids:
        require(all((sid, metric) in seen for metric in metrics), 'Every finalist needs all21 actual guard comparisons')
    lines = []
    for metric in metrics:
        entries = []
        for row, claim in sorted(groups[metric], key=lambda item: selected_ids.index(item[0]['source_case_id'])):
            parts = []
            for scope, label in [('nominal', '명목'), ('median30', '위상 중앙값'), ('physical', '물리')]:
                if scope in claim['number']:
                    value = claim['number'][scope]
                    unit = row.get('unit', '')
                    parts.append(label + ' 원안 ' + module.number(value['original']) + unit + ' → 후보 ' + module.number(value['candidate']) + unit)
            require(parts, 'Guard comparison cannot hide an unidentified original/candidate value')
            label = CLASS_LABELS[claim['reported_class']]
            identifier = row.get('short_label', row['source_case_id'])
            require('\n' not in identifier and '|' not in identifier, 'One-line candidate label required')
            status = {'passed': '충족', 'failed': '미충족', 'pending': '대기'}.get(row['status'], row['status'])
            entries.append('[' + label + '] ' + identifier + ': ' + '; '.join(parts) + '; 판정 ' + status + ' [' + claim['claim_id'] + ']')
        lines.append('- [공통] ' + groups[metric][0][0]['label'] + ' — ' + '. '.join(entries) + '.')
    return lines


def compact_text(full, typed_input, publication, claims, module, selected_ids):
    by_id = {row['claim_id']: row for row in claims}
    selected = publication['main_claim_ids']
    require(len(set(selected)) == len(selected), 'Main claim IDs must be explicit and unique')
    require(all(key in by_id for key in selected), 'Main claim source missing')
    required = {'problem_' + key for key in ['P1', 'P2', 'P3', 'P4', 'P5']}
    require(required <= set(selected), 'Each P1-P5 final verdict must be shown in the main report')
    roles = publication['critical_roles']
    require(set(roles) == set(CRITICAL_ROLES), 'Critical scope disclosure role missing')
    require(all(identity in selected for identity in roles.values()), 'Critical disclosure was hidden in the detailed appendix')
    text_by_role = {key: by_id[identity]['sentence'] for key, identity in roles.items()}
    require('하루' in text_by_role['valid_one_day_vs_annual_convergence'] and '연간' in text_by_role['valid_one_day_vs_annual_convergence']
            and '실패' in text_by_role['valid_one_day_vs_annual_convergence'], 'One-day matched validation and failed annual convergence must stay separate')
    require('실패' in text_by_role['representation_failures'], 'Fixed representation failure cannot be omitted')
    require('검열' in text_by_role['annual_right_censor'], 'Annual latency censoring must remain explicit')
    require('제안서와 다름' in text_by_role['classification_latest'], 'Latest Class B departure must remain explicit')
    statements = {row['claim_id']: row for row in typed_input.get('statements', [])}
    tags = {tag for key in selected for tag in statements.get(key, {}).get('scope_tags', [])}
    require(module.DISCLOSURES <= tags, 'A mandatory scientific scope disclosure was relegated entirely to details')
    sections = defaultdict(list)
    for identity in selected:
        row = by_id[identity]
        require('section' in row, 'Compact claims must carry an explicit report section')
        require('\n' not in row['sentence'] and '|' not in row['sentence'], 'Short single-line claims required')
        sections[row['section']].append('- ' + row['sentence'] + ' [' + identity + ']')
    guards = compact_guard_lines(typed_input['guard_comparisons'], claims, selected_ids, module)
    sections['preservation'].extend(guards)
    require(all(sections[section] for section in module.SECTION_ORDER), 'Compact report is missing a mandatory section')
    lines = ['# 궤도 군집 검증 최종 보고', '',
        '- [공통] 수치는 명시된 시뮬레이션 범위다. 후보 채택 판정과 실제 촬영·검출 성공을 구분한다.',
        '- [공통] 각 문장 끝의 식별자는 CLAIMS.json의 수치·실행·범위·원문 해시로 연결된다. 전체 근거는 REPORT_DETAILS_KO.md에 보존했다.']
    for section in module.SECTION_ORDER:
        lines += ['- [공통] ' + module.TITLES[section] + ':', *sections[section]]
    limit = publication.get('maximum_main_nonblank_lines', 120)
    require(80 <= limit <= 140, 'Main line budget must remain a compact presentation range')
    count = sum(bool(line.strip()) for line in lines)
    require(count <= limit, 'Main report exceeds its explicit line budget; trim main selection without dropping critical evidence')
    output = '\n'.join(lines) + '\n'
    require(not re.search(r'^\s*\|.*\|\s*$', output, re.M), 'Markdown table forbidden')
    return output, count


def prepare(root, publication):
    root = Path(root).resolve()
    require(root.name == ROOT_NAME, 'Publication must stay in the new study root')
    typed_input = read_source(root, publication['extended_report_input'])
    classification = read_source(root, publication['classification_source'])
    module_path = ORBIT / 'tools/constellation_report.py'
    require(sha(module_path) == publication['frozen_builder_sha256'], 'Frozen Builder changed')
    spec = importlib.util.spec_from_file_location('unchanged_report_builder', module_path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    builder = module.Builder(root, typed_input)
    full = builder.assemble('final')  # The unchanged complete science gate is mandatory.
    claims = classify_claims(full['claims']['claims'], typed_input, classification)
    for reference in publication.get('detail_claim_sources', []):
        fragment = read_source(root, reference)
        verify_detail_evidence(fragment['claims'], builder)
        extra = classify_claims(fragment['claims'], typed_input, classification)
        claims = merge_claims(claims, extra)
    selected_ids = [row['case_id'] for row in builder.frozen['selected']]
    if not selected_ids:
        selected_ids = [builder.frozen['original_spec']['case_id']]
    main, nonblank_lines = compact_text(full, typed_input, publication, claims, module, selected_ids)
    details = full['report'].replace('[Class B·규격 변경]', '[Class B·제안서와 다름]')
    # Detailed sentences are rebuilt from classified claims so a stale source A
    # label on a combined design cannot leak into the presentation appendix.
    old_claims = {row['claim_id']: row for row in full['claims']['claims']}
    for row in claims:
        if row['claim_id'] in old_claims:
            details = details.replace(old_claims[row['claim_id']]['sentence'], row['sentence'])
    record = dict(full['claims'], claims=claims, publication_scope='compact main plus complete detailed evidence; not full goal seal',
        classification_source=publication['classification_source'], source_and_reported_class_both_preserved=True)
    return {'report': main, 'details': details, 'claims': record, 'readiness': full['readiness'],
            'main_nonblank_lines': nonblank_lines, 'builder_sha256': sha(module_path)}


def publish(root, config_path):
    root = Path(root).resolve(); config_path = Path(config_path)
    if not config_path.is_absolute():
        config_path = root / config_path
    require(config_path.resolve().is_relative_to(root), 'Publication input must be inside the new root')
    config_sha = sha(config_path); source_sha = sha(Path(__file__))
    load_config = json.loads(config_path.read_text('utf8'))
    names = ['REPORT_KO.md', 'REPORT_DETAILS_KO.md', 'CLAIMS.json', 'control/REPORT_SCIENCE_READINESS.json', 'control/REPORT_BUILD.json']
    require(not any((root / name).exists() for name in names), 'Never overwrite an existing report, claims or readiness receipt')
    result = prepare(root, load_config)
    require(sha(config_path) == config_sha and sha(Path(__file__)) == source_sha, 'Publication input/source changed')
    outputs = [(names[0], result['report']), (names[1], result['details'])]
    for name, text in outputs:
        with (root / name).open('x', encoding='utf8') as stream:
            stream.write(text)
    for name, value in [(names[2], result['claims']), (names[3], result['readiness'])]:
        with (root / name).open('x', encoding='utf8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False); stream.write('\n')
    receipt = {'status': 'report_assembled_science_only_not_goal_complete', 'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'input': {'path': str(config_path.relative_to(root)), 'sha256': config_sha},
        'publisher_sha256': source_sha, 'unchanged_builder_sha256': result['builder_sha256'],
        'main_nonblank_lines': result['main_nonblank_lines'], 'claims': len(result['claims']['claims']),
        'all_detailed_claims_preserved': True, 'critical_main_disclosures_checked': list(CRITICAL_ROLES),
        'artifacts': [{'path': name, 'sha256': sha(root / name)} for name in names[:4]],
        'full_goal_completion': 'pending_downstream_completion_audit_and_delivery_seal',
        'no_physics_selection_or_production_mutation': True}
    with (root / names[4]).open('x', encoding='utf8') as stream:
        json.dump(receipt, stream, ensure_ascii=False, indent=2); stream.write('\n')
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True); parser.add_argument('--input', required=True)
    args = parser.parse_args()
    receipt = publish(args.root, args.input)
    print(json.dumps({'status': receipt['status'], 'main_nonblank_lines': receipt['main_nonblank_lines'], 'claims': receipt['claims']}))
