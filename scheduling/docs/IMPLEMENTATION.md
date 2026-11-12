# 자율 표적 선정과 관측 스케줄링 구현

## 목적과 현재 상태

짧은 통과에서 우선순위가 높은 시설을 관측하고 구름·자원 변화에 따라 실행 가능한 계획을 수정한다.

`src/model.py`의 `run_model(request, inputs)`를 구현했다. 독립 CLI, 제약 기반 후보 일정 생성, 선택/제외 이유, 전력 피드백에 따른 보수적 보류, 합성 비교와 독립 검사를 제공한다. 과학적 검증 범위는 아래의 고정 지속시간·보수적 자원 모델로 한정한다.

## 레퍼런스 사용

R06의 관측 선택·시간창·전환·보상 문제 정의를 채택한다. R07/T10의 CASPER는 계획 수정과 실제 우주 운용의 근거다. T11은 작은 문제의 최적성 대조 도구로 검토한다. 일반 Job Shop 예제를 완성된 위성 스케줄러로 보지 않는다.

- **R06 [Selecting and scheduling observations of agile satellites](https://doi.org/10.1016/S1270-9638(02)01173-2)** — M. Lemaître, G. Verfaillie, F. Jouhaud, J.-M. Lachiver, N. Bataille, 2002.
  적용: 관측 시간창·보상·전환 시간에 따른 표적 선택과 촬영 순서, 탐욕법·동적계획·제약계획·지역탐색 비교.
  한계: 해당 문제 구조를 채택하되 우리 전력·구름 조건과 통과 중 계산시간은 추가 검증.

- **R07 [Integrated AI in Space: The Autonomous Sciencecraft on Earth Observing One](https://cdn.aaai.org/AAAI/2006/AAAI06-238.pdf)** — S. Chien, 2006.
  적용: EO-1의 관측 결과 분석·우선순위 변경·CASPER 재계획·실행 구조와 실제 운용 사례.
  한계: 사건 탐지 후 후속 관측 사례이며 우리 통과 중 1~2분 재계획 성능을 직접 입증하지 않음.

- **T10 [CASPER Continuous Activity Scheduling Planning Execution and Replanning](https://superintelligence.jpl.nasa.gov/public/projects/casper/)** — NASA JPL, 공식 현행 문서.
  적용: 환경·자원 상태 변화에 따른 지속적인 계획 수정과 실제 우주 운용 사례.
  한계: 설계 참고 사례이며 오픈소스 Python 라이브러리로 간주하지 않음.

- **T11 [OR Tools CP SAT Job Shop Scheduling](https://developers.google.com/optimization/scheduling/job_shop)** — Google, 공식 현행 문서.
  적용: 시간 구간·순서·중복 금지 제약을 구현하는 최적화 도구.
  한계: 위성 특유의 시간 의존 전환·선택 관측·SOC 제약은 직접 모델링하며 최적해 상태 확인.

## 구현할 단계

1. 관측창·추적 가능 시간·창 쌍별 보수적 전환 비용·전력 예산을 필수 제약으로 묶는다.
2. 위험도·미관측 기간·누출/보수 후 확인 요청을 우선순위 보상에 반영한다.
3. 고정 순서/단순 탐욕법과 전환 비용 기반 방법을 동일 입력에서 비교한다.
4. 구름·실패·SOC 정보와 선택적 power_feedback으로 재계획을 구현하고 처리 시간을 측정한다.

## 입출력 계약

| 작업 | 필수 입력 | 출력 |
| --- | --- | --- |
| plan | observation_windows, maneuver_estimates, tracking_capability, energy_budget | observation_schedule, scheduling_decisions |

추적/기동/전력 결과를 임의 상수로 대체하지 않고 입력 계약에 따라 읽는다. 선택적 power_feedback은 제공된 경우 power_assessment 형식이다. 초기 통합 실행기는 자동 재계획 루프를 아직 실행하지 않는다.

출력 파일은 공통 실행기가 저장한다. 표의 열·타입·고유 키는 _interface/contract.json, JSON 세부 필드는 _interface/schemas/에서 확인한다. 공통 규격 사본은 docs/INTERFACE.md에도 포함했다.

## 최종 목표와 완료 기준

- observation_schedule과 선택/제외 이유 scheduling_decisions를 생성한다.
- 제약 위반 수, 가중 관측 보상, 긴급 재관측 충족, 성공 관측 수와 재계획 지연을 비교한다.
- 전력 verify가 실패한 일정을 확정 가능 일정으로 표시하지 않는다.

완료 판정에는 실제 실행 명령·입력 조건·사용 데이터·가정·그래프/수치·대조 결과·실패 사례를 남긴다. 목표 미달을 확인한 결과도 검증 근거로 보존한다.

## 해석 범위

모든 물리 제약을 점수 항목으로 바꾸어 불가능한 관측을 선택하지 않는다. 미래 구름 정보를 먼저 아는 불공정 비교를 피한다. EO-1의 시간 단위 후속 관측 사례가 우리 통과 중 실시간 처리 성능을 보장하지 않는다.

## 실행과 기록

```shell
python run.py --mode fixture
python -m unittest discover -s tests -v
python run.py --mode model
```

fixture는 보존한 정적 연결 예제이며 성능 결과가 아니다. model은 스케줄러를 호출한다. 이번 작업은 로컬 구현과 검증 문서에 기록하며 사용자 지시에 따라 Notion을 수정하지 않았다.

## Notion 구현 문서

[분야별 구현과 레퍼런스](https://app.notion.com/p/41637b33a10d8119ab3efd7c5fdab8b4?pvs=204) · [전체 구현 홈](https://app.notion.com/p/41637b33a10d81618bedc02d50abf4ac?pvs=204)

## 1.1.0 적용 사항

창 쌍별 단일 보수적 전환 비용을 사용한다. 에너지는 버스 측 추가 소모와 최소 SOC 위 가용 잔량으로 비교하며 잔량 표의 시간행을 합산하지 않는다. 시간별 비용 보간은 현재 규격 범위 밖이다.

## 구현과 목적함수

입력은 artifact_type 키를 사용하므로 선택 입력은 `inputs.get("power_assessment")`로 읽는다. 요청 파일의 alias만 `power_feedback`이다. 필수 입력의 열·고유 키와 관계를 직접 API 호출에서도 검사하며 요청과 입력을 수정하지 않는다. 출력 저장은 공통 실행기만 담당한다.

창별로 관측 0개 또는 1개를 선택한다. 위성별로 서로 독립인 가중 관측 보상의 합을 최대화한다. 같은 시설을 여러 번 관측하면 각각 보상을 받는다. 시설별 할당량, 위성 간 중복 시설 금지, 전역 공정성은 목적에 포함하지 않는다. 우선순위가 높아도 제약은 완화하지 않는다. 구름 추정치·가시각·태양고도와 추적 가능한 시간을 우선 필터링한다.

| algorithm | 동작 | 보장 범위 |
| --- | --- | --- |
| fixed_order | 창 시작 시각/종료/ID 순서로 가능한 관측을 뒤에 추가 | 기준 방법, 최적성 주장 없음 |
| greedy | 보상 내림차순으로 가능한 관측을 뒤에 추가 | 기준 방법, 선택 후 과거 창 삽입 없음 |
| transition_aware | 고정 순서·탐욕 후보 중 좋은 해를 먼저 보존하고, 가능한 다음 창을 확장해 beam_width개 상태 유지 | 동일 입력의 두 기준 방법 이상 보상, 근사 탐색, 최적성 주장 없음 |
| exact | 모든 부분집합·순서의 가능한 상태를 열거 | 지정 모델 안의 최적해, 한도 초과 시 명시적 오류 |

한 순서에서는 첫 관측을 가능한 가장 이른 시각에 놓고 다음 관측 시작을 `max(창 시작, 직전 종료 + 기동 duration_s + extra_settling_s)`로 둔다. 고정 관측 지속시간·시간 불변 전환·음수가 아닌 추가 에너지·가산 보상·전역 잔량 상한에서는 지연 배치가 더 나은 해를 만들지 않으므로 모든 순서의 가장 이른 배치로 정확 대조가 가능하다. 결과 동률은 관측 수, 에너지, 종료 시각, 안정적인 순서로 결정한다. beam은 노드 한도에 이르면 보존한 기준 후보와 그때까지 찾은 후보 중 좋은 해를 반환하고 이유에 `node_limit_reached`를 기록한다. exact는 같은 경우 `SCHEDULING_SEARCH_LIMIT`로 종료한다. 최대 창 수 이내여도 노드 한도에 걸릴 수 있다.

독립 검증에서 기본 beam이 고정 순서보다 12.07% 낮은 보상을 낸 사례를 수용해 `Planner._baseline`과 `solve`의 초기 최선해만 보완했다. 고정 순서·탐욕도 동일한 `extend`로 제약을 검사하며, 위성별로 두 기준 해보다 보상이 낮은 후보를 채택하지 않는다. 그 뒤 beam이 더 나은 해를 찾으면 갱신한다. 위성별 목적이 가산·독립이므로 전체 보상도 두 기존 기준 방법 이상이다. 결정 이유의 `baseline_guard`와 `retained_strategy`로 선택 출처를 확인한다. 기준 후보 생성과 정렬 비용은 추가되며 `max_search_nodes`는 beam 확장 횟수에만 적용한다. 임의의 탐욕법이나 최적해 이상을 보장하는 변경은 아니다. 원본 비교·실패 증거는 보존한다.

소수 초를 IEEE-754로 표현할 때 `0.5-0.4 < 0.1` 같은 반올림이 발생할 수 있다. 기동 간격은 필요하면 시작을 다음 표현 가능한 큰 값으로 올려 엄격한 제약을 만족시킨다. 관측 종료는 표현 반올림으로 요청 지속시간을 초과할 때만 한 ULP 안쪽으로 둔다. 허용 오차는 `min(4*max(ulp(start),ulp(end)), requested_duration_s*1e-9, 1e-8)`초이며 nominal 요청 시간과 에너지는 유지한다. 그 범위에서 양수 구간을 표현하지 못하면 numerical_resolution 이유로 제외한다. 이는 창/추적 부족을 해결하기 위한 요청 축소 정책이 아니다. 모든 최종 시간은 수정하지 않은 공통 실행기의 엄격한 포함·추적·기동 검사를 통과해야 한다.

R06의 선택·시간창·전환·보상 문제 구조를 `Planner._candidate`, `extend`, `solve`에 적용했다. R07/T10은 알려진 사건으로 미래 계획을 다시 계산하는 구조의 참고이며 CASPER 라이브러리나 성능을 재현했다고 주장하지 않는다. T11은 최적성 대조 도구 후보였지만 이번 표준 라이브러리 배포에서는 독립 순열 oracle과 exact 열거를 사용한다. OR-Tools를 설치하거나 Job Shop 모델을 위성 문제로 간주하지 않았다.

## parameters

기존 예제의 입력과 fixtures는 변경하지 않았다. 새 합성 요청은 아래 설정과 합성 데이터임을 명시한다. 미제공 우선순위 데이터는 측정값으로 추정하지 않고 기본값을 쓰며 선택 이유에 `synthetic_defaults`를 남긴다. 예측 구름 분율은 입력에서 받은 추정치이며 미래 정답이 아니다.

| 이름 | 기본값 / 의미 |
| --- | --- |
| algorithm | transition_aware |
| requested_duration_s | mission.constraints.stare_duration_target_s, 양수; 창/추적 한도를 넘으면 전체 요청 제외, 임의 축소 없음 |
| observation_mode | inspection; inspection 또는 quantification |
| observation_extra_power_w | 20 W, 합성 추가 부하 가정; 하드웨어 측정값 아님, baseline 제외 |
| window_parameters | window_id별 mode/requested_duration_s/observation_extra_power_w 재정의 |
| facility_priorities | facility_id별 base_priority=1, risk_score=0, last_observed_s=미제공, repair_confirmation=false |
| priority_weights | base=1, risk=1, age=1, repair=5, 모두 음수 불가 |
| age_scale_s | 86400, 양수 |
| max_cloud_fraction | 0.5, 합성 정책; 이 값 초과 제외 |
| replan_time_s | 0, epoch 이후 초; 이 시각 이후의 미래 후보만 생성 |
| failed_window_ids / unavailable_window_ids | 빈 목록; 알려진 사건으로 제외할 창 ID |
| extra_settling_s | 0, 기동 duration_s에 더하는 보수적 시간 여유 |
| energy_reserve_wh | 0, 잔량 상한에서 추가로 남기는 Wh |
| beam_width | 128, 1..4096 |
| max_search_nodes | 100000, 위성별 확장 시도 수, 1..5000000 |
| exact_max_windows | 9, 위성별 적격 창 한도, 1..10 |

보상은 `w_base*base_priority + w_risk*risk_score + w_age*age + w_repair*repair_confirmation`이다. `age=(replan_time_s-last_observed_s)/age_scale_s`이며 마지막 관측값이 없으면 0이다. epoch 이전 마지막 관측은 음수 초를 허용하고 재계획 시점 이후의 값은 거부한다. 위험도와 기본 보상은 0 이상, 수리 확인 요청은 boolean이다. 우선순위는 재계획 시점에 고정하며 미래 실행 결과나 창별 구름 정답으로 갱신하지 않는다. 모드별 시간/전력 차이는 window_parameters에 명시한다. `configuration_status` 등 출처 메모를 parameters에 보존할 수 있다.

## 보수적 전력 계산의 범위

위성 s의 한 실행 전체 추가 에너지 상한은 `C_s=max(0,min_t usable_energy_wh(s,t)-energy_reserve_wh)`이다. 해당 위성에 제공한 **모든** 예산행을 사용하므로 관측 이후의 잔량 저점도 제한한다. 재계획 시에도 입력 표의 모든 행을 사용한다. 같은 잔량을 가진 중간행을 늘려도 상한은 변하지 않는다.

총 소비는 `sum(관측 추가 W * 요청 지속시간 / 3600) + sum(연속 관측의 기동 energy_wh)`이며 `총 소비 <= C_s`를 요구한다. 가용 잔량은 이미 최소 SOC·방전효율과 baseline 궤적을 반영한 버스 측 Wh이다. baseline_load_w를 다시 적분하지 않으며 generation_w로 에너지를 새로 적립하지 않는다. 기동 energy_wh도 baseline 위 추가 에너지만 한 번 더한다. 관측 추가 부하는 기동 중 부하를 포함하지 않는다. 초기 자세 획득 에너지는 주어지지 않아 계산할 수 없다.

관측과 그 사이 기동은 예산 표의 첫/마지막 시각 안에 있어야 하며 외삽하지 않는다. 샘플 최솟값을 전체 구간 잔량의 하한으로 보는 가정에서 보수적이다. 샘플 사이 숨은 잔량 저점, 피크 전력·온도·충전 포화·실제 자세에 따른 발전 손실은 이 계산으로 검증하지 않는다. 시간별 충전 이득을 쓰지 않으므로 가능한 관측을 과도하게 제외할 수 있다. 관측 이후 저점 때문에 전부 제외되는 사례도 테스트로 보존한다. power.verify 재계산을 대체하지 않는다.

## 재계획과 실행 가능성

구름 변경·실패·SOC 예산 변경은 같은 run_model을 새 스냅샷으로 호출해 반영한다. 비교에서는 모든 방법이 같은 시점에 같은 정보를 받고 사건 이전 계획에는 미래 사건을 넣지 않는다. 실행 완료/진행 중 관측을 이어 붙이는 closed-loop 제어기는 구현하지 않았다. replan_time_s 이전 기록과 현재 자세를 교환할 수 없으므로 결과는 미래 suffix 후보이다. 실제 재계획에는 이미 소비한 에너지를 반영한 새로운 잔량 예산, 현재 자세에서 획득 가능한 가정, 새 전력 검증이 필요하다. 기존 전체 baseline 예산을 그대로 넣어 잔량 검증 완료라고 해석하면 안 된다.

선택적 power_assessment에서 feasible=false 또는 requires_replan=true이면 위반에 언급된 위성의 모든 창을 deferred로 보류한다. 위반 목록이 비어 있으면 모든 위성을 보류하고, 알 수 없는 위성 ID면 오류를 낸다. 다른 위성 후보도 항상 재검증 대기이다. 같은 실패 피드백으로 호출을 반복해 성공으로 바꾸지 않는다. 새로운 예산/해결 근거 없이 임의로 부하만 낮춰 해결했다고 주장하지 않는다. feedback의 feasible=true 역시 이번 새 일정의 검증을 의미하지 않는다.

계약에 일정 확정 상태 필드가 없어 선택 이유에 `candidate_requires_power_verify`와 `initial_acquisition_unassessed`를 남긴다. result.json의 status=completed와 implementation_status=implemented는 계산 실행의 완료이고 비행 승인이나 과학 검증 통과가 아니다. 공통 실행기의 validation.science=not_assessed를 유지한다.

## 자세/추적 가정과 미지원 조건

- 첫 관측의 초기 자세 획득 시간·에너지가 계약에 없어 보장하지 못한다. 첫 관측 전 이미 필요한 자세를 확보했다고 가정한 후보 계획이다.
- max_tracking_s는 시간 길이만 제공하므로 그 길이의 추적이 창 안의 선택 위치 어디서든 가능하다고 가정한다. 추적 가능한 세부 구간·연속 자세 경로는 검증하지 못한다.
- 기동 duration_s는 허용 후보 구간 전체에서 기동과 정착까지 준비 완료되는 보수적 시간으로 해석한다. 별도 정착시간이 필요한 데이터는 upstream에서 포함시키거나 extra_settling_s를 명시해야 한다.
- 1.1.0에는 불가/미평가 전환 플래그가 없다. 그 전환은 비용 행을 제공하지 않는 것으로 표현하고 보수적으로 제외한다. 0 비용은 **실제 제공한** 0 비용 행에만 허용된다. 같은 쌍 중복 행은 시각과 무관하게 거부한다. reference_time_s는 조회·최근접 선택·보간에 쓰지 않는다.
- 창별 각도·태양고도와 max_tracking_s 입력을 신뢰하며 토크/운동량을 재계산하지 않는다. 해당 하드웨어 모델과 실제 자세·발전 결합은 별도 검증 대상이다.

## 데이터와 검증 도구

`scripts/generate_synthetic.py`가 별도 synthetic/에 고정 시드 사례·사건 스냅샷을 생성한다. `_interface.validation`의 canonical_hash/file_hash/contract_hash를 사용해 파일 바이트, mission 정규화 JSON, 계약+전체 schema 해시를 계산한다. 기존 examples는 보존했다.

`src/audit.py`는 스케줄러를 import하지 않는 독립 검사기다. 창 포함·위성 중복·추적·요청 시간·기동/정착·에너지·구름·사건 제외·우선순위 계산을 다시 검사한다. `tests/test_model.py`의 별도 순열 oracle로 여러 작은 무작위 사례의 exact 보상을 대조한다. `scripts/compare.py`는 동일 입력에서 네 방법의 보상·긴급 확인 충족·제약 위반·조건부 합성 관측 수·지연을 비교하고 JSON/CSV/SVG를 저장한다. 실제 성공 관측 수는 알 수 없어 null이며 합성 조건부 수와 구별한다. 실측 결과와 사용 명령은 VALIDATION_RESULTS.md에 기록한다.

Notion 두 페이지는 2026-11-12에 연결 도구로 읽었고 접근 제한은 없었다. 참고문헌의 활용 위치는 위에 기록했다. 최초 구현에서는 Notion을 읽기만 했으며, 후속 피드백 수용 요청에 따라 스케줄링 상세와 관련 세부 계획·상태 문단을 갱신한다. 공통 계약·실행기는 수정하지 않는다. 규격 개선 제안은 INTEGRATION_REQUESTS.md에만 기록한다.
