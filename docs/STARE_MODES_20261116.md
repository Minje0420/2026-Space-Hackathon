# 정밀 40 s / 점검 1 s 촬영 모드 (2026-11-16 오후 팀 결정)

수환 님 40 s 변경(`adcs/docs/STARE_40S_20261116.md`) 위에 팀 결정을 반영했다.

| 모드 | 응시 | 사진 | 대상 | 목적 |
|---|---|---|---|---|
| 정밀 (quantification) | 40 s | 0·15·30 s 3장 + 여유 10 s | 지금 새는 곳, 수리 후 확인 대기 | 풍속 → 배출량(kg/h), 감소 확인 |
| 점검 (inspection) | 1 s | 1장 | 그 외 주요 매립지 | 메탄 농도(누출 유무)만 |

점검 1 s의 근거: 사진 한 장이면 되고, 노출 중 흔들림 0.2화소 기준을 지키려면 노출이 약 0.07~0.4 s 이하여야 하므로(`adcs/docs/METHANE_HANDOFF_500KM.md` 4-2) 한 장의 노출·읽기는 1 s 안에 들어간다고 보았다(분광기 노출 시간은 아직 미정). 응시 전 정착 2 s는 따로 있다. **1 s는 가정값**이라 카메라 노출 시간이 정해지면 `adcs/src/priority.py`의 `INSPECT_STARE_S`와 `scheduling/config/model_parameters.json`의 `mode_durations_s.inspection`만 바꾸면 된다.

**우선순위**: 정밀 대상 점수 합이 큰 계획을 먼저 고르고, 같으면 점검 대상 점수 합, 그다음 가장 빠듯한 여유, 총 회전각 순. 정밀 대상은 들어갈 수만 있으면(구름·자세·전력·관측창 조건 통과) 반드시 들어가고, 찍는 순서는 자유다(계획기가 순서를 바꿔 가며 찾음).

**지금 새는 곳 판정**: 그 시설의 마지막 관측(어느 위성이든)이 검출이고 730일 이내. 매립지 메탄은 보통 수개월~수년 지속된다는 관측(Cusworth et al. 2024)을 근거로 2년을 잡았다. 1년으로 하면 2025년 위성 검출(약 12~16개월 전)이 있는 부산·광주·수도권이 모두 점검으로 내려간다. 우리 위성이 깨끗하게 보면 다음부터 점검 1 s, 수리 통보가 오면 정밀 40 s.

20곳 기준 처음 상태: 정밀 3곳(부산, 광주, 수도권), 점검 17곳.

## 파트별 위치

| 파트 | 파일 | 내용 |
|---|---|---|
| 자세제어(위성 탑재) | `adcs/src/priority.py` | `Landfill.mode`, 업링크에 `mode`·`stare_s`·`frame_interval_s`·`frames`, 정밀이 목록 앞 |
| | `adcs/src/onboard.py` | 표적별 응시 시간·사진 장수, 배터리를 응시 시간만큼 계산, 정밀 우선 비교 |
| | `adcs/src/sequence.py` | 표적별 사진 시각: 정밀 15 s 간격 3장, 점검 응시 시작 1장. `frames`가 없는 예전 업링크는 그대로 3장 |
| 스케줄링(지상) | `scheduling/src/priority.py` | `observation_mode` (같은 규칙), 설정 `active_leak_days` 730 |
| | `scheduling/src/model.py`, `src/audit.py` | `mode_policy: "status"`(시설 상태로 40/1 s), `priority_tiers: true`(정밀 우선). 감사도 같은 규칙으로 확인 |
| | `scheduling/config/model_parameters.json` | 위 두 설정, `mode_durations_s` 점검 1·정밀 40 |
| | `scheduling/scripts/landfill_targets.py` | 순위표에 모드·응시 시간 표시, 정밀이 앞 |
| 전력 | `power/src/segments.py`, `config/segment_profile_20261116.json` | 통과 하나 = 정밀 40 s + 점검 1 s × 3곳(가정). 촬영 구간 평균 4.2 → 3.7 W |
| | `power/config/model_parameters.json` | 그대로: 탑재체 20 W × 일정표의 실제 응시 시간이라 40/1 s가 자동 반영 |

구간표 ④ "점검 촬영 10 s"(`inspection_s`)는 김경은 전력 구간 원문(2026-11-15) 재현용이라 그대로 두었다. 운용 계산은 `onboard_pass_stares_s`를 쓴다.

## 결과 (이 환경)

- 하루 최저 SOC: β 0° 79.9%, 20° 80.2%, 54.4° 83.1%, 63.4° 86.1%, 부족 0. 최저점은 밤 그림자가 정하므로 점검을 1 s로 줄여도 거의 같다(하루 소비가 1 Wh 미만 줄어듦)
- 시험: scheduling 180개, power 100개, adcs 실행 가능한 시험 모두 통과

## 관측창과 40 s

관측창 = 한 통과에서 표적이 기울임 ±30° 안에 있고 해 높이 30° 이상인 시간. 500 km에서 표적 하나당 약 58~87 s다(90일 계산 평균 71 s, `docs/NOTION_FEEDBACK_UPDATES.json`). 앞 표적에서 전환(약 20 s)과 정착(2 s)을 하고 나면 남은 창이 40 s보다 짧을 수 있고, 그때 정밀 표적은 이번 통과에서 못 찍는다.

**팀 결정(2026-11-16, 김경은): (가) 정밀은 40 s가 다 들어갈 때만 찍는다.** 40 s가 안 들어가면 그 통과에서는 건너뛰고(1 s 점검으로 바꿔 찍지 않음) 다음 통과에서 다시 본다. 배출량(kg/h)은 사진 3장·풍속이 있어야 구할 수 있어서, 농도만 보는 1 s로 대신하지 않는다. 코드는 이미 이렇게 동작한다(`adcs/src/onboard.py` `plan_pass`가 정밀 표적의 `stare_options`를 [40]으로 고정).

## 남은 일

- 매립지 20곳 7일 운용 시뮬레이션을 두 모드로 다시 돌리기 (궤도 계산 라이브러리가 있는 팀 PC, `adcs` 폴더에서 `python -m scripts.run_landfill_ops --output outputs/landfill_ops_modes`). 통과당 점검 개수(전력 가정 3곳)도 이 결과로 확인
- 전력 넘김 시간표(`power/examples/handoff_20261116`)는 10 s 응시 기준. 새 시간표는 `adcs`에서 `python -m scripts.export_schedule_power`로 다시 뽑아 `power/scripts/handoff_analysis.py --input <새 폴더>`로 확인
