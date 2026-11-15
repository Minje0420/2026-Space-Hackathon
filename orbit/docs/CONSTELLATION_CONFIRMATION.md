# 동결 후보 선택과 2024·SSO·민감도 확인

`constellation_finalists.py`, `constellation_confirm.py`,
`constellation_cache_import.py`는 새 보충 모듈이다. 실행 중인 search controller,
보호된 전파·관측·guard·score 구현과 과거 결과는 수정하지 않는다.
현재 준비 시험은 합성 데이터만 사용한다. 실제 후보 선택과 2024 실행은 별도다.

## 선택과 실행 순서

1. 순차 search가 최소 25회·전체 starter coverage·8회 연속 무개선 규칙으로 끝난다.
2. 2025 자료만 읽어 최대 세 잠정 후보를 선택한다.
3. `FINALISTS_FROZEN_2025.json`과 실제 SHA를 불변 기록으로 만든다.
4. 그 이후에만 2024 결과를 계산하거나 읽는다. 2024 결과로 후보를 교체하거나 조정하지 않는다.

```text
python -B tools/constellation_confirm.py --root <새 ROOT> --freeze-finalists
python -B tools/constellation_confirm.py --root <새 ROOT> --plan-only
python -B tools/constellation_confirm.py --root <새 ROOT> --previous-root <이전 ROOT> --workers 48 --chunk-size 6 --output <새 ROOT>/stage4_confirmation_v1
```

생산 실행은 ROOT가 검토한 뒤 시작한다. `--plan-only`는 not_run이다. 후보 동결이
없으면 confirmation은 처음부터 거부한다. 기존 controller와 동일한 PID/시작시각
lock을 써서 실제 search와 동시에 상태·cache를 변경하지 않는다.

## 선택 기준

기존 `FINALIST_SELECTION_METHOD.json`의 SHA는 `3bf979c4…`다. 합의한 계산식은
`SELECTOR_METHOD_IMPLEMENTATION.json`, SHA `6b053f1b…`에 별도 고정했다.

- 겨울: 1·11·12월 pass·point의 여섯 retention ratio 각각에서 명목/30위상 중앙값의 작은 값을 취한 뒤 평균. 1보다 커야 한다.
- SSO: 명목 연간 point/pass 배수 중 작은 값. 원안의 같은 최솟값보다 커야 한다.
- latency/strict pass: 명목과 30위상 중앙값의 세 개선비, 총 여섯 값의 최솟값. median·p90 latency는 원안/후보, 50% pass는 후보/원안이다. 1보다 커야 한다.
- fallback: 같은 component가 두 scope 모두 strict 개선한 개수. latency는 0.01초를 넘어야 한다. 미확정 위상 T2는 제외한다.

세 primary slot을 먼저 서로 다른 후보로 채우고 빈 slot만 fallback으로 채운다.
동점은 점수, Class A, lexical case_id 순이다. 현재 nondominated archive의 A/B만
대상이며 명목·median-value30·matched ratio/difference30 guard가 모두 passed여야
한다. C, pending, 기각 설계는 대체 후보로 사용하지 않는다. 적격 후보가 없으면
원안만 확인한다. 0 분모나 미확정 수치로 무한한 개선을 만들지 않는다.

동결 기록에는 전체 적격 pool, 선택 ID/역할/정확한 spec/실제 명목·중앙 측정,
30위상 raw 연결, guard와 비교 입력 SHA를 남긴다. 원안 v1 marker와 frozen
reference JSON은 그대로 둔다. 새 all-site 확인은 v2의 새 case_id로 수행한다.

모든 grid의 첫 KST 9시간은 `PREFIX_PROOF_LINEAGE_V1.json`이 연결하는 새
연도별 260-site observer proof로 다시 확인한다. proof의 실제 year/epoch/UTC
구간, frozen site 파일 SHA와 요청 시설 전체 ID, finite 태양고도 상한<30을
강제한다. legacy FIRST_KST 파일과 그 SHA는 바꾸지 않는다. year/epoch가
없고 scope가 모호한 과거 파일에서 수치의 역사적 연도를 추정하지 않는다.
각 확인 결과는 새 proof·legacy·primary Stage1·lineage의 실제 SHA를 함께
명시한다. 이 보충은 궤도 전파나 2024 후보 성능 조회가 아닌 observer-only
시간·지리 범위 증명이며 기존 window·조건·epoch를 바꾸지 않는다.

## 확인 범위

