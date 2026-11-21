# 순차 가설 제안과 실행 제어

새 `constellation_proposals.py`는 한 번에 새 설계 하나만 제안한다.
`constellation_search.py`가 실제 계산과 판정을 제어한다. 기존 242개 파일과
전파·관측·품질·계약 코드는 수정하지 않는다. 실행은 ROOT 검토 후 별도로 시작한다.

## 준비 상태와 실행

```text
python -B tools/constellation_search.py --root <새 ROOT> --previous-root <이전 ROOT> --workers 48 --dry-run
python -B tools/constellation_search.py --root <새 ROOT> --previous-root <이전 ROOT> --workers 48
```

`--dry-run`은 후보를 계산하지 않으며 항상 `not_completed`이다.
`--max-rounds N`은 호출의 시험 제한이며 이 제한으로 끝나도 `not_completed`이다.
그 제한은 목표 달성이나 동결 종료 규칙의 대체가 아니다.

초기 게이트는 `SEARCH_REFERENCES_NOMINAL.json`의 passed, 네 SSO 분모와 원안,
`SEARCH_REFERENCES_PHASE30.json`의 completed, 실제 30개 측정·위상 계보와
동결 정의 SHA를 요구한다. 미완료 중에는 후보를 실행하지 않고 기다린다.
`STOP_REQUESTED`는 새 ROOT 또는 control에 둘 수 있다. 반복 경계와 초기
대기 중에 확인한다. 실행 중인 pool을 임의 중단하거나 결과를 완료로 위장하지 않는다.

## 제안기의 입력과 실제 범위

`next_proposal(history, frozen_defs)`의 history 행:

```text
case_id
spec: 이전 제안 전체(architecture, perturbation, candidate_class, family 포함)
guard: status와 실제 수치가 있는 checks
targets: constellation_score.target_vector의 components
execution_status: completed 또는 명시된 not_run/queued/running/blocked
year: 2025
```

`API_SAMPLE` 상수와 `control/PROPOSALS_API_SAMPLE.json`은 형식을 설명한다.
그 예제는 계산된 사례나 탐색 회차가 아니다. 단위시험의 합성 history도 실제
실험으로 세지 않는다. 2024 결과를 제안기에 넣으면 거부한다.

Starter는 서로 다른 물리 설계 58개다.

- 경사각: 37~42도, 0.25도 간격의 21값 중 원안 40도 제외 20개.
- 고도: 450~550 km, 10 km 간격의 11값 중 원안 500 km 제외 10개.
- 비균등 면 간격: 6개.
- 공통 노드 회전: 15~105도, 15도 간격 7개.
- 위상 조합: 8개.
- 복합 starter: 4개.
- C 미래 진단: 혼합 경사각, 정오 SSO 한 기 혼합, 네 번째 위성의 3개.

경사각 scan은 500 km·원안 노드·원안 위상, 고도 scan은 40도·원안 노드·원안
위상을 고정한다. 원안 중복과 동일 위성들의 단순 순열인 노드 120/240도 회전은
새 회차로 세지 않는다. 전체 위성 파라미터를 풀어 각도 360도 alias·순열을
제거한 canonical hash로 중복을 막는다. 과학 파라미터를 임의 반올림하지 않는다.

처음 21개는 일곱 family를 세 번씩 교차한다. 고경사각 연속 기각으로 고도나
면 간격 및 C 진단을 시작하지 못하는 문제를 피한다. 이후에는 실제 측정된
보존 guard와 목표 격차를 사용해 아직 실행하지 않은 starter 값 또는 잠정
feasible 부모의 이웃을 고른다. 결과가 없을 때는 그 사실을 가설에 명시한다.
coverage는 실제 측정된 물리 설계만 완료로 표시한다. queued나 의도만 있는
pending 행은 coverage를 채우지 않는다.

Class A는 500 km·40도·같은 경사각의 세 위성/세 면을 유지한다. Class B는
37~42도·450~550 km 범위다. 모든 위성 질량 50 kg, off-nadir 30도, 태양고도
30도, 사이트와 seed는 고정이다. C는 future_only이며 네 위성 사례는
different_count를 명시한다. C를 제안서 설계, 주 개선이나 세 위성 대비 배수로
채택하지 않는다. 후보의 노드·면 간격을 SSO 분모의 LTAN에 적용하지 않는다.

## 실제 회차와 판정

