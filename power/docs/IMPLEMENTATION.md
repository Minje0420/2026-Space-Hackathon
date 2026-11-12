# 위성 전력계 구현

## 목적과 현재 상태

태양 거리·지구 식·운용 모드·기동·통신 부하를 포함한 에너지 수지와 배터리 여유를 검토한다. 일조 중 입사계수는 1이며 실제 자세에 따른 입사 손실은 미모델링이다.

`src/model.py`에 budget/verify 계산을 구현했다. 동일 하드웨어·부하·효율·정책 parameters를 사용하고, budget은 확정 촬영/기동을 넣기 전의 잔량, verify는 실제 입력 일정의 Wh 공급 조건을 평가한다. 과학 검증 근거는 [VALIDATION.md](VALIDATION.md), 직접 확인한 문헌은 [REFERENCES.md](REFERENCES.md)에 있다. 실행기의 science 상태는 `not_assessed` 그대로다.

## 레퍼런스 사용

R05에서 궤도·자세·전기·온도의 연계와 보수 조건을 가져온다. T05/T06의 1차 발전·저장 모델을 대조 자료로 쓰며 충방전 효율을 추가한다. T07은 부품·열화 조건의 근거, T09는 상용 ACU/PDU/MPPT 구성 사례로 사용한다.

- **R05 [An Integrated Thermal-Electrical Model for Simulations of Battery Behavior in CubeSats](https://www.mdpi.com/2076-3417/11/4/1554)** — S. Vega Martinez 외, 2021.
  적용: 궤도·자세에 따른 발전량과 부하, 배터리 SOC, 온도에 따른 용량·효율 영향.
  한계: CubeSat의 패널·배터리 수치를 50 kg 위성에 그대로 적용하지 않음.

- **R04 [Basilisk: A Flexible, Scalable and Modular Astrodynamics Simulation Framework](https://doi.org/10.2514/1.I010762)** — P. W. Kenneally, S. Piggott, H. Schaub, 2020.
  적용: 위치·자세·환경·탑재 알고리즘을 분리한 검증 구조, 모델 대조 및 몬테카를로 실험 설계.
  한계: 프레임워크의 검증과 우리 입력값·제어기·하드웨어의 검증은 구분.

- **T05 [Basilisk simpleSolarPanel](https://avslab.github.io/basilisk/Documentation/simulation/power/simpleSolarPanel/simpleSolarPanel.html)** — AVS Lab, 공식 현행 문서.
  적용: 입사각 코사인 법칙·식 영향·패널 면적·효율에 따른 발전 모델.
  한계: 자체 그림자·온도·열화는 이 단순 모델만으로 충분하지 않음.

- **T06 [Basilisk simpleBattery](https://avslab.github.io/basilisk/Documentation/simulation/power/simpleBattery/simpleBattery.html)** — AVS Lab, 공식 현행 문서.
  적용: 순전력 적분과 저장 용량 제한을 이용한 배터리 기준 모델.
  한계: Wh와 J 변환, 충방전 효율·피크 전류·온도 의존성은 추가 반영.

- **T07 [State of the Art of Small Spacecraft Technology Chapter 3 Power](https://www.nasa.gov/smallsat-institute/sst-soa/power-subsystems/)** — NASA, 2026.
  적용: 태양전지·배터리·전력 관리 기술과 BOL/EOL·온도·입사각 고려사항.
  한계: 부품 기술의 존재와 우리 임무의 전력 수지 성립은 별도.

- **T09 [NanoPower P60 Electrical Power System](https://gomspace.com/product/nanopower-p60/)** — GomSpace, 확인일 기준 공개본.
  적용: ACU·PDU·MPPT·배터리 인터페이스 등 상용 전력계 구성 사례.
  한계: 전력 처리 용량은 패널 발전량이나 우리 임무의 공급 가능 전력을 뜻하지 않음.

## 구현할 단계

1. budget 단계에서 궤도와 패널 가정에 따른 발전·기본 부하·가용 에너지를 산출한다.
2. 이상적 태양 추적 기준에서 태양 거리·구형 점태양 식을 계산하고 열화·용량·효율을 변화시킨다. 고정 패널/실제 자세 결합은 후속 범위다.
3. verify 단계에서 확정 촬영 일정과 기동 비용을 적용해 SOC·구간 평균 부하·미공급 에너지를 재계산한다. 순간 전류 피크를 검증하지 않는다.
4. 불가 판정 시 power_assessment에 위반과 requires_replan을 기록한다.

## 입출력 계약

| 작업 | 필수 입력 | 출력 |
| --- | --- | --- |
| budget | ephemeris | energy_budget |
| verify | ephemeris, observation_windows, maneuver_estimates, observation_schedule | power_timeline, power_assessment |

작업(operation)은 budget와 verify 두 개다. examples/request.json은 budget, examples/request_verify.json은 verify다. src/model.py에서 request["operation"]으로 분기한다.

출력 파일은 공통 실행기가 저장한다. 표의 열·타입·고유 키는 _interface/contract.json, JSON 세부 필드는 _interface/schemas/에서 확인한다. 공통 규격 사본은 docs/INTERFACE.md에도 포함했다.

## 최종 목표와 완료 기준

- energy_budget를 스케줄러에 제공하고 power_timeline과 power_assessment로 계획의 전력 조건을 재확인한다.
- 1궤도·24시간의 발전/소비/손실 Wh, 최소 SOC, 피크 공급 조건, 반복 운용 회복 여부를 제시한다.
- 제안서 표 11의 궤도 평균 **소비전력 약 25 W**와 부하별 가동률을 추적하고, 일조 발전 요구 약 70~80 W와 ADCS 예산을 별도로 평가한다. 25 W를 평균 발전량 목표로 해석하지 않는다.

완료 판정에는 실제 실행 명령·입력 조건·사용 데이터·가정·그래프/수치·대조 결과·실패 사례를 남긴다. 목표 미달을 확인한 결과도 검증 근거로 보존한다.

## 해석 범위

W와 Wh를 구분한다. SOC는 0~1 비율이며 포화로 잘린 발전량·미공급 에너지를 숨기지 않는다. 배터리 120 Wh, 효율 0.9, 최소 SOC 0.3 등은 초기 예시이며 선정된 하드웨어 사양이 아니다.

## 실행과 기록

```shell
python run.py --mode fixture
python -m unittest discover -s tests -v
python run.py --mode model --input examples/model_cases/request_24h_budget_baseline.json
```

fixture는 정적 연결 예제이며 성능 결과가 아니다. model은 실제 계산을 호출한다. 원래 예제 ephemeris가 짧고 하드웨어 설정도 완전하지 않으므로 실제 계산에는 별도 model 요청을 지정한다. 기본 `python run.py --mode model`이 기존 fixture 요청의 필수 설정 누락을 거부하는 동작은 유지한다. 초기 배포 때는 요청에 따라 Notion에 쓰지 않았고, 피드백 반영의 문서·Notion 갱신은 그 이후 작업으로 구분한다.

## Notion 구현 문서

[분야별 구현과 레퍼런스](https://app.notion.com/p/41637b33a10d816f8395d6a2acdec196?pvs=204) · [전체 구현 홈](https://app.notion.com/p/41637b33a10d81618bedc02d50abf4ac?pvs=204)

## 1.1.0 적용 사항

현재 발전 모델은 이상적 태양 추적과 입사계수 1 기준이다. 태양 거리·식은 계산하며 실제 촬영 자세와 발전의 결합은 미모델링이다. 네 필수 정책 parameters를 유지하고 budget/verify의 같은 설정을 사용한다. 고정 패널/실제 자세의 발전 손실은 후속 규격에서 다룬다.

## 계산 경계와 구현 함수

- `solar_vector` / `_environment`: JPL 저차 EM Bary 궤도요소를 이용한 태양 방향·거리와 구형 지구의 점태양 가림(0/1). `Ephemeris`는 위치·속도의 구간별 3차 Hermite 보간이며 외삽을 금지한다. 모든 임무 위성에 0부터 mission.duration_s까지 실제 데이터가 필요하다.
- `_events`: budget에도 알려진 통신·보조 부하를 포함한다. verify는 촬영의 모드별 추가 W와 기동 추가 Wh를 더한다. 중복 부하는 독립 소비로 합산한다. `baseline_load_w`는 상시 버스 소비이고 출력 `energy_budget.baseline_load_w`에는 시간별 통신·보조 부하까지 포함한 촬영 일정 독립 수요를 기록한다.
- `_mesh`: ephemeris 절점, `min(integration_step_s,eclipse_search_step_s)` 격자, 부하 시작·끝, 이분법으로 찾은 식 경계를 합친다. 각 조각에서 발전 중점 W를 사용한다. 접선 근처의 매우 짧은 식은 양끝·중점 탐지로 놓칠 수 있어 별도 고해상도 확인이 필요하다.
- `integrate_energy`: 조각별 일정 순전력 해석 적분. 태양 직접 공급분은 배터리 효율을 거치지 않는다. surplus를 ηcharge로 충전하고, deficit는 ηdischarge로 나눈 저장 에너지를 소모한다. SOC 하한 도달 후 demand는 미공급 Wh이며 저장량을 음수로 만들지 않는다. 초기 SOC가 하한 미만이면 초기 위반을 기록하고 에너지를 임의 복구하지 않는다.
- `run_model`: budget은 energy_budget만, verify는 power_timeline/power_assessment만 반환. `simulate`는 동일 계산과 별도 trace/진단을 메모리로 제공한다. 파일 쓰기는 runner/별도 분석 스크립트가 담당한다.

추가 기동 Wh는 이전 관측과 다음 관측 사이에서 **다음 촬영 직전 duration_s 구간**에 균등 배분한다. `reference_time_s`는 배분 시각이나 조회에 쓰지 않는다. 같은 창의 반복 관측에는 창쌍 전환 비용을 더하지 않는다. 첫 포착은 `initial_acquisition_energy_wh`/`initial_acquisition_duration_s`로 명시한다. 기간 0에 양의 Wh는 거부한다. 관측 전 여유가 부족해도 거부한다. 균등 W는 실제 모터/휠 순간 피크를 보장하지 않는다.

`usable_energy_wh(t)=max(E(t)-capacity×minimum_SOC,0)×ηdischarge`이다. `power_timeline.unserved_energy_wh`는 각 위성의 시간 0부터 **누적 버스 Wh**다. 두 열 모두 시간행을 합산하지 않는다. 누적 미공급 총량은 위성별 마지막 값만 합한다. CSV의 W는 시각별 오른쪽 구간 값이며, 단순 사다리꼴 적분 대신 별도 trace의 실제 구간 중점 W·Wh를 쓴다. 선택 주기 부하를 쓸 때 budget의 baseline_load_w에는 일정 독립 통신·보조 부하도 포함한다. 보조 부하 Wh 분해는 별도 diagnostics.auxiliary_wh에 기록하며 계약 출력 열을 추가하지 않는다.

## 초기 합성 스트레스 사례 parameters (가정)

| 이름 | 사례 값·단위 | 의미·미지정 동작 |
| --- | --- | --- |
| panel_area_m2 / panel_efficiency | 0.24 m² / 0.28 | 명시 필수. 확정 하드웨어 아님 |
| panel_degradation_factor / power_conversion_efficiency | 0.85 / 0.92 | 명시 필수. 상수 EOL·버스 전달 인자 가정 |
| solar_constant_w_m2 | 1361 W/m² | 1 AU 기준, 미지정시 1361 |
| battery_capacity_wh | 120 Wh | 명시 필수, 셀 저장 에너지 기준 |
| initial_soc_fraction | 0.8 | 명시 필수, 시간 0 초기 조건 |
| charge_efficiency / discharge_efficiency | 0.9 / 0.9 | 명시 필수, 0 초과 1 이하 |
| minimum_soc_fraction / maximum_soc_fraction | 0.3 / 0.95 | 최저 운용 SOC / 충전 상한. 상한 생략시 1 |
| baseline_load_w | 25 W | 상시 전체 baseline, 명시 필수 |
| imaging_incremental_w | inspection=35 W, quantification=55 W | baseline에 추가, 두 모드 명시 필수 |
| communication_incremental_w / communication_events | 20 W / 각 궤도 600 s | baseline에 추가, 미지정시 0 W / 빈 목록 |
| initial_acquisition_energy_wh / initial_acquisition_duration_s | 0.1 Wh / 15 s | 초기 포착 추가 비용, 미지정시 0 / 0 (제외 가정) |
| integration_step_s / eclipse_search_step_s | 20 / 10 s | 각각 생략시 20 / 10, 실제 격자는 작은 값 이하 |
| ephemeris_max_gap_s | 120 s | 생략시 120, 이를 넘으면 오류. 물리 정밀도 인증값 아님 |
| max_bus_load_w | 미제공 | 선택적 구간 평균 부하 한계. 제공시 양수이며 초과하면 재계획. 전류·전압 한계 아님 |

이 초기 설정의 baseline 25 W를 제안서의 평균 25 W를 재현하는 부하 구성으로 해석하지 않는다. 별도 합성 스트레스 설정이며 충분 일정의 평균 소비는 **27.793519 W**다. 기존 사례의 계산 검증 근거를 보존하기 위해 값을 바꾸지 않았다.

## 제안서 대응 및 통합 설정

`config/model_parameters.json`은 별도 완전 model 설정이다. 루트 통합기는 model 모드의 budget/verify에 같은 설정을 전달하고, fixture 모드는 기존 예제를 사용한다. 통합 실행기의 선택 옵션 `--power-parameters`로 다른 완전 설정 JSON을 지정할 수 있다. `power/run.py`, `_interface/`, 기존 예제·fixtures는 유지한다. 단독 model CLI는 완전한 parameters와 실제 평가 기간의 ephemeris가 들어 있는 `--input` 요청을 지정해야 한다.

표 11 대응 설정은 ADCS8 W + 컴퓨터8 W를 **상시16 W**, 탑재체·냉각을 **촬영 시 추가20 W**로 둔다. S밴드5 W×30%, X밴드20 W×10%, 열 제어·기타5 W×50%는 `periodic_loads`로 표현한다. payload를15% 가동한 참조 일정의 평균 소비는 **25 W**다. 부품 전력과 가동률은 제안서 가정의 대응이며 실제 선정·측정을 뜻하지 않는다. 하드웨어와 효율 값도 계속 가정으로 표시한다.

선택 parameter `periodic_loads`는 다음 행 목록이다. 생략하면 빈 목록이므로 초기 사례의 계산은 변하지 않는다.

```text
name, category("communication"|"auxiliary"), power_w,
period_s, duty_fraction, phase_fraction
```

모든 임무 위성에 동일한 주기 부하를 적용한다. 각 명목 주기 블록에 phase_fraction 위치부터 duty_fraction 길이로 균등 W를 배치하고, 마지막 부분 블록도 그 길이를 기준으로 축소한다. 따라서 정의한 평가 기간의 가동률을 정확히 보존하지만 실제 통신 접속·열 제어의 시각을 검증하지 않는다. 촬영은 이 목록에 중복 입력하지 않고 observation_schedule에 둔다. 실제 일정이15% 가동률과 다르면 평균 소비도 달라진다.

제안서의 평균25 W, 일조 비율 약2/3, 여유계수2에서 개념 발전 요구량은 **약75 W**다. 현재 계산된 약73 W는 열화·전달효율을 적용한 버스 출력이므로 패널 정격/BOL/EOL와 기준을 맞추기 전 충족 여부를 단정하지 않는다. 평균 발전44.994 W와 평균 소비25 W의 수치가 다르다는 이유만으로 오류나 목표 미달로 판정하지 않는다.

환경의 AU=149597870700 m, 구형 지구 반경=6378137 m. 발전량은 이미 버스 측 값으로, 패널 변환·열화·전달 손실은 상수 계수에 포함된다. 저장 손실/폐기와 구분한다. 자세·온도에 따른 효율 변화는 상수 계수로 검증되지 않는다. 정책 네 개는 스키마 상수 그대로 요청마다 명시해야 한다.

새로운 사례의 입력 파일·mission·contract 해시와 source_run_id는 `scripts/generate_cases.py`가 각 파일의 실제 바이트와 로컬 SDK의 canonical hash로 생성한다. 실행기는 parameters/parameters_sha256를 기록하며 모델은 request를 변경하지 않는다. 민감도는 별도 분석에서 parameters를 복사한 독립 계산이며, budget과 verify의 설정을 서로 다르게 적용하는 용도로 쓰지 않는다.
