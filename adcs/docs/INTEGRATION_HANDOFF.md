# 외부 ADCS 검증과 전력·통합 전달

## 기존 계약과 추가 파일의 관계

기존 계약1.1.0의 `maneuver_estimates`, `tracking_capability`, 기존 `run.py`와 `result.json`은 유지한다. 외부 Basilisk 검증 결과와 자세 시계열은 별도 교환 산출물이며 공통 `_interface/contract.json`의 새 열이나 required output으로 몰래 추가하지 않는다. 기존 `science=not_assessed`를 외부 검증 상태로 덮어쓰지 않는다.

`validation_summary.json`은 별도 `validation_schema_version="1.0"`을 사용하며 `module`, `run_id`, `case_id`, `status`, `tool_versions`, `input_hashes`, `criteria`, `metrics`, `artifacts`, `limitations`를 제공한다. 상태는 `passed/failed/blocked/not_run` 중 하나다. import만 성공하거나 일부 시험이 skip됐으면 실제 외부 검증 완료로 해석하지 않는다. 개별 case의 임무 적합성과 외부 모델 대조 통과는 구분해 읽는다.

## 현재 전달 상태

2026-11-13 사용자가 회수한 7970X 서버 증거에서 **실제 Basilisk 2.12.2 고정 9개 사례 대조 통과, 추가 시험 포함 17개 사례 대조 통과**를 확인했다. 이전 로컬 설치 차단은 현재 전체 외부 검증의 판정이 아니다. [원격 판정](../../../.review/external_validation/adcs/20261113T080651Z_independent_bsk/remote_followup/20261113T084547Z_7970X/review_verdict.json)과 [실행·네이티브 모듈 경로·해시 증거](../../../.review/external_validation/adcs/20261113T080651Z_independent_bsk/remote_followup/20261113T084547Z_7970X/execution_evidence.json)를 보존했다.

피드백의 메타데이터 세 문제만 수정해 실제 외부 자세 파일 17개의 보정본을 `outputs/metadata_feedback_20261113/attitude_handoff/`에 생성했다. body 각속도 좌표, 시나리오별 진입 가정과 정확한 초기 q/ω/h, `limitations[]`를 명시했다. 원본 CSV·초기 상태·기존 case 판정은 바이트 그대로 복사했으며 입력 해시·epoch·time_s를 바꾸지 않았다. 이번 보정은 외부 동역학 재실행이나 실패 사례의 통과 전환이 아니다. 파일별 경로·해시는 [보정 요약](../outputs/metadata_feedback_20261113/attitude_handoff/metadata_correction_summary.json)을 따른다.

## 전력 담당에게 넘기는 자세

각 위성/시험 구간별 `attitude_trace.csv`의 열은 다음과 같다.

```text
time_s,q_w,q_x,q_y,q_z,omega_x_rad_s,omega_y_rad_s,omega_z_rad_s
```

함께 제공하는 `attitude_trace_metadata.json`에는 다음을 포함한다.

```json
{
  "schema_version": "1.0",
  "epoch_utc": "원 임무의 UTC epoch",
  "satellite_id": "원 요청의 위성 ID",
  "quaternion_convention": "Hamilton_wxyz_body_to_GCRS",
  "time_unit": "s",
  "angular_rate_unit": "rad/s",
  "angular_rate_frame": "body",
  "angular_rate_reference_frame": "GCRS",
  "angular_rate_definition": "omega_BN_B: angular velocity of body relative to GCRS, expressed in body coordinates",
  "scenario_type": "실제 tracking/transition/static/coast/constant_torque 중 하나",
  "entry_assumption": "해당 시나리오의 진입 상태 가정",
  "initial_state": {
    "quaternion_wxyz": [1, 0, 0, 0],
    "body_rate_rad_s": [0, 0, 0],
    "absolute_wheel_momentum_nms": [0, 0, 0, 0]
  },
  "input_hashes": {},
  "file_hashes": {},
  "continuous_operation_validated": false,
  "limitations": ["각 실제 파일의 시험 범위와 미평가 항목"]
}
```

위 JSON의 초기 상태 수치는 형식 예시이며 각 실제 파일은 원 `initial_state.json`의 q/ω/h를 기록한다. `omega_*_rad_s`는 `omega_BN_B`, 즉 GCRS 관성계에 대한 body의 각속도를 body 좌표로 표현한 값이다. 관성계 성분의 각속도로 해석하지 않는다. `time_s`는 매 case의 상대 시작0이 아니라 원 임무 epoch 이후 초다. body→GCRS 능동 회전의 q로 body 고정 panel normal을 관성계에 옮길 수 있다. q와−q는 같은 자세이며 부호 불연속을 물리적인 급회전으로 해석하지 않는다. 오프셋·참조 좌표·시간 범위·파일 해시가 다른 파일을 혼용하지 않는다. 원본 Basilisk MRP, relative wheel speed, 토크·운동량 로그는 검증 근거 파일로 별도 보존한다.

이 자세 파일을 사용하면 전력 담당이 패널 기하와 태양방향을 결합하는 별도 후속 검증을 할 수 있다. 본 전달만으로 실제 패널 구동, 자체 그림자, 추적/대기 전력, 지터 또는 버스 peak 공급 성능을 검증한 것은 아니다. 현 `energy_wh`의 baseline 위 추가 기동 전기 에너지 정의와 baseline 분담은 그대로 유지한다. 실제 bus power map으로 교정되지 않은 계수를 실측 소비 전력으로 취급하지 않는다.

## 구간별 상태 초기화와 사용 제한

