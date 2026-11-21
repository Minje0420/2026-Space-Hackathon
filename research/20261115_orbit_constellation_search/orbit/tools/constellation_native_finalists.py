"""Frozen-finalist seasonal native analyses using unchanged validated helpers.

Existing500km SSO access analyses are byte-preserving reuse, never new GMAT runs.
New candidate and530km SSO trajectories require the same fixed export gate.
"""
from pathlib import Path
from copy import deepcopy
from contextlib import contextmanager
import argparse
import json
import math
import os
import shutil
import sys
import time

ORBIT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ORBIT), str(ORBIT/'tools')]
from constellation_native_analysis import (sha, load, save, write_csv, canonical,
    verify_force_case, verify_export, run_case, force_matched_comparisons, SSO_NAMES)
from constellation_native_interpolation import export_native
import constellation_native_analysis as native_analysis

SEASONS = {'2025-06-21', '2025-12-21'}


def validate_frozen_links(method, actual_selection_sha256, actual_definitions_sha256):
    if method['selection_sha256'] != actual_selection_sha256 or method['main_definitions_sha256'] != actual_definitions_sha256:
        raise ValueError('Frozen finalist selection or main definitions changed')


def verified_method(root):
    path = root/'control/FINALIST_NATIVE_ANALYSIS_METHOD.json'
    method = load(path)
    if sha(path) != path.with_suffix('.sha256').read_text().split()[0] or method['source_sha256'] != sha(__file__):
        raise ValueError('Finalist native method changed')
    validate_frozen_links(method, sha(root/'control/FINALISTS_FROZEN_2025.json'),
        sha(root/'control/CONSTELLATION_DEFINITIONS.json'))
    return method


def validate_scope(selected, entries):
    """An immutable selection, two seasons and four same-altitude references."""
    candidates = {item['case_id']: item for item in selected}
    if not 1 <= len(candidates) <= 3 or any(item['candidate_class'] not in ('A', 'B') for item in selected):
        raise ValueError('Only the immutable up-to-three A/B finalists are allowed')
    seen = set()
    for entry in entries:
        key = (entry['selection_case_id'], entry['season'], float(entry['altitude_m']))
        if key in seen:
            raise ValueError('Duplicate source/season/altitude')
        seen.add(key)
        if entry['selection_case_id'] not in candidates and entry['selection_case_id'] not in SSO_NAMES:
            raise ValueError('Unfrozen candidate is prohibited')
    expected = {(cid, season, float(item['spec']['architecture']['altitude_m']))
        for cid, item in candidates.items() for season in SEASONS}
    expected |= {(name, season, float(item['spec']['architecture']['altitude_m']))
        for name in SSO_NAMES for item in selected for season in SEASONS}
    if seen != expected:
        raise ValueError('Both seasons and allfour same-altitude SSO references are mandatory')


def rebased_spec(spec, old_request, new_request):
    result = deepcopy(spec)
    for key in ('force_completed', 'export_folder', 'control_windows', 'control_request', 'control_receipt'):
        path = (old_request.parent/result[key]['path']).resolve()
        result[key]['path'] = os.path.relpath(path, new_request.parent).replace('\\', '/')
    return result


def verify_reuse_folder(source, parent_summary, expected_marker_sha256):
    """Require every original artifact, including files absent from rglob."""
    prefix = source.relative_to(parent_summary.parent).as_posix()+'/'
    expected = {item['path'][len(prefix):]: item['sha256']
        for item in load(parent_summary)['artifacts'] if item['path'].startswith(prefix)}
    actual = {path.relative_to(source).as_posix(): path for path in source.rglob('*') if path.is_file()}
    if not expected or set(actual) != set(expected):
        raise ValueError('Existing SSO artifact set has missing or unexpected files')
    for name, digest in expected.items():
        path = actual[name]
        if path.is_symlink() or not path.resolve().is_relative_to(source.resolve()) or sha(path) != digest:
            raise ValueError('Existing SSO raw analysis artifact changed')
    if sha(source/'CASE_ANALYSIS_COMPLETED.json') != expected_marker_sha256:
        raise ValueError('Existing SSO marker changed')


