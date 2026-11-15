"""Read-only Stage4 access check using the unchanged previous independent method.

The input trajectories are shared. Only the application-level coordinate,
illumination, off-nadir, occultation and event calculations are independent.
This module never imports orbit/src, metrics, or a source predecessor module.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np

ORBIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ORBIT))
from tools.proposal_independent_access import (independent_windows, compare_window_sets,
    access_geometry, astropy_rotation, observer_sun_altitude, wgs84_ground)

DAY = 86400.0
PRIMARY = 'N8_sites'
SUPPLEMENTAL = 'K68_origin_lat0.0_lon0.0'


def sha(path):
    with Path(path).open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256')
    return digest.hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2,
                                   allow_nan=False) + '\n', encoding='utf-8')


def write_csv(path, rows):
    columns = list(dict.fromkeys(key for row in rows for key in row)) or ['window_id']
    with Path(path).open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows({key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
                         for key, value in row.items()} for row in rows)


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def clip_windows(rows, start_s, end_s, *, source_run_id, source_sha256, scope_id):
    """Preserve every intersecting physical interval and the clipped lineage."""
    result = []
    for original in rows:
        left, right = float(original['start_s']), float(original['end_s'])
        if right <= start_s or left >= end_s:
            continue
        row = dict(original, start_s=max(left, start_s), end_s=min(right, end_s),
                   source_run_id=source_run_id, source_windows_sha256=source_sha256)
        if left < start_s or right > end_s:
            row.update(parent_window_id=original['window_id'], parent_input_sha256=source_sha256,
                       window_id=original['window_id'] + ':stage4_clip:' + scope_id,
                       clipped_start=left < start_s, clipped_end=right > end_s)
        result.append(row)
    return sorted(result, key=lambda row: (row['start_s'], row['satellite_id'], row['facility_id']))


class ReadOnlyTrajectory:
    """Same saved position/velocity Hermite polynomial; no new propagation."""
    def __init__(self, folder, metadata=None):
        self.path = Path(folder)
        self.meta = metadata or load(self.path / 'metadata.json')
        self.step = float(self.meta['cache_step_s'])
        self.duration = float(self.meta['duration_s'])
        self.data = {sid: np.load(self.path / (sid + '.npy'), mmap_mode='r')
                     for sid in self.meta['satellites']}

    def state(self, sid, times):
        values = np.asarray(times, dtype=float)
        if not np.all(np.isfinite(values)) or np.any(values < 0) or np.any(values > self.duration):
            raise ValueError('No trajectory extrapolation')
        array = self.data[sid]
        indices = np.minimum((values / self.step).astype(np.int64), len(array) - 2)
        left = indices * self.step
        right = np.minimum(left + self.step, self.duration)
        h = (right - left)[..., None]
        u = ((values - left) / (right - left))[..., None]
        a, b = array[indices], array[indices + 1]
        r0, v0, r1, v1 = a[..., :3], a[..., 3:], b[..., :3], b[..., 3:]
        position = (2*u**3-3*u*u+1)*r0 + (u**3-2*u*u+u)*h*v0 + (-2*u**3+3*u*u)*r1 + (u**3-u*u)*h*v1
        velocity = ((6*u*u-6*u)/h)*r0 + (3*u*u-4*u+1)*v0 + ((-6*u*u+6*u)/h)*r1 + (3*u*u-2*u)*v1
        return np.concatenate((position, velocity), axis=-1)

    def close(self):
        for values in self.data.values():
            values._mmap.close()


def validate_inputs(case, request, marker, windows_path, trajectory_folder, definitions_sha256):
    """Reject a valid-looking CSV from a different run, case, or cache."""
    if marker['case_id'] != case['case_id'] or marker['run_id'] != request['run_id']:
        raise ValueError('Source case_id/run_id mismatch')
    if marker['candidate_class'] != case['candidate_class']:
        raise ValueError('Source candidate_class mismatch')
    if marker['mission_sha256'] != canonical_hash(request['mission']):
        raise ValueError('Mission hash mismatch')
    if marker['definitions_sha256'] != definitions_sha256:
        raise ValueError('Frozen constellation definitions mismatch')
    if marker['windows_sha256'] != sha(windows_path):
        raise ValueError('Raw window hash mismatch')
    meta = load(Path(trajectory_folder) / 'metadata.json')
    if meta['epoch_utc'] != request['mission']['epoch_utc']:
        raise ValueError('Trajectory epoch mismatch')
    if float(meta['duration_s']) < float(request['mission']['duration_s']):
        raise ValueError('Trajectory is shorter than the source mission')
    identifiers = [satellite['satellite_id'] for satellite in request['mission']['satellites']]
    if meta['satellites'] != identifiers or set(marker['state_array_sha256']) != set(identifiers):
        raise ValueError('Trajectory satellite identity mismatch')
    parts = {part['satellite_id']: part for part in meta['parts']}
    hashes = {}
    for sid in identifiers:
        path = Path(trajectory_folder) / (sid + '.npy')
        digest = sha(path)
        if digest != marker['state_array_sha256'][sid] or digest != parts[sid]['state_sha256']:
            raise ValueError('Trajectory state bytes mismatch')
        values = np.load(path, mmap_mode='r')
        count = int(np.ceil(float(meta['duration_s']) / float(meta['cache_step_s']))) + 1
        if values.dtype != np.float64 or values.shape != (count, 6):
            raise ValueError('Trajectory array shape/unit representation mismatch')
        hashes[sid] = digest
    return meta, hashes


def legacy_reference_bridge(case, request, marker, trajectory_folder):
    """Bind the original v1 marker without editing it or relaxing native checks.

    The original v1 snapshot predates state-hash fields. Its exact physical
    key and initial Cartesian state must identify the read-only predecessor
    cache before its metadata hashes are admitted as an explicit bridge.
    """
    native = {'run_id', 'cache_metadata_sha256', 'state_array_sha256'}
    if native <= set(marker):
        return marker, None
    if (native & set(marker) or case['case_id'] != 'reference_inc40_2025'
            or case['candidate_class'] != 'A_original' or marker.get('cache_origin') != 'read_only_predecessor'):
        raise ValueError('Missing state lineage is only compatible with the explicit original v1 reference')
    mission = request['mission']
    key = canonical_hash({'epoch': mission['epoch_utc'], 'satellites': mission['satellites'],
                          'force': 'j2', 'numerics': [1e-10, 1e-5, 120.]})[:24]
    if key != case['physical_key'] or key != Path(trajectory_folder).name:
        raise ValueError('Legacy physical canonical key mismatch')
    if mission['epoch_utc'] != '2025-01-01T00:00:00Z' or float(mission['duration_s']) != 444 * DAY:
        raise ValueError('Legacy reference epoch/duration differs from the original')
    parameters = request.get('parameters', {})
    for name, expected in {'force_model': 'j2', 'rtol': 1e-10, 'atol': 1e-5, 'max_step_s': 120.}.items():
        if parameters.get(name, expected) != expected:
            raise ValueError('Legacy reference dynamics setting mismatch: ' + name)
    meta_path = Path(trajectory_folder) / 'metadata.json'
    meta = load(meta_path)
    initials = {}
    for satellite in mission['satellites']:
        sid = satellite['satellite_id']
        a = 6378137.0 + float(satellite['altitude_m'])
        inc, raan, arg = np.deg2rad([satellite['inclination_deg'], satellite['raan_deg'],
                                    satellite['argument_of_latitude_deg']])
        p = np.array([np.cos(raan), np.sin(raan), 0.])
        q = np.array([-np.sin(raan)*np.cos(inc), np.cos(raan)*np.cos(inc), np.sin(inc)])
        expected = np.concatenate((a * (np.cos(arg)*p + np.sin(arg)*q),
            np.sqrt(3.986004418e14/a) * (-np.sin(arg)*p + np.cos(arg)*q)))
        values = np.load(Path(trajectory_folder) / (sid + '.npy'), mmap_mode='r')
        actual = np.array(values[0], copy=True)
        values._mmap.close()
        if not np.array_equal(actual, expected):
            raise ValueError('Legacy Cartesian initial state is not exactly the frozen circular GCRS state')
        initials[sid] = {'gcrs_cartesian_initial_state': actual.tolist(),
                         'exact_frozen_initial_formula_equal': True}
    state_hashes = {part['satellite_id']: part['state_sha256'] for part in meta['parts']}
    bridged = dict(marker, run_id=request['run_id'], cache_metadata_sha256=sha(meta_path),
                   state_array_sha256=state_hashes)
    return bridged, {'legacy_original_marker_unchanged': True,
        'source_case_id': case['case_id'], 'source_run_id': request['run_id'],
        'canonical_physical_key': key, 'initial_state_checks': initials,
        'cache_metadata_sha256': sha(meta_path), 'state_array_sha256': state_hashes,
        'reason': 'Original v1 geometry marker predates run_id and state-hash fields; exact physical identity plus independently hashed saved cache is explicitly bridged.'}


def geometry_probes(rows, facility, trajectory, epoch, constraints, source):
    """Record independent classification at each midpoint and boundary.

    These are diagnostics, not additional result-dependent pass criteria.
    The complete independent event sweep remains the comparison evidence.
    """
    if not rows:
        return []
    times = np.array([float(row[key]) if key != 'midpoint' else
                      (float(row['start_s']) + float(row['end_s'])) / 2
                      for row in rows for key in ('start_s', 'midpoint', 'end_s')])
    rotations = astropy_rotation(epoch, times)
    sun = observer_sun_altitude(epoch, times, facility)
    ground = wgs84_ground(facility)
    result = []
    for index, row in enumerate(rows):
        for offset, label in enumerate(('start', 'midpoint', 'end')):
            k = 3 * index + offset
            state = trajectory.state(row['satellite_id'], times[k])
            margin, off, clear = access_geometry(rotations[k] @ state[:3], ground, sun[k],
                constraints['off_nadir_max_deg'], constraints['min_sun_elevation_deg'])
            off_margin = float(constraints['off_nadir_max_deg'] - off)
            sun_margin = float(sun[k] - constraints['min_sun_elevation_deg'])
            limiting = ('earth_occultation' if not bool(clear) else
                        'off_nadir' if off_margin <= sun_margin else 'solar_elevation')
            result.append({'window_id': row['window_id'], 'source': source,
                'satellite_id': row['satellite_id'], 'facility_id': row['facility_id'],
                'probe': label, 'time_s': float(times[k]), 'off_nadir_deg': float(off),
                'sun_elevation_deg': float(sun[k]), 'earth_line_of_sight_clear': bool(clear),
                'off_nadir_condition': off_margin >= 0, 'solar_condition': sun_margin >= 0,
                'conjunction_margin': float(margin), 'limiting_geometric_condition': limiting,
                'boundary_tolerance_note': 'Boundary equality can differ by interpolation/root roundoff; midpoint and full intervals are retained.'})
    return result


def independent_job(job):
    trajectory = ReadOnlyTrajectory(job['trajectory_folder'])
    lo, hi = job['start_s'], job['end_s']
    times = np.arange(lo, hi + 1, 20.0)
    states = {sid: trajectory.state(sid, times) for sid in trajectory.meta['satellites']}
    rows, metadata = independent_windows(job['epoch_utc'], times, states,
        [job['facility']], job['constraints'], trajectory.state,
        event_step_s=60.0, frame_step_s=30.0, solar_step_s=60.0, root_tolerance_s=0.001)
    for row in rows:
        row.update(window_id=job['case_id'] + ':' + job['scope_id'] + ':' + row['window_id'],
                   source_run_id=job['source_run_id'], source_case_id=job['case_id'],
                   candidate_class=job['candidate_class'], source_windows_sha256=job['windows_sha256'])
    reference = clip_windows(job['reference'], lo, hi, source_run_id=job['source_run_id'],
        source_sha256=job['windows_sha256'], scope_id=job['scope_id'])
    comparison = compare_window_sets(reference, rows, tolerance_s=1.0)
    for pair in comparison['comparisons']:
        pair['reference_duration_s'] = pair['reference_end_s'] - pair['reference_start_s']
        pair['independent_duration_s'] = pair['independent_end_s'] - pair['independent_start_s']
        pair['duration_difference_s'] = pair['independent_duration_s'] - pair['reference_duration_s']
        pair['source_run_id'] = job['source_run_id']
        pair['source_case_id'] = job['case_id']
        pair['candidate_class'] = job['candidate_class']
        pair['source_windows_sha256'] = job['windows_sha256']
    probes = geometry_probes(reference, job['facility'], trajectory, job['epoch_utc'], job['constraints'], 'source_window')
    probes += geometry_probes(rows, job['facility'], trajectory, job['epoch_utc'], job['constraints'], 'independent_window')
    trajectory.close()
    folder = Path(job['output'])
    folder.mkdir(parents=True, exist_ok=False)
    for name, values in [('reference_windows', reference), ('independent_windows', rows),
                         ('comparisons', comparison['comparisons']), ('geometry_probes', probes)]:
        write_csv(folder / (name + '.csv'), values)
    save(folder / 'comparison.json', comparison)
    save(folder / 'metadata.json', dict(metadata, source_case_id=job['case_id'],
        source_run_id=job['source_run_id'], candidate_class=job['candidate_class'],
        source_windows_sha256=job['windows_sha256'], role=job['role'],
        site_set=job['site_set'], facility=job['facility']))
    return {'scope_id': job['scope_id'], 'season': job['season'], 'site_set': job['site_set'],
        'role': job['role'], 'facility_id': job['facility']['facility_id'],
        'status': comparison['status'], 'reference_count': len(reference), 'independent_count': len(rows),
        'maximum_boundary_difference_s': comparison['maximum_boundary_difference_s'],
        'maximum_duration_difference_s': max((abs(row['duration_difference_s']) for row in comparison['comparisons']), default=0.0),
        'mismatches': comparison['mismatches'], 'path': folder.name,
        'artifacts': [{'path': path.relative_to(folder).as_posix(), 'sha256': sha(path)} for path in sorted(folder.iterdir())]}


def run(root, case_id, output, *, trajectory_folder=None, workers=8):
    root, output = Path(root).resolve(), Path(output).resolve()
    if root.name != '20261115_orbit_constellation_search' or not output.is_relative_to(root):
        raise ValueError('Write only inside the new constellation study root')
    if output.exists():
        raise FileExistsError('Use a new output directory')
    if not case_id or any(char not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-' for char in case_id) or '..' in case_id:
        raise ValueError('Unsafe case identity')
    folder = root / 'cases' / case_id
    case_path, marker_path, request_path, windows_path = (folder / 'case.json', folder / 'GEOMETRY_COMPLETED.json',
        root / 'requests' / (case_id + '.json'), folder / 'windows.csv')
    case, marker, request = load(case_path), load(marker_path), load(request_path)
    if case['case_id'] != case_id or marker['request_sha256'] != sha(request_path):
        raise ValueError('Case identity/request hash mismatch')
    definitions = root / 'control/CONSTELLATION_DEFINITIONS.json'
    if sha(definitions) != definitions.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('Frozen definitions changed')
    method_path = root / 'control/INDEPENDENT_ACCESS_METHOD.json'
    method = load(method_path)
    if sha(method_path) != method_path.with_suffix('.sha256').read_text().split()[0]:
        raise ValueError('Frozen independent-access method changed')
    helper = ORBIT / 'tools/proposal_independent_access.py'
    if sha(helper) != method['frozen_helper_sha256']:
        raise ValueError('Independent geometry implementation changed')
    trajectory_folder = Path(trajectory_folder or marker['physics_cache']).resolve()
    original_marker = marker
    marker, legacy_bridge = legacy_reference_bridge(case, request, marker, trajectory_folder)
    contract_files = [ORBIT / '_interface/contract.json', *sorted((ORBIT / '_interface/schemas').glob('*.json'))]
    contract_sha256 = canonical_hash({path.relative_to(ORBIT / '_interface').as_posix(): sha(path) for path in contract_files})
    if marker['contract_sha256'] != contract_sha256:
        raise ValueError('Source contract hash differs from the frozen local contract')
    initial_manifest = load(root / 'control/INITIAL_COPY_MANIFEST.json')
    source_checks = {}
    for item in initial_manifest['source_files']:
        name = item['path']
        if name.startswith('work/orbit/') and ('/src/' in name or '/_interface/' in name or name.endswith('/proposal_engine.py')):
            path = ORBIT / name.removeprefix('work/orbit/')
            digest = sha(path)
            if digest != item['sha256']:
                raise ValueError('Frozen source changed: ' + name)
            source_checks[name] = digest
    meta, states = validate_inputs(case, request, marker, windows_path, trajectory_folder, sha(definitions))
    windows_sha256 = sha(windows_path)
    with windows_path.open(encoding='utf-8-sig', newline='') as stream:
        windows = list(csv.DictReader(stream))
    known_ids = {site['facility_id'] for site in request['mission']['facilities']}
    known_sids = set(meta['satellites'])
    seen = set()
    for row in windows:
        if row['window_id'] in seen or row['satellite_id'] not in known_sids or row['facility_id'] not in known_ids:
            raise ValueError('Duplicate or unknown raw window identity')
        seen.add(row['window_id'])
        lo, hi = float(row['start_s']), float(row['end_s'])
        if not np.isfinite([lo, hi]).all() or not 0 <= lo < hi <= float(meta['duration_s']):
            raise ValueError('Invalid raw window interval')
        if row.get('source_run_id', request['run_id']) != request['run_id']:
            raise ValueError('Raw window source_run_id mismatch')
    epoch = datetime.fromisoformat(request['mission']['epoch_utc'].replace('Z', '+00:00'))
    sets = {name: load(root / 'research_sites' / (name + '.json'))['sites'] for name in (PRIMARY, SUPPLEMENTAL)}
    facilities = {site['facility_id']: site for site in request['mission']['facilities']}
    jobs = []
    for site_set, sites in sets.items():
        for site in sites:
            if site['facility_id'] not in facilities or any(float(site[key]) != float(facilities[site['facility_id']][key])
                for key in ('latitude_deg', 'longitude_deg', 'altitude_m')):
                raise ValueError('Frozen site coordinates differ from the source request')
        for season in (str(epoch.year) + '-06-21', str(epoch.year) + '-12-21'):
            lo = (datetime.fromisoformat(season + 'T00:00:00+00:00') - epoch).total_seconds()
            hi = lo + 30 * DAY
            if lo < 0 or hi > float(meta['duration_s']):
                raise ValueError('Cache does not cover the exact 30-day seasonal scope')
            for facility in sites:
                scope_id = season + '__' + facility['facility_id']
                jobs.append({'case_id': case_id, 'candidate_class': case['candidate_class'],
                    'source_run_id': request['run_id'], 'epoch_utc': request['mission']['epoch_utc'],
                    'season': season, 'site_set': site_set, 'scope_id': scope_id,
                    'role': 'primary_previous_scope' if site_set == PRIMARY else 'supplemental_K63',
                    'start_s': lo, 'end_s': hi, 'facility': facility,
                    'constraints': request['mission']['constraints'], 'trajectory_folder': str(trajectory_folder),
                    'reference': [row for row in windows if row['facility_id'] == facility['facility_id']],
                    'windows_sha256': windows_sha256, 'output': str(output / scope_id)})
    implementation = {path.name: sha(path) for path in (Path(__file__), helper)}
    output.mkdir(parents=True)
    provenance = {'case_id': case_id, 'candidate_class': case['candidate_class'], 'source_run_id': request['run_id'],
        'created_at_utc': datetime.now(timezone.utc).isoformat(), 'methods_sha256': sha(method_path),
        'definitions_sha256': sha(definitions), 'implementation_sha256': implementation,
        'source_files': {str(path.relative_to(root)): sha(path) for path in (case_path, marker_path, request_path, windows_path)},
        'trajectory_folder': str(trajectory_folder), 'trajectory_metadata_sha256': sha(trajectory_folder / 'metadata.json'),
        'geometry_marker_historical_metadata_sha256': original_marker.get('cache_metadata_sha256'),
        'trajectory_state_sha256': states, 'cache_metadata_regenerated_but_state_bytes_identical': sha(trajectory_folder / 'metadata.json') != marker['cache_metadata_sha256'],
        'legacy_original_reference_bridge': legacy_bridge, 'verified_frozen_source_sha256': source_checks,
        'contract_sha256': contract_sha256, 'workers': min(8, max(1, int(workers))), 'jobs': len(jobs)}
    save(output / 'INPUT_PROVENANCE.json', provenance)
    started, results = time.monotonic(), []
    with ProcessPoolExecutor(max_workers=provenance['workers']) as pool:
        futures = {pool.submit(independent_job, job): job['scope_id'] for job in jobs}
        for future in as_completed(futures):
            results.append(future.result())
            print(json.dumps({'completed_scopes': len(results), 'total_scopes': len(jobs), 'case_id': case_id}), flush=True)
    results.sort(key=lambda item: (item['role'], item['season'], item['facility_id']))
    scopes = {}
    for site_set in sets:
        selected = [row for row in results if row['site_set'] == site_set]
        scopes[site_set] = {'status': 'passed' if all(row['status'] == 'passed' for row in selected) else 'failed',
            'facility_count': len(sets[site_set]), 'seasonal_jobs': len(selected),
            'reference_windows': sum(row['reference_count'] for row in selected),
            'independent_windows': sum(row['independent_count'] for row in selected),
            'maximum_boundary_difference_s': max(row['maximum_boundary_difference_s'] for row in selected),
            'maximum_duration_difference_s': max(row['maximum_duration_difference_s'] for row in selected)}
    if any(sha(ORBIT / 'tools' / name) != digest for name, digest in implementation.items()):
        raise RuntimeError('Implementation changed during execution')
    summary = {'validation_schema_version': '1.0', 'module': 'orbit', 'case_id': case_id,
        'source_run_id': request['run_id'], 'candidate_class': case['candidate_class'],
        'status': 'passed' if all(row['status'] == 'passed' for row in results) else 'failed',
        'elapsed_s': time.monotonic() - started, 'site_sets': scopes, 'results': results,
        'criteria': {'boundary_tolerance_s': 1.0, 'per_satellite_facility_counts_equal': True,
                     'origin': 'Unchanged prior independent30summer/30winter access criteria, fixed before this run.'},
        'independent_geometry': True, 'independent_propagation': False, 'independent_metric_aggregation': False,
        'limitations': ['Shared GCRS trajectories: this is an independent access-geometry check, not propagation validation.',
            'Separate Astropy transform/Sun APIs and explicit WGS84/atan2/occultation/event code still share ERFA/IAU and bundled IERS.',
            'N8 is the exact prior primary scope; K63 is a separately reported supplemental scope.',
            'Thirty days per season do not certify all yearly accesses or any hardware/imaging/detection capability.',
            'No constellation pass/visit/daily/latency metric is labelled independently validated by this check.'],
        'artifacts': [{'path': path.relative_to(output).as_posix(), 'sha256': sha(path)} for path in sorted(output.rglob('*')) if path.is_file()]}
    save(output / 'SUMMARY.json', summary)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--case', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--trajectory-folder')
    parser.add_argument('--workers', type=int, default=8)
    args = parser.parse_args()
    result = run(args.root, args.case, args.output, trajectory_folder=args.trajectory_folder, workers=args.workers)
    print(json.dumps({'status': result['status'], 'case_id': result['case_id'], 'scopes': result['site_sets']}))
