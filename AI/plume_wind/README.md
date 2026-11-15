> **2026-11-16 source snapshot:** [현재 LES 결과와5개 BASE](../../docs/part1_5/methane_ai_implementation_20261116.md), [필수 결과보고서](../../메탄_배출량추정_결과보고서_20261116.md). 데이터·가중치·캐시는 제외했으며 최종 보호시험 완료를 뜻하지 않는다.

# plume_wind — 플룸 이동 속도 추정과 속도 기반 메탄 배출률 계산

연속 촬영한 메탄 증가량 지도 2~3장에서 플룸 내부 무늬의 이동을 추적해 **플룸 이동 속도**를 구하고,
그 속도로 **배출률(kg/h)**을 계산한다. 분야 5(메탄 탐지)의 확장 기능이다.

**상태: 학습 전 단계까지 준비 완료.** 준비 코호트로 학습한 모델은 아직 없다. 학습은 서버에서 시작한다.

| 항목 | 상태 |
|---|---|
| 합성 데이터 1,590 시퀀스(고정 분할) | 생성·해시 고정. 재생성 시 동일 해시 확인 |
| 기준 방법(피라미드 Lucas–Kanade, 위상상관) | 구현, 전 분할 평가 완료 |
| 속도 → 배출률(IME / band) | 구현, 평가 완료 |
| RAFT 학습·평가·추론 코드 | 구현. CPU에서 12개 표본 3 epoch 소규모 실행으로 학습·재개·평가 경로 확인 |
| RAFT 준비 코호트 학습 | **미실행** (서버 작업) |
| 실측 AVIRIS-3 3프레임 평가 | **미실행**. 다운로드 스크립트와 절차만 준비 |
| `methane_project` 연결 | 없음. 계약 1.1.0 `enhancement_grid` CSV를 읽는 입력 경로만 있음 |

## 기준 방법 결과 (합성 자료, 학습 모델 아님)

고정 TEST 200개, 피라미드 LK. 신뢰도 임계값은 VAL에서 정했다. 원본은 `outputs/evaluation/lk/`.

| 지표 | TEST |
|---|---|
| 속도를 보고한 비율(나머지는 보류) | 183/200 |
| 속도 절대오차 중앙값 / 90백분위 | 0.17 / 1.26 m/s |
| 속도 편향 중앙값 | −0.16 m/s (느리게 추정) |
| 방향 오차 중앙값 / 90백분위 | 1.2° / 7.4° |
| 배출률 상대오차 중앙값 / 90백분위 (band, 179건) | 8.4% / 48.8% |
| 참고: 실제 속도를 넣었을 때 배출률 상대오차 중앙값 (191건) | 6.9% |

조건별:

| 조건 | 보고 | 속도 오차 중앙값 | 배출률 오차 중앙값 |
|---|---|---|---|
| 방출률 1000 kg/h 이상 | 70/70 | 0.09 m/s | 5.7% |
| 방출률 300~1000 kg/h | 72/72 | 0.18 m/s | 8.7% |
| **방출률 300 kg/h 미만** | 41/58 | **0.68 m/s** | **26.2%** |

스트레스 분할:

| 분할 | 결과 |
|---|---|
| 약한 신호 (50~150 kg/h, 잡음 120~200 ppm·m) | **80개 중 1개만 보고, 79개 보류.** 이 조건에서는 이동을 추적하지 못한다 |
| 빠른 이동 (8~12 m/s, 25~40 s) | 60/80 보고, 속도 오차 중앙값 0.36 m/s이지만 90백분위 8.7 m/s(큰 실패 존재) |
| 시차, 보정 없음 | 속도 벡터 오차 중앙값 8.5 m/s, 배출률 오차 중앙값 216% |
| 시차, 공칭 높이 300 m 가정 | 3.4 m/s, 64% |
| 시차, 실제 높이 사용(비행 중에는 알 수 없음) | 0.29 m/s, 13% |

