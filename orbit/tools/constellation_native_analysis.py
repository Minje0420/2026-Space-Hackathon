"""Access and matched-period statistics from validated actual GMAT exports.

This adapter uses the frozen proposal_engine.access_job without copying or
changing its geometry. It is a force-model sensitivity analysis, not another
independent access geometry or propagation verification.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from copy import deepcopy
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
sys.path.insert(0, str(ORBIT / 'tools'))
from proposal_engine import access_job, build_frame_cache, read_windows
from constellation_metrics import analyze_constellation
from proposal_metrics import analyze_period
import constellation_gmat as g

DAY = 86400.0
SITE_SETS = ('K68_origin_lat0.0_lon0.0', 'N8_sites')
TIERS = ('any', '25_percent', '50_percent', '75_percent')
SSO_NAMES = {'sso_three_1030', 'sso_one_1030', 'sso_one_1200', 'sso_one_1330'}


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def canonical(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def write_csv(path, rows):
    columns = list(dict.fromkeys(key for row in rows for key in row)) or ['window_id']
    with Path(path).open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
                         for key, value in row.items()} for row in rows)


def verify_force_case(force_path, expected_sha256):
    """Verify actual execution, compressed raw bytes and all run identities."""
    force_path = Path(force_path).resolve()
    if sha(force_path) != expected_sha256:
        raise ValueError('Force completion SHA mismatch')
    force = load(force_path)
    if force['status'] != 'passed':
        raise ValueError('Actual force propagation has not passed')
    parent = force_path.parent
    for artifact in force['artifacts']:
        path = (parent / artifact['path']).resolve()
        if not path.is_relative_to(parent) or sha(path) != artifact['sha256']:
            raise ValueError('Actual force artifact SHA mismatch')
    config_path = parent / force['configuration_path']
    attempt = config_path.parent
    request_path, case_path, execution_path = attempt/'request.json', attempt/'CASE_COMPLETED.json', parent/force['execution_path']
    request, case, meta, execution = load(request_path), load(case_path), load(config_path), load(execution_path)
    identities = [value['run_id'] for value in (force, request, case, meta)]
    case_ids = [value['case_id'] for value in (force, request, case, meta)]
    expected_run_id = 'constellation-' + canonical({key: value for key, value in request.items() if key != 'run_id'})[:24]
    if len(set(identities)) != 1 or len(set(case_ids)) != 1 or identities[0] != expected_run_id:
        raise ValueError('Actual source run_id/case_id mismatch')
    if case['status'] != 'passed' or sha(request_path) != case['request_sha256'] or sha(config_path) != case['configuration_sha256']:
        raise ValueError('Actual case request/configuration SHA mismatch')
    if canonical(request) != case['request_canonical_sha256']:
        raise ValueError('Actual request canonical hash mismatch')
    if execution['exit_code'] != 0 or canonical(execution) != canonical(case['execution']):
        raise ValueError('Actual execution receipt mismatch or nonzero exit')
    if execution['script_sha256'] != sha(attempt/'propagate.script'):
        raise ValueError('Actual executed script SHA mismatch')
    if execution['startup_sha256'] != sha(attempt/'gmat_startup_isolated.txt'):
        raise ValueError('Actual startup SHA mismatch')
    if canonical(force['mission']) != canonical(request['mission']):
        raise ValueError('Force/request mission mismatch')
    compression = force['raw_compression']
    if compression['status'] != 'passed' or not compression['lossless']:
        raise ValueError('Native report compression was not verified lossless')
    compressed = {row['raw_path']: row for row in compression['files']}
    raw_hashes = {}
    for raw in case['raw_outputs']:
        path = attempt / raw['path']
        if path.is_file():
            digest = sha(path)
        else:
            proof = compressed.get(raw['path'])
            if not proof or proof['raw_sha256'] != raw['sha256']:
                raise ValueError('Missing raw/compressed native output lineage')
            zipped = attempt / proof['gzip_path']
            if sha(zipped) != proof['gzip_sha256']:
                raise ValueError('Compressed native output SHA mismatch')
            with gzip.open(zipped, 'rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != raw['sha256']:
            raise ValueError('Recovered actual native output SHA mismatch')
        raw_hashes[raw['path']] = digest
    parsed = deepcopy(meta)
    # Rebase an in-memory parser view only. The original GMAT configuration,
    # its absolute paths, bytes and hashes remain untouched after retrieval.
    for field in ('native_reports', 'oem_reports'):
        parsed[field] = {sid: str(attempt/Path(path).name) for sid, path in parsed[field].items()}
    parsed['terminal_reports'] = {sid: dict(info, path=str(attempt/Path(info['path']).name))
                                  for sid, info in parsed['terminal_reports'].items()}
    reports, _ = g.parse_case(parsed)
    evidence = {'source_run_id': force['run_id'], 'source_case_id': force['case_id'],
        'force_case_completed_sha256': sha(force_path), 'configuration_sha256': sha(config_path),
        'case_completed_sha256': sha(case_path), 'request_sha256': sha(request_path),
        'execution_sha256': sha(execution_path), 'raw_uncompressed_sha256': raw_hashes,
        'actual_execution_exit_code': execution['exit_code'], 'actual_execution_command': execution['command']}
    return force, request, meta, reports, evidence


def verify_export(root, folder, force_evidence, expected_metadata_sha256, expected_validation_sha256):
    folder = Path(folder).resolve()
    if not folder.is_relative_to(Path(root).resolve()):
        raise ValueError('Use a verified export under the new root')
    metadata_path, validation_path = folder/'metadata.json', folder/'INTERPOLATION_VALIDATION.json'
    if sha(metadata_path) != expected_metadata_sha256 or sha(validation_path) != expected_validation_sha256:
        raise ValueError('Export metadata/validation SHA mismatch')
    meta, validation = load(metadata_path), load(validation_path)
    if validation['status'] != 'passed':
        raise ValueError('Actual native interpolation must PASS before access analysis')
    if validation['metadata_sha256'] != sha(metadata_path) or validation['criteria']['maximum_position_error_m'] != 1. or validation['criteria']['maximum_velocity_error_m_s'] != .001:
        raise ValueError('Native interpolation proof or fixed criteria mismatch')
    if meta['source_artifacts'] != validation['source_artifacts']:
        raise ValueError('Export/validation native parent mismatch')
    for key in ('source_run_id', 'source_case_id', 'force_case_completed_sha256', 'configuration_sha256'):
        if meta['source_artifacts'].get(key) != force_evidence[key]:
            raise ValueError('Export has a different actual native parent: ' + key)
    method = Path(root)/'control/NATIVE_ACCESS_INTERPOLATION_METHOD.json'
    if meta['method_sha256'] != sha(method) or validation['method_sha256'] != sha(method) or sha(method) != method.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('Native interpolation method changed')
    if meta['cache_step_s'] != 20.:
        raise ValueError('Frozen access adapter requires the verified 20s export')
    if validation['source_sha256'] != sha(ORBIT/'tools/constellation_native_interpolation.py'):
        raise ValueError('Interpolation validation came from a different implementation')
    for name, expected in meta['source_hashes'].items():
        if sha(ORBIT/'tools'/name) != expected:
            raise ValueError('Validated export helper changed: ' + name)
    for part in meta['parts']:
        sid = part['satellite_id']
        digest = sha(folder/(sid+'.npy'))
        if digest != part['state_sha256'] or digest != validation['state_array_sha256'][sid]:
            raise ValueError('Validated state export bytes changed')
    return meta, validation


def slice_j2_control(rows, offset_s, duration_s, *, source_run_id, input_sha256, scope_id):
    """Use exactly the same observed horizon and keep global parent identities."""
    answer = []
    end = offset_s + duration_s
    for original in rows:
        left, right = float(original['start_s']), float(original['end_s'])
        if right <= offset_s or left >= end:
            continue
        row = dict(original, window_id=original['window_id']+':matched90:'+scope_id,
            parent_window_id=original['window_id'], parent_input_sha256=input_sha256,
            source_run_id=source_run_id, source_windows_sha256=input_sha256,
            parent_start_s=left, parent_end_s=right, source_time_offset_s=offset_s,
            start_s=max(left, offset_s)-offset_s, end_s=min(right, end)-offset_s,
            left_boundary_censored=left < offset_s, right_boundary_censored=right > end,
            dynamics_label='frozen_continuous_Jan1_J2_control')
        answer.append(row)
    return sorted(answer, key=lambda row: (row['start_s'], row['satellite_id'], row['facility_id']))


def summarize(windows, facilities, epoch, duration, *, run_id, site_set, candidate_class, nominal_days=90.):
    """Preserve frozen actual-interval statistics and add explicit nominal rates."""
    constellation = analyze_constellation(windows, facilities, epoch, 0., duration,
        available_start_s=0., available_end_s=duration, run_id=run_id, site_set=site_set,
        candidate_class=candidate_class, include_months=False)
    point = analyze_period(windows, facilities, epoch, 0., duration,
        denominator_days=nominal_days, available_start_s=0., available_end_s=duration)
    original = constellation['statistics']['period']
    nominal = {}
    for tier in TIERS:
        nominal[tier] = {}
        for kind in ('passes', 'visits'):
            count = original['tiers'][tier][kind]['count']
            nominal[tier][kind] = {'count': count, 'normalization_days': nominal_days,
                                  'per_day': count/nominal_days}
    result = {'point': {key: value for key, value in point.items() if key != 'daily_rows'},
        'constellation': constellation['statistics'], 'nominal_90day_rates': nominal,
        'coverage': {'actual_start_s': 0., 'actual_end_s': duration, 'nominal_duration_s': nominal_days*DAY,
            'actual_duration_s': duration, 'unpropagated_nominal_tail_s': max(0., nominal_days*DAY-duration),
            'actual_native_extension_past_nominal_s': max(0., duration-nominal_days*DAY),
            'calendar_dates': point['aggregate']['calendar_dates_per_site'],
            'full_24h_days': point['aggregate']['full_24h_days_per_site'],
            'partial_kst_dates': point['aggregate']['partial_kst_dates'],
            'latency_arrivals': 'Only actual common native horizon; next-P-start tail is right-censored in both force models.',
            'boundary_count_rule': 'Intervals intersecting the observed segment are clipped. Starts at a clipped left boundary are segment starts, not proven global opportunity starts.'}}
    return result, {'passes': constellation['pass_rows'], 'visits': constellation['visit_rows'],
        'daily': constellation['daily_rows'], 'latency': constellation['latency_rows'], 'point_daily': point['daily_rows']}


def metric_counts(result):
    values = {'point_P': result['point']['aggregate']['p_count_total'],
              'point_U': result['point']['aggregate']['u_count_total']}
    for style in ('p', 'u'):
        for tier in ('40', '60', '70', '80'):
            values['point_'+style.upper()+'_dwell_'+tier] = sum(
                row[style+'_dwell_opportunity_counts'][tier] for row in result['point']['per_site'])
    for tier in TIERS:
        for kind in ('passes', 'visits'):
            values[tier+'_'+kind] = result['nominal_90day_rates'][tier][kind]['count']
    return values


def matched_model_comparisons(native, control, site_count):
    rows = []
    native_counts, control_counts = metric_counts(native), metric_counts(control)
    for metric, count in native_counts.items():
        old = control_counts[metric]
        denominator = 90*site_count if metric.startswith('point_') else 90
        rows.append({'metric': metric, 'actual_GMAT_count': count, 'matched_J2_count': old,
            'normalization_site_days_or_days': denominator,
            'actual_GMAT_per_day': count/denominator, 'matched_J2_per_day': old/denominator,
            'count_difference_GMAT_minus_J2': count-old,
            'rate_difference_GMAT_minus_J2': (count-old)/denominator,
            'GMAT_over_J2_ratio': count/old if old else None,
            'GMAT_over_J2_percent': 100*count/old if old else None,
            'interpretation': 'Physical force-model sensitivity through shared geometry, not an integrator accuracy error.'})
    return rows


def force_matched_comparisons(case_records):
    rows = []
    groups = {}
    for case in case_records:
        key = (case['season'], case['altitude_nominal_m'], case['force_model_sha256'])
        groups.setdefault(key, []).append(case)
    for key, records in groups.items():
        references = {case['architecture']: case for case in records if case['architecture'] in SSO_NAMES}
        candidates = [case for case in records if case['architecture'] not in SSO_NAMES]
        if set(references) != SSO_NAMES:
            if candidates:
                raise ValueError('All four same-force, same-altitude SSO references are required')
            continue
        for candidate in candidates:
            for site_set in SITE_SETS:
                numerator = metric_counts(candidate['statistics'][site_set])
                denominators = {name: metric_counts(record['statistics'][site_set]) for name, record in references.items()}
                for metric, count in numerator.items():
                    best = max(sorted(references), key=lambda name: denominators[name][metric])
                    denom = denominators[best][metric]
                    scale = len(candidate['site_ids'][site_set]) if metric.startswith('point_') else 1
                    ratio = count/denom if denom else None
                    rows.append({'season': key[0], 'altitude_nominal_m': key[1],
                        'force_model_sha256': key[2], 'candidate_case_id': candidate['case_id'],
                        'candidate_class': candidate['candidate_class'], 'site_set': site_set, 'metric': metric,
                        'candidate_count': count, 'normalization_site_days_or_days': scale*90,
                        'candidate_actual_horizon_s': candidate['statistics'][site_set].get('coverage', {}).get('actual_end_s'),
                        'all_four_SSO_actual_horizon_s': {name: record['statistics'][site_set].get('coverage', {}).get('actual_end_s') for name, record in references.items()},
                        'candidate_per_day': count/(scale*90),
                        'all_four_SSO_counts': {name: denominators[name][metric] for name in sorted(references)},
                        'all_four_SSO_rates': {name: denominators[name][metric]/(scale*90) for name in sorted(references)},
                        'best_SSO_architecture': best, 'best_SSO_case_id': references[best]['case_id'],
                        'best_SSO_count': denom, 'best_SSO_per_day': denom/(scale*90),
                        'candidate_over_best_SSO': ratio, 'candidate_over_best_SSO_percent': ratio*100 if ratio is not None else None,
                        'geometry_scope': 'Shared frozen access function on actual force-matched GMAT trajectories; not independent geometry.'})
    return rows


def run_case(root, input_path, spec, output, workers):
    resolve = lambda name: (input_path.parent/spec[name]['path']).resolve()
    force_path, export_folder = resolve('force_completed'), resolve('export_folder')
    force, request, meta, reports, evidence = verify_force_case(force_path, spec['force_completed']['sha256'])
    export, validation = verify_export(root, export_folder, evidence,
        spec['export_folder']['metadata_sha256'], spec['export_folder']['validation_sha256'])
    del reports
    if export['epoch_utc'] != force['mission']['epoch_utc'] or abs(export['duration_s']-90*DAY) > .001:
        raise ValueError('Stage4 requires the actual matched90day seasonal export')
    duration = float(export['duration_s'])
    candidate_class = spec['candidate_class']
    if candidate_class != force['class'] and not (force['architecture'] == 'original' and force['class'] == 'A' and candidate_class == 'A_original'):
        raise ValueError('Candidate class differs from the actual force case')
    control_path, control_request_path, control_receipt_path = resolve('control_windows'), resolve('control_request'), resolve('control_receipt')
    for name, path in [('control_windows', control_path), ('control_request', control_request_path), ('control_receipt', control_receipt_path)]:
        if sha(path) != spec[name]['sha256']:
            raise ValueError('Control input SHA mismatch: ' + name)
    control_request, control_receipt = load(control_request_path), load(control_receipt_path)
    initial = force['initial_state_source']
    if control_receipt['request_sha256'] != sha(control_request_path) or control_receipt['windows_sha256'] != sha(control_path):
        raise ValueError('J2 control completion has a different request/window hash')
    if initial['source_request_sha256'] != sha(control_request_path):
        raise ValueError('J2 control request is not the actual GMAT initial-state parent')
    if control_request['run_id'] != spec['control_source_run_id']:
        raise ValueError('J2 control source_run_id mismatch')
    offset = float((g.Time(force['mission']['epoch_utc'], scale='utc').tai-g.Time(control_request['mission']['epoch_utc'], scale='utc').tai).to_value('sec'))
    if abs(offset-float(initial['offset_s'])) > 1e-6:
        raise ValueError('Control/GMAT seasonal epoch offset mismatch')
    sets = {name: load(root/'research_sites'/(name+'.json'))['sites'] for name in SITE_SETS}
    expected_sites = {site['facility_id']: site for sites in sets.values() for site in sites}
    actual_sites = {site['facility_id']: site for site in force['mission']['facilities']}
    if set(expected_sites) != set(actual_sites):
        raise ValueError('Exactly the frozen K63+N8 sites are required')
    for fid, site in expected_sites.items():
        for name in ('latitude_deg', 'longitude_deg', 'altitude_m'):
            if site[name] != actual_sites[fid][name]:
                raise ValueError('Frozen facility coordinates changed')
    output.mkdir(parents=True, exist_ok=False)
    mission = deepcopy(force['mission']); mission['duration_s'] = duration
    geometry_request = {'run_id': force['run_id'], 'mission': mission, 'parameters': {'event_tolerance_s': .001}}
    save(output/'access_geometry_request.json', geometry_request)
    frame_folder = root/'cache/native_access_frames'/canonical({'epoch': mission['epoch_utc'], 'duration_s': duration})[:24]
    build_frame_cache(frame_folder, mission['epoch_utc'], duration)
    jobs = []
    parts = output/'access_parts'; parts.mkdir()
    for satellite in mission['satellites']:
        for day in range(90):
            lo, hi = day*DAY, duration if day == 89 else min((day+1)*DAY, duration)
            jobs.append({'request': geometry_request, 'start_s': lo, 'end_s': hi,
                'trajectory_folder': str(export_folder), 'frame_folder': str(frame_folder),
                'satellite_id': satellite['satellite_id'], 'facilities': list(actual_sites.values()),
                'output': str(parts/(satellite['satellite_id']+f'_{day:03d}.csv'))})
    receipts = []
    with ProcessPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futures = [pool.submit(access_job, job) for job in jobs]
        for index, future in enumerate(as_completed(futures), 1):
            receipts.append(future.result())
            if index % 30 == 0 or index == len(futures):
                print(json.dumps({'case_id': force['case_id'], 'completed_access_parts': index, 'total_parts': len(futures)}), flush=True)
    windows = []
    for receipt in receipts:
        if sha(receipt['path']) != receipt['sha256']:
            raise ValueError('Frozen access shard SHA mismatch')
        windows.extend(read_windows(receipt['path']))
    windows.sort(key=lambda row: (row['start_s'], row['satellite_id'], row['facility_id']))
    for row in windows:
        row.update(parent_window_id=row['window_id'], parent_input_sha256=spec['export_folder']['metadata_sha256'],
            window_id=force['run_id']+':shared_geometry:'+row['window_id'], source_run_id=force['run_id'],
            source_case_id=force['case_id'], candidate_class=candidate_class,
            left_boundary_censored=row['start_s'] == 0., right_boundary_censored=abs(row['end_s']-duration) < 1e-6,
            dynamics_label='actual_GMAT_full_forces')
    if len({row['window_id'] for row in windows}) != len(windows):
        raise ValueError('Overlapping access shards duplicated a physical interval')
    control_raw = read_windows(control_path)
    control = slice_j2_control([row for row in control_raw if row['facility_id'] in expected_sites], offset, duration,
        source_run_id=control_request['run_id'], input_sha256=sha(control_path), scope_id=force['case_id'].replace('/', ':'))
    write_csv(output/'native_windows.csv', windows); write_csv(output/'matched_J2_windows.csv', control)
    statistics, controls = {}, {}
    for name, sites in sets.items():
        view = output/name; view.mkdir()
        for label, source, run_id, destination in [('native', windows, force['run_id'], statistics),
                                                  ('matched_J2', control, control_request['run_id'], controls)]:
            summary, rows = summarize(source, sites, mission['epoch_utc'], duration,
                run_id=run_id, site_set=name, candidate_class=candidate_class)
            destination[name] = summary
            save(view/(label+'_statistics.json'), summary)
            for kind, values in rows.items():
                write_csv(view/(label+'_'+kind+'.csv'), values)
    result = {'status': 'passed', 'case_id': force['case_id'], 'architecture': force['architecture'],
        'candidate_class': candidate_class, 'source_producer_class': force['class'], 'run_id': force['run_id'],
        'season': force['season'], 'altitude_nominal_m': force['altitude_nominal_m'],
        'force_model': meta['force_model'], 'force_model_sha256': canonical(meta['force_model']),
        'source_artifacts': evidence, 'interpolation_validation_sha256': spec['export_folder']['validation_sha256'],
        'export_metadata_sha256': spec['export_folder']['metadata_sha256'],
        'source_J2_control': {'run_id': control_request['run_id'], 'windows_sha256': sha(control_path),
            'request_sha256': sha(control_request_path), 'receipt_sha256': sha(control_receipt_path), 'offset_s': offset},
        'site_ids': {name: [site['facility_id'] for site in sites] for name, sites in sets.items()},
        'statistics': statistics, 'matched_J2_statistics': controls,
        'matched_J2_comparisons': {name: matched_model_comparisons(statistics[name], controls[name], len(sites)) for name, sites in sets.items()},
        'shared_geometry': True, 'independent_geometry': False,
        'limitations': ['Native GMAT full forces and the local frozen-CIP J2 model differ in gravity, axes and perturbations; differences are model sensitivity, not local integration error.',
            'The exact same frozen access geometry is used on both trajectories; this is not independent geometry.',
            'Continuous 90day segments have 91 touched KST dates including two partial dates. Latency right-censoring is preserved in both models.',
            'Exactly nominal90days normalizes rate summaries. Tiny unobserved terminal-time residues are recorded without state extrapolation or time relabelling.',
            'Geometric opportunities do not establish pointing hardware, imaging or methane detection success.']}
    save(output/'CASE_ANALYSIS_COMPLETED.json', result)
    return result


def prepare_original_requests(root, request_output, export_base):
    """Verify and export ten completed native cases before any access results."""
    from constellation_native_interpolation import export_native
    root, request_output, export_base = Path(root).resolve(), Path(request_output).resolve(), Path(export_base).resolve()
    if not request_output.is_relative_to(root) or not export_base.is_relative_to(root) or request_output.exists() or export_base.exists():
        raise ValueError('New request and export folder under the study root required')
    propagation = root/'stage4/original_and_SSO500/PROPAGATION_SUMMARY.json'
    completed = load(propagation)
    if completed['status'] != 'passed' or len(completed['cases']) != 10:
        raise ValueError('All ten actual Stage4 force propagations must pass first')
    previous = root.parent/'20261114_orbit_proposal_check'
    previous_plan = load(previous/'control/RUN_PLAN.json')
    export_base.mkdir(parents=True)
    specifications = []
    for entry in sorted(completed['cases'], key=lambda item: (item['season'], item['architecture'])):
        force_path = (root/entry['case_id']).resolve().parent/'FORCE_CASE_COMPLETED.json'
        if not force_path.is_relative_to(root):
            raise ValueError('Unsafe actual force case path')
        force, _, _, reports, evidence = verify_force_case(force_path, sha(force_path))
        matches = [case for case in previous_plan['cases'] if case['request_sha256'] == force['initial_state_source']['source_request_sha256']]
        if len(matches) != 1:
            raise ValueError('J2 parent request does not uniquely identify the prior actual window run')
        old = matches[0]
        control_request = Path(old['request_path'])
        if not control_request.is_file():
            control_request = previous/'requests'/Path(old['request_path']).name
        control_windows = previous/'runs'/old['id']/'windows.csv'
        control_receipt = control_windows.parent/'RUN_COMPLETED.json'
        analysis_id = force['architecture']+'__'+force['season']
        if force['architecture'] == 'original' and force['season'] == '2025-06-21':
            export_folder = root/'stage4/native_export_original_summer_v1'
            if not (export_folder/'INTERPOLATION_VALIDATION.json').is_file():
                raise ValueError('The root actual-native interpolation preflight has not passed')
            metadata_sha, validation_sha = sha(export_folder/'metadata.json'), sha(export_folder/'INTERPOLATION_VALIDATION.json')
            verify_export(root, export_folder, evidence, metadata_sha, validation_sha)
        else:
            export_folder = export_base/analysis_id
            export_native(root, reports, export_folder, epoch_utc=force['mission']['epoch_utc'],
                source_artifacts=evidence, duration_s=90*DAY)
            metadata_sha, validation_sha = sha(export_folder/'metadata.json'), sha(export_folder/'INTERPOLATION_VALIDATION.json')
            verify_export(root, export_folder, evidence, metadata_sha, validation_sha)
        del reports
        import os
        relative = lambda path: os.path.relpath(path, request_output.parent).replace('\\', '/')
        specifications.append({'analysis_id': analysis_id,
            'candidate_class': 'A_original' if force['architecture'] == 'original' else force['class'],
            'force_completed': {'path': relative(force_path), 'sha256': sha(force_path)},
            'export_folder': {'path': relative(export_folder), 'metadata_sha256': metadata_sha, 'validation_sha256': validation_sha},
            'control_windows': {'path': relative(control_windows), 'sha256': sha(control_windows)},
            'control_request': {'path': relative(control_request), 'sha256': sha(control_request)},
            'control_receipt': {'path': relative(control_receipt), 'sha256': sha(control_receipt)},
            'control_source_run_id': load(control_request)['run_id']})
    request_output.parent.mkdir(parents=True, exist_ok=True)
    save(request_output, {'analysis_schema_version': '1.0', 'status': 'all_native_exports_verified_before_access_analysis',
        'source_propagation_summary_sha256': sha(propagation), 'cases': specifications})
    return {'status': 'passed', 'validated_export_cases': len(specifications), 'analysis_request_sha256': sha(request_output)}


def run(root, input_path, output, workers=2):
    root, input_path, output = Path(root).resolve(), Path(input_path).resolve(), Path(output).resolve()
    if root.name != '20261115_orbit_constellation_search' or not input_path.is_relative_to(root) or not output.is_relative_to(root) or output.exists():
        raise ValueError('Use a new output under the isolated study root')
    request = load(input_path)
    method = root/'control/NATIVE_ACCESS_ANALYSIS_METHOD.json'
    if sha(method) != method.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('Native access analysis method changed')
    before = {name: sha(ORBIT/'tools'/name) for name in ['constellation_native_analysis.py', 'proposal_engine.py', 'constellation_metrics.py', 'proposal_metrics.py']}
    method_value = load(method)
    if method_value['main_definitions_sha256'] != sha(root/'control/CONSTELLATION_DEFINITIONS.json'):
        raise ValueError('Main constellation definitions changed')
    expected = method_value['frozen_helpers_sha256']
    if any(before[name] != digest for name, digest in expected.items()):
        raise ValueError('A frozen geometry/statistics helper changed')
    output.mkdir(parents=True)
    (output/'analysis_request.json').write_bytes(input_path.read_bytes())
    records = []
    started = time.monotonic()
    for spec in request['cases']:
        name = spec['analysis_id']
        if not name or any(char not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-' for char in name) or '..' in name:
            raise ValueError('Unsafe native analysis identity')
        records.append(run_case(root, input_path, spec, output/name, workers))
    comparisons = force_matched_comparisons(records)
    write_csv(output/'FORCE_MATCHED_SSO_COMPARISONS.csv', comparisons)
    save(output/'FORCE_MATCHED_SSO_COMPARISONS.json', comparisons)
    if any(sha(ORBIT/'tools'/name) != digest for name, digest in before.items()):
        raise ValueError('Native analysis implementation changed during execution')
    result = {'status': 'passed', 'actual_analyzed_force_cases': len(records), 'cases': records,
        'force_matched_comparisons': comparisons, 'input_request_sha256': sha(input_path),
        'method_sha256': sha(method), 'source_sha256': before, 'elapsed_s': time.monotonic()-started,
        'scope': 'Force-matched external-trajectory sensitivity with shared frozen geometry and matched90day controls; not independent geometry.',
        'artifacts': [{'path': path.relative_to(output).as_posix(), 'sha256': sha(path)} for path in sorted(output.rglob('*')) if path.is_file()]}
    save(output/'SUMMARY.json', result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--input')
    parser.add_argument('--output')
    parser.add_argument('--prepare-original-request')
    parser.add_argument('--export-base')
    parser.add_argument('--workers', type=int, default=2)
    args = parser.parse_args()
    if args.prepare_original_request:
        if not args.export_base:
            parser.error('--export-base is required for preparation')
        result = prepare_original_requests(args.root, args.prepare_original_request, args.export_base)
        print(json.dumps(result))
    else:
        if not args.input or not args.output:
            parser.error('--input and --output are required for access analysis')
        result = run(args.root, args.input, args.output, args.workers)
        print(json.dumps({'status': result['status'], 'actual_analyzed_force_cases': result['actual_analyzed_force_cases']}))
