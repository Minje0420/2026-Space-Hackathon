# 부품 요구 스펙 반영: 스케줄링·전력계 (2026-11-15)

기준 문서: "궤도이탈 정밀 위성 부품 요구 스펙 (500 km · 최대 추적 1.1°/s)". 고도 500 km, 경사 40°, RAAN 0/120/240°, 최대 기울임 ±30°, 해 높이 30° 이상은 그대로다. 바뀐 것은 **추적 각속도 상한 0.8 → 1.1°/s**와 그에 맞춘 부품 값이다.

## 1. 공통

| 파일 | 바뀐 값 |
|---|---|
| `config/mission.json` (2026-11-16 팀 합의로 공용 파일에 반영, 따로 두었던 `mission_proposal_500km.json`은 삭제) | `stare_peak_rate_target_deg_s` **1.1** |
| `tools/run_qualified_observations.py` | `--rate-limit-deg-s` 기본값 1.1 |
| `tools/validate_selected_observations.py` | `--max-rate-limit-deg-s` 기본값 1.1 |

필요값: (7.61 − 0.36) km/s ÷ 500 km = 0.83°/s, 보수계수 1.15 적용 0.956°/s. 상한 1.1°/s(0.0192 rad/s)에서 여유 약 15%.

## 2. 스케줄링 (`scheduling/config/model_parameters.json`)

| 설정 키 | 값 | 근거 | 하는 일 |
|---|---|---|---|
| `tracking_rate_limit_deg_s` | 1.1 | 부품 스펙 | 추적 능력표의 `peak_rate_rad_s × rate_safety_factor`가 상한을 넘는 창은 `tracking_rate_limit`로 제외 |
| `rate_safety_factor` | 1.15 | 레포 ADCS 기준 | 위 검사의 보수계수 |
| `wheel_momentum_limit_nms` | 0.12 (기존 0.05) | RW-0.06: 토크 20 mN·m가 보장되는 운동량이 0.12 N·m·s | 추적 최대 0.058 N·m·s가 통과하도록 올림. 0.05였다면 1.1°/s 추적이 모두 제외됨 |
| `wheel_torque_limit_nm` | 0.020 | RW-0.06 20 mN·m | 기동 추정표의 최대 토크가 이보다 크면 전환 시간을 다시 잡음: t_new = t × √(T_peak / 0.020). 레포 명목 18.2 s·28 mN·m → **21.5 s** |

- 전환 시간을 다시 잡은 경우 결정 이유에 `slew_retimed_for_wheel_torque=18.2->21.5s`가 남는다.
- 독립 감사(`src/audit.py`)도 각속도 상한을 따로 검사한다(`TRACKING_RATE`).
- 21.5 s는 스펙의 "전환 20초 이내"를 넘는다. 휠을 0.2 N·m·s급(100 mN·m)으로 올리면 √(28/100)로 줄어 원래 18.2 s 안에 들어간다. 자세제어 담당이 실제 전환 시간을 다시 계산하면 그 표가 그대로 들어오므로 코드 수정은 필요 없다.

## 3. 전력계 (`power/`)

| 스펙의 전력 과제 | 구현 | 결과 (24시간, 500 km 제안 궤도) |
|---|---|---|
| ① 데이터시트 피크 전력으로 전환 1회 기동 에너지 | `src/adcs_load.py` `slew_energy_wh`, 설정 `maneuver_energy_model` | 레포 명목 0.047 Wh → **약 0.34 Wh**(18.2 s, 28 mN·m, `datasheet_scaled`). 상한(휠 4기 모두 60 W) 1.0~1.4 Wh |
| ② 자세제어 6.3~7.9 W가 8 W를 넘으면 GNSS를 버스로 | `adcs_load_summary` | 7.9 W ≤ 8 W → **그대로 둠**(여유 0.1 W). 예산이 줄면 자동으로 `move_gnss_to_bus` 판정 |
| ③ 1축 구동 + 요 조향, 촬영 중 구동 정지 | 설정 `pointing_power_loss_model: "single_axis_yaw_frozen_stare"` | 촬영 시작 순간 태양을 향하던 패널이 몸체와 함께 돌아감(표적 방향 최소 회전). 머리 위 통과 80 s 응시에서 하루 발전 손실 약 4 Wh(0.4%) |
| 최악 조건 여유 | `scripts/component_spec_check.py` | 그늘 37.8%, 표 11 부하 25 W 기준 여유 **1.62**(기동 레포값) / **1.58**(데이터시트 비례) / **1.46**(데이터시트 상한). 스펙의 1.57과 데이터시트 비례값이 거의 같음 |

`datasheet_scaled` 계산 방법: 휠 피크 60 W(최대 토크·최대 운동량에서의 값)에 (휠당 토크 ÷ 20 mN·m) × (휠 운동량 ÷ 0.18 N·m·s)를 곱한다. 피라미드(경사 54.74°) 4기가 한 축 토크를 나눠 내면 휠당 토크 = T ÷ (4 cos 54.74°). 소비 전력이 대략 토크 × 회전속도에 비례한다는 가정이며, 제조사 전력 곡선을 받으면 그 값으로 바꾼다.

실행:

```
cd power
python scripts/component_spec_check.py --output outputs/component_spec_500km
python -m unittest discover -s tests -v
```

## 4. 출처

- Rocket Lab, RW-0.06 Datasheet v3.0: https://rocketlabusa.com/assets/Uploads/RW-0.06-Datasheet-v3.0.pdf (0.06/0.18 N·m·s, 20 mN·m @0.12 N·m·s, 0.5 W @0.06, 0.9 W @0.12)
- satsearch, Rocket Lab 60 mNms RW-0.06: https://satsearch.co/products/rocketlab-60-mnms-reaction-wheel (피크 전력 60 W @최대 토크)
- 부품 요구 스펙(2026-11-15), 제안서(2026-11-05) 표 10·11

## 5. 한계

- 휠 피크 전력 곡선, 자이로 소비전력은 제조사 확인 전이다(스펙의 확인 항목).
- 검증 시나리오의 표적은 매 통과 머리 위에 놓은 합성 위치다(가장 빠른 회전 = 패널 손실 최악). 실제 관측창은 orbit/adcs를 500 km·1.1°/s로 다시 돌려 받아야 한다.
- 지구 자전각은 ERA 공식만 쓰고 세차·장동은 무시했다(패널 각도 계산에는 영향이 매우 작음).
