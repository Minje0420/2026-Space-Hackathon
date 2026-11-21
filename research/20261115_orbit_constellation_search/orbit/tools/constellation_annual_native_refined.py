"""First-year observation reanalysis of nine fresh continuous native15s GMAT grids.

Daily lifetime reports are never used as observation trajectories. Fresh
joint three-satellite native runs and their actual run identities are explicit.
The original27 coast/EOL runs remain separate upstream evidence. Frozen
interpolation, geometry, statistics and their numerical criteria are reused.
"""
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
import argparse
import gzip
import hashlib
import json
import sys

import numpy as np
import erfa

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT)); sys.path.insert(0, str(ORBIT/'tools'))
import constellation_gmat as g
from constellation_native_interpolation import export_native
from constellation_native_analysis import sha, load, save, canonical, write_csv, slice_j2_control
from proposal_engine import access_job, build_frame_cache, read_windows, HermiteTrajectory, frame_interpolators
from constellation_guard_compute import quality_job
from constellation_metrics import analyze_constellation
from proposal_metrics import analyze_period
from constellation_score import measurements, preservation_guards
from constellation_native_boundary import context_for_set

DAY = 86400.
YEAR = 2025
NOMINAL = 365*DAY
SETS = ('K68_origin_lat0.0_lon0.0', 'N8_sites')


