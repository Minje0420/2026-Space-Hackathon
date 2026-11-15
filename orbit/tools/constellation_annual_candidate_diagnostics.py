"""Attempt the unchanged native365 representation gate on 27 coast groups.

Original single-satellite GMAT runs stay immutable. Only qualified groups may
be handed to a separate observer. DAILY lifetime states are never used.
"""
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
import argparse
import json
import sys
import time
import traceback

import numpy as np

ORBIT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ORBIT), str(ORBIT/'tools')]
from constellation_annual_native import verify_dense_parent
from constellation_native_analysis import sha, load, save, canonical
from constellation_native_interpolation import export_native
import constellation_gmat as g

DAY = 86400.
YEAR_SECONDS = 365*DAY
GRID = {(a, f) for a in (.15, .25, .5) for f in (100., 150., 200.)}
HELPERS = ('constellation_annual_native.py', 'constellation_native_interpolation.py',
           'constellation_native_analysis.py', 'constellation_gmat.py')


def qualified_record(record):
    return record.get('source_validation_status') == 'passed' and record.get('export_status') == 'passed'


def verify_helpers(method):
    if set(method['frozen_helpers_sha256']) != set(HELPERS):
        raise ValueError('Every frozen verification/interpolation helper is required')
    for name, digest in method['frozen_helpers_sha256'].items():
        if sha(ORBIT/'tools'/name) != digest:
            raise ValueError('Frozen helper changed: '+name)


def validate_design(design, control):
    mission = design['mission']
    if mission['epoch_utc'] != '2025-01-01T00:00:00Z' or len(mission['satellites']) != 3:
        raise ValueError('Frozen three-satellite2025Jan1 design required')
    if canonical(mission['satellites']) != canonical(control['mission']['satellites']):
        raise ValueError('Actual coast design differs from its frozen J2 parent')
    if any(sat['mass_kg'] != 50. for sat in mission['satellites']):
        raise ValueError('Do not change the three50kg spacecraft')
    if mission['constraints']['off_nadir_max_deg'] != 30. or mission['constraints']['min_sun_elevation_deg'] != 30.:
        raise ValueError('Do not relax the mission illumination or pointing')


def validate_models(models, area, flux):
    if len(models) != 3 or len({canonical(model) for model in models}) != 1:
        raise ValueError('Three actual satellites must share the same physical forces')
    model = models[0]
    if model['kind'] != 'full' or model['mass_kg'] != 50. or model['drag_area_m2'] != area or model['f107'] != flux or model['station_keeping']:
        raise ValueError('Actual no-thrust physical grid differs from its declaration')


