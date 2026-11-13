"""Copy recovered native traces with corrected exchange metadata; never rerun physics.

Usage: python -m validation.basilisk.refresh_metadata --evidence <review> --output <new>
"""
import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import shutil

import numpy as np

from src.dynamics import State
from .artifacts import sha, write_json

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_CASES = 17
TRACE_COLUMNS = ['time_s', 'q_w', 'q_x', 'q_y', 'q_z',
                 'omega_x_rad_s', 'omega_y_rad_s', 'omega_z_rad_s']


def _json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _scenario_request(folder, evidence):
    for parent in folder.parents:
        if not parent.is_relative_to(evidence):
            break
        path = parent / 'validation_request.json'
        if path.is_file():
            scenarios = [s for s in _json(path)['scenarios'] if s['case_id'] == folder.name]
            if len(scenarios) != 1:
                raise ValueError(f'Expected one matching scenario in {path}')
            return path, scenarios[0]
    raise ValueError(f'Missing original validation request for {folder}')


def _check_trace(path, metadata, state):
    first = None
    last_time = None
    count = 0
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != TRACE_COLUMNS:
            raise ValueError(f'Unexpected attitude columns: {path}')
        for row in reader:
            time = float(row['time_s'])
            if not math.isfinite(time) or (last_time is not None and time <= last_time):
                raise ValueError(f'Nonfinite or nonincreasing trace time: {path}')
            if first is None:
                first = row
            last_time = time
            count += 1
    if first is None:
        raise ValueError(f'Empty attitude trace: {path}')
    q = np.asarray([float(first[k]) for k in TRACE_COLUMNS[1:5]])
    w = np.asarray([float(first[k]) for k in TRACE_COLUMNS[5:]])
    q_error = min(float(np.max(np.abs(q - state.q))),
                  float(np.max(np.abs(q + state.q))))
    w_error = float(np.max(np.abs(w - state.w)))
    if not np.all(np.isfinite(q)) or not np.all(np.isfinite(w)) or max(q_error, w_error) > 1e-12:
        raise ValueError(f'Trace initial state disagrees with initial_state.json: {path}')
    start = float(first['time_s'])
    if abs(start - float(metadata['start_s'])) > 1e-9 or abs(last_time - float(metadata['end_s'])) > 1e-9:
        raise ValueError(f'Trace time extent disagrees with original metadata: {path}')
    return {'sample_count': count, 'start_s': start, 'end_s': last_time,
            'initial_quaternion_max_abs_difference_allowing_sign': q_error,
            'initial_body_rate_max_abs_difference_rad_s': w_error}


