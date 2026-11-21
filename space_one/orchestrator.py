"""Five physical steps and explicit observation joins."""
from pathlib import Path
from datetime import datetime,timezone
import csv,json,math,sys
from .common import ROOT,read,write,run,fresh,require,python_for,IntegrationError,sha256
from .observations import bind_observations

STEPS=[('orbit','orbit','analyze'),('adcs','adcs','analyze'),('power_budget','power','budget'),
       ('scheduling','scheduling','plan'),('power_verify','power','verify')]

def validate_quantification_request(scheduling, duration):
    policy = scheduling.get('mode_policy', 'fixed')
    default_mode = scheduling.get('observation_mode', 'inspection')
    configured = scheduling.get('mode_durations_s', {}).get(
        'quantification', 80 if policy in ('auto', 'status') else duration)

    def check(value, field):
        require(value == duration, 'DECISION_REQUIRED',
                f'공통 정밀 응시 {duration}초와 {field}의 {value}초가 다릅니다.')

    check(configured, 'mode_durations_s.quantification')
    fixed_duration = scheduling.get('requested_duration_s', duration)
    if policy == 'fixed' and default_mode == 'quantification':
        check(fixed_duration, 'requested_duration_s')

    for window_id, override in scheduling.get('window_parameters', {}).items():
        mode = override.get('mode', default_mode if policy == 'fixed' else None)
        if mode in (None, 'quantification'):
            fallback = fixed_duration if policy == 'fixed' else configured
            check(override.get('requested_duration_s', fallback), f'{window_id}.requested_duration_s')


def verify_quantification_schedule(rows, expected_duration):
    for row in rows:
        if row['mode'] == 'quantification':
            start, end = row['start_s'], row['end_s']
            tolerance = min(4 * max(math.ulp(start), math.ulp(end)), expected_duration * 1e-9, 1e-8)
            require(abs((end - start) - expected_duration) <= tolerance, 'QUANTIFICATION_DURATION_MISMATCH',
                    f"{row['window_id']}: 정밀 관측은 {expected_duration}초여야 합니다.")