def diagnostic_job(job):
    root, folder = Path(job['root']), Path(job['folder'])
    folder.mkdir(parents=True, exist_ok=False)
    record = {key: deepcopy(job[key]) for key in ('candidate_id', 'candidate_class', 'source_class',
        'reported_class', 'map_sha256', 'analysis_id', 'area_m2', 'flux_sfu',
        'logical_analysis_run_id', 'design', 'control_request', 'control_windows', 'control_receipt')}
    record.update(diagnostic_schema_version='1.0', nominal_duration_s=YEAR_SECONDS,
        source_parent_group={'path': job['parent_path'], 'sha256': job['parent_sha256']},
        source_validation_status='not_run', export_status='not_run', annual_access_status='not_run')
    reports, parents, models = {}, [], []
    try:
        parent_path = root/job['parent_path']
        if sha(parent_path) != job['parent_sha256']:
            raise ValueError('Completed parent group changed')
        parent = load(parent_path)
        if parent['status'] != 'passed' or parent['candidate_id'] != job['candidate_id'] or parent['candidate_class'] != job['source_class']:
            raise ValueError('Actual parent identity/execution class mismatch')
        if (float(parent['area_m2']), float(parent['flux_sfu'])) != (job['area_m2'], job['flux_sfu']):
            raise ValueError('Parent force grid mismatch')
        design_path = root/job['design']['path']
        if sha(design_path) != job['design']['sha256']:
            raise ValueError('Actual design changed')
        design = load(design_path)
        plan_path = root/'stage3'/job['candidate_id']/'COAST_PLAN.json'
        plan = load(plan_path)
        selected = [row for row in plan['jobs'] if (row['area_m2'], row['flux_sfu']) == (job['area_m2'], job['flux_sfu'])]
        if len(selected) != 3 or {row['satellite_id'] for row in selected} != set(design['initial_states']):
            raise ValueError('Three distinct real single-satellite parent jobs required')
        ready_by_sid = {row['satellite_id']: row for row in parent['source_artifacts']['actual_parent_runs']}
        if set(ready_by_sid) != set(design['initial_states']):
            raise ValueError('Parent readiness must identify three distinct actual satellites')
        for source_job in sorted(selected, key=lambda row: row['satellite_id']):
            if source_job['design_sha256'] != sha(design_path):
                raise ValueError('Coast job design hash mismatch')
            partial = False
            try:
                sid, report, meta, evidence = verify_dense_parent(root, source_job)
            except ValueError as exc:
                if str(exc) != 'Dense first365 actual horizon is incomplete; no padding allowed':
                    raise
                # The frozen verifier already checked every raw/run/hash/parser
                # gate before its horizon rejection. Re-read native solely to
                # retain the actual incomplete horizon, never to pad it.
                attempt = Path(source_job['folder'])
                meta = load(attempt/'configuration.json'); sid = source_job['satellite_id']
                raw = attempt/Path(meta['native_reports'][sid]).name
                report = g.parse_native(raw, meta['native_columns'][sid], meta['max_step_s'],
                    expected_initial=np.asarray(meta['expected_post_burn_states'][sid]), checkpoint_duplicates=True)
                evidence = deepcopy(ready_by_sid[sid])
                evidence.update(actual_dense_horizon_s=float(report[0][-1]), dense_rows=len(report[0]),
                    verifier_scope='All frozen pre-horizon checks passed; actual dense horizon incomplete')
                partial = True
            actual_request = load(Path(source_job['folder'])/'request.json')
            if meta['epoch_utc'] != design['mission']['epoch_utc'] or actual_request['mission']['epoch_utc'] != design['mission']['epoch_utc']:
                raise ValueError('Actual configuration/request epoch differs from the frozen design')
            if abs(float(report[0][0])) > .001 or not np.all(np.isfinite(report[1])):
                raise ValueError('Actual native time origin or Cartesian values invalid')
            if meta['max_step_s'] != 30.:
                raise ValueError('This diagnostic is only the existing frozen max30s coast source')
            if not np.array_equal(np.asarray(meta['expected_post_burn_states'][sid]), np.asarray(design['initial_states'][sid])):
                raise ValueError('Actual Cartesian initial state differs from the frozen design')
            ready = ready_by_sid[sid]
            for key in ('actual_run_id', 'actual_case_id', 'coast_completed_sha256', 'case_completed_sha256', 'request_sha256', 'configuration_sha256', 'execution_sha256'):
                if evidence[key] != ready[key]:
                    raise ValueError('Parsed source differs from the completed parent evidence: '+key)
            evidence['actual_dense_horizon_s'] = float(report[0][-1])
            evidence['dense_rows'] = len(report[0])
            evidence['incomplete_first365'] = partial
            evidence['actual_native_start_s'] = float(report[0][0])
            evidence['actual_epoch_utc'] = meta['epoch_utc']
            evidence['parsed_units'] = {'time': 'SI seconds from actual epoch', 'position': 'GCRS-compatible EarthMJ2000Eq metres', 'velocity': 'metres/second'}
            reports[sid] = report; parents.append(evidence); models.append(meta['force_model'])
        validate_models(models, job['area_m2'], job['flux_sfu'])
        source = {'aggregation_kind': 'Three separate actual immutable max30s GMAT no-thrust executions; no new external run.',
            'analysis_group_id': job['analysis_id'], 'actual_parent_runs': parents,
            'design_sha256': sha(design_path), 'coast_plan_sha256': sha(plan_path),
            'parent_group_sha256': job['parent_sha256'], 'force_model': models[0],
            'source_candidate_class': job['source_class'], 'reported_candidate_class': job['reported_class'],
            'report_classification_map_sha256': job['map_sha256']}
        record.update(source_validation_status='passed', source_artifacts=source,
            actual_native_horizon_s_by_satellite={sid: float(value[0][-1]) for sid, value in reports.items()},
            actual_parent_run_ids=[row['actual_run_id'] for row in parents])
        export = Path(job['export_folder'])
        try:
            export_native(root, reports, export, epoch_utc=design['mission']['epoch_utc'],
                source_artifacts=source, duration_s=YEAR_SECONDS)
        except Exception:
            record['export_exception'] = traceback.format_exc()
        if (export/'INTERPOLATION_VALIDATION.json').is_file():
            validation = load(export/'INTERPOLATION_VALIDATION.json')
            record.update(export_folder=export.relative_to(root).as_posix(),
                metadata_sha256=sha(export/'metadata.json'), validation_sha256=sha(export/'INTERPOLATION_VALIDATION.json'),
                export_status=validation['status'], checks=validation['checks'], criteria=validation['criteria'])
        else:
            incomplete = abs(min(record['actual_native_horizon_s_by_satellite'].values())-YEAR_SECONDS) > .001
            record['export_status'] = 'failed_incomplete_native_horizon' if incomplete else 'failed_execution'
        if sha(parent_path) != job['parent_sha256']:
            raise ValueError('Immutable source group changed during diagnostic')
    except Exception:
        record.update(source_validation_status='failed', export_status='not_run_source_invalid', source_exception=traceback.format_exc())
    record['status'] = 'passed' if qualified_record(record) else 'failed'
    record['annual_access_status'] = 'qualified_not_run' if qualified_record(record) else 'not_run'
    record['limitations'] = ['Fixed1m/.001 representation criteria unchanged; failed or incomplete sources never enter annual access.',
        'Parent whole-EOL duration is never substituted for the actual dense first365 horizon.',
        'Execution source class stays frozen; reported class follows the separately hashed latest user map.']
    save(folder/'EXPORT_RESULT.json', record)
    return {'record_path': str(folder/'EXPORT_RESULT.json'), 'sha256': sha(folder/'EXPORT_RESULT.json'),
        'candidate_id': job['candidate_id'], 'analysis_id': job['analysis_id'], 'export_status': record['export_status']}