def normalized_source_time_view(force, expected_offset_s, expected_source_epoch):
    """A checked data-key alias; actual FORCE bytes and hashes stay unchanged."""
    initial = force['initial_state_source']
    if initial.get('source_epoch_utc') != expected_source_epoch:
        raise ValueError('Initial-state source epoch differs from its real parent')
    name = 'offset_s' if 'offset_s' in initial else 'source_state_offset_s'
    if name not in initial:
        raise ValueError('No declared source time-offset field; never infer missing lineage')
    value = float(initial[name])
    if not math.isfinite(value) or not math.isfinite(expected_offset_s) or abs(value-expected_offset_s) > 1e-6:
        raise ValueError('Declared source offset differs from the actual TAI epoch difference')
    if 'source_state_offset_s' in initial:
        alias = float(initial['source_state_offset_s'])
        if not math.isfinite(alias) or abs(alias-value) > 1e-6:
            raise ValueError('Conflicting source offset aliases')
    if name == 'offset_s':
        return force, None
    view = deepcopy(force)
    view['initial_state_source']['offset_s'] = value
    return view, {'kind': 'in_memory_source_field_alias_only', 'original_field': name,
        'normalized_field': 'offset_s', 'value_s': value,
        'actual_TAI_epoch_offset_s': expected_offset_s, 'tolerance_s': 1e-6,
        'preservation': 'Original FORCE/request/config/raw bytes, hashes and realrunIDs unchanged. No propagation/geometry/timevalue changed.'}


@contextmanager
def source_time_compatibility(input_path, spec):
    """Wrap only the verified FORCE data returned to the unchanged run_case."""
    original = native_analysis.verify_force_case
    if original is not verify_force_case:
        raise RuntimeError('Unexpected concurrent source-verification override')
    parent_path = (input_path.parent/spec['control_request']['path']).resolve()
    if sha(parent_path) != spec['control_request']['sha256']:
        raise ValueError('Real parent request changed before source alias verification')
    parent = load(parent_path)
    records = []

    def checked_view(path, expected_sha256):
        force, request, meta, reports, evidence = original(path, expected_sha256)
        expected_offset = float((native_analysis.g.Time(force['mission']['epoch_utc'], scale='utc').tai-
            native_analysis.g.Time(parent['mission']['epoch_utc'], scale='utc').tai).to_value('sec'))
        force, record = normalized_source_time_view(force, expected_offset, parent['mission']['epoch_utc'])
        if record is not None:
            records.append(dict(record, actual_force_completed_sha256=expected_sha256,
                parent_request_sha256=sha(parent_path), actual_source_run_id=force['run_id']))
        return force, request, meta, reports, evidence

    native_analysis.verify_force_case = checked_view
    try:
        yield records
    finally:
        native_analysis.verify_force_case = original


