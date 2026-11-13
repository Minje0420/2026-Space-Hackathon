# 스케줄링·운영 환류 인계

계약 1.1.0의 요청·산출물은 변경하지 않는다. 추가 검증과 운영 자료는 별도 schema 1.0이다. 입력·mission·계약·생산 결과의 해시를 검사하며, 입력에 source_run_id가 있으면 scheduling request.run_id와 같아야 한다. 과거 산출물의 ID만 바꿔 새 통합 실행으로 간주하지 않는다.

## 독립 실행

기존 스케줄러:

```powershell
python run.py --mode model --input <request.json> --output <새 scheduling 내부 폴더>
```

OR-Tools 별도 환경과 대조:

```powershell
python -m venv --without-pip .venv_ortools
python validation/ortools/install_local.py
.\.venv_ortools\Scripts\python.exe -B validate_external.py --input validation/ortools/cases/small_exact/verification.json --output outputs/external_single_new
.\.venv_ortools\Scripts\python.exe -B validation/ortools/run_suite.py --output outputs/external_suite_new
```

install_local.py는 Windows의 제한된 토큰에서 pip 임시 폴더를 만들기 위한 로컬 설치 보조이다. 이 프로세스 안에서만 임시 폴더·캐시·프록시 환경을 설정하고, 패키지는 .venv_ortools에만 설치한다. 보통 환경에서는 해당 가상환경의 pip로 validation/ortools/requirements.txt를 설치해도 된다. 전역 패키지나 시스템 환경은 변경하지 않는다.

운영층의 독립 fixture 메시지:

```powershell
python -B operations_demo/generate_fixture.py --output operations_demo/fixtures/my_demo_new
python -B operations_demo/run.py --input operations_demo/fixtures/my_demo_new/ops_request.json --output operations_demo/fixtures/my_demo_new/outputs/first
python -B operations_demo/generate_fixture.py --causal --output operations_demo/outputs/causal_demo_new
```

스키마는 operations_demo/schemas/에 있다. 새 운영 요청은 기존 일정과 실제 scheduling result.json을 path/sha256로 참조한다. fixture 생성기는 스케줄러 CLI를 실제로 호출하지만 지형·예산·메탄 분석·통신·현장 조치·수리 메시지는 명시적 합성 자료다. 전체 실제 통합 성공으로 해석하지 않는다.

## 운영 요청과 사건

ops_request는 schema_version=1.0, run_id, case_id, as_of_utc, scheduling_request, baseline_schedule, baseline_result, events, recurrence_policy, quality_policy, priority_policy를 받는다. 파일 참조는 path/sha256이다. 다음 실행은 history에 이전 event_history.json의 path/sha256를 넣는다. 기존 이력을 덮어쓰는 대신 새 출력 폴더에 이력과 상태를 저장한다.

이력에는 검증한 scheduling 결과의 레지스트리도 보존한다. 새로운 baseline이 수리 후 재계획 결과로 바뀌어도 과거 관측의 원래 결과·일정과 해시를 함께 재검증한다. 추가 결과는 registered_scheduling_results에 원본 result.json의 path/sha256 목록으로 전달할 수 있다. 같은 run·mission·contract와 parameters/입력/일정 해시가 검증돼야 하며 이 등록이 실제 위성 실행을 증명하지는 않는다.

--causal 시연은 수리 수신 시각에 운영 CLI를 호출해 새 일정을 계산하고, 그 일정에 묶인 명시적 합성 미검출 근거를 다음 호출에 전달한다. 다시 계산한 다음 일정에 후속 양성을 연결하는 세 번의 운영 CLI 호출을 실행한다. 각 단계는 스케줄러 CLI도 실제 호출한다. 기존 과거 분석 파일의 ID를 바꾸는 대신 새 synthetic analysis 근거를 별도로 생성한다. 결과의 actual_integration_status는 not_run이며 모의 환류와 실제 모델 공동 실행을 구분한다.

사건의 필수 필드는 event_id, facility_id, occurred_at_utc, received_at_utc, kind, basis, simulated이다. UTC는 Z 형식이다. 사건 종류는 observation_requested, satellite_analysis_completed, ground_message_received, field_action_reported, repair_reported, repair_result_received, methane_observation_received이다.