650 km v4 네105초 구간은 정확한 원 요청·창 시각·표적·동일 roll 정책으로 독립 실행한다. 매 구간의 q/ω는 사전 획득된 기준을 사용하며 휠 초기 상태는 원 요청을 따른다. 파일은 관측별 acquired-entry 검증을 의미하며 네 구간을 이어붙여 하나의 연속 임무로 해석하면 안 된다. 구간 사이 초기 획득·대기·덤핑·연속 휠 이력은 별도 미해결 사항이다.

진입 가정은 추적에만 해당하는 문구를 모든 파일에 적용하지 않는다. `tracking`은 그 창의 기준 자세·각속도를 사전 획득한 시작이다. `transition`은 source 기준을 획득한 시작에서 destination으로 전환하며 목적 자세 획득을 가정하지 않는다. `static`은 지정된 초기 상태에서 폐루프 기동, `coast`는 지정된 초기 상태에서 자유 운동, `constant_torque`는 지정된 초기 상태와 모터 토크에서 시작한다. 이들 초기조건과 완전 상태 피드백·강체/균형 휠·미평가 성능은 각 파일의 `entry_assumption`, `initial_state`, `limitations[]`에 들어간다.

원래500 km 부적격 사례는 그대로 유지하며0.8°/s 목표와 보수계수를 완화해 성공시키지 않는다. 외부와 내부 모델이 모두 같은 부적격 판정을 내리는 것은 검증의 정상 결과다. 650 km 변경이 특정 구간의 각속도를 낮춰도 모든 임무창·기동각·하드웨어 조합의 목표 달성을 뜻하지 않는다.

기존18.155초 창쌍 비용은 획득된 source 자세/각속도와 설정 h0에 조건부다. Basilisk 외부 적분을 추가했다고 임의 진입 휠 상태에 대한 전역 비용 상한이 생기는 것은 아니다. 관측창 분할이나 parallel-transport reference의 경로·시작 gauge를 바꾸면 q/reference와 비용을 재생성해야 하며 이전 결과의 임의 재사용을 보장하지 않는다.

## 실제 전달 목록

현재 전달 파일은 다음과 같다.

- `outputs/metadata_feedback_20261113/attitude_handoff/metadata_correction_summary.json`: 17개 사례의 실제 위치, 원본·복사본·보정 메타데이터 해시, 초기 상태 대조, 원 판정 보존과 메타데이터 전용 범위.
- 같은 트리의 사례별 `attitude_trace.csv`, `attitude_trace_metadata.json`, `initial_state.json`, `scenario_summary.json`: 실제 외부 자세·보정된 설명·기존 초기조건/판정. `returned/`와 `extra_results/` 하위의 원래 상대 경로를 유지한다.
- 원격 증거 루트의 `review_verdict.json`, `execution_evidence.json`, `review_report.html`과 `returned/`, `extra_results/`의 원시 상태·토크 로그 및 그래프: 실제 2.12.2 실행과 고정 입력/기준 대조 근거. 보정 폴더로 모든 원시 로그를 복제한 것은 아니므로 원격 증거와 함께 보관한다.
- `validation/basilisk/cases/`, `criteria.json`, `docs/EXTERNAL_REFERENCES.md`: 정확한 동결 입력·고정 기준·원문/공식 코드 근거.
- `outputs/metadata_feedback_20261113/unittest_execution.json`, `unittest.stderr.log`, `fixture_execution.json`: 수정 후 로컬 회귀 71개 통과와 fixture의 interface passed/science not_assessed 확인.

v4 4개×105초는 외부에서 적격이고 원래500 km와 휠 한계 부족은 부적격이다. 8° 정착16.11초와 60°/관성2배 정착33.51초를 구분하며 후자의20초 목표 미달 판정도 그대로 보존했다. 비교 대조 17/17 통과를 모든 사례의 임무 목표 달성으로 읽지 않는다. 연속 운용, 센서 정확도·추정기, 노출 지터, 실제 전력·실물 성능과 임의 진입 휠 이력의 비용 상한은 미평가다.

새 출력 폴더에 메타데이터만 다시 보정하려면 다음 명령을 사용한다. 저장된 증거를 읽는 작업이며 외부 plant를 재실행하지 않는다.

```powershell
python -m validation.basilisk.refresh_metadata --evidence C:/SPACE/.review/external_validation/adcs/20261113T080651Z_independent_bsk/remote_followup/20261113T084547Z_7970X --output outputs/metadata_feedback_new
```

## 과거 로컬 설치 차단 기록 (현재 종합 판정 아님)

원격 실행 이전 로컬 시도는 Basilisk 적분0/9, blocked였다. 해당 판정과 파일은 이력으로 그대로 유지한다. 이후 실제 7970X 실행이 성공했으며 현재 상태는 위 원격 증거와 전달 목록을 따른다.

- `outputs/external_basilisk_20261113_verified/{basic,original_500km,v4_650km}/validation_summary.json`: 당시 각 요청의 blocked 상태와 로컬 준비 지표.
- 같은 출력의 `local_matched_causal_trace.csv`, `local_native_midpoint_trace.csv`, `local_sampling_only.png`: 당시 로컬 준비 증거이며 Basilisk 측정값이 아니다.
- `validation/basilisk/installation_recovery_20261113.json`, `runtime_compatibility_20261113.json`, `runtime_local_search_20261113.json`: 당시 환경 생성/import 실패·공식 배포 확인·로컬 검색 근거.

당시 model CLI의 interface passed/science not_assessed와 로컬 회귀69개 기록도 보존한다. 이러한 과거 로그를 새 원격 실행 결과로 바꾸거나 합성/로컬 CSV를 실제 외부 자세로 대신 전달하지 않는다. 원격 실행의 상세 수치와 적용 범위는 [EXTERNAL_VALIDATION.md](EXTERNAL_VALIDATION.md)를 따른다.