def prepare(root, source_manifest, request_output, export_base):
    root, source_manifest, request_output, export_base = map(lambda p: Path(p).resolve(),
        (root, source_manifest, request_output, export_base))
    if root.name != '20261115_orbit_constellation_search' or not all(p.is_relative_to(root) for p in (source_manifest, request_output, export_base)):
        raise ValueError('All new inputs/outputs must remain inside the isolated study')
    if request_output.exists() or export_base.exists():
        raise FileExistsError('Use fresh request and export outputs')
    verified_method(root)
    selection_path = root/'control/FINALISTS_FROZEN_2025.json'
    selection = load(selection_path)
    if sha(selection_path) != selection_path.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('The immutable selection changed')
    selected = {item['case_id']: item for item in selection['selected']}
    input_index = {sha(root/'requests'/(cid+'.json')): cid for cid in selected}
    sources = load(source_manifest)
    if sources['status'] != 'passed':
        raise ValueError('Actual force propagations must complete before preparation')
    specs, scope = [], []
    export_base.mkdir(parents=True)
    relative = lambda path: os.path.relpath(path, request_output.parent).replace('\\', '/')
    for entry in sources['cases']:
        path = Path(entry['force_completed_path'])
        if not path.is_absolute(): path = root/path
        if not path.resolve().is_relative_to(root): raise ValueError('Unsafe external-source path')
        force, _, _, reports, evidence = verify_force_case(path, entry['force_completed_sha256'])
        initial = force['initial_state_source']
        control_candidates = [p for p in (root/'requests').glob('*.json') if sha(p) == initial['source_request_sha256']]
        if len(control_candidates) != 1:
            raise ValueError('Actual initial state must have one exact J2 parent request')
        control_request = control_candidates[0]
        control_id = control_request.stem
        parent = load(control_request)
        if force['architecture'] in SSO_NAMES:
            selection_case_id = force['architecture']
        else:
            selection_case_id = input_index.get(initial['source_request_sha256'])
            if selection_case_id is None or force['class'] != selected[selection_case_id]['candidate_class']:
                raise ValueError('A new force case is not an immutable selected finalist')
        control_windows = root/'cases'/control_id/'windows.csv'
        control_receipt = control_windows.parent/'GEOMETRY_COMPLETED.json'
        marker = load(control_receipt)
        if marker['request_sha256'] != sha(control_request) or marker['windows_sha256'] != sha(control_windows):
            raise ValueError('The real J2 parent catalog does not match its receipt')
        name = selection_case_id+'__'+force['season']
        folder = export_base/name
        export_native(root, reports, folder, epoch_utc=force['mission']['epoch_utc'],
            source_artifacts=evidence, duration_s=90*86400.)
        del reports
        metadata_sha, validation_sha = sha(folder/'metadata.json'), sha(folder/'INTERPOLATION_VALIDATION.json')
        verify_export(root, folder, evidence, metadata_sha, validation_sha)
        specs.append({'analysis_id': name, 'selection_case_id': selection_case_id,
            'candidate_class': force['class'], 'force_completed': {'path': relative(path), 'sha256': sha(path)},
            'export_folder': {'path': relative(folder), 'metadata_sha256': metadata_sha, 'validation_sha256': validation_sha},
            'control_windows': {'path': relative(control_windows), 'sha256': sha(control_windows)},
            'control_request': {'path': relative(control_request), 'sha256': sha(control_request)},
            'control_receipt': {'path': relative(control_receipt), 'sha256': sha(control_receipt)},
            'control_source_run_id': parent['run_id']})
        scope.append({'selection_case_id': selection_case_id, 'season': force['season'], 'altitude_m': force['altitude_nominal_m']})
    old_request = root/'analysis_requests/native_original_andSSO500_v1.json'
    old_summary_path = root/'stage4/native_analysis_original_andSSO500_v1/SUMMARY.json'
    old_summary = load(old_summary_path)
    if old_summary['status'] != 'passed' or old_summary['input_request_sha256'] != sha(old_request):
        raise ValueError('The existing500km SSO analysis is not a completed verified source')
    old_specs = {item['analysis_id']: item for item in load(old_request)['cases']}
    old_hashes = {item['path']: item['sha256'] for item in old_summary['artifacts']}
    need500 = any(float(item['spec']['architecture']['altitude_m']) == 500000. for item in selected.values())
    if need500:
        for name, old in old_specs.items():
            folder = old_summary_path.parent/name
            record_path = folder/'CASE_ANALYSIS_COMPLETED.json'
            record = load(record_path)
            if record['architecture'] not in SSO_NAMES: continue
            if sha(record_path) != old_hashes[record_path.relative_to(old_summary_path.parent).as_posix()]:
                raise ValueError('Existing SSO analysis marker changed')
            spec = rebased_spec(old, old_request, request_output)
            spec.update(analysis_id='reused500__'+name, selection_case_id=record['architecture'],
                reuse_analysis={'folder': relative(folder), 'case_marker_sha256': sha(record_path),
                    'source_summary': relative(old_summary_path), 'source_summary_sha256': sha(old_summary_path)})
            specs.append(spec)
            scope.append({'selection_case_id': record['architecture'], 'season': record['season'], 'altitude_m': record['altitude_nominal_m']})
    validate_scope(selection['selected'], scope)
    save(request_output, {'schema_version': '1.0', 'status': 'all_native_exports_verified_before_access',
        'selection_sha256': sha(selection_path), 'source_manifest_sha256': sha(source_manifest), 'cases': specs,
        'reuse_policy': 'Existing500km SSO records keep their actual originalrunIDs and rawbytes. They are never reported as fresh GMAT executions or fresh access computations.'})
    return {'status': 'passed', 'new_export_cases': sum('reuse_analysis' not in spec for spec in specs), 'reused_cases': sum('reuse_analysis' in spec for spec in specs)}


