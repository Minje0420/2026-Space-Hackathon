# OR-Tools 대조와 수리 결과 환류 검증

검증일 2026-11-13. 기존 계약 1.1.0·run.py·src/model.py와 네 알고리즘, 기존 Decimal 대조 기록은 보존했다. 신규 검증·운영 자료만 별도 schema 1.0으로 추가한다. Notion 세 문서를 읽었으며 이번 작업에서는 Notion·GitHub·공용 배포·전역 환경을 변경하지 않았다.

이 문서의 108개 회귀와 최초 환류·승인 결과는 독립 검토 이전 기록이다. 후속 검토에서 발견한 상태 후퇴·실패 근거·생산자 계보 승인 문제의 수정과 새 검증은 [REVIEW_FIXES_20261113.md](REVIEW_FIXES_20261113.md)를 기준으로 확인한다. 이전 보고서를 새 코드의 검증 결과로 덮어쓰지 않는다.

최종 전체 회귀는 **108개 통과, skip 0**이다. 기존 보호 대상 59개 파일의 해시가 유지됐고, 제출 요약 18개와 그림 SVG 27개의 형식·참조 해시를 확인했다. [종합 validation_summary.json](../outputs/external_campaign_20261113/validation_summary.json)은 CP-SAT·모의 환류·새 수치 전력 verify의 통과와 공동 Basilisk 재생의 미완료를 구분한다. 전체 status=blocked는 후자의 pending을 뜻하며 독립 대조 실패가 아니다. 회귀 명령·출력은 같은 폴더의 regression.json 및 regression.log에 있다.

## 구현 경계

| 부분 | 위치 | 기존 모델과의 관계 |
| --- | --- | --- |
| 동일 정수 문제 작성·자체 탐색·독립 검사 | validation/ortools/problem.py, source_audit.py | 생산 Planner의 탐색 함수를 재사용하지 않는 별도 대조 |
| 외부 CP-SAT | validation/ortools/cp_solver.py | 공식 OR-Tools 9.15.6755, 별도 .venv_ortools |
| 원래 입력 Decimal 전수탐색 | validation/ortools/decimal_oracle.py | 정수화 전의 별도 문제, 기존 기록도 유지 |
| 외부 검증 CLI | validate_external.py | 기존 run.py의 출력 두 종류를 늘리지 않음 |
| 운영 사건·이력·근거·우선순위 변환 | operations_demo/ | 기존 시설 우선순위로 변환해 스케줄링 CLI 재호출 |
| 정확한 일정 외부 재생 | operations_demo/external_runner.py | 명시적 interpreter/CLI를 subprocess로 호출, 내부 패키지 import 없음 |

참고문헌의 채택 위치와 한계는 [EXTERNAL_REFERENCES.md](../EXTERNAL_REFERENCES.md), 외부 담당의 파일·프로토콜은 [INTEGRATION_HANDOFF.md](../INTEGRATION_HANDOFF.md)에 있다.

## 설치와 재현

```powershell
python -m venv --without-pip .venv_ortools
python validation/ortools/install_local.py
.\.venv_ortools\Scripts\python.exe -B -m unittest discover -s tests -p test_external_validation.py -v
.\.venv_ortools\Scripts\python.exe -B validate_external.py --input validation/ortools/cases/small_exact/verification.json --output outputs/external_one_new
.\.venv_ortools\Scripts\python.exe -B validation/ortools/run_suite.py --output outputs/ortools_suite_new
python -B operations_demo/generate_fixture.py --output operations_demo/fixtures/demo_new
python -B operations_demo/run.py --input operations_demo/fixtures/demo_new/ops_request.json --output operations_demo/outputs/demo_new
python -B operations_demo/generate_fixture.py --causal --output operations_demo/outputs/causal_new
python -B operations_demo/external_runner.py --input <replay_config.json> --output outputs/replay_new
```

출력은 scheduling 내부의 새 폴더로 지정한다. 설치 보조는 제한된 Windows 토큰의 임시 폴더 문제에 맞춰 해당 프로세스의 임시 폴더·캐시 설정만 조정한다. OR-Tools와 전이 의존성은 validation/ortools/requirements.txt에 고정했다. 기존 requirements.txt와 기존 .venv를 변경하지 않았다.