def refresh(evidence, output):
    """Write new metadata and byte-identical trace/state/verdict copies inside ADCS."""
    from .artifacts import ANGULAR_RATE_METADATA, scenario_attitude_metadata

    evidence, output = Path(evidence).resolve(), Path(output).resolve()
    if not evidence.is_dir():
        raise ValueError('Evidence root must be an existing directory')
    if not output.is_relative_to(ROOT) or output.is_relative_to(ROOT / '_interface'):
        raise ValueError('Output must stay in ADCS and outside its read-only _interface')
    if output.exists():
        raise FileExistsError('Choose a new metadata correction output directory')
    if output.is_relative_to(evidence):
        raise ValueError('Corrected copies must not be placed inside original evidence')
    sources = sorted(p for branch in ('returned', 'extra_results')
                     for p in (evidence / branch / 'adcs' / 'outputs').rglob('attitude_trace_metadata.json'))
    if len(sources) != EXPECTED_CASES:
        raise ValueError(f'Expected {EXPECTED_CASES} recovered attitude artifacts; found {len(sources)}')

    prepared, original_hashes = [], {}
    for metadata_path in sources:
        folder = metadata_path.parent
        files = {'attitude_trace': folder / 'attitude_trace.csv', 'metadata': metadata_path,
                 'initial_state': folder / 'initial_state.json',
                 'scenario_summary': folder / 'scenario_summary.json'}
        request_path, scenario = _scenario_request(folder, evidence)
        files['validation_request'] = request_path
        hashes = {key: sha(path) for key, path in files.items()}
        original_hashes.update({path: hashes[key] for key, path in files.items()})
        metadata, initial, verdict = _json(metadata_path), _json(files['initial_state']), _json(files['scenario_summary'])
        if metadata['file_hashes']['attitude_trace.csv'] != hashes['attitude_trace']:
            raise ValueError(f'Original trace hash disagrees with metadata: {folder}')
        state = State(np.asarray(initial['quaternion_wxyz'], dtype=float),
                      np.asarray(initial['body_rate_rad_s'], dtype=float),
                      np.asarray(initial['absolute_wheel_momentum_nms'], dtype=float))
        if state.q.shape != (4,) or state.w.shape != (3,) or state.h.ndim != 1 or not state.h.size:
            raise ValueError(f'Invalid recorded initial-state shape: {folder}')
        if not all(np.all(np.isfinite(a)) for a in (state.q, state.w, state.h)):
            raise ValueError(f'Nonfinite recorded initial state: {folder}')
        checks = _check_trace(files['attitude_trace'], metadata, state)
        prepared.append((folder, files, hashes, scenario, state, metadata, verdict, checks))

    output.mkdir(parents=True)
    records = []
    for folder, files, hashes, scenario, state, metadata, verdict, checks in prepared:
        relative = folder.relative_to(evidence)
        destination = output / relative
        destination.mkdir(parents=True)
        copied_hashes = {}
        for key in ('attitude_trace', 'initial_state', 'scenario_summary'):
            target = destination / files[key].name
            shutil.copyfile(files[key], target)
            copied_hashes[key] = sha(target)
            if copied_hashes[key] != hashes[key]:
                raise ValueError(f'Byte-preserving copy failed: {target}')
        metadata.update(ANGULAR_RATE_METADATA)
        metadata.update(scenario_attitude_metadata(scenario, state))
        metadata['metadata_correction'] = {
            'metadata_only': True, 'external_physics_rerun': False,
            'source_paths': {key: path.relative_to(evidence).as_posix() for key, path in files.items()},
            'source_sha256': hashes,
            'original_case_verdict_unchanged': True,
        }
        corrected_path = destination / 'attitude_trace_metadata.json'
        write_json(corrected_path, metadata)
        records.append({'case_id': scenario['case_id'], 'scenario_type': scenario['type'],
                        'source': relative.as_posix(), 'destination': relative.as_posix(),
                        'source_sha256': hashes, 'copied_sha256': copied_hashes,
                        'corrected_metadata_sha256': sha(corrected_path), 'checks': checks,
                        'existing_scenario_status': verdict.get('status'),
                        'existing_performance_and_qualification': {
                            key: value for key, value in verdict.items() if 'goal' in key or 'qualif' in key}})
    changed = [str(path) for path, before in original_hashes.items() if sha(path) != before]
    summary = {'validation_schema_version': '1.0', 'module': 'adcs',
               'status': 'failed' if changed else 'passed', 'scope': 'metadata correction only',
               'metadata_only': True, 'external_physics_rerun': False,
               'original_case_verdicts_unchanged': True,
               'evidence_root': str(evidence), 'output_root': str(output),
               'case_count': len(records),
               'scenario_counts': dict(Counter(row['scenario_type'] for row in records)),
               'source_files_checked': len(original_hashes), 'source_files_changed': changed,
               'trace_and_initial_state_tolerance': 1e-12,
               'time_policy': 'Original epoch and epoch-relative time_s preserved without rebasing',
               'cases': records}
    write_json(output / 'metadata_correction_summary.json', summary)
    if changed:
        raise ValueError('Original evidence changed during metadata correction; see summary')
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence', required=True, help='Recovered 17-case Basilisk review root')
    parser.add_argument('--output', required=True, help='New folder inside ADCS for corrected copies')
    args = parser.parse_args(argv)
    summary = refresh(args.evidence, args.output)
    print(f"Metadata correction {summary['status']}: {summary['case_count']} cases; physics was not rerun")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