def run(root, request_path, output, workers=4):
    root, request_path, output = map(lambda p: Path(p).resolve(), (root, request_path, output))
    if not request_path.is_relative_to(root) or not output.is_relative_to(root) or output.exists():
        raise ValueError('Fresh output inside the isolated root required')
    request = load(request_path)
    if request['selection_sha256'] != sha(root/'control/FINALISTS_FROZEN_2025.json'):
        raise ValueError('Finalists changed after native preparation')
    method_path = root/'control/FINALIST_NATIVE_ANALYSIS_METHOD.json'
    method = verified_method(root)
    before = {name: sha(ORBIT/'tools'/name) for name in method['frozen_helpers_sha256']}
    if before != method['frozen_helpers_sha256']:
        raise ValueError('A frozen native, geometry or statistics helper changed')
    output.mkdir(parents=True)
    (output/'analysis_request.json').write_bytes(request_path.read_bytes())
    records, reused, fresh = [], [], []
    for spec in request['cases']:
        name = spec['analysis_id']
        if not name or '..' in name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-' for c in name):
            raise ValueError('Unsafe analysis identity')
        if 'reuse_analysis' in spec:
            reuse = spec['reuse_analysis']; source = (request_path.parent/reuse['folder']).resolve()
            parent_summary = (request_path.parent/reuse['source_summary']).resolve()
            if not source.is_relative_to(root) or sha(parent_summary) != reuse['source_summary_sha256']:
                raise ValueError('Existing SSO evidence changed')
            marker = source/'CASE_ANALYSIS_COMPLETED.json'
            verify_reuse_folder(source, parent_summary, reuse['case_marker_sha256'])
            shutil.copytree(source, output/name)
            save(output/name/'REUSE_EVIDENCE.json', reuse)
            record = load(marker); reused.append(name)
        else:
            with source_time_compatibility(request_path, spec) as compatibility:
                record = run_case(root, request_path, spec, output/name, workers)
            save(output/name/'SOURCE_FIELD_COMPATIBILITY.json', {'records': compatibility,
                'scope': 'Data-key compatibility only; all originalactual verification and frozen geometry retained.'})
            fresh.append(name)
        records.append(record)
    comparisons = force_matched_comparisons(records)
    write_csv(output/'FORCE_MATCHED_SSO_COMPARISONS.csv', comparisons)
    save(output/'FORCE_MATCHED_SSO_COMPARISONS.json', comparisons)
    if any(sha(ORBIT/'tools'/name) != digest for name, digest in before.items()):
        raise ValueError('Frozen source changed during access analysis')
    result = {'status': 'passed', 'actual_analyzed_force_cases': len(records), 'new_access_analyses': fresh,
        'reused_access_analyses': reused, 'cases': records, 'force_matched_comparisons': comparisons,
        'input_request_sha256': sha(request_path), 'selection_sha256': request['selection_sha256'],
        'method_sha256': sha(method_path), 'source_sha256': before,
        'scope': 'Selected provisional finalists, same-force same-altitude fourSSO. Shared geometry, no adoption or hardware claim.',
        'artifacts': [{'path': p.relative_to(output).as_posix(), 'sha256': sha(p)} for p in sorted(output.rglob('*')) if p.is_file()]}
    save(output/'SUMMARY.json', result)
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', required=True); p.add_argument('--source-manifest'); p.add_argument('--prepare-request')
    p.add_argument('--export-base'); p.add_argument('--input'); p.add_argument('--output'); p.add_argument('--workers', type=int, default=4)
    a = p.parse_args()
    if a.prepare_request:
        if not a.source_manifest or not a.export_base: p.error('Preparation requires the explicit actual-source manifest and fresh export base')
        print(json.dumps(prepare(a.root, a.source_manifest, a.prepare_request, a.export_base)))
    else:
        if not a.input or not a.output: p.error('Analysis requires input and fresh output')
        result = run(a.root, a.input, a.output, a.workers)
        print(json.dumps({'status': result['status'], 'new': len(result['new_access_analyses']), 'reused': len(result['reused_access_analyses'])}))
