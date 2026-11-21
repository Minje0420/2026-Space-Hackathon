# 후보 루트 기록 (발표·검증용, 2026-11-17, 전력·스케줄링: 여수환)

위성 탑재 계획기(`src/onboard.py` `PassOptimizer`)는 조건을 모두 지키는 루트 중에서 비교 기준으로 **하나를 고른다**.
이 기능은 그 과정에서 **다른 루트가 왜 탈락했는지**를 남겨서, 발표에서 "가능한 루트 ○개 중에서 이 기준으로 이걸 골랐다"를 보여주기 위한 것이다.

**실제 운영(위성 탑재 비행 소프트웨어)에서는 이 기능을 뺀다.** 위성은 루트 하나만 고르면 되고, 후보 표는 지상 시뮬레이션에서 보여줄 때만 필요하다.
- 기본값은 꺼져 있다(`record_top=0`). 끄면 예전 코드와 똑같이 동작한다.
- 비행 소프트웨어로 옮길 때는 `record_top` 인자, `PassOptimizer._note_rejected`·`_make_record`, `src/route_records.py`, `run_landfill_ops --record-routes`를 뺀다.
- 기록을 켜면 모든 루트를 끝까지 계산하려고 분기 한정(가지치기)을 끈다. 그래서 더 느리지만(표적 5~6곳이면 수백 개, 1초 안팎), **고르는 루트는 같다**(`tests/test_route_records.py`의 무작위 문제 60개로 확인).

## 탈락하는 두 종류

| 종류 | 뜻 | 기록되는 것 |
|---|---|---|
| ① 조건 위반 | 관측창 시간 부족, 휠 운동량, 별추적기 태양·지구 회피, 배터리 중 하나에 걸림 | 이유별 개수, 이유마다 예시 3개 (예: "부산 → 대구: 관측창 시간 부족") |
| ② 우선순위에서 짐 | 조건은 다 지켰지만 비교에서 짐 | 상위 N개 루트의 비교 키 4개와 **몇 번째 기준에서 졌는지** |

비교 기준(팀 결정 2026-11-17): 1단계 정밀 개수 → 2단계 전체 점수 합 → 3단계 가장 빠듯한 여유 → 4단계 총 회전각.
구름(운량 > 0.5)·배터리(응시 하나도 못 함)·후보 수 제한(최대 12곳)에 걸린 표적은 루트를 만들기 전에 빠지므로 "처음부터 뺀 표적"으로 따로 남긴다.

후보 루트는 **더 붙일 표적이 없는 루트**만 센다. 예를 들어 "부산 → 대구 → 경주"가 가능하면 "부산 → 대구"는 따로 세지 않는다(표적을 더 찍는 쪽이 항상 점수 합이 크거나 같기 때문).

## 켜는 방법

```
python -m scripts.run_landfill_ops --output outputs/landfill_ops_NEW --record-routes 10
```
→ `outputs/landfill_ops_NEW/route_records/<통과 이름>/route_records.md`(발표용 표)와 `route_records.json`(전체 값).
`summary.json`에는 넣지 않는다.

코드에서 직접:
```python
trace, events, final = run_onboard_pass(..., record_top=10)
from src.route_records import write_records
write_records(trace['route_records'], 'outputs/route_demo', names=SHORT)
```

통과 하나에 기록이 여러 개 생긴다. 첫 번째가 **통과 전체 계획**이고, 그 뒤는 표적 하나를 찍을 때마다 남은 표적으로 **다시 계획**한 것이다(실제 회전 시간이 예측과 달라서).

## 기록 내용 (`route_records.json`, 계획 한 번)

| 키 | 내용 |
|---|---|
| `t` | 계획 시각 [s] |
| `candidates` | 이번 계획의 후보 표적 |
| `excluded_targets` | 처음부터 뺀 표적과 이유 (`cloud`, `battery`, `over max_targets`) |
| `chosen` | 고른 루트 |
| `n_feasible_routes` / `n_rejected_routes` | 조건을 지킨 루트 수 / 조건에 걸린 루트 수 |
| `rejected_by_reason` | 이유별 `{count, examples}` |
| `top_routes` | 순위, 루트, `chosen`, 정밀 개수, 점수 합, 최소 여유 [s], 총 회전각 [°], `lost_at_tier`(1~4, 0 = 모든 기준 동률), 표적별 응시 시작·끝·회전각·여유·가치 |

## 발표용 표 예시 (장난감 문제, `tests/test_route_records.py`)

정밀 부산(1점)을 40 s 찍으면 신속 대구·경주(2점씩)는 관측창이 닫힌다.

| 순위 | 루트 | 결과 | 정밀 개수 | 점수 합 | 최소 여유 [s] | 총 회전각 [°] | 탈락 이유 |
|---|---|---|---|---|---|---|---|
| 1 | 부산(정밀) | 선택 | 1 | 1.0 | 5.0 | 0.0 | — |
| 2 | 대구(신속) → 경주(신속) | 가능 | 0 | 4.0 | 26.67 | 10.0 | 1단계(정밀 개수)에서 짐 |
| 3 | 경주(신속) → 대구(신속) | 가능 | 0 | 4.0 | 26.67 | 15.0 | 1단계(정밀 개수)에서 짐 |

조건에 걸려 버린 루트: 관측창 시간 부족 6개 (예: 부산 → 대구, 부산 → 경주, 대구 → 부산)

## 시험

```
python -m pytest -q tests/test_route_records.py tests/test_stare_modes.py
```
`test_route_records.py` 10개: 기본값 꺼짐, 고른 루트가 1위, 탈락 단계(정밀 개수·점수 합), 조건 위반 이유, 응시 시각, 상위 N개 제한, 구름으로 뺀 표적, 표·파일 출력, 무작위 문제 60개에서 기록을 켜도 같은 루트.
기존 `test_stare_modes.py`의 계획기 시험(정밀 우선, 신속으로 채움, 배터리, 정밀 개수 → 점수 합)도 그대로 통과한다.