원안과 최대 세 선택 후보에 대해 다음을 계산한다.

- 2025와 2024 명목: 새 case_id와 모든 네 shifted grid/N8의 실제 접근창·지표.
- 2025의 30위상: 이미 완성되어 동결된 search/reference raw와 계보를 명시 재사용. 새 전파로 표시하지 않는다.
- 2024의 30위상: 같은 30 offset, 실제 leap-year 366일과 445일 source horizon. 같은 연도의 원안과 보존 guard 대조.
- 같은 고도·위성 수·힘 모형의 네 SSO 변형, 각 30 offset. SSO의 LTAN과 단일면 명목 0/120/240 위상을 보존한다.
- 2025의 경사각 ±0.25도, 고도 ±10 km, 면 간격 ±5도의 여섯 명목 민감도. 새 설계나 search 회차로 세지 않는다.

면 간격은 `[n0,n1+d,n2+2d]`로 적용한다. 앞 두 gap은 d만큼, closing gap은
-2d만큼 바뀐다. 실제 노드와 전후 circular gap을 남긴다. A/B 범위를 벗어나면
`historical_reference_outside_search`와 diagnostic_reference로 표시하고 채택하지 않는다.
여섯 민감도의 30위상 factorial 조합은 실행하지 않는다고 명시한다.

SSO 분모는 각 phase와 metric마다 네 실제 결과 중 가장 큰 값이다. raw 네
분모와 승자, 고정 명목 승자 시리즈, numerator/denominator count, ratio·percent,
paired ratio의 최소/중앙/최대와 count 중앙값끼리의 비율을 따로 보존한다.
nominal 분모를 phase30 분모 대신 사용하지 않는다. SSO denominator의 전체
kinematic quality는 생략하며 독립 관측 기하나 하드웨어 인증으로 표현하지 않는다.

모든 site raw는 기존 case engine의 요청·window·daily·pass·summary 파일에 있다.
확인 보고서는 `stage4_confirmation_v1`의 설계·연도별 JSON, SSO30 CSV,
`SENSITIVITY_2025.json`, SUMMARY와 artifact manifest에 기록한다. 실제 서버 절대
경로는 실행 provenance이며, 비교 raw 파일과 요청은 새 ROOT의 case/request 구조에 보존한다.

## Cache와 계보

한 번에 1~8개 case, 기본 6개를 처리한다. 모든 pool이 닫힌 경계에서 새 배열
예약을 포함한 35/25 GiB 정책을 적용한다. 원안/최종 명목과 해당 SSO 명목,
현재 active 배열을 보호한다. 이전 ROOT와 원본은 읽기만 한다.

완료 search의 `SEARCH_CACHE_REGISTRY.json` SHA도 후보 동결 입력에 포함한다.
같은 owner인 constellation_search, completed 증거, 요청의 실제 physical key,
현재 metadata·배열 SHA 또는 완성된 eviction archive를 전수 확인한 뒤 private
registry에 명시 import한다. 원 registry는 변경하지 않는다. 원본 바이트 사본,
IMPORT receipt, 옛 metadata 세대와 재생성 명령을 보존한다. archived 상태는
현재 배열을 재검증했다고 표현하지 않는다. ownership을 임의로 바꾸지 않는다.

재시작 시 source·선택·정의·기존 request/output SHA가 바뀌면 중단한다.
`STOP_REQUESTED`는 chunk 경계에서 확인한다. 실패는 not_completed attempt이며
search 회차나 무개선 streak를 늘리지 않는다.

## 결과의 의미

보존 guard 통과와 목표 달성은 따로 기록한다. 2024의 선택 이득이 사라지거나
민감도 범위에서 guard/이득이 무너지면 downgrade를 권고하며 재선택하지 않는다.
수명·유지비·full-force·독립 기하·구름과 전체 임무 결론은 별도 stage와 결합해야 한다.

30위상은 동결된 유한 paired 표본이다. 초기 위상 세 개가 iid uniform이면 고정
offset을 modulo 360으로 더해도 모집단 분포는 같다. 순수 위상 변경의 명목 또는
30표본 중앙 개선을 일반적인 무작위 위상 성능 보장으로 부르지 않는다. 각
component의 30개 gain/loss/tie/미확정 수와 최악값을 제공한다. RAAN ±2도 유지비는
u/along-track 위상 유지비를 계산한 것이 아니다. 실제 기상·촬영·검출·ADCS 하드웨어
성공은 이 확인으로 인증되지 않는다.
