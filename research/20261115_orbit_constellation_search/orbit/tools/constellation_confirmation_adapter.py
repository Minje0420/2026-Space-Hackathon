"""Read-only schema adapters for completed confirmation and actual source IDs.

The producer JSON/CSV, file paths inside case recipes and raw class labels are
unchanged. New derived records group the120 SSO recipes by their four variants
for the frozen completion auditor. This runs no propagation or selection.
"""
from pathlib import Path
from copy import deepcopy
from datetime import datetime, timezone
from collections import Counter
import argparse
import hashlib
import json

ROOT_NAME = '20261115_orbit_constellation_search'
VARIANTS = {'sso_three_1030', 'sso_one_1030', 'sso_one_1200', 'sso_one_1330'}


class AdapterError(ValueError):
    pass


def require(value, message):
    if not value:
        raise AdapterError(message)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def load(path):
    return json.loads(Path(path).read_text('utf8'))


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False); stream.write('\n')
    return {'path': str(path), 'sha256': sha(path)}


def normalized_execution(raw, frozen_sha, raw_source):
    require(raw['status'] == 'completed' and raw['exit_code'] == 0, 'Actual confirmation process did not complete')
    require(raw['finalists_frozen_sha256_before_execution'] == frozen_sha, 'Actual confirmation used another finalist freeze')
    result = deepcopy(raw)
    result['frozen_finalists_sha256'] = raw['finalists_frozen_sha256_before_execution']
    result['source_hashes'] = {row['path']: row['sha256'] for row in raw['source_files']}
    require(len(result['source_hashes']) == len(raw['source_files']) and result['source_hashes'], 'Actual source inventory duplicated or missing')
    result['raw_source'] = raw_source
    result['adapter_scope'] = 'Field aliases only in a new derived record; actual command/time/exit/source paths remain unchanged.'
    return result


def normalized_record(raw, expected_id, year, reported_class, raw_source):
    require(raw['source_case_id'] == expected_id and raw['year'] == year, 'Wrong completed design/year')
    require(raw['adoption_status'] == 'not_adopted', 'Geometry confirmation cannot certify adoption')
    require(len(raw['phase30_cases']) == 30 and sorted(row['phase_index'] for row in raw['phase30_cases']) == list(range(1, 31)),
            'Original/candidate matched30 bank incomplete')
    flat = raw['SSO_phase_cases']
    require(isinstance(flat, list) and len(flat) == 120, 'Exactly four actual SSO30 banks required')
    groups = {variant: [] for variant in sorted(VARIANTS)}
    seen = set()
    for recipe in flat:
        variant, phase = recipe['variant_id'], recipe['phase_index']
        require(variant in groups and (variant, phase) not in seen, 'Unknown or duplicated SSO phase recipe')
        require(recipe['year'] == year and recipe['candidate_class'] == 'SSO_reference', 'SSO year/class differs')
        groups[variant].append(deepcopy(recipe)); seen.add((variant, phase))
    require(seen == {(variant, phase) for variant in VARIANTS for phase in range(1, 31)}, 'SSO variant/phase bank incomplete')
    for values in groups.values():
        values.sort(key=lambda row: row['phase_index'])
    result = deepcopy(raw)
    result['SSO_phase_cases'] = groups
    result['source_class'] = raw['candidate_class']
    result['reported_class'] = reported_class
    result['raw_source'] = raw_source
    result['schema_adapter'] = 'Lossless grouping only; nested recipe dictionaries and original filesystem locators are unchanged.'
    return result


