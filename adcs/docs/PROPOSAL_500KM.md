# 제안서 설계(500 km) 기준 자세제어 재검증 (2026-11-15)

> **게인 재설계 반영:** 아래 3절의 설계 실행, 재검증, Basilisk, MEKF 결과는 제어 게인 ωn = 1.0 rad/s, ζ = 0.7(`GAIN_REDESIGN.md`)로 다시 낸 것이다. 응시 일정(2건, 75.4/77.5 s)과 필요 각속도는 이전과 같다. 표적 전환 비용은 19.7초에서 13.0초로 줄었다.

팀 결정에 따라 궤도를 제안서 값인 **고도 500 km, 경사각 40°, RAAN 0/120/240°**로 되돌렸다. 응시 각속도 목표는 **1.1°/s**로 정했다. 자세제어 결과를 이 기준으로 다시 냈고, 이 문서의 숫자가 최신이다. 650 km v4 결과(`docs/QUALIFIED_OBSERVATIONS.md`, `MEKF_STUDY.md`의 650 km 수치)는 이력으로만 남긴다.

## 1. 판단 기준

| 항목 | 값 |
| --- | --- |
| 응시 각속도 목표 `stare_peak_rate_target_deg_s` | **1.1°/s** (팀 결정, 이전 0.8°/s) |
| 판정 방식 `tracking_rate_criterion` | `mission_target`: 여유 1.15 × 최대 각속도 ≤ 1.1°/s |
| 실제로 통과할 수 있는 최대 각속도 | 1.1 ÷ 1.15 ≈ **0.96°/s** |
| 응시 시간 | 80초. 관측창이 더 짧으면 창 길이를 0.1초 단위로 내림 (`--exposure-mode cap_to_window`) |
| roll | 자유 roll (`parallel_transport`) |

제안서 문장과의 관계는 이렇다.
- 제안서의 "약 0.8°/s"는 **필요한 각속도 예상치**다. 시뮬레이션 결과 0.79~0.83°/s로 맞았다.
- 1.1°/s는 **허용 상한**이다. 여유 1.15를 곱해도 필요 각속도가 이 안에 들어온다.

1.1°/s 상한에서 남는 여유는 이렇다.
- **고도 여유:** 회전 속도는 대략 고도에 반비례한다. 가장 빠른 창(0.83°/s) 기준으로 고도가 약 **435 km**까지 내려가도 통과한다. 0.95°/s 상한이었다면 약 490 km까지만 버틸 수 있었다.
- **하드웨어 여유:** 휠 세트 한계 약 13.6°/s, 별추적기 추적 한계 3°/s보다 충분히 낮다.
- **평가 안 한 것:** 영상 번짐(노출 지터)은 평가하지 않았다.

다른 판정 방식(`hardware_capability`: 0.8°/s는 예상치로만 보고 휠·별추적기 한계로 판정)도 코드에 옵션으로 남겨 두었다. 이번 결과에는 쓰지 않았다.

## 2. 바꾼 코드와 설정

| 파일 | 변경 |
| --- | --- |
| `config/mission.json` | `stare_peak_rate_target_deg_s` 0.8 → **1.1** (공통 미션 기본값, `run_pipeline.py`가 사용) |
| `adcs/src/qualification.py` | `tracking_rate_limit` (판정 기준을 한곳에서 계산), `wheel_rate_capacity_rad_s` (휠 세트 각속도 한계, 방향 600개에 대한 선형계획) 추가 |
| `adcs/src/model.py` | 공유 출력(`tracking_capability`) 판정이 `tracking_rate_limit`를 사용. 진단 정보에 판정 근거 기록 |
| `adcs/validation/basilisk/comparison.py` | Basilisk 판정도 같은 함수 사용 |
| `tools/run_qualified_observations.py` | `--stare-rate-target-deg-s`, `--rate-criterion`, `--star-tracker-max-rate-deg-s`, `--exposure-mode` 추가. 0.8°/s 고정 검사를 설정값 검사로 변경. 기본값은 이전 동작 |
| `tools/validate_selected_observations.py` | 0.8°/s 고정 검사 대신 미션 설정값과 설계 실행값의 일치 확인. 창별 응시 시간 반영 |
| `adcs/scripts/run_mekf_study.py` | `--design`으로 임의 설계 결과에 MEKF 적용 |
| `adcs/tests/test_rate_criterion.py` | 판정 기준 테스트 4개 |
| `adcs/tests/test_external_cases.py` | v4 동결 증거와 소스 일치 검사에서, 이번에 바뀐 두 파일은 동결 기록끼리의 일치만 확인 |

