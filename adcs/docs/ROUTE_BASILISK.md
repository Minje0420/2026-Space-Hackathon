# 스케줄러가 고른 루트를 Basilisk에서 실행 (검증 2단계, 2026-11-17, 여수환)

1단계(스케줄링, `scripts/run_landfill_ops.py`)가 통과마다 고른 표적 순서를 **Basilisk 2.12.2**의 강체·반작용 휠 모델(`Spacecraft` + `ReactionWheelStateEffector`, 명제누나 `validation/basilisk/plant.py`와 같은 구성)에서 실행해 정말 되는지 확인한다.

- 실행기 `validation/basilisk/route_replay.py`: 넘겨받은 순서대로 회전 → 안정 판정(자세 오차 ≤ 1e-3 rad, 각속도 오차 ≤ 5e-4 rad/s, 2 s 유지) → 응시(정밀 40 s / 신속 1 s) → 다음 표적. 회전 속도 제한(carrot), 관측창 판정, 제어기(쿼터니언 PD) + 영공간 휠 관리는 `run_pass`와 같은 규칙. 위성의 움직임만 Basilisk가 계산한다. `plant='model'`이면 같은 실행기를 우리 모델로 돌린다(대조용).
- 판정 스크립트 `scripts/run_route_basilisk.py`: 통과마다 Basilisk와 우리 모델로 실행하고 아래를 확인한다.

| 확인 | 기준 |
|---|---|
| 루트의 모든 표적 응시 완료 | 전부 |
| 응시 중 각속도 | ≤ 1.1°/s |
| 응시 중 기울임(시선 ↔ 천저) | ≤ 30° |
| 휠 운동량 | ≤ 0.9 × 0.4 N·m·s |
| 별추적기(태양 34°, 지구 가장자리 +20°) | 1기 이상 (통과 전체) |

## 실행

```
pip install bsk==2.12.2            # validation/basilisk/requirements.txt
# run_landfill_ops 준비물 (레포에 없음): 궤도 결과와 자세제어 설정
#   ../outputs/landfill20_orbit_500km_20261116_7d  ← orbit/: python run.py --mode model --input ../adcs/examples/landfill20/orbit_request.json --output ../outputs/landfill20_orbit_500km_20261116_7d
#   ../outputs/design_500km_proposal/requests/adcs.json  ← 없으면 validation/basilisk/cases/proposal_500km/adcs_request.json 복사(같은 500 km 제안 설계)
python -m scripts.run_landfill_ops --output outputs/landfill_ops_modes --record-routes 10     # 1단계, 약 7분
python -m scripts.run_route_basilisk --ops outputs/landfill_ops_modes --output outputs/route_basilisk_modes   # 2단계, 통과당 약 3 s
```
결과: `route_basilisk_summary.json`(통과별 판정, 표적별 응시 시각·여유·최대 각속도·기울임), `trace_passNN_basilisk.npz`(0.1 s 시간 기록).

## 결과 (매립지 20곳, 500 km·경사 40°·위성 3기, 2026-11-16부터 7일, 정밀 40 s / 신속 1 s)

| 통과 | 루트 (스케줄러가 찍은 순서) | Basilisk |
|---|---|---|
| 1 | 수도권(정밀) → 부산(정밀) | 통과 |
| 2 | 수도권(정밀) → 부산(정밀) | 통과 |
| 3 | 영광 → 광주(정밀) → 순천 → 여수 → 창원 → 경주 | 통과 |
| 4 | 수도권(정밀) → 청주 → 대전 → 대구 → 울산 → 포항 | 통과 |
| 5 | 영광 → 목포 → 전주 → 순천 → 부산(정밀) | 통과 |
| 6 | 제주 → 부산(정밀) | 통과 |

- 6번 모두 루트 전체를 응시. 응시 중 각속도 최대 0.83°/s, 기울임 최대 28.7°, 휠 최대 39%, 별추적기 항상 1기 이상.
- Basilisk와 우리 모델의 응시 시작 시각 차 0.0 s(0.1 s 단위).
- 회전 중 각속도가 최대 2.27°/s로 계획 한계 2°/s를 조금 넘음(별추적기 추적 한계 3°/s 안). 회전 중 휠 토크 포화가 통과당 1.8~4.6 s 있음.

## 발견: 첫 표적의 회전 시간 예측이 낙관적

계획기(`PassOptimizer`)의 응시 시작 예측 `max(지금 + 8 s + 각도/1.5°/s, 관측창 시작)`과 실제를 비교하면(표적 23개)
- 통과 중 다음 표적: 실제가 1~7 s **빠름** (보수적, 의도대로)
- 각 통과의 **첫 표적: 항상 약 +6.2 s 늦음.** 관측창 시작에 걸리는 경우, 창이 열린 뒤 움직이는 표적을 잡고 2 s 안정을 확인하는 시간이 예측에 없음.

영향: 통과 3의 첫 계획 "영광 → 광주(정밀) → 부산(정밀)"은 부산 여유가 1.28 s였다. 영광이 6.2 s 늦어져 부산 40 s가 창에 안 들어갔고, 위성이 통과 중 다시 계획해 신속 4곳으로 채웠다. 처음 계획을 그대로 Basilisk에 넣어도 부산은 `missed (window cannot hold the stare after slew)`.
개선안(미적용): 예측 응시 시작이 관측창 시작에 걸리면 +6~7 s(획득 + 2 s 안정)를 더한다.

## 한계
`plant.py`와 같음: 외란 토크·중력 경사 없음, 자세를 완벽히 앎, 휠 마찰·불평형 없음. 휠 회전자 관성 1e-4(자세 결과와 무관, 전력만 영향). 외란·추정 오차를 넣은 몬테카를로는 아직.