- event_id와 불변 내용이 같고 수신 시각만 다른 재전송은 중복으로 기록하고 다시 적용하지 않는다. 같은 ID의 내용 변경은 충돌이다.
- 발생 시각이 현재 시설 상태의 적용 시각보다 과거면 이력에 늦은 수신으로 남기고 상태를 되돌리지 않는다.
- 이와 별도로 관측 근거의 observed_at_utc도 검사한다. 새로 도착한 분석이 과거 관측을 가리키면 이력으로만 보존하고 최신 관측 시각·결과·계획 기준을 후퇴시키지 않는다.
- 수리 사건은 report_id/status/source_type/description을 갖는 구조화된 repair_report를 사용한다. completed 보고와 같은 보고를 담은 업링크가 확인돼야 재관측을 요청한다. 모의 보고는 mock_field_message로 표시한다. 이 검사는 메시지 정합성 검사이며 현장 수리 효과의 인증이 아니다.
- 사전 선언한 recurrence/quality/priority 정책은 이력 해시와 함께 고정한다. 결과를 보고 임계값을 낮춰 과거 이력을 재발로 재분류하지 않는다.

수리 후 정책은 기존 facility_priorities의 base_priority, risk_score, last_observed_s, repair_confirmation과 priority_weights의 base/risk/age/repair로 변환한다. 모드·요청 시간·추가 전력은 기존 parameters/window_parameters를 유지한다. 재계획 시각은 운영 스냅샷 이후로 제한한다. 원본 입력의 source_run_id를 바꾸지 않으며 새로 생성한 일정도 전력 재검증이 필요한 후보다.

## 메탄 담당에게 필요한 별도 파일

기존 result.json이나 공통 계약을 확장하지 말고 관측별 methane_observation_evidence.json을 작성한다. 정확한 형식은 operations_demo/schemas/methane_observation_evidence.schema.json이다.

| 필드 | 인계 규칙 |
| --- | --- |
| schema_version | 문자열 1.0 |
| facility_id / observation_id / scene_id | 실제 mission·일정·grid_metadata에 존재하는 동일 ID. 임의 대응을 만들지 않음 |
| observed_at_utc | 해당 일정의 관측 구간 안에 있는 UTC Z 시각, 수리 후 근거는 업링크 수신 이후여야 함 |
| assessment | positive / negative / unknown |
| reason_codes | 근거 코드 문자열 목록 |
| quality | cloud_fraction, valid_pixel_fraction, analysis_valid, quality_passed. 미확인 값은 null을 쓰고 pending으로 처리 |
| evidence_refs | observation_schedule, grid_metadata, detection_summary, source_result 역할별 파일 참조 |

각 evidence_refs 항목은 path, sha256, source_info를 담는다. source_info에는 source_kind(fixture/synthetic/derived/observed), description, run_id, mission_sha256가 필요하다. source_result는 원래 분석 결과의 manifest 또는 명시적인 합성 근거 기록이며 그 종류를 바꾸지 않는다. 분석 결과·장면·일정 파일 해시와 생산 입력 계보가 맞아야 한다. 파생 파일이라고 해서 합성 원자료가 실제 관측으로 바뀌지는 않는다.

실제 model 생산자 결과는 공통 result 봉투의 completed·implemented·interface passed 및 parameters 해시를 검사하며 명시적인 science 실패도 인정하지 않는다. 축약된 합성 근거는 별도 fixture 형식을 검증하고 simulated=true에서만 허용한다. 그 경우에도 명시적인 failed·미구현·실패 검증 상태를 무시하지 않는다. 검증하지 못한 근거는 유효 미검출이나 재발 이력으로 승격하지 않는다.

근거가 없거나 ID·시각·품질·해시를 검증할 수 없으면 unknown/pending이다. 같은 관측·장면을 다른 사건 ID로 다시 전달해도 유효 미검출 횟수를 늘리지 않는다. 같은 관측의 상충 판정은 추가 확인 대상이다.

negative는 해당 관측 조건에서의 미검출이다. 수리 성공·누출 종료가 아니다. 수리 직후 positive는 추가 확인 필요 상태다. 사전 정책의 유효한 수리 후 미검출 횟수와 마지막 미검출 이후 지연을 모두 만족하는 후속 positive에서만 suspected_recurrence를 표시한다. 재발 확정은 출력하지 않는다.

## ADCS·전력 담당에게 필요한 외부 CLI