위상상관(장면 전체 이동 1개)은 TEST 속도 오차 중앙값 0.32 m/s, 방향 오차 90백분위 56°로 LK보다 나쁘고,
약한 신호에서 보류 없이 틀린 값을 낸다(오차 중앙값 8.2 m/s). 비교 기준으로만 둔다.

### 이 숫자를 읽는 법

- **전부 합성 자료다.** 실제 센서·실제 플룸 성능이 아니며 그렇게 발표하지 않는다. 합성 무늬는 실제보다 추적이 쉬울 수 있다.
- 제안서의 목표 탐지 규모(100~200 kg/h)는 위 표의 가장 어려운 구간이다. 300 kg/h 미만에서 오차가 4배로 커지고, 150 kg/h 이하·고잡음에서는 거의 전부 보류한다.
- **시차가 가장 큰 위험이다.** 플룸 높이를 모르면 응시 중 시선각 변화가 속도와 배출률을 크게 틀리게 만든다. 프레임 사이의 시선각 변화를 줄이는 촬영 계획이나 플룸 높이를 제한할 수단이 필요하다.
- 느리게 추정하는 편향은 움직이지 않는 성분(지면 고정 잡음, 플룸의 정상 윤곽)이 이동량을 0 쪽으로 당기기 때문이다.
- RAFT가 이 기준선을 넘는지는 학습 후 같은 TEST에서 확인한다. 넘지 못하면 그대로 보고한다.

## 구조

```
configs/default.json      물리·표본·추정기·학습 설정 (데이터 생성부 해시는 manifest와 대조)
src/plume_wind/
  synth.py                입자 플룸 시뮬레이터, 고정 잡음
  flow_classic.py         피라미드 LK, 위상상관
  confidence.py           신호·전방후방 일치·무늬 기준
  geometry.py             px↔m/s, 방위, 시차
  emission.py             IME / band 배출률
  pipeline.py             프레임 → 속도 → 배출률 (모든 방법 공용)
  scoring.py              공용 채점
  data.py                 분할, 해시, 증강
  raft_model.py           torchvision RAFT 래퍼, 데이터셋, 손실
train.py / evaluate.py / predict.py
scripts/                  prepare_data, preflight, export_figures, fetch_aviris3, setup_server.sh, package/verify
data/synthetic/           고정 분할 6개 + manifest + 평가 잡음 해시
figures/                  데이터 준비·기준 방법 그림 (PNG/PDF)
outputs/evaluation/       기준 방법 metrics.json, per_sample.csv
docs/                     METHOD, SERVER, REAL_DATA
references/               서지와 확인 여부
```

## 로컬 실행 (torch 불필요)

```shell
python -m pytest -q                       # 47 통과 / 3 건너뜀(torch 경로)
python scripts/preflight.py
python evaluate.py --method lk --split test
python scripts/export_figures.py
```

torch가 있는 환경에서는 50개가 모두 실행된다(임시 CPU 환경 torch 2.15에서 50 통과 확인).

## 서버 학습

[docs/SERVER.md](docs/SERVER.md). 요약:

```bash
bash scripts/setup_server.sh cu128
python train.py --device cuda
python evaluate.py --method raft --checkpoint outputs/raft_small_synthetic_v1/best.pt --split test --device cuda
```

## 문서

- [방법·데이터·한계](docs/METHOD.md)
- [서버 실행](docs/SERVER.md)
- [실측 AVIRIS-3 자료](docs/REAL_DATA.md)
- [레퍼런스와 확인 여부](references/references.json)

## 기존 AI 5종과의 관계

`C:\SPACE\AI`의 기존 5개 모듈과 `ai_manifest.json`, 공통 README, 번들 인벤토리는 건드리지 않았다.
이 폴더는 독립 준비본이며 전체 ZIP(`full_pipeline_ai_training_ready`)에 포함돼 있지 않다.
배출률 보정 모듈(`flux_uncertainty`)은 제공자가 보고한 배출률을 보정하는 것이고, 이 모듈은 영상에서 속도를 직접 재서 배출률을 계산한다. 서로 대체하지 않는다.