다른 분야의 예제·합성 입력에 들어 있는 0.8°/s(scheduling/synthetic 등)는 각 분야의 고정 시험 입력이라 바꾸지 않았다. 계약 1.1.0과 `_interface/`·`contracts/`는 그대로다. ADCS 테스트 81개, 저장소 공통 테스트 71개, 규격 동기화 검사가 통과했다(Linux, Python 3.12).

## 3. 결과

### 3-1. 전체 설계 실행 (`outputs/design_500km_proposal/`)

궤도 → ADCS → 전력 예산 → 일정 → 전력 재검증을 실제로 실행했다. 조건은 epoch 2025-06-21부터 하루, 합성 표적 2곳, 맑음, 30° 지향 제한, 해 높이 30° 이상이다.

| 관측창 | 창 길이 | 필요 최대 각속도 (자유 roll) | 판정 | 북쪽 고정 roll (비교) |
| --- | --- | --- | --- | --- |
| sat-A 1차 통과(10:52 KST), 표적 1 | 75.5 s | 0.79°/s | ✅ | 1.35°/s ❌ |
| sat-A 1차 통과, 표적 2 | 79.8 s | 0.80°/s | ✅ | 1.28°/s ❌ |
| sat-A 2차 통과(14:11 KST), 표적 1 | 77.5 s | 0.81°/s | ✅ | 1.31°/s ❌ |
| sat-A 2차 통과, 표적 2 | 85.4 s | 0.83°/s | ✅ | 1.13°/s ❌ |

- 자유 roll이면 4개 창 모두 통과한다.
- 한 통과에서 두 표적의 창이 겹치기 때문에, 일정기는 통과당 1건씩 총 **2건**(75.4초, 77.5초, 둘 다 표적 1)을 골랐다.
- 전력 재검증 결과는 `feasible=true`, 위반 0이다.
- 이 날 sat-B와 sat-C는 낮 시간에 두 표적을 지나가지 않았다(제안서 그림 4(b)의 궤도면별 낮/밤 통과 교대).
- **북쪽 고정 roll은 1.1°/s 기준에서 불가하다.** 창마다 7~27초 조각만 통과해서 80초 응시를 할 수 없다(`outputs/design_500km_north_roll_compare/`). 따라서 이 기준에서는 자유 roll이 필수이고, 영상 회전 보정이 필요하다.

### 3-2. 정확한 시각 재검증 (`outputs/design_500km_proposal_exact/`)

선택된 2건을 예정된 시작·끝 시각 그대로 폐루프로 다시 돌렸고, 모두 통과했다. 여유를 적용한 최대 각속도는 0.910°/s와 0.929°/s로, 1.1°/s 이하다.

### 3-3. Basilisk 2.12.2 외부 검증 (`adcs/outputs/external_basilisk_500km_20261115/`)

공식 `bsk==2.12.2`를 설치(Linux, Python 3.13)하고, 우리 제어기 + Basilisk 강체·휠로 2건을 실행했다. 둘 다 통과했고, 임무 판정도 일치했다.

- 우리 모델과의 최대 차이: 자세 3.4e-15 rad, 각속도 1.7e-15 rad/s, 휠 운동량 2.8e-15 N·m·s
- 최대 자세 오차 약 3.5e-6 rad, 최대 휠 운동량 0.0042 N·m·s, 포화 없음
- 케이스 정의: `adcs/validation/basilisk/cases/proposal_500km.json`

