"""Verify physical orbit -> ADCS and orbit -> power-budget handoffs.

This is a three-step synthetic integration experiment, not the full six-step
mission pipeline or a hardware/observation-success validation. Field adapters
remain independent; cross-field imports below exist only in this root verifier.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import csv
from datetime import datetime, timezone
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
import time
import traceback

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from interface_sdk.runtime import write_json
from interface_sdk.validation import (canonical_hash, contract_hash, file_hash,
                                     load_json, read_artifact, validate_json)
from run_pipeline import artifact_reference, verify_result


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def _local_path(value):
    value = Path(value)
    path = (value if value.is_absolute() else ROOT / value).resolve()
    require(path.is_relative_to(ROOT), 'Output must remain within methane_project')
    return path


def _case():
    mission = deepcopy(load_json(ROOT / 'orbit/examples/request.json')['mission'])
    mission['mission_id'] = 'orbit-handoff-synthetic-20250621-v2'
    mission['epoch_utc'] = '2025-06-21T00:00:00Z'
    mission['duration_s'] = 86400.0
    mission['assumptions'] = {
        'targets': 'Two synthetic point targets, latitude36/36.5deg longitude127/128deg; no actual facilities.',
        'orbit': '3 circular osculating500km states, GCRS inclination40deg, RAAN0/120/240deg, u0/0/0deg; Cartesian J2 about frozen epoch CIP.',
        'weather': 'cloud_fraction=0 is a clear-sky assumption, not measured meteorology.',
        'scope': 'Orbit to ADCS and power-budget integration only; no schedule, power verify, methane detection or hardware validation.',
        'hardware': 'ADCS and power scenario parameters are copied from their declared illustrative model cases, not selected flight hardware.',
    }
    for i, facility in enumerate(mission['facilities']):
        facility['facility_id'] = f'handoff-syn-{i+1}'
        facility['name'] = f'Synthetic handoff target {i+1}; not a real facility'
    return mission


def _parameters(reference_step):
    orbit = {
        'configuration_status': 'Synthetic physical handoff validation; no qualified hardware or actual facilities',
        'force_model': 'j2', 'rtol': 1e-10, 'atol': 1e-5,
        'max_step_s': 120., 'event_step_s': 60., 'event_tolerance_s': 1e-5,
        'frame_interpolation_step_s': 10., 'cloud_fraction': 0.,
        'ephemeris_step_s': 5.,
        # Same physical thresholds as research; tighter event/frame numerics
        # keep endpoint roundoff beneath downstream's strict geometry guard.
    }
    adcs = deepcopy(load_json(ROOT / 'adcs/examples/model_cases/request_nominal.json')['parameters'])
    adcs['earth_rotation_model'] = 'iau2006_2000a'
    adcs['reference_step_s'] = reference_step
    adcs['max_ephemeris_step_s'] = 5.
    power = deepcopy(load_json(ROOT / 'power/examples/model_cases/request_24h_budget_baseline.json')['parameters'])
    # Existing power communication event satellite IDs belong to its separate
    # model case; the handoff experiment declares no communication events.
    power['communication_events'] = []
    power['configuration_status'] = 'Illustrative power model-case parameters; baseline-budget handoff only; no qualified hardware'
    return orbit, adcs, power


def execute_step(output, step, module, operation, mission, parameters, inputs,
                 run_id, interpreter, timeout):
    request = {'schema_version': '1.1.0', 'run_id': run_id, 'module': module,
               'operation': operation, 'mission': deepcopy(mission),
               'parameters': deepcopy(parameters), 'inputs': deepcopy(inputs)}
    validate_json(request, 'request.schema.json')
    request_path = output / 'requests' / f'{step}.json'
    write_json(request_path, request)
    destination = output / 'steps' / step
    command = [interpreter, '-X', 'utf8', str(ROOT / module / 'run.py'),
               '--mode', 'model', '--input', str(request_path), '--output', str(destination)]
    start = time.perf_counter()
    try:
        process = subprocess.run(command, cwd=ROOT / module, capture_output=True,
                                 text=True, encoding='utf-8', timeout=timeout, shell=False)
    except subprocess.TimeoutExpired as error:
        write_json(output / 'logs' / f'{step}.json', {
            'command': command, 'timeout_s': timeout, 'elapsed_s': time.perf_counter()-start,
            'error': 'timeout', 'stdout': str(error.stdout or ''), 'stderr': str(error.stderr or '')})
        raise
    elapsed = time.perf_counter()-start
    write_json(output / 'logs' / f'{step}.json', {
        'command': command, 'returncode': process.returncode, 'elapsed_s': elapsed,
        'stdout': process.stdout, 'stderr': process.stderr})
    require(process.returncode == 0, f'{step}: CLI failed: {process.stderr.strip()}')
    result_path = destination / 'result.json'
    result = verify_result(result_path, run_id, mission, 'model', module, operation)
    require(result['parameters'] == parameters, f'{step}: changed parameter snapshot')
    require(result['parameters_sha256'] == canonical_hash(parameters), f'{step}: parameter hash mismatch')
    require(result['validation'] == {'interface': 'passed', 'science': 'not_assessed'},
            f'{step}: changed common validation flags')
    tables = {name: read_artifact(destination / reference['path'], name)
              for name, reference in result['artifacts'].items()}
    entry = {'step': step, 'module': module, 'operation': operation,
             'elapsed_s': elapsed, 'request_sha256': file_hash(request_path),
             'parameters_sha256': result['parameters_sha256'],
             'result_sha256': file_hash(result_path),
             'result_path': result_path.relative_to(output).as_posix(),
             'artifact_rows': {key: len(value) for key, value in tables.items()},
             'validation': result['validation']}
    print(f'{step}: actual model CLI passed, {entry["artifact_rows"]}, {elapsed:.2f}s', flush=True)
    return result, tables, entry


def frame_comparison(mission, ephemeris, windows):
    from adcs.src.geometry import ground_position, Ephemeris
    from orbit.src.frames import FrameContext
    frame = FrameContext(mission['epoch_utc'])
    facilities = {f['facility_id']: f for f in mission['facilities']}
    rows = []
    for window in windows:
        facility = facilities[window['facility_id']]
        eph = Ephemeris(ephemeris, window['satellite_id'])
        ground_itrs, _ = frame.ground(facility)
        a, b = window['start_s'], window['end_s']
        for label, t in [('start', a), ('middle', (a+b)/2), ('end', b)]:
            r = eph.position(t)
            expected = frame.rotation(t).T @ ground_itrs
            actual = np.asarray(ground_position(facility, mission['epoch_utc'], t))
            def off(ground):
                los = ground-r
                return float(np.rad2deg(np.arccos(np.clip(np.dot(los, -r)/(np.linalg.norm(los)*np.linalg.norm(r)), -1, 1))))
            delta = float(np.linalg.norm(actual-expected))
            off_expected, off_actual = off(expected), off(actual)
            require(np.isfinite(delta) and delta < .001, 'ADCS/orbit ground difference exceeds1mm')
            require(abs(off_expected-off_actual) < 1e-6, 'ADCS/orbit off-nadir mismatch')
            rows.append({'window_id': window['window_id'], 'boundary': label, 'time_s': t,
                         'ground_position_difference_m': delta,
                         'off_nadir_orbit_deg': off_expected, 'off_nadir_adcs_deg': off_actual,
                         'off_nadir_difference_deg': abs(off_expected-off_actual)})
    return {'checks': rows,
            'max_ground_position_difference_m': max(r['ground_position_difference_m'] for r in rows),
            'max_off_nadir_difference_deg': max(r['off_nadir_difference_deg'] for r in rows),
            'orbit_frame_metadata': frame.metadata(),
            'scope': 'Root-only cross-field verifier; same GCRS satellite position for both ground vectors. Individual field code does not import another field.'}


def window_metrics(rows):
    durations = np.asarray([w['end_s']-w['start_s'] for w in rows], dtype=float)
    return {'count': len(rows), 'mean_s': float(durations.mean()) if durations.size else None,
            'min_s': float(durations.min()) if durations.size else None,
            'max_s': float(durations.max()) if durations.size else None,
            'count_ge80s': int(np.count_nonzero(durations >= 80)),
            'count_ge105s': int(np.count_nonzero(durations >= 105))}


def historical_90day_metrics():
    path = ROOT / 'orbit/outputs/studies_20261112_final/baseline_40_90d/observation_windows.csv'
    if not path.exists():
        return {'available': False, 'repropagated': False}
    rows = read_artifact(path, 'observation_windows')
    return {'available': True, 'repropagated': False,
            'source_csv_path': str(path.relative_to(ROOT)), 'source_csv_sha256': file_hash(path),
            'all_windows': window_metrics(rows),
            'facilities': {key: window_metrics([w for w in rows if w['facility_id'] == key])
                           for key in sorted({w['facility_id'] for w in rows})},
            'scope': 'Independent aggregation of archived90day CSV only, not a new propagation or current-source certification.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--python', default=sys.executable, help='Python interpreter for the three real module CLIs')
    parser.add_argument('--reference-step-s', type=float, default=.2)
    parser.add_argument('--timeout-s', type=float, default=1800.)
    args = parser.parse_args()
    require(np.isfinite(args.reference_step_s) and args.reference_step_s > 0, 'Invalid reference step')
    output = _local_path(args.output or Path('outputs') / ('orbit_handoff_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')))
    output.mkdir(parents=True, exist_ok=False)
    run_id = 'orbit-handoff-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    mission = _case()
    orbit_params, adcs_params, power_params = _parameters(args.reference_step_s)
    report = {'status': 'failed', 'schema_version': '1.1.0', 'run_id': run_id,
              'mission_sha256': canonical_hash(mission), 'contract_sha256': contract_hash(),
              'scope': 'Three-step orbit->ADCS and orbit->power budget physical-model handoff only; not full pipeline, qualified hardware, image acquisition, or methane detection success.',
              'steps': [], 'created_at_utc': datetime.now(timezone.utc).isoformat(),
              'versions': {name: version(name) for name in ['numpy', 'astropy', 'pyerfa', 'astropy-iers-data']}}
    write_json(output / 'mission_snapshot.json', mission)
    started = time.perf_counter()
    try:
        orbit_result, orbit_tables, entry = execute_step(output, 'orbit', 'orbit', 'analyze', mission,
            orbit_params, {}, run_id, args.python, args.timeout_s)
        report['steps'].append(entry)
        ephemeris, windows = orbit_tables['ephemeris'], orbit_tables['observation_windows']
        require(windows, 'Synthetic integration case needs nonzero physical windows')
        gaps = {}
        for satellite in mission['satellites']:
            times = sorted(w['time_s'] for w in ephemeris if w['satellite_id'] == satellite['satellite_id'])
            require(times[0] == 0 and times[-1] == mission['duration_s'], 'Incomplete mission coverage')
            maximum = float(np.max(np.diff(times)))
            require(0 < maximum <= 5., 'Orbit default output exceeds downstream5s limit')
            gaps[satellite['satellite_id']] = maximum
        report['ephemeris_max_gap_s'] = gaps
        report['new_window_metrics'] = window_metrics(windows)
        report['frame_comparison'] = frame_comparison(mission, ephemeris, windows)
        write_json(output / 'frame_comparison.json', report['frame_comparison'])
        refs = {key: artifact_reference(output / 'steps/orbit' / orbit_result['artifacts'][key]['path'],
                     key, 'derived', run_id, mission) for key in ['ephemeris', 'observation_windows']}
        _, adcs_tables, entry = execute_step(output, 'adcs', 'adcs', 'analyze', mission,
            adcs_params, refs, run_id, args.python, args.timeout_s)
        report['steps'].append(entry)
        track = adcs_tables['tracking_capability']
        require(len(track) == len(windows), 'Missing tracking rows')
        require(any(row['max_tracking_s'] > 0 for row in track), 'All actual ADCS tracking trials failed')
        report['tracking'] = {'nonzero_windows': sum(row['max_tracking_s'] > 0 for row in track),
                              'rows': track, 'transition_rows': len(adcs_tables['maneuver_estimates'])}
        _, power_tables, entry = execute_step(output, 'power_budget', 'power', 'budget', mission,
            power_params, {'ephemeris': refs['ephemeris']}, run_id, args.python, args.timeout_s)
        report['steps'].append(entry)
        budget = power_tables['energy_budget']
        report['power_budget'] = {}
        for satellite in mission['satellites']:
            sat = satellite['satellite_id']
            selected = [row for row in budget if row['satellite_id'] == sat]
            require(selected and selected[0]['time_s'] == 0 and selected[-1]['time_s'] == mission['duration_s'],
                    'Power output does not cover every mission satellite')
            report['power_budget'][sat] = {'rows': len(selected),
                'minimum_soc_fraction': min(row['soc_fraction'] for row in selected),
                'maximum_soc_fraction': max(row['soc_fraction'] for row in selected),
                'minimum_usable_energy_wh': min(row['usable_energy_wh'] for row in selected)}
        report['historical_90day_duration_aggregation'] = historical_90day_metrics()
        with (output / 'window_metrics.csv').open('w', encoding='utf8', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=['window_id','satellite_id','facility_id','start_s','end_s','duration_s','ge80s','ge105s'])
            writer.writeheader()
            for w in windows:
                duration = w['end_s']-w['start_s']
                writer.writerow({**{key: w[key] for key in ['window_id','satellite_id','facility_id','start_s','end_s']},
                                 'duration_s': duration, 'ge80s': duration >= 80, 'ge105s': duration >= 105})
        source_paths = [Path(__file__), *sorted((ROOT/'orbit/src').glob('*.py')),
                        *sorted((ROOT/'adcs/src').glob('*.py')), *sorted((ROOT/'power/src').glob('*.py')),
                        ROOT/'orbit/requirements.txt', ROOT/'adcs/requirements.txt', ROOT/'power/requirements.txt']
        report['source_sha256'] = {str(p.relative_to(ROOT)): file_hash(p) for p in source_paths}
        report['status'] = 'passed'
    except Exception as error:
        report['error'] = str(error)
        report['traceback'] = traceback.format_exc()
        raise
    finally:
        report['elapsed_s'] = time.perf_counter()-started
        write_json(output / 'handoff_verification.json', report)
        print(json.dumps({'status': report['status'], 'report': str(output/'handoff_verification.json'),
                          'elapsed_s': report['elapsed_s']}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
