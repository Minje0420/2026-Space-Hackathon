# 자세제어와 표적 전환 구현

## 목적과 현재 상태

정해진 관측창에서 50 kg 기체의 표적 전환과 연속 응시가 휠 토크·운동량 제한 안에서 가능한지 분석한다.

공통 계약 1.1.0을 유지한 독립 수치 모델을 구현했다. `src/geometry.py`는 이동 지상점 LOS와 roll 기준, `src/dynamics.py`는 강체·휠 동역학과 쿼터니언 PD/피드포워드, `src/model.py`는 창 전체 추적과 방향별 비용 집계를 담당한다. 수치 검증 결과와 한계는 [VALIDATION.md](VALIDATION.md)에 기록한다. 실행기의 `science=not_assessed`는 별도 과학 검증 근거와 구분하여 유지한다.

2026-11-12 독립 검토 피드백 반영: `src/frames.py`의 IAU2006/2000A 변환을 기본으로 사용한다. 위성 GCRS 상태와 GMST-only 지상 벡터를 섞던 문제를 수정했고 `gmst_z_only`는 명시적으로 거부한다. UTC epoch+SI초, TT 세차·장동, UT1 회전, IERS-A xp/yp 및 범위 밖 끝값 근사를 메타데이터에 기록한다. 다른 분야의 소스를 import하지 않는다. 5초 ephemeris 최대 간격 검사는 완화하지 않았다. 신규 수치·재실행 명령은 [FRAME_ALIGNMENT_VALIDATION.md](FRAME_ALIGNMENT_VALIDATION.md)에 있다.

## 레퍼런스 사용

R03의 시간 변화 기준 자세·각속도 추적과 휠 결합 운동을 사용한다. T02/T04로 표적 유도와 휠 모델을 대조한다. T03은 MRP 제어기이므로 쿼터니언 PD와 동일 코드로 설명하지 않는다. T08로 토크·운동량·정상/피크 전력의 입력 범위를 선정한다.

