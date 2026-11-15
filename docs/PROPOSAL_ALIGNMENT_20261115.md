# 제안서 기준 정렬: 스케줄링·전력계 (2026-11-15)

기준 문서는 `부문3_궤도이탈_아이디어제안서.pdf`(17~19쪽, 표 4·10·11·12)다. 제안서에 있지만 코드에 없던 기능을 넣고, 제안서와 다르게 동작하던 부분을 제안서대로 바꿨다. 모든 새 기능은 **설정으로 켜는 방식**이라 기존 예제·fixture·테스트 결과는 바뀌지 않는다.

## 1. 궤도와 응시 각속도

| 항목 | 제안서 | 바꾸기 전 코드 | 바꾼 뒤 |
|---|---|---|---|
| 고도·궤도면 | 500 km, 경사 40°, RAAN 0/120/240° | 공용 설정은 제안서와 같음. 관측 검증 도구(`tools/run_qualified_observations.py`)의 기본값만 650 km·105초 | 도구 기본값을 500 km·80초로 변경 |
| 응시 각속도 | 필요 각속도 최대 약 0.8°/s (지상속도 ÷ 고도) | 0.8°/s를 위성의 **최대 능력**으로 쓰고 여유계수 1.15를 곱해 검사 → 500 km 응시 일정 0건 | 실제 필요값 0.83°/s(×1.15 = 0.956°/s). 부품 요구 스펙에 따라 위성 상한을 **1.1°/s**로 선언. 여유계수 1.15는 유지 |

- `config/mission_proposal_500km.json`: 공용 `config/mission.json`과 같고 `stare_peak_rate_target_deg_s`만 1.1이다. 공용 파일은 다른 분야 예제와 해시로 묶여 있어 직접 바꾸지 않았다. 팀 합의 후 공용 파일에 반영한다.
- 1.1°/s에 필요한 휠 각운동량: 3 kg·m² × 0.0192 rad/s ≈ 0.058 N·m·s. RW-0.06(최대 0.18 N·m·s) 범위 안이다. 자세한 내용은 `docs/COMPONENT_SPEC_20261115.md`.
- 500 km에서 30° 이내로 연속 응시 가능한 시간은 한 번 통과에 최대 약 88초, 80초 이상은 약 39%의 통과뿐이다. 그래서 80초가 안 되는 통과는 스케줄러가 자동으로 점검(5초) 모드로 바꾼다(아래 2절).

## 2. 스케줄링 (`scheduling/`)

설정 파일: `scheduling/config/model_parameters.json` (통합 실행기 model 모드가 자동으로 읽음)

| 제안서 내용 (17~18쪽) | 구현 위치 | 설정 키 |
|---|---|---|
| 우선순위가 높고 자세 전환이 짧은 표적부터 촬영 | `src/model.py` `_priority_slew` | `"algorithm": "priority_slew"`, `decision_horizon_s`(현재 통과로 보는 시간, 기본 120초) |
| 누출 의심 표적은 정량 모드(약 80초), 그 외는 점검(약 5초) | `src/model.py` `_auto_mode` | `"mode_policy": "auto"`, `mode_durations_s`, 시설별 `facility_priorities.<시설>.leak_suspected: true` |
| 배터리가 부족한 날은 정량을 줄이고 점검 위주 | `_auto_mode` | `low_energy_threshold_wh` (가용 Wh가 이보다 적으면 정량 → 점검) |
| 천리안위성 2A호 구름 자료로 사전 제거 | `src/cloud_inputs.py`, `scripts/apply_cloud_grid.py` | `pre_pass_cloud_fraction` |
| 가시광 카메라로 다음 표적 구름 미리 확인 | `_candidate` | `lookahead_cloud_fraction`, `lookahead_max_cloud_fraction` |
| 휠이 빠르게 돌면 큰 회전이 필요한 표적 제외 | `_wheel_margin` | `wheel_momentum_limit_nms`, `wheel_initial_momentum_nms` |
| 별추적기가 태양에 가까워지는 경로 제외 | `_candidate`, `extend` | `star_tracker_blocked_windows`, `star_tracker_blocked_transitions` (ADCS가 판정한 목록) |

- 독립 감사(`src/audit.py`)도 자동 모드·새 구름 값·별추적기 차단을 이해하도록 함께 고쳤다.
- 기존 방식(빔 탐색 `transition_aware`)은 그대로 남아 있어 `"algorithm"`만 바꾸면 비교할 수 있다.

### 천리안 구름 자료 넣는 법

천리안위성 2A호 공식 구름 산출물은 NetCDF 형식이다. 지상국에서 아래 4개 열의 CSV로 뽑은 뒤 스크립트로 요청 파일에 넣는다.

```
time_s,latitude_deg,longitude_deg,cloud_fraction
3000,36.00,127.00,0.20
```

```
cd scheduling
python scripts/apply_cloud_grid.py --request <요청.json> --windows <observation_windows.csv> --grid <구름.csv> --target pre_pass --output <새 요청.json>
```