각 가설은 실행 전에 immutable `INTENTION.json`, SEARCH_LOG와 체크포인트에
기록한다. 명목 계산 후 모든 보존 guard 수치로 명확히 기각되면 완료된 과학
회차로 남기며 phase는 not_run이다. guard 증거가 pending이거나 실행·계보·디스크
오류이면 실패 attempt로 남기고 완료 회차와 무개선 streak를 늘리지 않는다.

명목 guard를 통과한 A/B는 동결된 30개 위상 offset을 기존 명목 위상/offset에
더해 같은 원안 offset과 대조한다. 중앙값 보존 guard까지 통과한 A/B만 잠정
기하 Pareto 후보가 된다. 명목 및 median30의 개선 component를 따로 남긴다.
그 어느 주 component가 기존 최고를 넘으면 streak를 초기화한다. 수치 latency
감소는 0.01초를 넘어야 한다. C 진단은 실제 명목 회차로 기록하지만 streak를
초기화하거나 주 Pareto에 들어가지 않는다.

중앙값끼리의 count 비교와 위상별 paired ratio의 중앙값을 구분한다. 생산 전에
`PHASE_GUARD_PAIRING_METHOD.json`/SHA를 추가 동결했고 두 gate를 모두 요구한다.
연간·봄·여름 point와 연간 pass의 paired ratio 중앙값은 0.98 이상, 각 N8은
0.95 이상이다. ≥1/≥2일 수의 paired 차이는 -4일 이상, 60초 접근 비중 차이는
-2 percentage point 이상, 최장 무기회 연속일 차이는 1일 이하여야 한다.
평균 pass 가시시간·raw body rate·고도의 절대 gate는 기존 중앙값 기준을
그대로 쓴다. 0 분모/미확정 pair를 제거하지 않으며 evidence pending으로 둔다. 30개
실제 분자·분모, 비율의 최소/중앙/최대, 원시 peak와 가시 시간의 최악값을
보존한다. T2는 search의 명목 same-altitude 네 SSO 중 최대 분모만 사용한다.
위상 T2는 별도 30 paired SSO 검증 전 null/pending이다. 명목 이득만으로
robust한 위상 이득이라고 주장하지 않는다.

종료는 최소 25회, 연속 8회 무개선, 전체 starter coverage가 모두 충족되어야
한다. 유한 탐색이 끝나도 연속 설계 공간의 불가능성 증명이 아니다. 채택은 항상
비어 있으며 수명/유지비·2024 holdout·Stage4·robust pairedSSO 확인은 pending이다.

## 재시작과 캐시

체크포인트와 결과 파일은 원자적으로 쓴다. PID와 process creation identity,
호스트, token lock으로 중복 실행을 막는다. 유령/다른 호스트 lock은 명확한
오류로 보존하며 자동 삭제하지 않는다. 정의·참조·소스 SHA가 바뀐 재시작은
거부한다. 완료 round의 raw SHA가 일치하면 다시 계산하지 않고 상태 반영을
재생할 수 있다. 다른 기존 case의 이름·해시를 바꿔 새 실행으로 표시하지 않는다.

큰 pool 전에 실제 여유 공간과 예상 새 배열을 검사한다. 예약을 포함한
35 GiB 상한/25 GiB 목표에 맞춰 cache_policy를 호출한다. 원안/SSO의 명목,
현재 같은 고도 SSO 명목, 잠정 Pareto 명목과 현재 active batch를 pin한다.
측정과 원시 guard가 완료된 30위상 배열은 재생성 자료를 보존한 뒤 정리할 수
있다. 이전 ROOT와 원본 캐시는 소유권 주장과 관계없이 절대 삭제하지 않는다.

이전 cache는 metadata의 epoch·위성 ID·기간이 실제 요구된 444일을 충족하고
배열 파일과 SHA도 일치해야만 예약 면제를 받는다. 예전 365일 phase cache가
있다는 이유로 444일 신규 배열 예약을 생략하지 않는다.

재생성된 owned cache는 state SHA가 원래 geometry provenance와 같은지
검사한다. elapsed 등이 달라진 새 metadata SHA는 registry의 현재 세대로
기록하고 이전 세대와 과거 raw marker를 보존한다. state가 다르면 즉시
거부한다. 이미 cache가 정리됐어도 완성된 raw 결과 재사용을 실패시키지 않는다.

재생성 명령은 각 보존 spec에 다음 형태로 기록한다.

```text
python -B tools/constellation_search.py --root <새 ROOT> --previous-root <이전 ROOT> --workers 48 --regenerate-spec <보존 spec.json>
```

이 명령은 캐시 복원만 하며 탐색 회차나 새 관측 성능으로 세지 않는다.
