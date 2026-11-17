# 정밀 40 s / 신속 관측 1 s 촬영 모드 (2026-11-16 오후 팀 결정, 11-17 보완)

수환 님 40 s 변경(`adcs/docs/STARE_40S_20261116.md`) 위에 팀 결정을 반영했다. 2026-11-17부터 "점검"을 **"신속 관측"**으로 부른다. 코드 안의 영어 이름은 팀원 코드와 연결돼 있어 `inspection` 그대로 둔다.

| 모드 | 코드 이름 | 응시 | 사진 | 대상 | 목적 |
|---|---|---|---|---|---|
| 정밀 관측 | `quantification` | 40 s | 0·15·30 s 3장 + 여유 10 s | 지금 새는 곳, 수리 후 확인 대기 | 풍속 → 배출량(kg/h), 감소 확인 |
| 신속 관측 | `inspection` | 1 s | 1장 | 그 외 주요 매립지 | 메탄 농도(누출 유무)만 |

응시 시간에는 자세제어 시간이 들어가지 않는다. 표적 하나 = **회전(각도에 따라 약 18~21.5 s, 매번 계산) + 안정 확인 2 s + 응시(40 s 또는 1 s)**. 회전 에너지(휠)와 촬영 에너지(탑재체 20 W × 응시 시간)도 따로 계산한다.

신속 관측 1 s의 근거: 사진 한 장이면 되고, 노출 중 흔들림 0.2화소 기준을 지키려면 노출이 약 0.07~0.4 s 이하여야 하므로(`adcs/docs/METHANE_HANDOFF_500KM.md` 4-2) 한 장의 노출·읽기는 1 s 안에 들어간다고 보았다(분광기 노출 시간은 아직 미정). **1 s는 가정값**이라 노출 시간이 정해지면 `adcs/src/priority.py`의 `INSPECT_STARE_S`와 `scheduling/config/model_parameters.json`의 `mode_durations_s.inspection`만 바꾸면 된다.

## 경로 고르는 순서 (2026-11-17 팀 결정)

1. **정밀 표적 개수**가 많은 경로 (무조건 우선)
2. 같으면 **정밀 + 신속 관측 전체 점수 합**이 큰 경로
3. 같으면 가장 빠듯한 여유(관측창 끝 − 촬영 끝)가 큰 경로
4. 같으면 총 회전각이 작은 경로

예: 정밀 1곳(점수 900)과 정밀 2곳(점수 합 500)이 서로 겹치면 정밀 2곳을 고른다. 정밀 개수가 같으면 신속 관측까지 더한 점수 합으로 비교한다. 정밀 대상은 조건(구름·자세·전력·관측창)을 통과하면 반드시 들어가고, 찍는 순서는 자유다(계획기가 순서를 바꿔 가며 찾음). 지상 스케줄러(`priority_tiers`)도 같은 순서로 1·2번을 비교한다.

**지금 새는 곳 판정**: 그 시설의 마지막 관측(어느 위성이든)이 검출이고 730일 이내. 매립지 메탄은 보통 수개월~수년 지속된다는 관측(Cusworth et al. 2024)을 근거로 2년을 잡았다. 1년으로 하면 2025년 위성 검출(약 12~16개월 전)이 있는 부산·광주·수도권이 모두 신속 관측으로 내려간다. 우리 위성이 깨끗하게 보면 다음부터 신속 관측 1 s, 수리 통보가 오면 정밀 40 s.

20곳 기준 처음 상태: 정밀 3곳(부산, 광주, 수도권), 신속 관측 17곳.

## 임무 흐름

지상: 위험 점수(S = Q×D×P×A) 계산 + 천리안 운량 → 정밀/신속 표적 목록을 위성에 보냄 → 위성: 도착 직전 구름 AI로 운량 재확인 + 전력·자세 조건 확인 → 위 순서로 경로 선택 → 촬영 → 메탄 탐지 결과 송신 → 지상: 점수·모드 갱신 → 반복. 자세제어 시뮬레이션(Basilisk 등)은 이 흐름 밖의 검증 단계다.

## 파트별 위치

| 파트 | 파일 | 내용 |
|---|---|---|
| 자세제어(위성 탑재) | `adcs/src/priority.py` | `Landfill.mode`, 업링크에 `mode`·`stare_s`·`frame_interval_s`·`frames`, 정밀이 목록 앞 |
| | `adcs/src/onboard.py` | 표적별 응시 시간·사진 장수, 배터리를 응시 시간만큼 계산, 비교 순서(정밀 개수 → 전체 점수 합 → 여유 → 회전각) |
| | `adcs/src/sequence.py` | 표적별 사진 시각: 정밀 15 s 간격 3장, 신속 관측 응시 시작 1장. `frames`가 없는 예전 업링크는 그대로 3장 |
| 스케줄링(지상) | `scheduling/src/priority.py` | `observation_mode` (같은 규칙), 설정 `active_leak_days` 730 |
| | `scheduling/src/model.py`, `src/audit.py` | `mode_policy: "status"`(시설 상태로 40/1 s), `priority_tiers: true`(정밀 개수 → 전체 점수 합). 감사도 같은 규칙으로 확인 |
| | `scheduling/config/model_parameters.json` | 위 두 설정, `mode_durations_s` 신속 1·정밀 40 |
| | `scheduling/scripts/landfill_targets.py` | 순위표에 모드·응시 시간 표시, 정밀이 앞 |
| 전력 | `power/src/segments.py`, `config/segment_profile_20261116.json` | 통과 하나 = 정밀 40 s + 신속 1 s × 3곳(가정). 촬영 구간 평균 4.2 → 3.7 W |
| | `power/config/model_parameters.json` | 그대로: 탑재체 20 W × 일정표의 실제 응시 시간이라 40/1 s가 자동 반영 |