def prepare(root, output):
    root, output = Path(root).resolve(), Path(output).resolve()
    require(root.name == ROOT_NAME and output.is_relative_to(root) and not output.exists(), 'Fresh isolated adapter folder required')
    frozen_path = root / 'control/FINALISTS_FROZEN_2025.json'
    frozen_sha = sha(frozen_path)
    require(frozen_sha == frozen_path.with_suffix('.sha256').read_text().split()[0], 'Immutable selection changed')
    frozen = load(frozen_path)
    require(frozen['selection_year'] == 2025 and frozen['never_read2024_outcomes'] and not frozen['holdout_used_for_selection'],
            'Selection was not frozen from2025 alone')
    mapping = load(root / 'control/CLASSIFICATION_REPORTING_MAP_2025_V1.json')
    by_id = {row['case_id']: row for row in mapping['finalists'] + [mapping['original']]}
    expected = {frozen['original_spec']['case_id'], *[row['case_id'] for row in frozen['selected']]}
    source_folder = root / 'stage4_confirmation_v1'
    raw_summary = load(source_folder / 'SUMMARY.json')
    require(raw_summary['status'] == 'completed_confirmation_analysis' and raw_summary['finalist_selection_sha256'] == frozen_sha,
            'Confirmation is not the completed frozen study')
    require(set(raw_summary['year_scopes']) == {2024, 2025} and len(raw_summary['original_and_finalists']) == 8,
            'Completed original/finalist year scopes missing')
    output.mkdir(parents=True)
    source_records = []
    records = []
    all_recipes = []
    for item in raw_summary['original_and_finalists']:
        cid, year = item['case_id'], item['year']
        require(cid in expected and year in {2024, 2025}, 'Unexpected completed scope')
        raw_path = source_folder / f'{cid}__{year}.json'
        descriptor = {'path': raw_path.relative_to(root).as_posix(), 'sha256': sha(raw_path)}
        raw = load(raw_path)
        record = normalized_record(raw, cid, year, by_id[cid]['reported_class'], descriptor)
        target = output / 'records' / raw_path.name
        save(target, record)
        records.append({'source_case_id': cid, 'year': year, 'path': 'records/' + raw_path.name,
                        'candidate_class': raw['candidate_class'], 'reported_class': by_id[cid]['reported_class']})
        source_records.append(descriptor)
        all_recipes += [raw['nominal_case'], *raw['phase30_cases'], *raw['SSO_phase_cases'], *raw['SSO_nominal_cases']]
    require({(row['source_case_id'], row['year']) for row in records} == {(cid, year) for cid in expected for year in [2024, 2025]},
            'Duplicate/missing original or finalist year scope')
    source_sensitivity = source_folder / 'SENSITIVITY_2025.json'
    sensitivity = load(source_sensitivity)
    require(len(sensitivity) == 6 * len(expected), 'Sensitivity24 cases missing')
    for cid in expected:
        rows = [row for row in sensitivity if row['source_case_id'] == cid]
        require(Counter(row['sensitivity']['parameter'] for row in rows) == {'inclination': 2, 'altitude': 2, 'spacing': 2}, 'Sensitivity axes incomplete')
    save(output / 'sensitivity.json', sensitivity)
    all_recipes += [row['case'] for row in sensitivity]
    summary = deepcopy(raw_summary)
    summary['original_and_finalists'] = records
    summary['raw_source'] = {'path': (source_folder / 'SUMMARY.json').relative_to(root).as_posix(), 'sha256': sha(source_folder / 'SUMMARY.json')}
    summary['adapter_scope'] = 'Schema only; numerical outcomes, raw execution classes, request/window hashes and case recipes unchanged.'
    save(output / 'summary.json', summary)
    actual_execution_path = root / 'inputs/confirmation_completed_packet_v1/control/CONFIRMATION_ACTUAL_EXECUTION.json'
    raw_execution_ref = {'path': actual_execution_path.relative_to(root).as_posix(), 'sha256': sha(actual_execution_path)}
    execution = normalized_execution(load(actual_execution_path), frozen_sha, raw_execution_ref)
    save(output / 'execution.json', execution)
    producer_manifest = source_folder / 'ARTIFACT_MANIFEST.json'
    artifacts = list(load(producer_manifest)['files'])
    for row in artifacts:
        require(sha(root / row['path']) == row['sha256'], 'Raw completed confirmation artifact changed')
    artifacts += [{'path': producer_manifest.relative_to(root).as_posix(), 'sha256': sha(producer_manifest)}, raw_execution_ref]
    artifacts += [{'path': path.relative_to(root).as_posix(), 'sha256': sha(path)} for path in sorted(output.rglob('*.json'))]
    save(output / 'manifest.json', {'files': artifacts, 'scope': 'Actual producer files plus new schema adapters, no case recipe rewriting.'})
    refs = {key: {'path': (output / name).relative_to(root).as_posix(), 'sha256': sha(output / name)}
            for key, name in [('execution', 'execution.json'), ('summary', 'summary.json'), ('sensitivity', 'sensitivity.json'), ('manifest', 'manifest.json')]}
    receipt = {'status': 'normalized_actual_confirmation_schema_only', 'time_utc': datetime.now(timezone.utc).isoformat(),
        'confirmation': refs, 'raw_sources': source_records, 'designs': len(expected), 'year_scopes': len(records),
        'sensitivity_cases': len(sensitivity), 'logical_recipe_references': len(all_recipes),
        'unique_case_ids': len({row['case_id'] for row in all_recipes}),
        'unique_physical_keys': len({row['physical_key'] for row in all_recipes}),
        'case_recipes_unchanged': True, 'raw_source_files_modified': False, 'new_propagations': 0,
        'geometry_raw_validation': 'Separate actual server certificate plus PC archive-member binding required for archive-only cases.'}
    save(output / 'ADAPTER_RECEIPT.json', receipt)
    print(json.dumps({'status': receipt['status'], 'designs': len(expected), 'year_scopes': len(records),
                      'unique_cases': receipt['unique_case_ids'], 'physical_keys': receipt['unique_physical_keys']}))
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True); parser.add_argument('--output', required=True)
    args = parser.parse_args(); prepare(args.root, args.output)