### 3-4. MEKF 폐루프 (`adcs/outputs/mekf_study_500km_20261115/`, 광섬유 자이로 `..._fog_20261115/`)

센서, 장착 방향, 몬테카를로 20회 조건은 `MEKF_STUDY.md`와 같다. 게인은 재설계 값이다.

| 관측 | 자이로 | 광축 자세추정 오차 RMS | 지상 오차 RMS / 최대(95%) | 지향 오차 RMS / 최대 |
| --- | --- | --- | --- | --- |
| obs_001 (75.4 s, 별추적기 1번 태양 가림) | MEMS (STIM300급) | 12.7″ | 34 m / 114 m | 18″ / 53″ |
| obs_002 (77.5 s) | MEMS | 9.6″ | 25 m / 91 m | 15″ / 47″ |
| obs_001 | 광섬유 (Astrix NS급) | 2.6″ | 7 m / 16 m | 3″ / 9″ |
| obs_002 | 광섬유 | 2.5″ | 7 m / 19 m | 3″ / 10″ |

- 500 km nadir 화소는 25 m다. MEMS 자이로이면 평균 지상 오차가 화소 1개 수준이고, 광섬유 자이로이면 화소 0.3개 수준이다.
- 20초 동안 별추적기 둘 다 꺼진 경우의 지향 최대: MEMS 약 98″, 광섬유 약 10″. 둘 다 허용치 206″ 안이다.

### 발표용 그림

- `adcs/outputs/rate_500km_roll_comparison.png`: 창별 필요 각속도(자유 roll과 북쪽 roll), 0.8°/s 예상치, 1.1°/s ÷ 1.15 한계선
- `adcs/outputs/mekf_study_500km_20261115/mekf_closed_loop.png`, `mekf_bias_convergence.png`
- `adcs/outputs/external_basilisk_500km_20261115/*/comparison.png`

## 4. 이전 기록

- `outputs/design_500km_freeroll_80s_probe/`: 0.8°/s 상한(이전 기준)과 표적 사전 배정으로 같은 500 km를 돌린 기록이다. 80초 관측은 0건이었다. 여유를 적용한 각속도 약 0.91°/s가 0.8°/s를 넘었기 때문이다. 소스 변경 전에 실행했다.
- 같은 날 `hardware_capability` 기준(한계 3°/s)으로 먼저 낸 결과는 팀이 1.1°/s를 정하면서 대체됐다. 선택된 관측과 동역학 수치는 같았다.
- v4 650 km 결과와 동결 ZIP은 그대로 보존했다.

## 5. 한계와 남은 일

- 합성 표적 2곳, 하루, 맑음 조건이다. 관측 빈도(하루 약 2회, 태양동기궤도 대비 2.5배)는 궤도 팀의 90일 분석을 따른다.
- 휠·관성 값은 예시 가정이다.
- 영상 번짐과 노출 지터는 평가하지 않았다.
- 자유 roll의 영상 회전 보정 가능 여부는 메탄 분석 담당의 확인이 필요하다.
- 각 관측은 사전 획득된 자세와 설정된 초기 휠 상태에서 시작한다. 통과 중 연속 운용(전환 → 응시)은 아직 없다.
- 제어 게인 재설계와 별추적기 장착 방향 최적화는 `MEKF_STUDY.md`의 후속 과제와 같다.

## 재현

```bash
# 저장소 루트
python tools/run_qualified_observations.py --output outputs/design_NEW --altitude-km 500 --raan-deg 0 120 240 \
  --roll-reference parallel_transport --exposure-s 80 --exposure-mode cap_to_window \
  --stare-rate-target-deg-s 1.1 --reference-step-s .5
python tools/validate_selected_observations.py --input outputs/design_NEW/qualified_observation_result.json --output outputs/exact_NEW
# adcs/
python -m scripts.run_mekf_study --output outputs/mekf_NEW --runs 20 --design ../outputs/design_NEW
python validate_external.py --input validation/basilisk/cases/proposal_500km.json --output outputs/bsk_NEW   # bsk==2.12.2 환경
```