구간표 ④ "점검 촬영"(`inspection_s`)은 신속 관측 4곳을 도는 전체 시간이다: 1곳당 전환 21.5 s + 안정 2 s + 촬영 1 s, × 4 = **98 s**(원문 `segment_profile.json`은 105 s). 2026-11-17 전에는 응시 10 s 하나만 들어가 있어서, 휠 전환 에너지 4번이 10 s에 몰려 ④의 부하가 66.8 W(데이터시트 휠 에너지 민감도에서는 527.6 W)로 지나치게 크게 나왔다. 하루 에너지·최저 SOC 계산은 `onboard_pass_stares_s`를 쓰므로 바뀌지 않는다.

## 결과 (이 환경)

- 하루 최저 SOC: β 0° 79.9%, 20° 80.2%, 54.4° 83.1%, 63.4° 86.1%, 부족 0. 최저점은 밤 그림자가 정하므로 신속 관측을 1 s로 줄여도 거의 같다(하루 소비가 1 Wh 미만 줄어듦)
- 시험: scheduling 182개, power 100개, adcs 실행 가능한 시험 41개 통과. 정밀 개수 우선·전체 점수 합 비교는 새 시험 4개(위성 2, 지상 2)로 확인했고, 예전 규칙(정밀 점수 합 우선)으로 되돌리면 지상 시험 2개가 실패하는 것도 확인함

## 관측창과 40 s

관측창 = 한 통과에서 표적이 기울임 ±30° 안에 있고 해 높이 30° 이상인 시간. 500 km에서 표적 하나당 약 58~87 s다(90일 계산 평균 71 s, `docs/NOTION_FEEDBACK_UPDATES.json`). 앞 표적에서 전환(약 20 s)과 정착(2 s)을 하고 나면 남은 창이 40 s보다 짧을 수 있고, 그때 정밀 표적은 이번 통과에서 못 찍는다.

**팀 결정(2026-11-16, 김경은): (가) 정밀은 40 s가 다 들어갈 때만 찍는다.** 40 s가 안 들어가면 그 통과에서는 건너뛰고(1 s 신속 관측으로 바꿔 찍지 않음) 다음 통과에서 다시 본다. 배출량(kg/h)은 사진 3장·풍속이 있어야 구할 수 있어서, 농도만 보는 1 s로 대신하지 않는다. 코드는 이미 이렇게 동작한다(`adcs/src/onboard.py` `plan_pass`가 정밀 표적의 `stare_options`를 [40]으로 고정).

## 남은 일

- 매립지 20곳 7일 운용 시뮬레이션을 두 모드로 다시 돌리기 (궤도 계산 라이브러리와 궤도 결과 폴더가 있는 팀 PC, `adcs` 폴더에서 `python -m scripts.run_landfill_ops --output outputs/landfill_ops_modes`). 통과당 신속 관측 개수(전력 가정 3곳)도 이 결과로 확인
- 전력 넘김 시간표(`power/examples/handoff_20261116`)는 10 s 응시 기준. 새 시간표는 `adcs`에서 `python -m scripts.export_schedule_power`로 다시 뽑아 `power/scripts/handoff_analysis.py --input <새 폴더>`로 확인

## 2026-11-17 추가: 회전 속도 2.5°/s, 전력은 실제 루트로

- **최대 회전 속도(팀 결정, 김경은):** 표적 따라가기 + 회전을 합친 몸체 전체 각속도를 2.5°/s로 제한(`adcs/src/onboard.py` `MAX_SLEW_RATE_DEG_S = 2.5`, `RATE_LIMIT_TOTAL = True`, Basilisk 루트 재생 `route_replay.py`도 같은 규칙). 예전 2°/s는 회전분만 막아 실제 최대가 2.27~2.45°/s였다. 근거: `adcs/docs/SLEW_TIMING.md`(하루치 한국 통과: 최대 2.43°/s, 촬영 수 18/8/4로 그대로, 예측보다 늦게 도착하는 경우 없음).
- **전력 = 실제 루트:** `power/config/segment_profile_20261116.json`의 `events.onboard_pass_routes`에 위성 탑재 계획기가 실제로 고른 6개 루트(정밀 2곳, 정밀 1 + 신속 5곳 등, `adcs/docs/ROUTE_BASILISK.md`)를 넣었다. 하루 최악 계산은 에너지가 가장 큰 루트(정밀 2곳 = 80 s, 0.48 Wh)를 쓴다. 예전 가정(정밀 1 + 신속 3 = 0.32 Wh)보다 하루 0.17 Wh 많고, 최저 SOC(β 0° 79.9%)는 그대로(밤 그림자가 정함).
- 새 운용 결과로 바꾸기: `power` 폴더에서 `python scripts/segment_analysis.py --output outputs/segments_routes --config config/segment_profile_20261116.json --routes ../adcs/outputs/landfill_ops_modes/summary.json` → `summary.md` 끝에 루트별 표.