def verify_dense_parent(root, job):
    """Actual source identity and dense first365, not parse_case DAILY states."""
    attempt = Path(job['folder']).resolve()
    if not attempt.is_relative_to(root):
        raise ValueError('Use a completed coast under the isolated root')
    coast_path = attempt.parent/'COAST_COMPLETED.json'
    coast = load(coast_path)
    if coast['status'] != 'passed' or coast['job_hash'] != canonical(job):
        raise ValueError('Completed actual coast job identity mismatch')
    for item in coast['artifacts']:
        path = (attempt.parent/item['path']).resolve()
        if not path.is_relative_to(attempt.parent) or sha(path) != item['sha256']:
            raise ValueError('Completed coast artifact SHA mismatch')
    request, meta, case, execution = [load(attempt/name) for name in
        ['request.json', 'configuration.json', 'CASE_COMPLETED.json', 'execution.json']]
    if len({item['run_id'] for item in (coast, request, meta, case)}) != 1 or len({item['case_id'] for item in (coast, request, meta, case)}) != 1:
        raise ValueError('Actual coast source_run_id/case_id mismatch')
    if request['run_id'] != 'constellation-'+canonical({key: value for key, value in request.items() if key != 'run_id'})[:24]:
        raise ValueError('Actual coast canonical run identity mismatch')
    if sha(attempt/'request.json') != case['request_sha256'] or sha(attempt/'configuration.json') != case['configuration_sha256'] or canonical(request) != case['request_canonical_sha256']:
        raise ValueError('Actual coast request/configuration SHA mismatch')
    if execution['exit_code'] != 0 or execution != case['execution'] or execution['script_sha256'] != sha(attempt/'propagate.script'):
        raise ValueError('Actual coast execution receipt failed')
    if execution['startup_sha256'] != sha(attempt/'gmat_startup_isolated.txt'):
        raise ValueError('Actual coast startup changed')
    if meta['output_mode'] != 'daily_terminal' or meta['epoch_utc'] != '2025-01-01T00:00:00Z':
        raise ValueError('Expected Jan1 coast with separate native first365 output')
    compression = load(attempt/'RAW_COMPRESSION.json')
    if compression['status'] != 'passed' or not compression['lossless']:
        raise ValueError('Dense native compression has no lossless proof')
    zipped = {item['raw_path']: item for item in compression['files']}
    raw_hashes = {}
    for item in case['raw_outputs']:
        path = attempt/item['path']
        if path.is_file():
            digest = sha(path)
        else:
            info = zipped[item['path']]
            archive = attempt/info['gzip_path']
            if sha(archive) != info['gzip_sha256'] or info['raw_sha256'] != item['sha256']:
                raise ValueError('Dense native compressed/raw SHA mismatch')
            with gzip.open(archive, 'rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != item['sha256']:
            raise ValueError('Actual coast raw bytes changed')
        raw_hashes[item['path']] = digest
    sid = job['satellite_id']
    if list(meta['native_reports']) != [sid] or meta['force_model']['drag_area_m2'] != job['area_m2'] or meta['force_model']['f107'] != job['flux_sfu']:
        raise ValueError('Coast satellite/force-grid identity mismatch')
    # Direct dense parser is intentional. parse_case(daily_terminal) returns
    # daily checkpoints and must never feed observation geometry.
    raw_path = attempt/Path(meta['native_reports'][sid]).name
    times, states = g.parse_native(raw_path, meta['native_columns'][sid], meta['max_step_s'],
        expected_initial=np.asarray(meta['expected_post_burn_states'][sid]), checkpoint_duplicates=True)
    if abs(float(times[-1])-NOMINAL) > .001:
        raise ValueError('Dense first365 actual horizon is incomplete; no padding allowed')
    evidence = {'satellite_id': sid, 'actual_run_id': case['run_id'], 'actual_case_id': case['case_id'],
        'coast_completed_sha256': sha(coast_path), 'case_completed_sha256': sha(attempt/'CASE_COMPLETED.json'),
        'request_sha256': sha(attempt/'request.json'), 'configuration_sha256': sha(attempt/'configuration.json'),
        'execution_sha256': sha(attempt/'execution.json'), 'actual_command': execution['command'],
        'actual_exit_code': execution['exit_code'], 'raw_uncompressed_sha256': raw_hashes,
        'dense_rows': len(times), 'actual_dense_horizon_s': float(times[-1]),
        'parser': 'g.parse_native(...checkpoint_duplicates=True), never DAILY lifetime states'}
    return sid, (times, states), meta, evidence


def unique_actual_parent_run_ids(specs):
    return sorted({parent['actual_run_id'] for spec in specs for parent in spec['source_artifacts']['actual_parent_runs']})


def prepare(root, output_request, export_base):
    from constellation_native_analysis import verify_force_case
    root, output_request, export_base = Path(root).resolve(), Path(output_request).resolve(), Path(export_base).resolve()
    if root.name != '20261115_orbit_constellation_search' or not output_request.is_relative_to(root) or not export_base.is_relative_to(root) or output_request.exists() or export_base.exists():
        raise ValueError('Fresh refined annual request/exports under the isolated root required')
    manifest_path = root/'control/ANNUAL_15S_REFINEMENT_MANIFEST.json'
    manifest = load(manifest_path)
    if manifest['status'] != 'passed' or len(manifest['cases']) != 9:
        raise ValueError('All nine actual15s native refinements must complete first')
    expected = {(a, f) for a in (.15, .25, .5) for f in (100., 150., 200.)}
    if {(row['area_m2'], row['flux_sfu']) for row in manifest['cases']} != expected:
        raise ValueError('Refinement must preserve the original fixed nine physical force cases')
    design_path = root/'stage3/original/DESIGN.json'
    design = load(design_path); mission = design['mission']
    if mission['epoch_utc'] != '2025-01-01T00:00:00Z' or len(mission['satellites']) != 3:
        raise ValueError('Original Jan1 three-satellite design required')
    previous = root.parent/'20261114_orbit_proposal_check'
    control_case = next(row for row in load(previous/'control/RUN_PLAN.json')['cases'] if row['id'] == 'baseline__inc40')
    control_request_path = Path(control_case['request_path'])
    control = load(control_request_path)
    if sha(control_request_path) != control_case['request_sha256'] or canonical(control['mission']['satellites']) != canonical(mission['satellites']):
        raise ValueError('Preserved J2 original request/initial design mismatch')
    trajectory_folder = previous/'cache/trajectories'/control_case['physical_key']
    trajectory_meta = load(trajectory_folder/'metadata.json')
    for part in trajectory_meta['parts']:
        sid = part['satellite_id']
        if sha(trajectory_folder/(sid+'.npy')) != part['state_sha256']:
            raise ValueError('J2 original state bytes changed')
        array = np.load(trajectory_folder/(sid+'.npy'), mmap_mode='r')
        equal = np.array_equal(array[0], np.asarray(design['initial_states'][sid])); array._mmap.close()
        if not equal: raise ValueError('Refinement and J2 Cartesian initial states differ')
    import os
    relative = lambda path: os.path.relpath(path, output_request.parent).replace('\\', '/')
    specs = []; export_base.mkdir(parents=True); output_request.parent.mkdir(parents=True, exist_ok=True)
    for row in sorted(manifest['cases'], key=lambda value: (value['area_m2'], value['flux_sfu'])):
        force_path = Path(row['force_completed_path'])
        if not force_path.is_absolute(): force_path = root/force_path
        force, request, meta, reports, evidence = verify_force_case(force_path, row['force_completed_sha256'])
        if meta['output_mode'] != 'native' or meta['max_step_s'] != 15. or abs(meta['duration_s']-NOMINAL) > .001:
            raise ValueError('Fresh continuous365day native15s source is required')
        if canonical(request['initial_states']) != canonical(design['initial_states']):
            raise ValueError('Refinement changed original Cartesian initial conditions')
        if request['mission']['epoch_utc'] != mission['epoch_utc'] or canonical(request['mission']['satellites']) != canonical(mission['satellites']):
            raise ValueError('Refinement changed epoch/spacecraft/phase design')
        model = meta['force_model']
        if model['drag_area_m2'] != row['area_m2'] or model['f107'] != row['flux_sfu'] or model['mass_kg'] != 50. or model['station_keeping']:
            raise ValueError('Refinement changed physical forcing or spacecraft mass')
        name = f"A{row['area_m2']:g}_F{row['flux_sfu']:g}"
        original_export = (root/'stage3/annual_native_exports_original9_v1'/name if name == 'A0.15_F100'
                           else root/'stage3/annual_native_export_diagnostics_v1'/name)
        original_meta = load(original_export/'metadata.json')
        if canonical(model) != canonical(original_meta['source_artifacts']['force_model']):
            raise ValueError('Refinement physical force model differs from the original30s coast')
        original_parent_runs = original_meta['source_artifacts']['actual_parent_runs']
        parent = dict(evidence, actual_run_id=force['run_id'], actual_case_id=force['case_id'],
                      satellite_ids=sorted(reports), source_kind='One actual joint three-satellite native15s365day GMAT execution')
        source = {'aggregation_kind': 'One fresh actual joint365day15s GMAT run; upstream30s coast/EOL runs remain separate valid references.',
            'analysis_group_id': 'annual-refined-original-'+name, 'actual_parent_runs': [parent],
            'refinement_manifest_sha256': sha(manifest_path), 'original_design_sha256': sha(design_path),
            'upstream_original_coast_actual_run_ids': [parent['actual_run_id'] for parent in original_parent_runs],
            'upstream_original30s_export_metadata_sha256': sha(original_export/'metadata.json'),
            'force_model': model, 'original30s_export_gate': 'Failed coarse60s withheld criterion retained; not used for access.'}
        folder = export_base/name
        export_native(root, reports, folder, epoch_utc=mission['epoch_utc'], source_artifacts=source, duration_s=NOMINAL)
        del reports
        specs.append({'analysis_id': name, 'area_m2': row['area_m2'], 'flux_sfu': row['flux_sfu'],
            'logical_analysis_run_id': 'annual-native15-analysis-original-'+name,
            'export_folder': relative(folder), 'metadata_sha256': sha(folder/'metadata.json'),
            'validation_sha256': sha(folder/'INTERPOLATION_VALIDATION.json'), 'source_artifacts': source})
    control_windows = previous/'runs/baseline__inc40/windows.csv'; control_receipt = control_windows.parent/'RUN_COMPLETED.json'
    save(output_request, {'schema_version': '1.0', 'scope': 'Fresh native15s first365 reanalysis; source/EOL references are not relabelled.',
        'design_path': relative(design_path), 'design_sha256': sha(design_path), 'cases': specs,
        'refinement_manifest_sha256': sha(manifest_path), 'actual_source_run_ids': unique_actual_parent_run_ids(specs),
        'control_request': relative(control_request_path), 'control_request_sha256': sha(control_request_path),
        'control_windows': relative(control_windows), 'control_windows_sha256': sha(control_windows),
        'control_receipt': relative(control_receipt), 'control_receipt_sha256': sha(control_receipt),
        'control_trajectory_folder': relative(trajectory_folder), 'control_trajectory_metadata_sha256': sha(trajectory_folder/'metadata.json')})
    return {'status': 'passed', 'native_exports': len(specs), 'actual_external_parent_runs': len(unique_actual_parent_run_ids(specs)), 'request_sha256': sha(output_request)}


def yearly_statistics(windows, facilities, duration, *, run_id, site_set, known_prefix):
    constellation = analyze_constellation(windows, facilities, '2025-01-01T00:00:00Z', 0., duration,
        calendar_year=2025, available_end_s=duration, run_id=run_id, site_set=site_set,
        candidate_class='A_original', known_no_access_intervals=known_prefix)
    point, daily = {}, []
    year = analyze_period(windows, facilities, '2025-01-01T00:00:00Z', 0., duration,
        local_calendar_year=2025, denominator_days=365., available_end_s=duration)
    daily.extend(dict(row, period='year') for row in year.pop('daily_rows'))
    point['year'] = year
    epoch = datetime(2025, 1, 1, tzinfo=timezone.utc)
    for name, date in [('spring', '2025-03-21'), ('summer', '2025-06-21')]:
        lo = (datetime.fromisoformat(date+'T00:00:00+00:00')-epoch).total_seconds()
        value = analyze_period(windows, facilities, '2025-01-01T00:00:00Z', lo, lo+90*DAY,
                              denominator_days=90., available_end_s=duration)
        daily.extend(dict(row, period=name) for row in value.pop('daily_rows')); point[name] = value
    for month in range(1, 13):
        period = constellation['statistics'][f'm_{month:02d}']['period']
        value = analyze_period(windows, facilities, '2025-01-01T00:00:00Z', period['start_s'], period['end_s'],
            denominator_days=period['normalization_days'], available_end_s=duration)
        daily.extend(dict(row, period=f'm_{month:02d}') for row in value.pop('daily_rows')); point[f'm_{month:02d}'] = value
    nominal = {tier: {kind: {'count': value[kind]['count'], 'normalization_days': 365.,
        'per_day': value[kind]['count']/365.} for kind in ('passes', 'visits')}
        for tier, value in constellation['statistics']['year']['tiers'].items()}
    return {'point': point, 'constellation': constellation['statistics'], 'nominal_365day_rates': nominal}, {
        'passes': constellation['pass_rows'], 'visits': constellation['visit_rows'],
        'daily': constellation['daily_rows'], 'latency': constellation['latency_rows'], 'point_daily': daily}


def sampled_height(folder, frame_folder):
    """Return definite sampled violations; do not borrow a J2-only certificate."""
    trajectory, rotation = HermiteTrajectory(folder), frame_interpolators(frame_folder)[0]
    result = []
    duration = float(trajectory.meta['duration_s'])
    times = np.unique(np.r_[np.arange(0., duration, 20.), duration])
    for sid in trajectory.meta['satellites']:
        minimum, maximum = float('inf'), -float('inf')
        for start in range(0, len(times), 20000):
            values = times[start:start+20000]
            p = np.einsum('nij,nj->ni', rotation(values), trajectory.state(sid, values)[:, :3])
            height = erfa.gc2gd(1, p)[2]
            minimum, maximum = min(minimum, float(height.min())), max(maximum, float(height.max()))
        result.append({'satellite_id': sid, 'sampled_minimum_m': minimum, 'sampled_maximum_m': maximum})
    low, high = min(row['sampled_minimum_m'] for row in result), max(row['sampled_maximum_m'] for row in result)
    return {'status': 'failed' if low < 449999. or high > 550001. else 'pending',
        'guard_minimum_m': low if low < 449999. else None,
        'guard_maximum_m': high if high > 550001. else None,
        'sampled_minimum_m': low, 'sampled_maximum_m': high, 'satellites': result,
        'limitation': 'Samples give definite represented-trajectory violations. Passing samples are not a continuous fullforce height certificate; the frozen J2-specific bound is not silently reused.'}


def analyze(root, request_path, output, workers=3):
    root, request_path, output = Path(root).resolve(), Path(request_path).resolve(), Path(output).resolve()
    if root.name != '20261115_orbit_constellation_search' or not request_path.is_relative_to(root) or not output.is_relative_to(root) or output.exists():
        raise ValueError('Fresh annual analysis under the isolated root required')
    method = root/'control/ANNUAL_NATIVE_REFINED_ANALYSIS_METHOD.json'
    if sha(method) != method.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('Annual native analysis method changed')
    source_before = {name: sha(ORBIT/'tools'/name) for name in ['constellation_annual_native_refined.py', 'constellation_annual_native.py',
        'constellation_native_interpolation.py', 'constellation_native_analysis.py', 'proposal_engine.py',
        'constellation_quality.py', 'constellation_metrics.py', 'constellation_score.py']}
    request = load(request_path); resolve = lambda key: (request_path.parent/request[key]).resolve()
    design = load(resolve('design_path'))
    if sha(resolve('design_path')) != request['design_sha256']:
        raise ValueError('Actual coast design SHA mismatch')
    for key in ('control_request', 'control_windows', 'control_receipt'):
        if sha(resolve(key)) != request[key+'_sha256']:
            raise ValueError('Preserved J2 input changed')
    control_request, receipt = load(resolve('control_request')), load(resolve('control_receipt'))
    if receipt['request_sha256'] != request['control_request_sha256'] or receipt['windows_sha256'] != request['control_windows_sha256']:
        raise ValueError('Preserved J2 completion linkage mismatch')
    lineage_path = root/'control/PREFIX_PROOF_LINEAGE_V1.json'
    if sha(lineage_path) != lineage_path.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('Strict prefix proof lineage changed')
    lineage = load(lineage_path)
    if lineage['status'] != 'passed' or lineage['source_sha256'] != sha(ORBIT/'tools/constellation_bounds.py'):
        raise ValueError('Strict prefix observer implementation/status mismatch')
    prefix_record = next(row for row in lineage['years'] if row['year'] == 2025)
    proof_path = root/prefix_record['proof']['path']
    if sha(proof_path) != prefix_record['proof']['sha256']:
        raise ValueError('Strict 2025 observer proof changed')
    proof = load(proof_path)
    if proof.get('year') != 2025 or proof.get('epoch_utc') != '2025-01-01T00:00:00Z' or proof.get('status') != 'passed' or proof.get('continuous_upper_bound_max_deg', 90.) >= 30.:
        raise ValueError('Independent first9h solar no-access proof is required')
    if proof['observer_interval_utc'] != ['2024-12-31T15:00:00Z', '2025-01-01T00:00:00Z']:
        raise ValueError('Strict prefix proof interval differs from the missing KST prefix')
    prefix = [(-32400., 0.)]
    sets = {name: load(root/'research_sites'/(name+'.json'))['sites'] for name in SETS}
    ids = {site['facility_id'] for sites in sets.values() for site in sites}
    sites = {site['facility_id']: site for site in design['mission']['facilities']}
    if set(sites) != ids or any(sites[site['facility_id']][key] != site[key]
        for values in sets.values() for site in values for key in ('latitude_deg', 'longitude_deg', 'altitude_m')):
        raise ValueError('The original annual analysis must keep the frozen K63+N8 sites')
    proof_sites = {site['facility_id']: site for site in proof['sites']}
    if not ids <= set(proof_sites) or not all(proof_sites[fid].get('no_sun_ge_30') for fid in ids):
        raise ValueError('The first9h proof does not cover every observation site')
    all_control = [row for row in read_windows(resolve('control_windows')) if row['facility_id'] in ids]
    baseline = next(row for row in load(root/'control/SEARCH_REFERENCES_NOMINAL.json')['measurements'] if row['candidate_class'] == 'A_original')
    # The same Jan1 absolute-time frame cache is shared with the frozen J2
    # study. Computing coordinate/Sun frames beyond the native state horizon
    # does not extrapolate or append an orbital state or an access window.
    frames = root/'cache/frames_2025_extended'
    frame_metadata = build_frame_cache(frames, design['mission']['epoch_utc'], 444*DAY)
    for name, digest in frame_metadata['files'].items():
        if sha(frames/name) != digest:
            raise ValueError('Frozen absolute-time frame cache bytes changed')
    output.mkdir(parents=True); (output/'analysis_request.json').write_bytes(request_path.read_bytes())
    results = []
    for spec in request['cases']:
        folder = output/spec['analysis_id']; folder.mkdir()
        export = (request_path.parent/spec['export_folder']).resolve()
        metadata, validation = load(export/'metadata.json'), load(export/'INTERPOLATION_VALIDATION.json')
        if sha(export/'metadata.json') != spec['metadata_sha256'] or sha(export/'INTERPOLATION_VALIDATION.json') != spec['validation_sha256'] or validation['status'] != 'passed':
            raise ValueError('The actual annual native export has not passed its fixed criteria')
        if validation['metadata_sha256'] != spec['metadata_sha256'] or validation['criteria']['maximum_position_error_m'] != 1. or validation['criteria']['maximum_velocity_error_m_s'] != .001:
            raise ValueError('Annual native representation proof or fixed criteria differ')
        if validation['source_sha256'] != source_before['constellation_native_interpolation.py']:
            raise ValueError('Annual native interpolation implementation changed')
        if metadata['source_artifacts'] != spec['source_artifacts'] or validation['source_artifacts'] != spec['source_artifacts']:
            raise ValueError('Annual combined export actual-parent lineage mismatch')
        for part in metadata['parts']:
            if sha(export/(part['satellite_id']+'.npy')) != part['state_sha256']:
                raise ValueError('Annual actual native state bytes changed')
        duration = float(metadata['duration_s'])
        mission = deepcopy(design['mission']); mission['duration_s'] = duration
        geometry = {'run_id': spec['logical_analysis_run_id'], 'mission': mission, 'parameters': {'event_tolerance_s': .001}}
        save(folder/'access_geometry_request.json', geometry)
        parts = folder/'access_parts'; parts.mkdir(); jobs = []
        for satellite in mission['satellites']:
            for day in range(365):
                jobs.append({'request': geometry, 'start_s': day*DAY,
                    'end_s': duration if day == 364 else (day+1)*DAY,
                    'trajectory_folder': str(export), 'frame_folder': str(frames),
                    'satellite_id': satellite['satellite_id'], 'facilities': mission['facilities'],
                    'output': str(parts/(satellite['satellite_id']+f'_{day:03d}.csv'))})
        windows = []
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(access_job, job) for job in jobs]
            for count, future in enumerate(as_completed(futures), 1):
                part = future.result()
                if sha(part['path']) != part['sha256']:
                    raise ValueError('Actual annual access shard changed')
                windows.extend(read_windows(part['path']))
                if count % 150 == 0 or count == len(jobs):
                    print(json.dumps({'analysis_id': spec['analysis_id'], 'access_parts': count, 'total': len(jobs)}), flush=True)
        windows.sort(key=lambda row: (row['start_s'], row['satellite_id'], row['facility_id']))
        for row in windows:
            row.update(parent_window_id=row['window_id'], parent_input_sha256=spec['metadata_sha256'],
                window_id=spec['logical_analysis_run_id']+':'+row['window_id'],
                logical_analysis_run_id=spec['logical_analysis_run_id'],
                actual_parent_run_ids=[parent['actual_run_id'] for parent in spec['source_artifacts']['actual_parent_runs']],
                dynamics_label=spec['source_artifacts']['aggregation_kind'])
        if len({row['window_id'] for row in windows}) != len(windows):
            raise ValueError('Duplicate annual physical window')
        control = slice_j2_control(all_control, 0., duration, source_run_id=control_request['run_id'],
            input_sha256=request['control_windows_sha256'], scope_id='annual-'+spec['analysis_id'])
        write_csv(folder/'native_windows.csv', windows); write_csv(folder/'matched_J2_windows.csv', control)
        statistics, controls, contexts = {}, {}, {}
        for name, facilities in sets.items():
            view = folder/name; view.mkdir()
            contexts[name] = {}
            for label, catalog, source_id, target in [('native', windows, spec['logical_analysis_run_id'], statistics),
                    ('matched_J2', control, control_request['run_id'], controls)]:
                value, rows = yearly_statistics(catalog, facilities, duration, run_id=source_id, site_set=name, known_prefix=prefix)
                target[name] = value; save(view/(label+'_statistics.json'), value)
                for kind, content in rows.items():
                    write_csv(view/(label+'_'+kind+'.csv'), content)
                contexts[name][label] = context_for_set(catalog, facilities, duration, run_id=source_id,
                    site_set=name, candidate_class='A_original', satellite_ids=metadata['satellites'])
        quality_folder = folder/'quality_parts'; quality_folder.mkdir()
        yearly = [row for row in windows if float(row['start_s']) < 365*DAY-32400.]
        qjobs = [{'windows': [row for row in yearly if row['facility_id'] == site['facility_id']],
            'request': geometry, 'case_id': spec['analysis_id'], 'candidate_class': 'A_original',
            'facility_id': site['facility_id'], 'trajectory_folder': str(export), 'frame_folder': str(frames),
            'output': str(quality_folder/(site['facility_id']+'.csv'))} for sites in sets.values() for site in sites]
        with ProcessPoolExecutor(max_workers=workers) as pool:
            qresults = list(pool.map(quality_job, qjobs))
        k63 = {site['facility_id'] for site in sets[SETS[0]]}
        primary = [row for row in qresults if row['facility_id'] in k63]
        total, long = sum(row['access_count'] for row in primary), sum(row['dwell_ge60_count'] for row in primary)
        quality = {'K63_access_count': total, 'K63_dwell_ge60_count': long,
            'K63_dwell_ge60_percent': 100*long/total if total else None,
            'maximum_raw_fixed_north_deg_s': max((row['maximum_raw_fixed_north_deg_s'] for row in qresults if row['maximum_raw_fixed_north_deg_s'] is not None), default=None),
            'per_facility': qresults}
        altitude = sampled_height(export, frames)
        guard_view = {'case_id': spec['analysis_id'], 'candidate_class': 'A_original', 'year': 2025,
            'satellite_count': 3, 'sites': statistics}
        measured = measurements(guard_view, quality, altitude)
        measured['actual_duration_normalized_pass_year'] = measured['pass_year']
        measured['pass_year'] = measured['pass_year_count']/365.
        guard = preservation_guards(measured, baseline, nominal_altitude_m=500000.)
        result = {'status': 'passed', 'analysis_id': spec['analysis_id'], 'candidate_class': 'A_original',
            'area_m2': spec['area_m2'], 'flux_sfu': spec['flux_sfu'], 'statistics': statistics,
            'matched_J2_statistics': controls, 'boundary_context': contexts, 'quality': quality,
            'height': altitude, 'measurements': measured, 'preservation_guard': guard,
            'actual_parent_runs': spec['source_artifacts']['actual_parent_runs'],
            'actual_native_horizon_s': duration, 'nominal_normalization_days': 365.,
            'frame_cache_metadata_sha256': sha(frames/'metadata.json'),
            'known_first9h_solar_proof_sha256': sha(proof_path),
            'known_first9h_solar_proof_lineage_sha256': sha(lineage_path),
            'limitations': ['Daily lifetime states were never used for access. All states come from dense native first365 reports.',
                'Logical geometry analysis IDs are separate from actual GMAT source run IDs; each fresh15s joint source run is explicit.',
                'No-thrust coast sensitivity is not a maintained mission or attitude-hardware demonstration.',
                'Annual native-to-J2 comparison uses shared geometry and equal365day lookahead limits; right-censored latency is retained.',
                'The frozen J2 continuous height certificate is not automatically transferred to fullforce; passing samples leave that guard pending.']}
        save(folder/'CASE_ANALYSIS_COMPLETED.json', result); results.append(result)
    if any(sha(ORBIT/'tools'/name) != digest for name, digest in source_before.items()):
        raise ValueError('Annual native analysis source changed during execution')
    result = {'status': 'passed', 'actual_area_flux_cases': len(results), 'actual_external_parent_runs': len(unique_actual_parent_run_ids(request['cases'])), 'actual_source_run_ids': unique_actual_parent_run_ids(request['cases']),
        'cases': results, 'analysis_request_sha256': sha(request_path), 'source_sha256': source_before,
        'adoption_status': 'not_assessed_by_no_thrust_native_reanalysis',
        'artifacts': [{'path': path.relative_to(output).as_posix(), 'sha256': sha(path)} for path in sorted(output.rglob('*')) if path.is_file()]}
    save(output/'SUMMARY.json', result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True); parser.add_argument('--input'); parser.add_argument('--output')
    parser.add_argument('--prepare-request'); parser.add_argument('--export-base'); parser.add_argument('--workers', type=int, default=3)
    args = parser.parse_args()
    if args.prepare_request:
        if not args.export_base: parser.error('--export-base is required')
        print(json.dumps(prepare(args.root, args.prepare_request, args.export_base)))
    else:
        if not args.input or not args.output: parser.error('--input and --output are required')
        result = analyze(args.root, args.input, args.output, args.workers)
        print(json.dumps({'status': result['status'], 'actual_area_flux_cases': result['actual_area_flux_cases']}))