- **R03 [Spacecraft Attitude and Angular Rate Tracking using Reaction Wheels and Magnetorquers](https://doi.org/10.1016/j.ifacol.2020.12.1924)** — M. E. Grøtte 외, 2020.
  적용: 시간에 따라 변하는 기준 자세·각속도, 쿼터니언 오차, 반작용휠 각운동량 및 자기토커 모델.
  한계: 논문의 6U 기체 결과와 제어 이득은 50 kg 기체의 전환 시간·응시 오차를 보장하지 않음.

- **R04 [Basilisk: A Flexible, Scalable and Modular Astrodynamics Simulation Framework](https://doi.org/10.2514/1.I010762)** — P. W. Kenneally, S. Piggott, H. Schaub, 2020.
  적용: 위치·자세·환경·탑재 알고리즘을 분리한 검증 구조, 모델 대조 및 몬테카를로 실험 설계.
  한계: 프레임워크의 검증과 우리 입력값·제어기·하드웨어의 검증은 구분.

- **T02 [Basilisk locationPointing](https://avslab.github.io/basilisk/Documentation/fswAlgorithms/attGuidance/locationPointing/locationPointing.html)** — AVS Lab, 공식 현행 문서.
  적용: 지상 표적 방향의 기준 자세와 유도 모델 대조.
  한계: 카메라 시선 외에 광축 주위 회전 기준도 일관되게 지정.

- **T03 [Basilisk mrpFeedback](https://avslab.github.io/basilisk/Documentation/fswAlgorithms/attControl/mrpFeedback/mrpFeedback.html)** — AVS Lab, 공식 현행 문서.
  적용: 기준 자세·각속도 추적 및 휠 자이로 효과를 포함한 제어기 대조.
  한계: MRP 기반 제어기이므로 쿼터니언 PD의 동일 코드로 소개하지 않음.

- **T04 [Basilisk reactionWheelStateEffector](https://avslab.github.io/basilisk/Documentation/simulation/dynamics/reactionWheels/reactionWheelStateEffector.html)** — AVS Lab, 공식 현행 문서.
  적용: 반작용휠·기체의 결합 운동 모델.
  한계: 휠별 토크·운동량 제한과 배치행렬은 우리 사양으로 설정.

- **T08 [Reaction Wheels Product Range](https://www.cubespace.co.za/uploads/ee37948b-0f02-4651-96e3-c6274f1d8797.pdf)** — CubeSpace, 확인일 기준 공개본.
  적용: 휠별 정격 토크·운동량·회전수·정상 및 피크 전력의 실제 입력 범위.
  한계: 제조사 표기값은 선정 후보이며 4휠 배치와 지터·열·수명 적합성을 보장하지 않음.

## 구현할 단계

1. Hamilton wxyz, body→GCRS 능동 회전의 공통 약속에 맞춰 광축과 광축 주위 기준을 정의한다.
2. 강체·완전 자세 정보 가정에서 쿼터니언 PD와 PD+피드포워드를 비교한다.
3. 4휠 배치와 휠별 토크·운동량 제한을 반영하고 표적쌍·시각에 따른 전환 비용을 산출한다.
4. 전환의 가속·감속·안정화와 약 80초 추적을 별도 실험으로 검증한다.

## 입출력 계약

| 작업 | 필수 입력 | 출력 |
| --- | --- | --- |
| analyze | ephemeris, observation_windows | maneuver_estimates, tracking_capability |

주요 수정 대상: src/model.py와 parameters. 결과 각속도는 rad/s, 각도는 rad, 토크는 N·m, 운동량은 N·m·s, 에너지는 Wh다. CSV 표적·관측창 ID를 유지한다.

출력 파일은 공통 실행기가 저장한다. 표의 열·타입·고유 키는 _interface/contract.json, JSON 세부 필드는 _interface/schemas/에서 확인한다. 공통 규격 사본은 docs/INTERFACE.md에도 포함했다.

## 최종 목표와 완료 기준

- maneuver_estimates에 창 쌍별 보수적 전환 시간과 기동 에너지·휠 요구량을 제공한다.
- tracking_capability에 관측창별 연속 추적 시간과 지향 오차·최대 요구량을 제공한다.
- 15~20초 전환과 약 80초 응시 목표를 관성·휠 사양의 민감도와 함께 판단한다.

완료 판정에는 실제 실행 명령·입력 조건·사용 데이터·가정·그래프/수치·대조 결과·실패 사례를 남긴다. 목표 미달을 확인한 결과도 검증 근거로 보존한다.

## 해석 범위

0.8°/s는 응시 요구값이며 전환 최고 속도를 자동 확정하지 않는다. 강체 추적 오차가 센서 추정 정확도·노출 지터의 실증을 대신하지 않는다. 초기 관성·휠 값은 검증되지 않은 예시 가정이다.

## 실행과 기록

```shell
python run.py --mode fixture
python -m unittest discover -s tests -v
python run.py --mode model --input examples/model_cases/request_nominal.json
python scripts/validate_model.py --output outputs/validation_new
```

fixture는 정적 연결 예제이며 성능 결과가 아니다. model은 실제 동역학을 계산한다. 기존 examples/input 및 examples/fixtures는 보존했다. 별도 scripts/generate_cases.py가 물리적 0.5초 원궤도와 해시를 가진 요청을 생성한다. 최신 생성 사례는 2025-06-21 epoch·IAU 변환의 v3 요청이며 mission의 초기 위상도 실제 첫 ephemeris 상태에 맞게 기록한다. 레퍼런스 사용 위치는 REFERENCES.md, 통합 필요사항은 INTEGRATION_REQUESTS.md에 기록한다. Notion 기존 세부 구현 페이지의 변경 기록과 로컬 실행 증거를 구분한다.

## Notion 구현 문서

[분야별 구현과 레퍼런스](https://app.notion.com/p/41637b33a10d81689633f39a80e8ab98?pvs=204) · [전체 구현 홈](https://app.notion.com/p/41637b33a10d81618bedc02d50abf4ac?pvs=204)

## 1.1.0 적용 사항

창 쌍당 비용 1행만 허용하며 reference_time_s로 시간 선택·보간하지 않는다. 시간별 상세 분석에서 유효 구간의 보수적 상한을 내보내고 초기 포착 비용은 별도 가정으로 명시한다. energy_wh는 기본 부하를 제외한 버스 측 추가 전기에너지다.