창 시작 전 1시간 이내의 가장 최근 자료 중 시설에서 10 km 이내의 가장 가까운 격자를 쓴다(`--max-age-s`, `--max-distance-km`로 조정).

## 3. 전력계 (`power/`)

| 제안서 내용 (19·24쪽) | 구현 위치 | 결과 |
|---|---|---|
| 응시 중 태양전지판이 태양을 못 향함 | `src/model.py` `pointing_incidence`, 설정 `pointing_power_loss_model: "zenith_fixed_panel"` (부품 스펙 이후 기본 설정은 `single_axis_yaw_frozen_stare`로 바뀜) | 촬영·기동 구간에 천정 방향 패널 입사각을 적용. 표 11 가동률(촬영 15%)을 낮 시간에 배치하면 하루 발전 1079.9 → 1056.7 Wh(약 23 Wh, 2%) 감소, 여전히 가능 판정 |
| MPPT 제어기 | `src/mppt.py`, `scripts/mppt_demo.py` | 단일 다이오드 태양전지 모델 + P&O 제어. 예시 궤도에서 실제 최대전력점의 99.9% 추적. 고정 전압 운전 대비 손실 약 43%를 막음(가정 셀 값 기준) |
| 베타각 ±63° 계절 변화, 최악 조건 기준 패널 면적 | `src/season.py`, `scripts/season_analysis.py` | 500 km·40°·RAAN 0/120/240°에서 베타각 약 ±62~63°(제안서와 일치), 최대 그늘 비율 약 37.8% |
| 저발전 시기 정량 모드 축소 | 스케줄링 `low_energy_threshold_wh` | 위 2절 |

- 공통 정책 라벨(`attitude_power_coupling: not_modelled`)은 계약(contract) 스키마로 고정되어 있어 바꾸면 모든 분야의 해시가 바뀐다. 그래서 라벨은 두고 추가 설정 `pointing_power_loss_model`로 손실을 반영했다. 손실을 켜면 전력 판정 note에 그 사실이 함께 기록된다. 팀 합의로 계약 버전을 올릴 때 라벨도 바꾸는 것을 권한다.

## 4. 제안서 쪽을 고쳐야 하는 수치 (코드로 맞출 수 없음)

| 제안서 문구 | 계산 결과 | 권장 수정 |
|---|---|---|
| 그늘 구간은 최대 궤도의 약 1/3 | 500 km에서 최대 약 37.8% | "약 38%" |
| 2배 여유 기준 일조 시 70~80 W 필요 | 그늘 37.8%로 같은 규칙을 적용하면 약 87.5 W 필요(패널 약 0.29 m²). 현재 가정 패널은 약 73 W | "약 90 W" 또는 여유계수를 1.7로 명시 |
| 응시 시간(정량 모드) 약 80초 | 80초는 거의 바로 위를 지날 때만 가능(통과의 약 39%) | "최대 약 80초(바로 위 통과), 짧은 통과는 점검 모드" |
| 응시 각속도 최대 약 0.8°/s | 필요값은 0.83°/s | "필요 0.83°/s, 설계 상한 1.1°/s" |

## 5. 실행과 테스트

```
cd scheduling
python -m unittest discover -s tests -v
cd ..\power
python -m unittest discover -s tests -v
python scripts\season_analysis.py --output outputs\season_500km
python scripts\mppt_demo.py
cd ..
python -m unittest tests.test_scheduling_configuration tests.test_power_configuration tests.test_power_policy
```

이 변경을 만든 환경(Linux, Python 3.13)에서의 결과:

- scheduling: 기존 133개 + 새 13개 모두 통과(외부 OR-Tools 4개는 원래대로 skip)
- power: 기존 61개 + 새 8개 모두 통과
- 루트: 새 설정 테스트 2개 통과. `tests/test_interfaces.py`의 실패 목록은 변경 전과 정확히 같음(이 환경에 궤도 계산용 `erfa`/`astropy`가 없어 orbit·adcs 실행이 필요한 테스트만 실패)

## 6. 남은 한계

- 궤도·자세(orbit/adcs) 코드는 이 환경에서 실행하지 못했다. 500 km·1.1°/s 설정으로 관측창·추적 능력을 다시 계산하는 일은 팀 PC에서 해야 한다.
- 별추적기 태양 회피는 ADCS가 판정한 차단 목록을 받아 쓰는 구조다. 회전 경로와 태양 방향의 기하 계산은 ADCS 쪽 후속 과제다.
- 탑재 컴퓨터에서의 실행 시간, 통과 중 실시간 재계획 루프, 실제 천리안 NetCDF 판독, 패널·배터리의 전압·전류·온도는 아직 다루지 않는다.
- MPPT 셀 값, 저전력 기준 15 Wh는 개념설계 가정값이다. 휠 한계는 RW-0.06 데이터시트 값으로 바꿨다(`docs/COMPONENT_SPEC_20261115.md`).