def plan(request_path,output,python_map=None,timeout=3600):
    # Imports are from the unmodified shared runtime, not reimplemented contracts.
    from run_pipeline import verify_result,artifact_reference,check_power_parameters
    from interface_sdk.validation import canonical_hash,get_contract,validate_json,read_artifact
    from interface_sdk.semantics import validate_relations
    from tools.sync_interfaces import synchronize
    request_path=Path(request_path).resolve(); spec=read(request_path)
    require(spec.get('schema')=='space_one_plan_v1','SCHEMA_MISMATCH','space_one_plan_v1 요청이 필요합니다.')
    require(not synchronize(check=True),'BUNDLE_DRIFT','공통 SDK 사본이 다릅니다. 원본 규격을 확인하세요.')
    mission=spec['mission'];validate_json(mission,'mission.schema.json')
    parameters=spec['parameters']
    require(set(parameters)=={'orbit','adcs','power','scheduling'},'PARAMETERS_REQUIRED','네 분야의 model parameters를 명시해야 합니다.')
    for module in parameters:
        if isinstance(parameters[module],str):parameters[module]=read(request_path.parent/parameters[module])
    check_power_parameters(parameters['power'],parameters['power'])
    duration=mission['constraints']['stare_duration_target_s']
    validate_quantification_request(parameters['scheduling'], duration)
    tracking=parameters['scheduling'].get('tracking_rate_limit_deg_s')
    require(tracking is not None,'PARAMETERS_REQUIRED','지상 스케줄러의 tracking_rate_limit_deg_s를 명시하세요. 과거 예제의 암묵적 기본값을 승계하지 않습니다.')
    require(tracking==mission['constraints']['stare_peak_rate_target_deg_s'],'DECISION_REQUIRED','공통 임무와 지상 스케줄러의 추적 각속도 상한이 다릅니다. 값을 임의 교정하지 않았습니다.')
    output=fresh(output);output.mkdir(parents=True)
    run_id=spec.get('run_id') or datetime.now(timezone.utc).strftime('space-one-%Y%m%dT%H%M%S%fZ')
    write(output/'mission_snapshot.json',mission);write(output/'plan_input.json',spec)
    available={}; completed=[]; step_id='initialization'
    try:
        for step_id,module,operation in STEPS:
            operation_spec=get_contract()['modules'][module]['operations'][operation]
            wanted={**operation_spec['inputs'],**operation_spec.get('optional_inputs',{})}
            inputs={alias:available[name] for alias,name in wanted.items() if name in available}
            request={'schema_version':get_contract()['schema_version'],'run_id':run_id,'module':module,'operation':operation,
                     'mission':mission,'parameters':parameters[module],'inputs':inputs}
            req=output/'requests'/f'{step_id}.json';write(req,request)
            dest=output/'steps'/step_id
            command=[python_for(module,python_map),'-B','-X','utf8',str(ROOT/module/'run.py'),'--mode','model','--input',str(req),'--output',str(dest)]
            log=run(command,ROOT/module,timeout);write(output/'logs'/f'{step_id}.json',log)
            require(log['returncode']==0,'MODULE_EXECUTION_FAILED',f'{step_id}: {log["stderr"][-1600:]}')
            result=verify_result(dest/'result.json',run_id,mission,'model',module,operation)
            require(result['parameters_sha256']==canonical_hash(parameters[module]),'PARAMETERS_MISMATCH','요청과 모델 설정이 다릅니다.')
            completed.append({'step':step_id,'result':str((dest/'result.json').relative_to(output))})
            for name,reference in result['artifacts'].items():
                available[name]=artifact_reference(dest/reference['path'],name,reference['source_kind'],run_id,mission)
            if step_id == 'scheduling':
                schedule = read_artifact(available['observation_schedule']['path'], 'observation_schedule')
                verify_quantification_schedule(schedule, duration)
        combined={name:read_artifact(ref['path'],name) for name,ref in available.items()}
        validate_relations(request,combined)
        assessment=combined['power_assessment']
        result={'schema':'space_one_plan_result_v1','run_id':run_id,'mode':'model','steps':completed,
            'mission_sha256':canonical_hash(mission),'epoch_utc':mission['epoch_utc'],'parameters_sha256':{k:canonical_hash(v) for k,v in parameters.items()},
            'power_verified':assessment['feasible'] is True and not assessment['requires_replan'],
            'scheduled_observations':len(combined['observation_schedule']),
            'planning_status':'scheduled' if combined['observation_schedule'] else 'no_observations_selected',
            'scientific_status':'not_assessed','artifacts':available,
            'scope':'공통 CLI의 다섯 model 작업. 연속 탑재 경로·센서 촬영·실제 영상 생성은 별도이며 성공으로 표시하지 않음'}
        write(output/'SPACE_ONE_PLAN_RESULT.json',result);return result
    except Exception as e:
        write(output/'SPACE_ONE_FAILURE.json',{'failed_step':step_id,'code':getattr(e,'code','MODULE_ERROR'),'message':str(e),'completed_steps':completed})
        raise