실제로 완료한 외부 대조의 기준은 [ortools_external_recovered/validation_summary.json](../outputs/ortools_external_recovered/validation_summary.json)이다. 서버 재시작 때 중단된 ortools_external_final은 성공으로 집계하지 않고 보존했으며 새 폴더에서 전체를 실행했다.

## 같은 정수화 문제의 정의

기본 시간 단위는 0.1초, 에너지 단위는 0.0001 Wh, 보상 배율은 1,000,000이다. 요청 JSON의 quantization에서 명시적으로 바꿀 수 있고 변환 규칙은 quantized_problem.json에 보존한다. 입력은 Decimal(str(value))로 읽어 정수화한다.

| 값 | 반올림 | 이유 |
| --- | --- | --- |
| 창/예산/재계획의 이른 시작 | 올림 | 허용 시각보다 일찍 시작하지 않음 |
| 창/예산의 마지막 끝 | 내림 | 허용 구간을 넘지 않음 |
| 관측 요청 지속시간 | 올림 | 요청한 시간보다 짧게 정수화하지 않음 |
| 추적 가능한 시간 | 내림 | 추적 능력을 늘리지 않음 |
| 기동+추가 정착 시간 | 합한 뒤 올림 | 정착까지 필요한 간격 확보 |
| 관측 추가 Wh | 추가 W×정수화 지속시간/3600을 올림 | 늘어난 정수 지속시간의 소비까지 포함 |
| 기동 추가 Wh | 올림 | 추가 소비 축소 방지 |
| 에너지 상한 | max(0,표 전체 usable_energy_wh 최솟값−reserve)를 내림 | 잔량 시간행을 합산하지 않음 |
| 보상 | 원래 보상×배율을 내림 | 명시한 정수 목적함수. 원래 목적과 차이를 별도 기록 |

자체 정수 exact/beam과 CP-SAT는 같은 quantized_problem.json을 사용한다. CP-SAT는 선택 관측의 optional interval과 NoOverlap 외에 위성별 dummy 노드를 둔 circuit 경로를 모델링한다. 선택하지 않은 창은 self-loop이며 인접 선택 창의 알려진 방향별 기동만 arc로 허용한다. 해당 arc에 기동·정착 간격과 기동 Wh를 부과한다. 비인접 창 쌍에 기동 비용을 잘못 부과하지 않는다.

같은 시설의 다른 접근 창은 반복 선택할 수 있다. 시설당 1회 제한을 추가하지 않았다. 누락 전환 비용은 0이 아니며 reference_time_s 선택·보간을 하지 않는다. 관측 에너지와 기동 에너지는 baseline 위 추가 소비다. 발전량·baseline은 잔량에 이미 반영돼 있으므로 다시 적립·차감하지 않는다.

원래 고정 지속시간 문제와 정수화한 지속시간 문제는 다를 수 있다. 원래 Decimal 최적값, 기존 네 방법의 원래 입력 결과, 동일 정수 문제의 자체·외부 결과를 각각 저장한다. 정수화로 더 긴 노출이 생기면 원래의 요청 시간과 동일하다고 부르지 않는다. 독립 raw Decimal 검사도 원래 창·추적·방향별 비용·가용 Wh에 대해 보수성을 확인하되 이를 원래 고정 지속시간 문제의 최적성으로 해석하지 않는다.

## 실제 CP-SAT 결과

실제 OR-Tools 환경에서 전용 테스트 21개가 skip 없이 통과했다. 전체 대조는 12/12 사례 통과, 독립 정수 검사와 raw Decimal 제약 위반은 모두 0건이다. 작은 문제의 CP-SAT와 자체 정수 exact 보상/불가 판정이 모두 일치했다.

