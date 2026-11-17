# 스케줄링 → Basilisk 검증 결과 (2026-11-17, 여수환)

> 주의: 이 결과는 회전 시간 예측 보정(커밋 9561729, adcs/docs/SLEW_TIMING.md) 전 코드로 돌린 것이다. 아래 '첫 표적 +6.2 s', '회전 중 최대 2.27°/s'는 그 커밋에서 고쳐졌으므로, 보정 후 코드로 다시 돌려 비교해야 한다.

코드 기준: `main-part-3,4` `2b13020` (스케줄러 `ab8bbc5` + `validation/basilisk/route_replay.py`, `scripts/run_route_basilisk.py`). 설명·결과 요약: `adcs/docs/ROUTE_BASILISK.md`.
환경: Python 3.13, numpy 2.3.5, astropy 7.1.1, bsk 2.12.2 (Linux). adcs 시험 154개 통과.
궤도: `orbit/run.py --mode model --input ../adcs/examples/landfill20/orbit_request.json` (ephemeris.csv 48 MB라 올리지 않음).
자세제어 설정: `validation/basilisk/cases/proposal_500km/adcs_request.json`을 `outputs/design_500km_proposal/requests/adcs.json`으로 복사해 사용.

| 폴더 | 내용 | 만든 명령 (adcs/에서) |
|---|---|---|
| `scheduling/` | 7일 운용 `summary.json`, 점수 그림, 통과·규칙별 후보 루트 기록 `route_records/<이름>/route_records.{md,json}` | `python -m scripts.run_landfill_ops --output outputs/landfill_ops_modes --record-routes 10` |
| `basilisk/` | 통과별 판정 `route_basilisk_summary.json`, 통과 3 처음 계획 재생 `pass03_original_plan.json`, 0.1 s 시간 기록 `trace_passNN_basilisk.npz` | `python -m scripts.run_route_basilisk --ops outputs/landfill_ops_modes --output outputs/route_basilisk_modes` |
| `figures/` | `fig1_slew_prediction.png` 회전 시간 예측 vs 실제(표적 23개), `fig2_pass3_basilisk.png` 통과 3 시간표·자세 오차·각속도·휠 | 결과 파일로 그림 |

요약: 6번 통과 모두 Basilisk에서 루트 전체 응시(각속도 ≤ 0.83°/s, 기울임 ≤ 28.7°, 휠 ≤ 39%, 별추적기 ≥ 1기). 각 통과 첫 표적은 예측보다 약 6.2 s 늦게 응시를 시작해, 통과 3 처음 계획의 부산(정밀, 여유 1.28 s)을 놓침 → 통과 중 다시 계획.
`route_records`는 계획할 때마다 남겨서 통과당 100개 남짓이다. 첫 번째가 통과 전체 계획.