def run(root, output, workers=6, poll_s=10.):
    root, output = Path(root).resolve(), Path(output).resolve()
    if root.name != '20261115_orbit_constellation_search' or not output.is_relative_to(root) or output.exists():
        raise ValueError('Fresh isolated top-level diagnostic output required')
    selection_path = root/'control/FINALISTS_FROZEN_2025.json'
    selection = load(selection_path)
    if sha(selection_path) != selection_path.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('Frozen candidate selection changed')
    method_path = root/'control/FINALIST_ANNUAL_NATIVE30_METHOD_V1.json'
    method = load(method_path)
    if sha(method_path) != method_path.with_suffix('.sha256').read_text().split()[0] or method['source_sha256'] != sha(__file__):
        raise ValueError('Native30 diagnostic method changed')
    mapping_path = root/'control/CLASSIFICATION_REPORTING_MAP_2025_V1.json'
    mapping = load(mapping_path)
    if sha(mapping_path) != method['classification_map_sha256']:
        raise ValueError('Reported classification map changed')
    reported = {row['case_id']: row for row in mapping['finalists']}
    if method['frozen_selection_sha256'] != sha(selection_path) or method['frozen_definitions_sha256'] != sha(root/'control/CONSTELLATION_DEFINITIONS.json'):
        raise ValueError('Frozen selection/definitions differ from the diagnostic method')
    verify_helpers(method)
    output.mkdir(parents=True)
    jobs = []
    for candidate in selection['selected']:
        cid = candidate['case_id']
        if reported[cid]['source_class'] != candidate['candidate_class']:
            raise ValueError('Latest reported classification must preserve the execution source class')
        if candidate['candidate_class'] not in ('A', 'B'):
            raise ValueError('Only the frozen three source A/B candidates')
        design_path = root/'stage3'/cid/'DESIGN.json'
        request = root/'requests'/(cid+'.json'); windows = root/'cases'/cid/'windows.csv'
        receipt = root/'cases'/cid/'GEOMETRY_COMPLETED.json'
        design, control, marker = load(design_path), load(request), load(receipt)
        validate_design(design, control)
        if marker['request_sha256'] != sha(request) or marker['windows_sha256'] != sha(windows):
            raise ValueError('Actual matched J2 control changed')
        for area, flux in sorted(GRID):
            name = f'A{area:g}_F{flux:g}'
            job = {'root': str(root), 'candidate_id': cid, 'candidate_class': candidate['candidate_class'],
                'source_class': candidate['candidate_class'], 'reported_class': reported[cid]['reported_class'],
                'map_sha256': method['classification_map_sha256'], 'analysis_id': cid+'__'+name,
                'logical_analysis_run_id': 'annual-native30-analysis-'+cid+'-'+name,
                'area_m2': area, 'flux_sfu': flux, 'folder': str(output/'groups'/cid/name),
                'export_folder': str(root/'stage3/finalist_annual_coast30_exports_v1'/cid/name),
                'parent_path': f'stage3/{cid}/annual_native_parent_groups/{name}/PARENTS_COMPLETED.json',
                'design': {'path': design_path.relative_to(root).as_posix(), 'sha256': sha(design_path)},
                'control_request': {'path': request.relative_to(root).as_posix(), 'sha256': sha(request)},
                'control_windows': {'path': windows.relative_to(root).as_posix(), 'sha256': sha(windows)},
                'control_receipt': {'path': receipt.relative_to(root).as_posix(), 'sha256': sha(receipt)}}
            jobs.append(job)
    save(output/'PLAN.json', {'method_sha256': sha(method_path), 'frozen_selection_sha256': sha(selection_path), 'jobs': jobs})
    pending, active, completed = list(jobs), {}, []
    with ProcessPoolExecutor(max_workers=max(1, int(workers))) as pool:
        while pending or active:
            for job in list(pending):
                if len(active) >= workers: break
                path = root/job['parent_path']
                try: ready = path.is_file() and load(path).get('status') == 'passed'
                except json.JSONDecodeError: ready = False
                if not ready: continue
                actual = dict(job, parent_sha256=sha(path))
                active[pool.submit(diagnostic_job, actual)] = actual
                pending.remove(job)
            if active:
                done, _ = wait(active, timeout=poll_s, return_when=FIRST_COMPLETED)
                for future in done:
                    result = future.result(); active.pop(future); completed.append(result)
                    print(json.dumps({'completed_groups': len(completed), 'total': 27, **result}), flush=True)
            elif pending:
                time.sleep(poll_s)
            save(output/'PROGRESS.json', {'status': 'running', 'completed': len(completed), 'active': len(active),
                'waiting_source_groups': len(pending), 'total_groups': 27})
    records = [load(row['record_path']) for row in completed]
    verify_helpers(method)
    if sha(mapping_path) != method['classification_map_sha256'] or sha(selection_path) != method['frozen_selection_sha256']:
        raise ValueError('Immutable method parents changed during the diagnostic')
    qualified = [row for row in records if qualified_record(row)]
    result = {'status': 'completed', 'diagnostic_schema_version': '1.0', 'attempted_logical_groups': len(records),
        'planned_logical_groups': 27, 'expected_actual_single_satellite_runs': 81,
        'qualified_count': len(qualified), 'qualified': qualified, 'records': records,
        'method_sha256': sha(method_path), 'source_sha256': sha(__file__),
        'classification_map_sha256': method['classification_map_sha256'],
        'annual_access_status': 'not_run_no_qualified_sources' if not qualified else 'qualified_sources_ready_for_separate_observer',
        'limitations': ['Only actual first365 native data; no DAILY observation trajectory, no extrapolation or relaxed criterion.',
            'Source class and latest reported class are separately preserved; scientific source/selection is unchanged.']}
    save(output/'SUMMARY.json', result)
    return result


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', required=True); p.add_argument('--output', required=True); p.add_argument('--workers', type=int, default=6)
    a = p.parse_args(); result = run(a.root, a.output, a.workers)
    print(json.dumps({'status': result['status'], 'attempted': result['attempted_logical_groups'], 'qualified': result['qualified_count']}))