| 사례 | CP-SAT 상태 | 정수 보상 / 배율 환산 | 원래 Decimal 보상 |
| --- | --- | ---: | ---: |
| small_exact | OPTIMAL | 9,000,000 / 9 | 9 |
| maneuver_boundary | OPTIMAL | 2,000,000 / 2 | 2 |
| conservative_rounding | OPTIMAL | 1,000,000 / 1 | 2 |
| power_shortage | OPTIMAL | 0 | 0 |
| cloud_exclusion | OPTIMAL | 7,000,000 / 7 | 7 |
| no_eligible | OPTIMAL | 0 | 0 |
| mandatory_infeasible | INFEASIBLE | 해 없음 | 원래 선택적 문제는 0 |
| post_repair_priority | OPTIMAL | 12,000,000 / 12 | 12 |
| missing_direction | OPTIMAL | 5,000,000 / 5 | 5 |
| adjacent_cost_only | OPTIMAL | 12,000,000 / 12 | 12 |
| v4_control_500km | OPTIMAL | 0 | 0 |
| v4_design_650km | OPTIMAL | 4,000,000 / 4 | 4 |

모든 관측이 선택 사항인 원래 문제에서는 빈 일정도 실행 가능한 해다. 따라서 무관측 가능 상태를 INFEASIBLE이라고 쓰지 않는다. mandatory_infeasible만 검증 전용 mandatory_window_ids를 명시한 별도 진단 문제이며 생산 모델의 요구를 바꾸지 않는다.

OPTIMAL은 정의한 정수 문제의 최적성이다. FEASIBLE이나 UNKNOWN, 시간초과, 자체 검색 한도는 최적성 증명이 아니다. 결과 파일에는 상태·보상·상계·격차·벽시계 시간과 독립 검사를 저장하고, 시간 한도에 따른 UNKNOWN 처리도 시험했다. 실제 실행 성능은 PC 측정이며 비행 컴퓨터 성능으로 확대하지 않는다.

v4는 동결 실행의 원래 run_id·mission·contract와 입력 파일 해시를 보존해 byte-copy한 자료를 사용했다. 500 km 대조와 변경 650 km 설계는 별도 case다. 650 km 정수 일정은 105초 관측 4개이지만 정수화 시작 시각은 과거의 연속 시각과 달라질 수 있다. 과거 자세 재생을 이번 일정의 정확한 재생 증거로 전용하지 않는다. 이 작업의 CP-SAT 실행은 새 외부 대조이며 궤도부터 메탄까지 전체 파이프라인을 새로 실행한 기록은 아니다.

각 case에는 validation_summary.json, result_details.json, quantized_problem.json, solver 원본 통계·응답, 각 방법의 일정 CSV, gantt.svg, reward.svg가 있다. validation/summary.schema.json은 별도 제출 요약의 필수 필드를 정의한다.

## 운영 환류와 해석 범위

운영층은 원래 요청→분석→지상 전달→현장 조치→수리→결과 업링크→재관측·재발 감시를 사건 파일로 재현한다. 구조화된 수리 보고를 검사한 뒤 기존 우선순위 필드로 변환하고 실제 로컬 scheduling CLI를 재호출한다. 통신·현장·수리·메탄 분석 fixture는 명시적 모의 자료다.

불변 내용이 같은 재수신은 중복 처리하고, 같은 ID의 내용 변경은 충돌 처리한다. 수신 시각은 각 전달 이력에 보존한다. 늦은 사건은 현재 상태를 과거로 되돌리지 않는다. 정책은 사전 선언·해시로 고정하고 같은 관측의 재전달로 미검출 횟수를 늘리지 않는다. 상충 판정·잘못된 ID/시각·누락/저품질·구름은 pending/unknown으로 남긴다.

정상 fixture의 미검출은 post_repair_non_detection, 유효 미검출 이력이 없는 수리 후 양성은 confirmation_needed, 사전 조건을 충족하는 이전 유효 미검출 이후 양성은 suspected_recurrence이다. 수리 성공·누출 종료·재발 확정으로 표현하지 않는다. 진행 중 관측, 실제 SOC와 연속 휠 상태를 자동으로 승계하는 기능은 없다.

운영 전용 테스트 24개가 통과했다. 정상/중복/충돌/늦은 수신/잘못된 ID·시각/품질·구름/무관측창/미검출/직후 양성/재발 의심과 소스 계보·정책 해시·동일 관측 중복/상충·출력 경계를 검사한다. 빈 메시지나 부분 단계만으로 전체 fixture 환류 성공을 표시하지 않는다.

