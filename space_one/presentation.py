"""Run the presentation scenario with physical planning and a synthetic methane scene."""

import math

from interface_sdk.validation import canonical_hash, get_contract, read_artifact
from run_pipeline import artifact_reference, verify_result
from .common import ROOT, fresh, python_for, read, require, run, sha256, write
from .orchestrator import plan


PLAN_REQUEST = ROOT / 'examples/space_one/plan_40s.json'
SCENE_REQUEST = ROOT / 'methane/examples/generalization_cases/physical_25m_24px.json'


def present(output, python_map=None, timeout=3600):
    output = fresh(output)
    planning_dir = output / 'plan'
    result = plan(PLAN_REQUEST, planning_dir, python_map, timeout)
    require(result['power_verified'], 'POWER_REPLAN_REQUIRED', '발표용 계획이 전력 재검증을 통과해야 합니다.')
    schedule_ref = result['artifacts']['observation_schedule']
    schedule = read_artifact(schedule_ref['path'], 'observation_schedule')
    observation = next((row for row in schedule if row['mode'] == 'quantification'), None)
    require(observation is not None, 'NO_PRECISION_OBSERVATION', '발표용 계획에 정밀 관측이 없습니다.')
    duration = observation['end_s'] - observation['start_s']
    require(math.isclose(duration, 40, rel_tol=0, abs_tol=1e-8), 'OBSERVATION_DURATION', '발표용 정밀 관측은 40초입니다.')

    mission = read(planning_dir / 'mission_snapshot.json')
    run_id = result['run_id']
    scene = read(SCENE_REQUEST)
    scene_files = {}
    for name in ('grid_metadata', 'enhancement_grid'):
        reference = scene['inputs'][name]
        path = SCENE_REQUEST.parent / reference['path']
        require(sha256(path) == reference['sha256'], 'INPUT_HASH_MISMATCH', f'발표용 합성 자료 해시가 다릅니다: {name}')
        scene_files[name] = path

    grid = read_artifact(scene_files['grid_metadata'], 'grid_metadata')
    require(grid['source_kind'] == 'synthetic', 'EVIDENCE_MISMATCH', '발표용 장면은 합성 입력이어야 합니다.')
    grid.update(observation_id=observation['observation_id'], facility_id=observation['facility_id'],
                description='Prepared synthetic 25 m grid associated with the planned ID for presentation.')
    metadata_path = output / 'scene' / 'grid_metadata.json'
    write(metadata_path, grid)
    request = {
        'schema_version': get_contract()['schema_version'],
        'run_id': run_id,
        'module': 'methane',
        'operation': 'detect',
        'mission': mission,
        'parameters': scene['parameters'],
        'inputs': {
            'observation_schedule': schedule_ref,
            'grid_metadata': artifact_reference(metadata_path, 'grid_metadata', 'synthetic', run_id, mission),
            'enhancement_grid': artifact_reference(scene_files['enhancement_grid'], 'enhancement_grid', 'synthetic', run_id, mission),
        },
    }
    request_path = output / 'methane_request.json'
    write(request_path, request)
    detection_dir = output / 'methane'
    command = [python_for('methane', python_map), '-B', '-X', 'utf8', str(ROOT / 'methane/run.py'),
               '--mode', 'model', '--input', str(request_path), '--output', str(detection_dir)]
    log = run(command, ROOT / 'methane', timeout)
    write(output / 'methane_log.json', log)
    require(log['returncode'] == 0, 'METHANE_EXECUTION_FAILED', log['stderr'][-1600:])
    detection = verify_result(detection_dir / 'result.json', run_id, mission, 'model', 'methane', 'detect')
    require(detection['parameters_sha256'] == canonical_hash(request['parameters']),
            'PARAMETERS_MISMATCH', '메탄 검출 실행 설정과 요청이 다릅니다.')
    summary = read_artifact(detection_dir / detection['artifacts']['detection_summary']['path'], 'detection_summary')

    report = {
        'schema': 'space_one_presentation_result_v1',
        'integration_status': 'passed',
        'run_id': run_id,
        'mission_sha256': result['mission_sha256'],
        'epoch_utc': result['epoch_utc'],
        'scheduled_observations': len(schedule),
        'presentation_observation': observation,
        'planned_frame_times_s': [observation['start_s'] + offset for offset in (0, 16, 32)],
        'power_verified': result['power_verified'],
        'methane_backend': 'robust_plane_mad',
        'scene_source_kind': 'synthetic',
        'scene_input_sha256': request['inputs']['enhancement_grid']['sha256'],
        'plume_candidates': summary['candidate_count'],
        'emission_kg_h': None,
        'scientific_status': 'not_assessed',
        'artifacts': {'plan_result': 'plan/SPACE_ONE_PLAN_RESULT.json', 'methane_result': 'methane/result.json'},
    }
    write(output / 'SPACE_ONE_PRESENTATION_RESULT.json', report)
    return report