외부 재생은 내부 Python 패키지 import 없이 명시적 interpreter/CLI를 subprocess로 호출한다.

```powershell
python -B operations_demo/external_runner.py --input <replay_config.json> --output <새 scheduling 내부 폴더>
```

replay_config는 scheduling_request, observation_schedule, power_parameters의 path/sha256 참조와 config를 받는다. config에는 case_id, adcs와 power의 python/cli/protocol, 추가 artifacts, source_results를 넣는다. 코드 안에 다른 담당의 절대 경로나 Python 실행 파일을 고정하지 않는다.

| 담당 | 필요한 파일·내용 |
| --- | --- |
| ADCS | 실제 ephemeris, observation_windows, tracking_capability, maneuver_estimates, adcs.analyze의 원본 result.json; 정확한 선택 start/end 구간을 받아 재생하는 CLI |
| 전력 | 동일 임무의 ephemeris, energy_budget, power.budget result.json과 그때 사용한 power parameters 전체; 정확한 일정으로 verify 또는 외부 EPS를 실행하는 CLI |
| 공통 | source_run_id·mission·contract·artifact 해시, 실행 로그·도구 버전·구간별 판정과 원본 결과 |

validation_v1 프로토콜은 기본적으로 외부 CLI에 --input verification.json --output 새폴더를 전달한다. payload는 실제 일정 파일과 추가 입력, 전체 power parameters, case/run ID, input_hashes와 invocation_id를 포함한다. 응답 validation_summary.json은 validation_schema_version=1.0, module(adcs/power), case_id/run_id, 이번 invocation_id, validation_kind=numerical_replay와 같은 입력 해시를 되돌려야 한다. criteria는 비어 있지 않고 모두 통과해야 하며 artifacts의 path/sha256를 검사한다.

원본 ADCS/budget 생산자 결과도 필수 입력 집합·별칭/자료 종류·중복·실제 파일 해시·derived 출처를 검사하고 전달한 ephemeris/window 입력과 대조한다. power.verify의 fixture 입력·산출물은 수치 재생 승인으로 사용하지 않는다. fresh 일정 결과는 요청한 parameters와 전체 입력 계보까지 일치해야 한다. validation_v1의 미평가 종료 코드 2는 pending으로 구분하되, 제공된 summary의 잘못된 nonce·해시·식별자는 거부한다. blocked/not_run은 비어 있는 artifacts를 허용하며 passed에는 실행 근거가 필요하다. 새 결과의 생성 시각은 실행 시작과 수신 시각 범위를 모두 만족해야 한다.

ADCS의 metrics에는 exact_schedule_replayed=true 및 observations 목록이 필요하다. 각 행은 observation_id/satellite_id/facility_id/window_id/start_s/end_s와 passed를 포함하고 전체 선택 일정과 정확히 대응해야 한다. 전력은 exact_schedule_replayed=true, feasible=true, requires_replan=false를 요구한다. 프로세스 종료 코드 0이나 과거 feasible=true 파일만으로 통과시키지 않는다.

power_verify 프로토콜은 기존 power/run.py의 --mode model 요청을 새로 생성하고 결과 manifest·실제 입력·동일 parameters·새 실행 시각·power_assessment를 검사한다. 이는 기존 수치 전력 모델 실행이며 Basilisk 전체 런타임 검증과 별도다. ADCS analyze의 길이 추정은 선택한 정확한 구간 재생을 대신하지 않는다.

실패 전력 피드백 뒤에는 budget_refresh CLI로 새 예산을 실제 생성하고 새 후보 일정과 새 verify를 실행해야 한다. 새 예산의 값이 우연히 같아도 실제 실행·manifest가 확인되면 내용 해시가 같을 수 있다. 복사나 ID 수정은 fresh budget이 아니다. 값이 달라 새 후보가 필요하면 그 상태로 대기하며 과거 일정을 확정하지 않는다.

CLI가 없거나 현재 프로토콜을 지원하지 않으면 blocked/not_run과 pending 사유를 남긴다. fixture 환류 통과, 실제 모델 subprocess 호출, 외부 Basilisk 동역학/EPS 통과, 비행 운용 성공은 각각 별도 상태다. 원래 500 km 대조와 변경 650 km v4도 서로 다른 case·mission 해시로 인계한다.