[causal_verified/validation_summary.json](../operations_demo/outputs/causal_verified/validation_summary.json)은 세 번의 운영 CLI와 각 단계의 새 스케줄러 CLI 실행을 기록한다. 수리 수신 시각 320초의 새 일정 → 그 일정에 묶인 미검출 근거와 680초의 새 일정 → 그 다음 일정에 묶인 후속 양성과 1080초 재발 감시를 연결했다. 상태는 awaiting_reobservation → post_repair_non_detection → suspected_recurrence이고, 검증된 일정 레지스트리는 1→2→3개로 늘었다. 각 후속 근거는 새 일정의 관측·시설·장면을 검사하며 과거 이력의 원래 일정도 함께 검증한다. 모든 분석·현장·수리·통신 근거는 모의 자료이며 actual_integration_status=not_run을 유지한다.

이전 단일 배치 시연은 seven_stage_final, positive_final, recurrence_final에 별도로 보존했다. 각각 미검출·추가 확인 필요·재발 의심의 문구를 확인한 것이고, 최신 인과 연결 시연은 causal_verified를 기준으로 한다. 사건 타임라인은 그 안의 stage3_recurrence_monitor/event_timeline.svg이다.

## 외부 물리 재생과 미완료 조건

외부 재생기는 정확한 일정 start/end, 전체 power parameters와 입력·출력 해시를 전달한다. 실제 실행 nonce와 계보를 확인하며 종료 코드 0이나 오래된 feasible 결과만으로 일정 확정을 허용하지 않는다. 전력 불가 이후에는 실제 fresh budget·새 계획·새 verify가 필요하다.

현재 다른 분야의 외부 ADCS/전력 CLI는 생성됐지만 요청 형식·출력 소유 폴더와 공통 echo 프로토콜이 이 어댑터와 다르다. 다른 분야 안에 결과를 쓰도록 제한한 CLI를 우회하거나 해당 코드를 수정하지 않는다. 정확한 새 일정의 Basilisk 동역학/EPS 공동 재생은 pending이다.

기존 power/run.py는 실제 subprocess로 새로 호출했다. [replay_v4_power_partial_final/validation_summary.json](../outputs/replay_v4_power_partial_final/validation_summary.json)에 2026-11-13T06:09:03Z에 생성한 power.verify 결과가 있고, 정확한 CP-SAT 4개 105초 구간에 대해 feasible=true, requires_replan=false였다. 기존 budget과 같은 전체 parameters의 해시는 `1e5a348da62bc217f2da53a210ebf44b11ade3dae52d3d7a5273585b04e384ce`, 일정 파일 해시는 `b9ebf14920c255a3a18134452631b02208195b6e4bdb7d51fe26bf4a37fc6dea`이다. 이는 실제 수치 전력 모델의 부분 재생 통과이며 Basilisk EPS 통과가 아니다. 전체 재생 summary는 blocked와 pending 후보 상태를 유지한다. 인계 설정과 원본 계보는 outputs/replay_v4_handoff/replay_config.json 및 source_provenance.json이다.

특히 v4의 원래 충방전 효율 0.9를 simpleBattery에 맞추려고 1로 바꿔 같은 문제의 성공이라고 하지 않는다. 공통 표현 가능한 조건의 새 검증은 다른 case로 정의해야 한다. 외부 담당이 scheduling 내부 지정 출력과 새 exact schedule의 입력·결과 계보를 지원하면 다시 실행한다.

## PPT용 설명

1. “같은 보수적 정수 문제를 자체 탐색과 실제 OR-Tools CP-SAT로 풀고 독립 제약·보상을 검사했다. 원래 Decimal 문제는 별도로 대조했다.”
2. “수리 보고는 모의 업링크 메시지이며 우선순위와 재관측 요청에 실제로 반영된다. 관측 근거가 없으면 대기하고 단일 미검출로 수리 성공을 확정하지 않는다.”
3. “이전 유효 미검출과 사전 조건을 만족한 후속 양성에만 재발 의심을 붙인다. 실제 통신·현장 저감·비행 컴퓨터·전체 Basilisk 운용 완료는 이번 결과로 주장하지 않는다.”

그림은 case별 gantt.svg·reward.svg와 운영 실행의 event_timeline.svg를 사용한다. 각 그림에 정수/원래 문제, 합성 여부와 물리 검증 범위를 표시했다. 실패·불가·pending 결과도 함께 제시한다.
