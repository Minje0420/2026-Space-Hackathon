"""Qualified first-year native access for the immutable three finalists.

This new observer reuses frozen access/quality/statistics functions. Daily EOL
checkpoints never become access trajectories. A diagnostic failure is retained
as not_run, not converted to a passed access analysis. Raw and reporting classes
are separate metadata. No selection or holdout result is changed here.
"""
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
import argparse
import hashlib
import json
import sys

ORBIT = Path(__file__).resolve().parents[1]
ROOT_NAME = '20261115_orbit_constellation_search'
DAY = 86400.
DURATION = 365 * DAY
SETS = ('K68_origin_lat0.0_lon0.0', 'N8_sites')
FIXED_CRITERIA = {'maximum_position_error_m': 1., 'maximum_velocity_error_m_s': .001}


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def load(path):
    return json.loads(Path(path).read_text('utf8'))


def save(path, document):
    with Path(path).open('x', encoding='utf8') as stream:
        json.dump(document, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def canonical(document):
    return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def inside(root, value):
    root = Path(root).resolve()
    lexical = Path(value)
    if not lexical.is_absolute():
        lexical = root / lexical
    target = lexical.resolve()
    if not target.is_relative_to(root):
        raise ValueError('Candidate annual evidence escapes the isolated root')
    for node in [lexical, *lexical.parents]:
        if node == root:
            break
        if node.is_symlink() or getattr(node, 'is_junction', lambda: False)():
            raise ValueError('Linked annual evidence is forbidden')
    return target


def referenced(root, record):
    if set(record) != {'path', 'sha256'}:
        raise ValueError('Annual evidence needs an explicit path and SHA')
    path = inside(root, record['path'])
    if not path.is_file() or sha(path) != record['sha256']:
        raise ValueError('Candidate annual evidence missing or changed: ' + str(record['path']))
    return path


def validate_export(root, spec):
    """Identity and fixed representation gate; no synthetic pass substitution."""
    folder = inside(root, spec['export_folder'])
    metadata_path, validation_path = folder / 'metadata.json', folder / 'INTERPOLATION_VALIDATION.json'
    if sha(metadata_path) != spec['metadata_sha256'] or sha(validation_path) != spec['validation_sha256']:
        raise ValueError('Candidate native metadata/validation SHA mismatch')
    metadata, validation = load(metadata_path), load(validation_path)
    if validation['status'] != 'passed' or validation['metadata_sha256'] != spec['metadata_sha256']:
        raise ValueError('Only fixed-gate passed native representations may enter access')
    if any(validation['criteria'].get(key) != value for key, value in FIXED_CRITERIA.items()):
        raise ValueError('Native representation criteria must not be relaxed')
    if abs(float(metadata['duration_s']) - DURATION) > .001:
        raise ValueError('Dense actual first365 horizon required; no partial source padding')
    if metadata['epoch_utc'] != '2025-01-01T00:00:00Z':
        raise ValueError('Candidate annual source must use the frozen2025 epoch')
    if metadata['source_artifacts'] != spec['source_artifacts'] or validation['source_artifacts'] != spec['source_artifacts']:
        raise ValueError('Candidate native actual-parent lineage mismatch')
    parents = spec['source_artifacts']['actual_parent_runs']
    satellites = set(metadata['satellites'])
    source_kind = spec['source_artifacts'].get('source_kind')
    if source_kind == 'fresh_joint_native15s':
        if spec['area_m2'] != .25 or spec['flux_sfu'] != 150.:
            raise ValueError('Fresh joint replacement is limited to the predeclared nominal force condition')
        if len(parents) != 1 or not parents[0].get('actual_run_id') or set(parents[0]['satellite_ids']) != satellites:
            raise ValueError('Joint source is one actual run with all three satellite identities, never three invented runs')
        if len(parents[0]['satellite_ids']) != 3:
            raise ValueError('Exactly three distinct satellite identities in the joint parent required')
        superseded = referenced(root, spec['source_artifacts']['superseded_source'])
        previous = load(superseded)
        if previous['status'] != 'failed' or previous['candidate_id'] != spec['candidate_id'] or previous['area_m2'] != spec['area_m2'] or previous['flux_sfu'] != spec['flux_sfu']:
            raise ValueError('Joint replacement must preserve the same nominal failed coast diagnostic')
    else:
        if source_kind not in {None, 'three_single_satellite_coast_native'}:
            raise ValueError('Unknown actual native execution mode')
        if len(parents) != 3 or len({row['actual_run_id'] for row in parents}) != 3:
            raise ValueError('Exactly three distinct actual single-satellite coast parents required')
        if {row['satellite_id'] for row in parents} != satellites:
            raise ValueError('Actual parent satellite identities differ from the export')
    if len(satellites) != 3:
        raise ValueError('Exactly three native satellite identities required')
    if len(metadata['parts']) != 3 or {row['satellite_id'] for row in metadata['parts']} != satellites:
        raise ValueError('All three native state arrays are required')
    for part in metadata['parts']:
        state_path = folder / (part['satellite_id'] + '.npy')
        if not state_path.is_file() or sha(state_path) != part['state_sha256']:
            raise ValueError('Candidate dense state array missing or corrupted')
    return folder, metadata, validation


def validate_spec(root, spec, selected, reporting_map):
    if spec.get('status', 'passed') != 'passed':
        raise ValueError('A failed/partial diagnostic must never enter access')
    sid = spec['candidate_id']
    if sid not in selected or spec['candidate_class'] != selected[sid]['candidate_class']:
        raise ValueError('Candidate was not the immutable finalist with this raw class')
    if spec.get('source_class', spec['candidate_class']) != spec['candidate_class']:
        raise ValueError('Raw source_class must remain the production class')
    if spec['reported_class'] != reporting_map[sid]['reported_class']:
        raise ValueError('Latest reporting class must use the separate reporting map')
    paths = {key: referenced(root, spec[key]) for key in ['design', 'control_request', 'control_windows', 'control_receipt']}
    design, request, receipt = load(paths['design']), load(paths['control_request']), load(paths['control_receipt'])
    if receipt['request_sha256'] != spec['control_request']['sha256'] or receipt['windows_sha256'] != spec['control_windows']['sha256']:
        raise ValueError('Candidate J2 completion receipt does not bind its request/windows')
    if receipt.get('run_id') != request['run_id']:
        raise ValueError('Candidate J2 source_run_id mismatch or absent in new completed case')
    if receipt.get('case_id') != sid or request['run_id'] != 'constellation-' + sid:
        raise ValueError('Use the original frozen candidate J2 source, not another design')
    mission = design['mission']
    if canonical(mission['satellites']) != canonical(request['mission']['satellites']):
        raise ValueError('Native and matched J2 candidate initial elements differ')
    if mission['epoch_utc'] != '2025-01-01T00:00:00Z' or mission['constraints']['off_nadir_max_deg'] != 30 or mission['constraints']['min_sun_elevation_deg'] != 30:
        raise ValueError('Epoch/off-nadir/Sun headline conditions changed')
    sats = mission['satellites']
    if len(sats) != 3 or any(row['mass_kg'] != 50 for row in sats):
        raise ValueError('The candidate observer retains three50kg satellites')
    altitudes = {float(row['altitude_m']) for row in sats}
    if len(altitudes) != 1 or not 450000 <= next(iter(altitudes)) <= 550000:
        raise ValueError('One actual finalist altitude in the frozen450-550km envelope required')
    folder, metadata, validation = validate_export(root, spec)
    if set(metadata['satellites']) != {sat['satellite_id'] for sat in sats}:
        raise ValueError('Native/J2 satellite identity mismatch')
    force = spec['source_artifacts']['force_model']
    if force['mass_kg'] != 50 or force['station_keeping'] or force['drag_area_m2'] != spec['area_m2'] or force['f107'] != spec['flux_sfu']:
        raise ValueError('Native source force combination or no-thrust scope changed')
    return {'paths': paths, 'design': design, 'control_request': request, 'export': folder,
            'metadata': metadata, 'validation': validation, 'nominal_altitude_m': next(iter(altitudes))}


def validate_diagnostic(diagnostic, selected):
    """A completed27-condition diagnostic may yield a qualified subset only."""
    if diagnostic['status'] not in {'passed', 'completed', 'completed_with_failures'}:
        raise ValueError('All candidate diagnostic attempts must finish before annual analysis')
    expected = {(cid, area, flux) for cid in selected for area in (.15, .25, .5) for flux in (100., 150., 200.)}
    records = diagnostic['records']
    keyed = {(row['candidate_id'], row['area_m2'], row['flux_sfu']): row for row in records}
    if len(keyed) != len(records) or set(keyed) != expected:
        raise ValueError('The complete fixed nine-force diagnostic grid is required for every finalist')
    specs = diagnostic['qualified']
    keys = [(row['candidate_id'], row['area_m2'], row['flux_sfu']) for row in specs]
    if len(set(keys)) != len(keys):
        raise ValueError('Duplicate qualified physical force condition')
    for key, spec in zip(keys, specs):
        record = keyed[key]
        if record['status'] != 'passed':
            raise ValueError('A failed diagnostic record cannot be relabelled qualified')
        for field in ['metadata_sha256', 'validation_sha256', 'export_folder', 'source_artifacts']:
            if spec[field] != record[field]:
                raise ValueError('Qualified export differs from the completed diagnostic record')
    if set(keys) != {key for key, row in keyed.items() if row['status'] == 'passed'}:
        raise ValueError('Every passed diagnostic must be included; no favorable-case omission')
    return specs, expected


def yearly_statistics(windows, facilities, duration, *, run_id, site_set, candidate_class, known_prefix):
    from constellation_metrics import analyze_constellation
    from proposal_metrics import analyze_period
    constellation = analyze_constellation(windows, facilities, '2025-01-01T00:00:00Z', 0., duration,
        calendar_year=2025, available_end_s=duration, run_id=run_id, site_set=site_set,
        candidate_class=candidate_class, known_no_access_intervals=known_prefix)
    point, daily = {}, []
    year = analyze_period(windows, facilities, '2025-01-01T00:00:00Z', 0., duration,
        local_calendar_year=2025, denominator_days=365., available_end_s=duration)
    daily.extend(dict(row, period='year') for row in year.pop('daily_rows'))
    point['year'] = year
    epoch = datetime(2025, 1, 1, tzinfo=timezone.utc)
    for name, date in [('spring', '2025-03-21'), ('summer', '2025-06-21')]:
        lo = (datetime.fromisoformat(date + 'T00:00:00+00:00') - epoch).total_seconds()
        value = analyze_period(windows, facilities, '2025-01-01T00:00:00Z', lo, lo + 90 * DAY,
            denominator_days=90., available_end_s=duration)
        daily.extend(dict(row, period=name) for row in value.pop('daily_rows'))
        point[name] = value
    for month in range(1, 13):
        period = constellation['statistics'][f'm_{month:02d}']['period']
        value = analyze_period(windows, facilities, '2025-01-01T00:00:00Z', period['start_s'], period['end_s'],
            denominator_days=period['normalization_days'], available_end_s=duration)
        daily.extend(dict(row, period=f'm_{month:02d}') for row in value.pop('daily_rows'))
        point[f'm_{month:02d}'] = value
    nominal = {tier: {kind: {'count': value[kind]['count'], 'normalization_days': 365., 'per_day': value[kind]['count'] / 365.}
               for kind in ('passes', 'visits')} for tier, value in constellation['statistics']['year']['tiers'].items()}
    return {'point': point, 'constellation': constellation['statistics'], 'nominal_365day_rates': nominal}, {
        'passes': constellation['pass_rows'], 'visits': constellation['visit_rows'], 'daily': constellation['daily_rows'],
        'latency': constellation['latency_rows'], 'point_daily': daily}


def analyze(root, diagnostic_path, output, workers=3):
    root = Path(root).resolve()
    diagnostic_path, output = inside(root, diagnostic_path), inside(root, output)
    if root.name != ROOT_NAME or output.exists() or workers < 1:
        raise ValueError('Fresh candidate annual output under the isolated root required')
    sys.path.insert(0, str(ORBIT)); sys.path.insert(0, str(ORBIT / 'tools'))
    from proposal_engine import access_job, build_frame_cache, read_windows
    from constellation_native_analysis import write_csv, slice_j2_control
    from constellation_annual_native_refined import sampled_height
    from constellation_guard_compute import quality_job
    from constellation_score import measurements, preservation_guards
    from constellation_native_boundary import context_for_set
    protected = ['constellation_annual_native_refined.py', 'constellation_native_interpolation.py',
        'constellation_native_analysis.py', 'proposal_engine.py', 'constellation_guard_compute.py',
        'constellation_quality.py', 'constellation_metrics.py', 'proposal_metrics.py', 'constellation_score.py',
        'constellation_native_boundary.py', 'constellation_annual_candidate_access.py']
    source_before = {name: sha(ORBIT / 'tools' / name) for name in protected}
    diagnostic = load(diagnostic_path)
    frozen_path = root / 'control/FINALISTS_FROZEN_2025.json'
    if sha(frozen_path) != frozen_path.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('Immutable finalist record changed')
    frozen = load(frozen_path)
    selected = {row['case_id']: row for row in frozen['selected']}
    map_path = root / 'control/CLASSIFICATION_REPORTING_MAP_2025_V1.json'
    reporting = {row['case_id']: row for row in load(map_path)['finalists']}
    method_path = root / 'control/ANNUAL_NATIVE_REFINED_ANALYSIS_METHOD.json'
    if sha(method_path) != method_path.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('The unchanged annual analysis method SHA differs')
    input_hashes = {str(path.relative_to(root)): sha(path) for path in [diagnostic_path, frozen_path, map_path,
        method_path, root / 'control/SEARCH_REFERENCES_NOMINAL.json']}
    specs, planned_conditions = validate_diagnostic(diagnostic, selected)
    if any(spec['map_sha256'] != sha(map_path) for spec in specs):
        raise ValueError('Candidate reporting class map SHA mismatch')
    # Validate every qualified source before creating output or running access.
    verified = [(spec, validate_spec(root, spec, selected, reporting)) for spec in specs]
    for spec, checked in verified:
        input_hashes.update({str(path.relative_to(root)): sha(path) for path in checked['paths'].values()})
        input_hashes.update({str((checked['export'] / name).relative_to(root)): sha(checked['export'] / name)
                             for name in ['metadata.json', 'INTERPOLATION_VALIDATION.json']})
        if spec['source_artifacts'].get('source_kind') == 'fresh_joint_native15s':
            old_path = referenced(root, spec['source_artifacts']['superseded_source'])
            input_hashes[str(old_path.relative_to(root))] = sha(old_path)
    if any(checked['validation']['source_sha256'] != source_before['constellation_native_interpolation.py'] for _, checked in verified):
        raise ValueError('Native representation implementation differs from the frozen helper')
    output.mkdir(parents=True)
    (output / 'diagnostic_input.json').write_bytes(diagnostic_path.read_bytes())
    if not verified:
        summary = {'status': 'not_run', 'reason': 'No candidate dense native export passed the unchanged representation criteria.',
            'actual_access_cases': 0, 'qualified_export_cases': 0, 'planned_force_conditions': len(planned_conditions),
            'all_planned_conditions_analyzed': False, 'cases': [], 'skipped_failed_diagnostics_preserved': diagnostic['records'],
            'diagnostic': {'path': str(diagnostic_path.relative_to(root)), 'sha256': sha(diagnostic_path)},
            'source_sha256': source_before, 'input_hashes': input_hashes,
            'adoption_status': 'not_assessed', 'not_a_successful_annual_access_validation': True}
        save(output / 'SUMMARY.json', summary)
        return summary
    lineage_path = root / 'control/PREFIX_PROOF_LINEAGE_V1.json'
    if sha(lineage_path) != lineage_path.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('Strict observer prefix lineage changed')
    lineage = load(lineage_path)
    if lineage['status'] != 'passed' or lineage['source_sha256'] != sha(ORBIT / 'tools/constellation_bounds.py'):
        raise ValueError('Strict observer prefix proof implementation/status mismatch')
    record = next(row for row in lineage['years'] if row['year'] == 2025)
    proof_path = referenced(root, record['proof'])
    proof = load(proof_path)
    if proof['year'] != 2025 or proof['epoch_utc'] != '2025-01-01T00:00:00Z' or proof['status'] != 'passed' or proof['continuous_upper_bound_max_deg'] >= 30.:
        raise ValueError('Missing correct-year continuous first9h solar proof')
    if proof['observer_interval_utc'] != ['2024-12-31T15:00:00Z', '2025-01-01T00:00:00Z']:
        raise ValueError('Missing KST prefix interval differs')
    sets = {name: load(root / 'research_sites' / (name + '.json'))['sites'] for name in SETS}
    ids = {site['facility_id'] for sites in sets.values() for site in sites}
    proof_sites = {site['facility_id']: site for site in proof['sites']}
    if not ids <= set(proof_sites) or not all(proof_sites[fid]['no_sun_ge_30'] for fid in ids):
        raise ValueError('Observer prefix proof does not cover every selected site')
    prefix = [(-32400., 0.)]
    baseline = next(row for row in load(root / 'control/SEARCH_REFERENCES_NOMINAL.json')['measurements'] if row['candidate_class'] == 'A_original')
    frames = root / 'cache/frames_2025_extended'
    frame_metadata = build_frame_cache(frames, '2025-01-01T00:00:00Z', 444 * DAY)
    if any(sha(frames / name) != value for name, value in frame_metadata['files'].items()):
        raise ValueError('Absolute time frame cache bytes changed')
    results = []
    for spec, checked in verified:
        cid, analysis_id = spec['candidate_id'], spec['analysis_id']
        folder = output / cid / analysis_id
        if not folder.resolve().is_relative_to(output) or folder.exists():
            raise ValueError('Fresh distinct candidate/force analysis folder required')
        folder.mkdir(parents=True)
        export, metadata = checked['export'], checked['metadata']
        duration = float(metadata['duration_s'])
        mission = deepcopy(checked['design']['mission'])
        source_sites = {row['facility_id']: row for row in mission['facilities']}
        if not ids <= set(source_sites) or any(source_sites[row['facility_id']][key] != row[key]
            for values in sets.values() for row in values for key in ['latitude_deg', 'longitude_deg', 'altitude_m']):
            raise ValueError('Frozen primary K63/N8 sites changed in candidate mission')
        mission['facilities'] = [source_sites[fid] for fid in sorted(ids)]
        mission['duration_s'] = duration
        raw_class = spec['candidate_class']
        geometry = {'run_id': spec['logical_analysis_run_id'], 'mission': mission, 'parameters': {'event_tolerance_s': .001}}
        save(folder / 'access_geometry_request.json', geometry)
        parts = folder / 'access_parts'; parts.mkdir()
        jobs = [{'request': geometry, 'start_s': day * DAY, 'end_s': duration if day == 364 else (day + 1) * DAY,
                 'trajectory_folder': str(export), 'frame_folder': str(frames), 'satellite_id': satellite['satellite_id'],
                 'facilities': mission['facilities'], 'output': str(parts / (satellite['satellite_id'] + f'_{day:03d}.csv'))}
                for satellite in mission['satellites'] for day in range(365)]
        windows = []
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for index, future in enumerate(as_completed([pool.submit(access_job, job) for job in jobs]), 1):
                part = future.result()
                if sha(part['path']) != part['sha256']:
                    raise ValueError('Native access shard bytes changed')
                windows.extend(read_windows(part['path']))
                if index % 150 == 0 or index == len(jobs):
                    print(json.dumps({'candidate_id': cid, 'analysis_id': analysis_id, 'access_parts': index, 'total': len(jobs)}), flush=True)
        windows.sort(key=lambda row: (row['start_s'], row['satellite_id'], row['facility_id']))
        parents = spec['source_artifacts']['actual_parent_runs']
        for row in windows:
            row.update(parent_window_id=row['window_id'], parent_input_sha256=spec['metadata_sha256'],
                window_id=spec['logical_analysis_run_id'] + ':' + row['window_id'],
                logical_analysis_run_id=spec['logical_analysis_run_id'], actual_parent_run_ids=[parent['actual_run_id'] for parent in parents],
                dynamics_label=spec['source_artifacts']['aggregation_kind'])
        if len({row['window_id'] for row in windows}) != len(windows):
            raise ValueError('Duplicate native physical window IDs')
        all_control = [row for row in read_windows(checked['paths']['control_windows']) if row['facility_id'] in ids]
        control = slice_j2_control(all_control, 0., duration, source_run_id=checked['control_request']['run_id'],
            input_sha256=spec['control_windows']['sha256'], scope_id='annual-' + cid + '-' + analysis_id)
        write_csv(folder / 'native_windows.csv', windows); write_csv(folder / 'matched_J2_windows.csv', control)
        statistics, controls, contexts = {}, {}, {}
        for name, facilities in sets.items():
            view = folder / name; view.mkdir(); contexts[name] = {}
            for label, catalog, source_id, target in [('native', windows, spec['logical_analysis_run_id'], statistics),
                ('matched_J2', control, checked['control_request']['run_id'], controls)]:
                value, rows = yearly_statistics(catalog, facilities, duration, run_id=source_id, site_set=name,
                    candidate_class=raw_class, known_prefix=prefix)
                target[name] = value; save(view / (label + '_statistics.json'), value)
                for kind, content in rows.items():
                    write_csv(view / (label + '_' + kind + '.csv'), content)
                contexts[name][label] = context_for_set(catalog, facilities, duration, run_id=source_id, site_set=name,
                    candidate_class=raw_class, satellite_ids=metadata['satellites'])
        quality_folder = folder / 'quality_parts'; quality_folder.mkdir()
        yearly = [row for row in windows if float(row['start_s']) < DURATION - 32400.]
        qjobs = [{'windows': [row for row in yearly if row['facility_id'] == site['facility_id']], 'request': geometry,
                  'case_id': cid + '_' + analysis_id, 'candidate_class': raw_class, 'facility_id': site['facility_id'],
                  'trajectory_folder': str(export), 'frame_folder': str(frames), 'output': str(quality_folder / (site['facility_id'] + '.csv'))}
                 for sites in sets.values() for site in sites]
        with ProcessPoolExecutor(max_workers=workers) as pool:
            qresults = list(pool.map(quality_job, qjobs))
        k63 = {site['facility_id'] for site in sets[SETS[0]]}
        primary = [row for row in qresults if row['facility_id'] in k63]
        total, long = sum(row['access_count'] for row in primary), sum(row['dwell_ge60_count'] for row in primary)
        quality = {'K63_access_count': total, 'K63_dwell_ge60_count': long, 'K63_dwell_ge60_percent': 100 * long / total if total else None,
            'maximum_raw_fixed_north_deg_s': max((row['maximum_raw_fixed_north_deg_s'] for row in qresults if row['maximum_raw_fixed_north_deg_s'] is not None), default=None),
            'per_facility': qresults}
        altitude = sampled_height(export, frames)
        guard_view = {'case_id': cid + '_' + analysis_id, 'candidate_class': raw_class, 'year': 2025, 'satellite_count': 3, 'sites': statistics}
        measured = measurements(guard_view, quality, altitude)
        measured['actual_duration_normalized_pass_year'] = measured['pass_year']
        measured['pass_year'] = measured['pass_year_count'] / 365.
        guard = preservation_guards(measured, baseline, nominal_altitude_m=checked['nominal_altitude_m'])
        result = {'status': 'passed', 'candidate_id': cid, 'analysis_id': analysis_id,
            'candidate_class': raw_class, 'source_class': raw_class, 'reported_class': spec['reported_class'], 'map_sha256': spec['map_sha256'],
            'area_m2': spec['area_m2'], 'flux_sfu': spec['flux_sfu'], 'nominal_altitude_m': checked['nominal_altitude_m'],
            'statistics': statistics, 'matched_J2_statistics': controls, 'boundary_context': contexts,
            'quality': quality, 'height': altitude, 'measurements': measured, 'preservation_guard': guard,
            'actual_parent_runs': parents, 'actual_native_horizon_s': duration, 'nominal_normalization_days': 365.,
            'source_artifacts': spec['source_artifacts'],
            'actual_external_execution_count': len({parent['actual_run_id'] for parent in parents}),
            'control_request_sha256': spec['control_request']['sha256'], 'control_windows_sha256': spec['control_windows']['sha256'],
            'frame_cache_metadata_sha256': sha(frames / 'metadata.json'), 'known_first9h_solar_proof_sha256': sha(proof_path),
            'known_first9h_solar_proof_lineage_sha256': sha(lineage_path),
            'limitations': ['Raw execution class and latest reporting class remain separate; no frozen choice is replaced.',
                'Actual dense365day native sources only; DAILY EOL states never enter access.',
                'Matched J2 control is this candidate, preservation baseline is the original design.',
                'Right-censored yearly latency and uncertain boundary groups remain explicit.',
                'Passing samples do not certify continuous height or nativeGMAT uniform trajectory error.',
                'Execution complete may coexist with failed or pending performance guards. No maintained mission or adoption claim.']}
        save(folder / 'CASE_ANALYSIS_COMPLETED.json', result); results.append(result)
    if any(sha(ORBIT / 'tools' / name) != value for name, value in source_before.items()):
        raise ValueError('Frozen annual helper source changed during observer execution')
    if any(sha(root / path) != value for path, value in input_hashes.items()):
        raise ValueError('Candidate annual source evidence changed during observer execution')
    summary = {'status': 'passed', 'scope': 'Qualified no-control annual observation analysis only, not mission adoption.',
        'actual_access_cases': len(results), 'qualified_export_cases': len(specs),
        'planned_force_conditions': len(planned_conditions), 'all_planned_conditions_analyzed': len(results) == len(planned_conditions),
        'actual_external_parent_runs': len({row['actual_run_id'] for item in results for row in item['actual_parent_runs']}),
        'cases': results, 'diagnostic': {'path': str(diagnostic_path.relative_to(root)), 'sha256': sha(diagnostic_path)},
        'skipped_failed_diagnostics_preserved': diagnostic.get('records', []),
        'source_sha256': source_before, 'input_hashes': input_hashes, 'adoption_status': 'not_assessed',
        'artifacts': [{'path': path.relative_to(output).as_posix(), 'sha256': sha(path)} for path in sorted(output.rglob('*')) if path.is_file()]}
    save(output / 'SUMMARY.json', summary)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True); parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True); parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()
    result = analyze(args.root, args.input, args.output, args.workers)
    print(json.dumps({key: value for key, value in result.items() if key in {'status', 'actual_access_cases', 'qualified_export_cases'}}))