def infer(request_path,output,*,purpose=None,seed=7,python_map=None,device='cpu',timeout=3600,capsule_root=None):
    spec=read(request_path)
    require(spec.get('schema')=='space_one_precision_v1','SCHEMA_MISMATCH','space_one_precision_v1 요청이 필요합니다.')
    require(spec.get('units')=='ppm*m','UNIT_MISMATCH','농도 지도의 signed ppm*m 단위를 명시하세요.')
    require(spec.get('registered') is True,'REGISTRATION_REQUIRED','세 장의 지상 정합 완료를 명시하세요.')
    from .common import finite
    times=spec['frame_times_s']
    require(len(times)==3 and all(finite(a,'frame_times_s')<finite(b,'frame_times_s') for a,b in zip(times,times[1:])),'FRAME_TIMING','실제 촬영시각 세 개가 증가해야 합니다.')
    require(finite(spec['gsd_m'],'gsd_m')>0,'BAD_GEOMETRY','gsd_m은 양수여야 합니다.')
    require(len(spec['source_rc'])==2 and all(0<=finite(v,'source_rc')<128 for v in spec['source_rc']),'BAD_GEOMETRY','누출원 행·열이 관심영역 안에 있어야 합니다.')
    require(spec.get('source_kind') in ('synthetic','measured'),'EVIDENCE_MISSING','관측 출처를 명시하세요.')
    purpose=purpose or spec.get('purpose')
    require(purpose in ('general','target'),'DECISION_REQUIRED','일반용 general 또는 표적용 target을 명시하세요. 정답 배출량으로 자동 선택하지 않습니다.')
    registry=read(ROOT/'provenance/CAPSULES.json')
    candidates=[x for x in registry if x['seed']==seed and x['purpose']==purpose]
    require(len(candidates)==1,'MODEL_MISSING','선택한 봉인 모델이 없습니다.')
    capsule_root=Path(capsule_root or ROOT/'ai/sealed_les/capsules').resolve()
    require((capsule_root/candidates[0]['id']/'capsule.json').is_file(),'CAPSULE_MISSING',
            '봉인 모델이 없습니다. 기존 capsule 폴더를 --capsule-root로 지정하세요.')
    source=(Path(request_path).resolve().parent/spec['maps_path']).resolve()
    require(source.is_file() and sha256(source)==spec.get('sha256'),'INPUT_HASH_MISMATCH','지도 파일이 없거나 지정한 SHA256과 다릅니다.')
    output=fresh(output)
    # The request and log live outside the integrity-protected capsule.
    req=output.parent/(output.name+'_ai_request.json')
    require(not req.exists(),'OUTPUT_EXISTS',f'기존 요청을 덮어쓰지 않습니다: {req}')
    write(req,dict(spec,maps_path=str(source),capsule_id=candidates[0]['id']))
    command=[python_for('methane_ai',python_map),'-B','-X','utf8',str(ROOT/'space_one/ai_worker.py'),
             '--request',str(req),'--output',str(output),'--device',device,'--capsule-root',str(capsule_root)]
    log=run(command,ROOT,timeout);write(output.parent/(output.name+'_ai_log.json'),log)
    require(log['returncode']==0,'AI_EXECUTION_BLOCKED',log['stderr'][-2000:])
    return read(output/'result.json')

def analyze_observations(plan_result_path,manifest_path,output,*,purpose=None,seed=7,python_map=None,device='cpu',timeout=3600,capsule_root=None):
    result=read(plan_result_path)
    require(result.get('schema')=='space_one_plan_result_v1','SCHEMA_MISMATCH','SPACE_ONE 계획 결과가 필요합니다.')
    require(result.get('power_verified') is True,'POWER_REPLAN_REQUIRED','전력 재검증을 통과한 계획만 분석합니다.')
    require(result.get('planning_status','scheduled')=='scheduled','NO_OBSERVATIONS_SELECTED','관측 일정이 비어 있습니다. 기존 제약·경계값 충돌 보고서를 확인하세요.')
    manifest=read(manifest_path)
    require(manifest.get('mission_sha256')==result['mission_sha256'] and manifest.get('epoch_utc')==result['epoch_utc'],'MISSION_MISMATCH','영상 manifest의 임무 해시·UTC epoch가 계획과 다릅니다.')
    schedule_ref=result['artifacts']['observation_schedule']
    require(sha256(schedule_ref['path'])==schedule_ref['sha256'],'INPUT_HASH_MISMATCH','일정 파일이 변경됐습니다.')
    with open(schedule_ref['path'],encoding='utf-8-sig',newline='') as f:schedule=list(csv.DictReader(f))
    observations=bind_observations(schedule,manifest_path,check_arrays=False)
    precision_observations=[item for item in observations if item['mode']=='quantification']
    require(precision_observations,'NO_PRECISION_OBSERVATION','봉인 LES 모델에는 정밀 관측 3장이 필요합니다.')
    skipped=[{'observation_id':item['observation_id'],'reason':'inspection_requires_separate_detection'}
             for item in observations if item['mode']!='quantification']
    output=fresh(output);output.mkdir(parents=True);results=[]
    for index,item in enumerate(precision_observations):
        req=output/f'precision_{index:04d}.json'
        write(req,dict(item,schema='space_one_precision_v1',units='ppm*m',purpose=purpose))
        pred=infer(req,output/f'observation_{index:04d}',purpose=purpose,seed=seed,python_map=python_map,
                   device=device,timeout=timeout,capsule_root=capsule_root)
        results.append(pred)
    combined={'schema':'space_one_result_v1','plan_run_id':result['run_id'],'observations':results,
              'skipped_observations':skipped,
              'scientific_status':'not_assessed','scope':'검증한 계획과 외부 제공 지상 정합 농도 지도를 ID·시간으로 연결'}
    write(output/'SPACE_ONE_RESULT.json',combined);return combined
