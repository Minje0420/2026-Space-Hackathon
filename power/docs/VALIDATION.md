# 전력 예산·일정 재검증: 독립 검증 기록

초기 배포 검증일 2026-11-12, 계약 **1.1.0**. `budget`과 `verify` 실제 Wh 모델을 구현하고 해석해·독립 부하합·물리 합성 궤도·정상/부족 일정으로 검증했다. 24시간 충분 일정은 최소 SOC **0.674744**, 미공급 **0 Wh**, `feasible=true`다. 같은 하드웨어·정책의 부족 일정은 **298.437279 Wh** 미공급으로 `feasible=false`, `requires_replan=true`다. 이는 이상적 태양 추적 기준의 조건부 Wh 판정이며 실제 자세 발전 손실이나 전류·전압 안정성을 입증하지 않는다. 아래 기존 수치와 그래프는 초기 합성 스트레스 사례의 기록이며, 제안서 표 11 대응 사례와 구분한다.

## 자료와 변경 범위

- 분야 [Notion 전력 문서](https://app.notion.com/p/41637b33a10d816f8395d6a2acdec196?pvs=204)와 [공통 인터페이스](https://app.notion.com/p/41637b33a10d819a834bd1cae8ae4c67?pvs=204)를 직접 읽었다. 두 페이지 모두 접근 가능했다. 로컬 README, IMPLEMENTATION, INTERFACE, contract 및 관련 schemas도 확인했다. 초기 배포 때는 요청에 따라 Notion을 수정하지 않았다.
- 논문·공식 문서의 직접 확인과 적용/생략 요소는 [REFERENCES.md](REFERENCES.md)에 있다. MDPI 열전기 통합모델 전체나 Basilisk 프로그램을 실행해 결과를 재현한 것은 아니다. Basilisk 발전식과 저장 적분 원리를 대조 근거로 삼고 독립 구현했다.
- 초기 구현의 수정 범위는 `power/` 내부다. `_interface/`, `run.py`, 기존 request/input/fixtures 및 `docs/INTERFACE.md`의 **39개 파일 바이트 해시를 보존**했다. [원래 해시](protected_files_before.json), [검증 스크립트](../scripts/verify_delivery.py) 참조. 피드백 반영에서는 별도 완전 전력 설정을 읽도록 루트 통합기의 설정 연결을 보완한다. 분야 모델의 다른 분야 import 또는 상위 코드 의존성은 추가하지 않는다.
- 추가/수정: `src/model.py`, `tests/test_model.py`, `scripts/{generate_cases,analyze_cases,verify_delivery}.py`, `examples/model_cases/`, README, requirements, 이 문서와 IMPLEMENTATION/REFERENCES/INTEGRATION_REQUESTS, 독립 진단/그림/실행 결과. 공통 문서는 바꾸지 않았다.

## 재현 환경과 명령

실제 환경: Windows PowerShell, Python **3.13.9**. Python 3.11+를 대상으로 작성했으나 3.11에서 별도 실행하지는 않았다. 모델·CLI·테스트·사례 생성은 표준 라이브러리만 사용한다. `power/.venv`를 사용했다. 이 환경의 ensurepip는 임시 디렉터리 권한 문제로 실패하여 `python -m venv --without-pip .venv`로 생성했다. 분석은 별도 `.venv-analysis`에서 기존 시스템 패키지를 읽도록 만들었으며 matplotlib **3.10.6**, NumPy **2.3.5**를 사용했다. 버전은 자신의 [requirements.txt](../requirements.txt)에 고정했다. 외부 서비스나 다른 모듈을 설치하지 않았다.

일반 환경의 설치·재현 예:

```powershell
cd C:\SPACE\methane_project\power
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt  # PNG/표준 plotting용, 모델 실행에는 불필요
python scripts/generate_cases.py
python run.py --mode fixture
python run.py --mode fixture --input examples/request_verify.json
python -m unittest discover -s tests -v
python run.py --mode model --input examples/model_cases/request_24h_budget_baseline.json
python run.py --mode model --input examples/model_cases/request_24h_verify_sufficient.json
python run.py --mode model --input examples/model_cases/request_24h_verify_shortage.json
python run.py --mode model --input examples/model_cases/request_one_orbit_budget_baseline.json
python run.py --mode model --input examples/model_cases/request_one_orbit_verify_sufficient.json
$env:MPLCONFIGDIR = "$PWD/.cache/matplotlib"
python scripts/analyze_cases.py --output outputs/analysis_NEW
python scripts/verify_delivery.py
```

실제로는 위 명령의 `python` 위치에 `.\.venv\Scripts\python.exe`를 지정했다. 분석·독립 JSON Schema 검사만 `.\.venv-analysis\Scripts\python.exe`를 사용했다. matplotlib가 없으면 분석 스크립트는 stdlib SVG를 생성한다. `analysis_NEW`는 매번 새 이름으로 바꾼다. CLI의 기본 출력은 마이크로초가 포함된 새 폴더다. `--operation` 옵션은 사용하지 않으며 요청 JSON의 operation이 작업을 정한다.

[실제 CLI result 경로 7개](cli_runs.json): fixture 2개와 model 5개는 모두 종료 코드 0, `interface=passed`였다. 부족 일정의 독립 CLI 종료 코드도 0이다(계산 자체 성공); 재계획 판단은 생성된 assessment의 false/true를 읽어야 한다. 통합 실행기의 종료 코드는 이번 독립 검증에서 실행하지 않았다. 모든 result의 `science=not_assessed`는 실행기 원래 값이며 수동 변경하지 않았다.

## 합성 물리 입력과 동일 설정

원래 fixture는 24시간 궤도가 아니다. `scripts/generate_cases.py`가 독립 해석식으로 500 km 원궤도 위치·속도를 생성한다. 구형 지구 R=6378137 m, μ=3.986004418e14 m³/s², 경사각 40°, RAAN 0°, 초기 위상 0°, 주기 **5676.978028526 s**. 30초 표본과 정확한 끝점을 사용하여 24시간 **2881행**, 한 궤도 **191행**을 실제로 포함한다. 샘플 반경 오차는 1.86e-9 m 이하, 속력 오차 2.73e-12 m/s 이하(해석식의 부동소수점 오차)다. J2·항력·정밀 궤도 예측을 검증한 것은 아니다.

`sat-model-A`, `synthetic-electrical-target`, 새 window/observation/transition ID를 생성했다. 일정은 전기부하 스트레스 사례이며 실제 가시성·촬영 태양고도·ADCS 추적·메탄 검출 성능은 검증하지 않는다. 충분 일정은 inspection 16회×80초, 부족 일정은 quantification 30회×1500초. 각 궤도 600초 통신(24h 전체 9000초), 연속 다른 창 전환은 추가 0.3 Wh/20초, 첫 포착은 추가 0.1 Wh/15초다.

초기 합성 스트레스 사례의 하드웨어 값은 **가정**이다: 면적 0.24 m², PV 효율 0.28, 열화 0.85, 발전 전달효율 0.92, 1 AU 복사조도 1361 W/m²; 120 Wh, 충·방전 효율 각 0.9, 초기 SOC 0.8, 운용 SOC 0.3..0.95. 상시 25 W에 inspection +35 W / quantification +55 W / 통신 +20 W를 더한다. 측정되지 않은 히터·준비·냉각·실제 ADCS 운용은 baseline에 포함한다고 가정하며 각 부하의 실측 근거가 없다. 충분 일정의 평균 소비는 667.044444/24 = **27.793519 W**이며, 이 설정은 제안서의 평균 소비 25 W를 재현한 설정이 아니다. 기존 사례와 수치를 보존하고 제안서 대응 사례를 별도로 추가한다. 상세 parameter 표와 생략 기본값은 [IMPLEMENTATION.md](IMPLEMENTATION.md)에 있다.

세 24시간 요청의 run_id=`power-physical-v1`, mission_sha256=`a44c9b8d9c7d8225d03265c95e04b3f401299a7778abdc07780fb737c76bfa5e`, parameters_sha256=`46144a746a07f164be45f70022dc268cbc734ac95882234642af0f8bf6e93203`으로 동일하다. 한 궤도 budget/verify도 서로 동일하며 parameters_sha256=`800b3ce3ba60f53050403041801503bbc7057920e5acf6d6633219b801772a2c`다. 통신 이벤트의 시간 범위가 달라 두 임무 간 해시는 다르다. 입력 sha256·mission/contract hash·source_run_id는 새 입력에서 다시 생성했다.

네 정책은 모든 요청에서 그대로다:

```json
{
  "solar_pointing_model": "ideal_sun_tracking",
  "attitude_power_coupling": "not_modelled",
  "maneuver_energy_basis": "incremental_bus_wh_above_baseline",
  "usable_energy_basis": "deliverable_bus_wh_above_soc_floor"
}
```

## 에너지 수지와 판정

발전은 위성–태양 거리 역제곱과 구형 지구 점태양 식을 계산하며 일조 중 입사계수 1이다. 태양 벡터는 JPL의 J2000 EM Bary 케플러 요소를 이용한 저차 근사다. 열화/전달효율은 상수이며 자세·열 시뮬레이션에서 얻지 않았다. 아래 발전 Wh는 **버스 측 발전**이다. PV 변환·열화·발전 전달 손실은 이미 계수에 반영됐고 표의 배터리 충/방전 손실과 구분한다.

| 평가 범위·사례 | 발전 Wh | 요구 부하 Wh | 충전 손실 Wh | 방전 손실 Wh | 상한 폐기 Wh | 미공급 Wh | 최저 SOC | 최종 저장 Wh | 판정 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1궤도 budget | 71.970375 | 42.756792 | 3.561709 | 1.641180 | 8.367108 | 0 | 0.682872 | 111.643586 | 일정 전 예산 |
| 1궤도 충분 verify | 71.970375 | 43.634570 | 3.670077 | 1.738711 | 7.283432 | 0 | 0.674744 | 111.643586 | 조건부 가능 |
| 24h budget | 1079.864919 | 650.000000 | 29.100692 | 25.575640 | 369.038765 | 0 | 0.682872 | 102.149822 | 일정 전 예산 |
| 24h 충분 verify | 1079.864919 | 667.044444 | 31.071885 | 27.469467 | 349.326831 | 0 | 0.674744 | 100.952291 | true / 재계획 false |
| 24h 부족 verify | 1079.864919 | 1346.300000 | 39.581488 | 40.423632 | 0 | 298.437279 | 0.300000 | 47.997078 | false / 재계획 true |

모든 초기 저장량은 96 Wh다. 수지 검사는 아래 식으로 진행했다:

```text
E_final = E_initial + generated - (demand - unserved)
          - curtailed - charge_loss - discharge_loss
```

다섯 기본 사례의 수지 잔차 절댓값 최대 **2.00e-10 Wh**, 독립 이벤트 지속시간 합계와 수치 부하 적분의 차이 최대 **1.95e-10 Wh**. 분석 스크립트는 각 오차가 1e-7 Wh를 넘으면 실패한다. 이는 회계·수치 검증이며 모델 물리 정확도나 측정오차 한계는 아니다.

24h 부하 독립 분해: 상시 **600 Wh**, 통신 **50 Wh**는 공통이다. 충분 일정 촬영 **12.444444 Wh**, 기동 **4.6 Wh**(초기 0.1 + 15×0.3), 부족 일정 촬영 **687.5 Wh**, 기동 **8.8 Wh**(초기 0.1 + 29×0.3). baseline을 기동에 다시 더하지 않았다. ADCS 토크/각운동량 수치를 전류 피크로 변환하지 않는다.

`usable_energy_wh`는 `max(E−120×0.3,0)×0.9`의 **시점별 버스 잔량**이다(초기 54 Wh). 시간행을 합산하지 않았다. timeline의 미공급 Wh는 위성별 누적값이며 마지막 값이 총량이다. budget에는 확정 촬영/기동이 없으므로 예산 잔량이 충분해 보여도 해당 일정의 최종 가능 판정이 아니다. verify는 전체 0..duration_s를 재계산하고, 초기 하한 미달·미공급·선택적 구간 평균 부하 한계 초과를 위반으로 기록한다.

부족 일정의 최초 위반 출력 시각은 **7180 s**이며 이는 `[7170,7180)` 미공급 발생 조각의 **끝**이다. 정확한 전기적 brownout 시각이 아니다. SOC는 운용 하한에서 보호되므로, 부족이 있어도 출력 SOC가 0.3 아래로 내려가지 않는 것이 정상이다. 최종 SOC 회복만으로 앞선 미공급을 지우지 않는다.

충분 일정은 초기 궤도 최저 0.674744 이후 완전한 각 궤도에서 0.95에 다시 충전된다. 두 번째~열다섯 번째 완전 궤도의 최저는 약 0.80319..0.80322다. 부족 일정은 두 번째 궤도부터 0.3에 반복 도달하며 이후 미공급이 누적된다. 이 24시간 결과만으로 계절·다일·수명 전체의 지속 가능성을 보증하지 않는다.

일조 발전은 **72.978..73.019 W**, 24h 일조 14.79277 h, 전체 평균 발전 **44.994 W**(한 궤도 약 45.6 W)다. 제안서 표 11의 **25 W는 평균 소비전력**이므로 평균 발전량과 수치 일치를 요구하는 비교는 잘못이다. 일조 비율 약 2/3와 개념 여유계수 2를 적용한 발전 요구량은 25/(2/3)×2 = **약 75 W**다. 현재 약 73 W는 가정한 면적·효율·열화·버스 전달효율에서 계산한 버스 출력이며, 제안서의 70–80 W 발전 능력과 비교하려면 패널 정격·BOL/EOL·버스 측 기준을 먼저 맞춰야 한다. 부품 선정과 요구 여유 충족은 아직 입증되지 않았다. 충분/부족 일정 최대 **구간 평균** 부하는 각각 79/80 W다. 전압·전류·충방전 전력 한계 자료가 없으므로 이 값으로 공급 피크 하드웨어 적합성을 주장하지 않는다.

## 제안서 표 11의 부하 예산 대응

피드백에 따라 평균 소비와 발전 요구량을 분리했다. 제안서 표 11의 가동률을 전기부하 검증용으로 옮기면 다음과 같다. 작동 전력과 가동률은 제안서의 개념설계 가정이며 실측값이나 선정 부품의 보증값이 아니다.

| 제안서 부하 | 작동 전력 W | 가동률 | 평균 소비 W | 24h 요구 Wh | 모델 대응 |
| --- | ---: | ---: | ---: | ---: | --- |
| 탑재체·검출기 냉각 | 20 | .15 | 3 | 72 | observation_schedule 촬영 구간에 +20 W |
| 자세제어계 | 8 | 1 | 8 | 192 | 상시 baseline에 포함 |
| 탑재 컴퓨터 | 8 | 1 | 8 | 192 | 상시 baseline에 포함 |
| S밴드 | 5 | .30 | 1.5 | 36 | communication 주기 부하 |
| X밴드 | 20 | .10 | 2 | 48 | communication 주기 부하 |
| 열 제어·기타 | 5 | .50 | 2.5 | 60 | auxiliary 주기 부하 |
| 합계 | | | **25** | **600** | 상시16 W + 가동률 부하 |

별도 `config/model_parameters.json`은 하드웨어·효율·정책을 모두 명시하고 루트 통합기의 model 모드에서 budget/verify에 같은 설정을 전달하기 위한 기준이다. `periodic_loads`는 통신·보조 부하를 일정으로 풀어 계산한다. 명목 궤도 블록마다 duty_fraction/phase_fraction을 적용하고 마지막 부분 블록도 그 길이로 축소하여 정확한 가동률을 유지한다. 실제 통신 가시성이나 온도에 따른 히터 제어를 재현하는 것은 아니다.

제안서 대응용 별도 budget은 촬영을 제외하므로 이론 소비 **528 Wh/24h(22 W)**, 촬영 가동률 15%를 넣은 verify는 **600 Wh/24h(25 W)**가 기준이다. 두 작업의 parameters는 동일하며 촬영 부하는 일정에서만 결정한다. 첫 포착·추가 전환 Wh는 이 표의 8 W ADCS 예산과 별도로 입증되지 않았으므로 대응 사례에서는 0이라는 명시적 제외 가정을 둔다. 실제 ADCS가 공급하는 추가 기동 비용이나 실제 촬영 일정을 쓰면 25 W를 넘을 수 있으며, 그때의 차이를 감추기 위해 baseline을 줄이지 않는다.

이 대응은 제안서 부하 합계와 코드 사이의 추적성을 보완한다. 실제 임무 일정·부품 선정·열 및 전류 피크·요구 여유 충족 판정은 후속 검증 범위다. 새 사례의 실행 결과와 회귀 검증은 별도 기록하며 위 초기 사례의 수치나 그래프를 덮어쓰지 않는다.

동일한 24시간 발전·부하 trace에 종료 저장량을 다음 주기의 초기값으로 넘기는 반복 시험은 초기 충전량이 부족을 가리는지 확인하는 시험이다. 이는 실제 연속 3일의 궤도·태양·일정을 전파한 결과가 아니며, 한 번의 `feasible=true`로 다일 지속 운용을 보증하지 않는다.

## 발전·부하·SOC 그래프와 진단

아래 그림은 실제 계산 trace의 조각별 발전/부하 W, SOC, 누적 발전/수요 Wh 및 폐기/미공급 Wh다. W는 조각 중점 평가를 계단으로 표시했다. SOC 점선은 0.3/0.95 운용 범위다. 독립 파일 SVG와 PNG를 함께 보관했다.

![24시간 충분 일정의 발전·부하·SOC·누적 Wh](figures/24h_verify_sufficient_sat-model-A.png)

![24시간 전력 부족 일정의 발전·부하·SOC·누적 Wh](figures/24h_verify_shortage_sat-model-A.png)

[24h budget 그래프](figures/24h_budget_baseline_sat-model-A.svg) · [한 궤도 verify 그래프](figures/one_orbit_verify_sufficient_sat-model-A.svg) · [원본 진단 summary.json](../outputs/analysis_validation_v1/summary.json) · [민감도 JSON](../outputs/analysis_validation_v1/sensitivity.json) · [수렴 JSON](../outputs/analysis_validation_v1/convergence.json). 각 trace CSV도 같은 분석 폴더에 있다. 계약 반환 키에는 그래프나 진단을 넣지 않았다.

## 해석해·실패 조건·수렴 검증

초기 배포 검증 `python -m unittest discover -s tests -v`: **26개 통과**. 피드백 반영 후 현재 결과는 아래의 추가 검증 기록을 따른다. 원래 인터페이스 검사를 유지했다.

| 독립 검사 | 기대값·검증 내용 | 결과 |
| --- | --- | --- |
| 일정 발전·부하 해석해 | 60 Wh 초기, 발전65/부하25 W×900 s, ηc=.9 → 69 Wh, 충전 손실1 Wh | 일치 |
| 일정 부족 해석해 | 80 Wh 초기, 발전10/부하28 W×1800 s, ηd=.9 → 70 Wh, 손실1 Wh | 일치 |
| 야간 방전·reserve | 48 Wh 초기, 36 W×1h → 저장36 Wh, 미공급25.2 Wh, 손실1.2 Wh | 일치 |
| 충전 상한 | 110 Wh 초기, 순발전80 W×1h → 저장114 Wh, 폐기75.555556 Wh | 일치 |
| 낮은 초기 SOC | 저장24 Wh가 floor36 Wh 미만이면 방전하지 않고 25 Wh 수요를 미공급으로 보존 | 일치 / 위반 |
| 부하 이벤트·기동 | 모드별 지속시간 합계, 통신 중복 합산, baseline 중복 없음, reference_time_s 변경 무영향 | 통과 |
| 식 진입·이탈 | 양수 발전과 0 W 모두 존재, 한 궤도 진입/이탈 확인 | 통과 |
| 독립 식 길이 | 적도 원궤도/고정 먼 점태양의 해석값2109.511041 s, 모델 유한 이동 태양2108.922500 s | 차이0.588541 s < 2 s |
| 태양 거리 sanity | 1월 약147 Gm < 7월 약152 Gm, 하지/동지 z 부호 | 통과, 정밀 행성력 대조는 아님 |
| 범위·입력 | 짧은 ephemeris의24h 외삽, 큰 gap, 누락정책, 비유한 값, 잘못된 통신 구조 | 명시 오류 |
| 계약·manifest | 반환키/스키마, 설정 불변, 입력해시, science 상태 유지 | 통과 |

해석적 식 길이 비교는 모델 태양 벡터로 beta를 구하고 **독립 원궤도 식 길이 식**을 적용한 기하 대조다. 태양 벡터 자체를 독립적으로 인증하지는 않는다.

두 verify 일정 모두 integration과 eclipse search를 **함께** 40/20/10/5초로 줄였다. ephemeris 절점 때문에 요청40초의 실제 최대 조각은30초, 나머지는 각각20/10/5초다. 결과는 모든 격자에서 판정이 같았다. 5초 결과 대비 오차:

| 요청 step s | 충분 발전 Wh 차이 | 충분 최종 저장 Wh 차이 | 부족 발전 Wh 차이 | 부족 미공급 Wh 차이 |
| ---: | ---: | ---: | ---: | ---: |
| 40 | +1.33924e-6 | +2.16e-10 | +1.33014e-6 | −1.08277e-6 |
| 20 | +6.41080e-7 | +6.96e-13 | +6.37686e-7 | −5.19382e-7 |
| 10 | +1.75341e-7 | 0 | +1.74833e-7 | −1.42381e-7 |
| 5 | 0 | 0 | 0 | 0 |

기본 요청20초/search10초의 유효 최대 조각은10초다. 식 경계는 양끝·중점 부호 탐지 후 이분법(시간폭1e-7 s 이하)으로 분할한다. 매우 짧은 grazing eclipse는 탐지 세 점 사이에 들어가면 누락될 수 있다. 이 사례의 수렴과 표본 간격은 모든 궤도/접선 상황에 대한 오차 보증이 아니다. 태양/식 물리 근사 오차는 위 수치 차이보다 크며 별도 정밀 환경 대조가 필요하다.

## 민감도

독립 분석에서 원래 parameters를 복사해 한 요인씩 변경했다. 1.1.0 기본 budget/verify 요청을 서로 다른 설정으로 실행하지 않았다. 효율 변화는 충·방전 효율을 함께 변경했다.

| 변수 | 값 | 충분 최저 SOC / 미공급 Wh | 부족 미공급 Wh |
| --- | --- | --- | --- |
| 용량 Wh | 60 / 120 / 240 | .54949 / .67474 / .73737, 모두0 Wh | 325.437 / 298.437 / 244.437 |
| 충·방전 효율 | .8 / .9 / 1.0 | .65909 / .67474 / .68727, 모두0 Wh | 367.221 / 298.437 / 222.267 |
| 패널 열화 인자 | .7 / .85 / 1.0 | 모두 .67474, 0 Wh | 459.784 / 298.437 / 144.984 |
| 초기 SOC | .31 | .3 / **12.447623 Wh** → 불가 | 351.357 |

충분 일정에서 열화 인자가 달라도 초기 식에서의 최저 SOC가 같고 일조 때 상한으로 회복되므로 최종 저장량이 같을 수 있다. 대신 폐기량은158.762→349.327→539.891 Wh로 달라진다. 이는 열화가 영향 없다는 뜻이 아니다. 부족 일정은 용량240 Wh·효율1.0·열화1.0의 각 단독 변경에서도 불가다. 민감도는 부품 성능 분포나 하드웨어 선정 근거가 아니다.

## 남은 범위와 통합 요청

실제 촬영 자세·패널 구동 한계·자체 그림자에 따른 발전 손실은 **미모델링**이다. 입사계수1은 낙관적 기준이다. 저차 JPL EM Bary 태양의 UTC/TDB 차이·달 오프셋·광행차/장동, 구형 지구·점태양의 반영/편평도/대기를 생략했다. 온도·히터 피드백·전압·전류·내부저항·MPPT/PDU 동특성·충방전 전력 제한·정밀 기동 전력파형도 검증하지 않는다. R05 전체 열전기 결합이나 Basilisk와의 동시 실행 대조를 수행한 것으로 표현하지 않는다.

실제 자세 이력과 패널 법선/구동/그림자, 초기 포착·시간별 ADCS 부하, 통신/히터 이벤트, 온도·전압/전류 자료와 진단 산출물 교환은 [INTEGRATION_REQUESTS.md](INTEGRATION_REQUESTS.md)에 필드·단위·미제공 동작·영향 소비자를 제안했다. 공통 규격을 임의로 확장하지 않았다.

## 독립 배포 확인

`scripts/package_delivery.py`로 `power/` 최상위가 들어 있는 ZIP을 생성한다. 소스·요청·fixtures·검증 문서·그림·7개 CLI manifest와 산출물·분석 trace를 포함하고 `.venv`, `.venv-analysis`, 캐시, 테스트 임시 폴더는 제외한다.

```powershell
python scripts/package_delivery.py --output dist/power_model_v1.1.0.zip
```

검증용 ZIP을 `outputs/package_extraction_check/power/`에 풀어 model 24h 충분 요청과 fixture verify를 실행했고 둘 다 종료 코드0이었다. 추출본에서 전체26개 테스트와 보호파일39개·요청5개·manifest7개·산출물11개의 검사를 다시 통과했다. 독립 jsonschema Draft202012 검사도 11개 산출물에 통과했다. 최종 ZIP은 같은 검증 소스/데이터와 이 배포 확인 기록을 포함한다. 원래 상위 `methane_project/dist/`는 수정하지 않고, 자신의 폴더 안 [dist/power_model_v1.1.0.zip](../dist/power_model_v1.1.0.zip)에 새 배포본을 저장한다. SHA-256은 옆 `.zip.sha256` 파일에 기록한다. 재생성할 때 출력 파일명을 새로 지정한다.

## 피드백 반영 후 추가 실행 기록

평균 소비25 W의 해석과 통합 설정 누락을 수정했다. `integrate_energy`, `solar_vector`, `Ephemeris`, `_environment`, `_mesh`, `run_model`의 함수/클래스 AST가 초기 ZIP과 같고, 기존 모델 요청5개의 계약 출력도 이전 결과와 정확히 같다. [회귀 대조](../outputs/feedback_regression.json). 제안서 대응에 필요한 선택 주기 부하와 보조 부하 회계만 추가했다. 기본 예제·fixtures·계약39개 보호 파일은 그대로다. 이번 피드백 수용 범위에서 루트 `run_pipeline.py`에는 model 설정 파일 선택/전달과 `--power-parameters` 옵션만 연결했고 공통 SDK·스키마 및 `power/run.py`는 바꾸지 않았다.

새 설정은 `power/config/model_parameters.json`이다. 예전 불완전한 fixture parameters를 model 통합에 쓰지 않는다. 모든 임무 위성에 같은 부하 정책을 독립 적용하고, budget과 verify는 같은 JSON과 해시를 사용한다. 별도 입력 없이 실행한 standalone `power/run.py --mode model`의 기본 fixture 요청 오류는 유지한다. 실제 계산에는 완전한 요청을 `--input`으로 지정한다.

| 새 24h 사례 | 발전 Wh | 소비 Wh / 평균W | 충전손실 Wh | 방전손실 Wh | 상한폐기 Wh | 미공급 Wh | 최소SOC | 최종저장 Wh |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 표11 budget | 1079.864919 | 528 / 22 | 24.048118 | 20.832334 | 498.874746 | 0 | .701612315 | 104.109720 |
| 표11 verify | 1079.864919 | 600 / 25 | 32.808887 | 28.832334 | 411.267061 | 0 | .657808472 | 102.956637 |

verify는 `feasible=true`, `requires_replan=false`다. 두 작업의 설정 해시는 `201da4f4d5578a4ad17793c0929a881230630287e0a150044c4bfb99e5c3dbbb`. 초기96 Wh 기준 수지 잔차는3.57e-11 Wh 이하, 독립 부하합 오차는2.06e-11 Wh 이하. [새 분석 결과](../outputs/proposal_feedback_validation/summary.json) 및 [발전·소비·SOC 그래프](../outputs/proposal_feedback_validation/proposal_verify_sat-model-A.svg). 부품 실증이나 제안서 요구 여유 달성을 뜻하지 않는다.

```powershell
# power 폴더
python scripts/generate_proposal_cases.py
python run.py --mode model --input examples/proposal_cases/request_budget.json
python run.py --mode model --input examples/proposal_cases/request_verify.json
python -m unittest discover -s tests -v
python scripts/analyze_proposal.py --output outputs/proposal_analysis_NEW
python scripts/verify_delivery.py --runs docs/feedback_cli_runs.json
# methane_project 폴더
python -B -m unittest discover -s tests -p test_power_configuration.py -v
python -B -m unittest discover -s tests -p test_v11_integration.py -v
python -B tools/sync_interfaces.py --check
python run_demo.py --output power/outputs/fixture_NEW --run-id fixture_NEW
python run_pipeline.py --mode model --output power/outputs/model_NEW --run-id model_NEW
```

현재 검증: **전력33개·설정 선택3개·기존1.1.0통합7개 테스트 통과**, fixture6단계 통과. 실제 model통합은 orbit→ADCS→power budget→scheduling→power verify의5단계를 완료했다. 전력 두 결과는 interface=passed, science=not_assessed와 같은 설정 해시를 보존했다. 마지막 methane 단계는 `Scene does not match a scheduled observation`으로 중단됐다. 외부 장면의 observation ID와 실제 생성 일정의 불일치이며 해당 분야 코드는 이번에 바꾸지 않았다. 전체 model통합 성공으로 기록하지 않는다. [통합 실패 기록](../outputs/feedback_pipeline_model/integration_failure.json)을 보존했다. 전력verify의 조건부 Wh 판정은 true이며, 새로운 표11 대응 사례와 실제 관측 일정의 평균 부하는 구분한다.

[전력 Notion 페이지](https://app.notion.com/p/41637b33a10d816f8395d6a2acdec196)의 상태·25 W 해석·추가 검증·남은 범위를 실제 실행 후 갱신했다. 공통 Notion은 바꾸지 않았다.

피드백 반영 배포본은 [dist/power_model_v1.1.0_feedback.zip](../dist/power_model_v1.1.0_feedback.zip)이다. 초기 ZIP은 보존했다. 새 ZIP은 power 폴더의 설정·사례·코드·검증 자료를 포함한다. 현재 작업공간 루트의 `run_pipeline.py` 설정 연결은 power 단독 ZIP 밖의 변경이므로, 이전 루트 프로젝트에 power만 교체할 때는 이 문서의 model 설정 선택 연결도 함께 반영해야 한다.
