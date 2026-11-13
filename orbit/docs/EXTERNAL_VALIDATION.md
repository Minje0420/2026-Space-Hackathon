# GMAT 외부 검증

## 설치와 실제 외부 실행 확인

NASA GMAT R2026a의 공식 Windows 포터블 배포판을 `validation/gmat/vendor/`에 설치했다. [NASA 소프트웨어 카탈로그](https://software.nasa.gov/software/GSC-19640-1) 및 [NASA 공식 릴리스](https://github.com/nasa/GMAT/releases/tag/R2026a)가 안내하는 [SourceForge 배포판](https://sourceforge.net/projects/gmat/files/GMAT/GMAT-R2026a/)을 사용했다. 전역 환경은 변경하지 않았다.

실행 파일은 `validation/gmat/vendor/bin/GmatConsole.exe`이며 SHA256은 `36c880ad6c3f5e69b2e7e90c9d9cec4086eced9c1073fc5b289966d54db15f5f`이다. 원본 403,517,137-byte ZIP의 SHA256은 `f7b00bdeb51e75f5f0a93380a97109f0505e75396f69a43cd5583c21f5fed9fc`이다. 해시는 로컬 무결성 식별자이며 공급자의 별도 서명을 뜻하지 않는다.

공식 배포판의 `docs/help/html/CommandLine.html`과 실제 실행 파일의 `--help`를 대조했다. `--help`, `--version`, 60초 지구 점질량 설치 smoke를 실제로 실행했고 모두 종료 코드 0이었다. GMAT의 원본 위치·속도 출력과 명령·로그를 `validation/gmat/install_evidence/`에 남겼다. 빌드 표시 날짜는 `Mar 26 2026 15:02:55`이다. 이 설치 smoke는 후술할 동일 조건 과학 비교의 완료를 의미하지 않는다.

실제 콘솔 호출 형식은 다음과 같다. 정식 검증 실행기는 실행마다 새 설정·로그·결과 경로를 생성한다.

```powershell
<orbit>/validation/gmat/vendor/bin/GmatConsole.exe --startup_file <배포판_bin/gmat_startup_file.txt> --logfile <새_GMAT.log> --run <생성한_case.script>
```

설치 절차, 실제 도움말 원본, 전체 배포 파일 체크섬과 환경 제약은 [INSTALLATION.md](../validation/gmat/INSTALLATION.md)에 있다. 현재 환경에서 선택 Python 3.12·MATLAB·Fmincon 플러그인은 로드되지 않았으나 핵심 전파 엔진은 실행됐다. 해당 경고는 원본 stdout에 보존했다.

## 별도 검증 CLI와 고정 기준

`validate_external.py --input 검증요청.json --output 새폴더`는 기존 `run.py`와 별개다. 입력 참조는 요청 JSON 위치 기준으로 해석하고 파일 SHA256, mission/parameters/contract/model-run 해시를 먼저 대조한다. 그 뒤 변경하지 않은 공통 SDK의 `load_inputs`를 실행한다. 기존 규격 1.1.0과 공식 출력 두 개, 공통 `validation.science=not_assessed`는 유지한다. 검증 결과는 별도 `validation_summary.json`에 기록한다.

본 비교 전 UTC **2026-11-13 05:48:12**에 `validation/gmat/criteria.json`을 고정했다. SHA256은 **`2d4529ebb8f41fa7f1e1c35b727315e3948492310df5a42810c8a32dbaaeb363`**이다. 이후 실패를 포함한 모든 시험에서 같은 파일을 사용했다.

| 항목 | 사전 기준 | 근거·범위 |
|---|---:|---|
| 위치 / 속도 최대차 | 1 m / 0.001 m/s | 기존 독립 구현 대조의 수치 예산. 실제 궤도 예측 정확도 상한이 아님 |
| 초기 위치 / 속도 | 0.001 m / 0.000001 m/s | Cartesian 텍스트·좌표·단위 초기 정합 검사 |
| 관측창 경계 / 지속시간 | 0.01 s / 0.02 s | 같은 기하 함수와 ≤0.001 s 근 찾기, 최대 5초 상태 보간의 예산 |
| 수렴 위치 / 속도 | 0.1 m / 0.0001 m/s | 주 비교 예산의 10% 이하 |
| 보고 시각·끝점 / 최대 보고 간격 | 0.00001 s / 5 s | 실제 SI 경과초 유지, 누락·중복·범위 밖 시각 검출 |

허용오차는 발표용 단순화 모델의 **구현 비교** 기준이다. 실제 임무 오차 허용량이나 하드웨어 성능을 역산한 값이 아니다. 시간창 개수도 일치해야 하며 스침 창을 임의로 제거하지 않는다. 검사 예외를 통과로 처리하지 않는다.

## 최종 실제 실행 결과

`outputs/gmat_external_final_20261113_v2/validation_summary.json`의 최종 상태는 **passed**다. 순서대로 네 사례를 실제 새로 실행했고 사례마다 5초·2.5초 설정의 GMAT 프로세스 두 개, **총 8개 외부 실행이 모두 종료 코드 0**이었다. 스크립트 생성이나 import만으로 통과를 기록하지 않았다. 각 사례의 보호 소스와 입력 파일 해시는 실행 전후 같았다. 실행한 소스45개는 사례별 `source_snapshot/`에 보존했다. v1의 발표 그림 색상·범례 정리 및 소스 사본 추가 후 v2에서 전부 다시 실행했으며 네 사례의 수치 metrics는 v1과 완전히 같다.

| 실제 1일 사례 | 위치 최대차 m | 속도 최대차 m/s | 관측창 자체/GMAT | 시작·종료 최대차 s | 판정 |
|---|---:|---:|---:|---:|---|
| 2체·500 km·1기 | 0.007892854 | 8.751750e-6 | 4 / 4 | 2.799716e-7 | passed |
| 고정 CIP J2·500 km·1기 | 0.008056240 | 9.031702e-6 | 4 / 4 | 2.455890e-7 | passed |
| 원래 500 km·3기 | 0.008146518 | 9.178603e-6 | 4 / 4 | 2.455890e-7 | passed |
| 변경 650 km v4·3기 | 0.008181058 | 8.899111e-6 | 12 / 12 | 2.557426e-7 | passed |

표의 최대차는 각 사례의 5초·2.5초 실행 중 큰 값이다. 같은 관측 함수의 경계 오차가 상쇄된 차이를 µs 미만의 독립 관측 시각 정확도로 해석하지 않는다. 실제 요청은 탐색60초·경계허용치1e-5초·프레임보간10초를 사용했다.

| 수렴 시험 | 위치 최대차 m | 속도 최대차 m/s |
|---|---:|---:|
| 2체 외부5/2.5초 및 보간 | 0.001251422 | 1.408531e-6 |
| J2 1기 외부5/2.5초 및 보간 | 0.001278129 | 1.454914e-6 |
| 500 km 3기 외부5/2.5초 및 보간 | 0.001286195 | 1.463862e-6 |
| 650 km 3기 외부5/2.5초 및 보간 | 0.001271954 | 1.389238e-6 |
| 자체120/60초, 네 사례 중 최대 | 0.000120397 | 1.306189e-7 |

RMS·초기 상태 차이·시각별 성분·지속시간 차이는 각 사례의 `validation_summary.json`, `state_comparison.csv`, `refined_state_comparison.csv`, `window_comparison.csv`에 있다. 사례별 원본 GMAT 보고서·COF·FK·명령·stdout/stderr도 같은 폴더에 보존했다. 선택한 epoch에서 자체 오프라인 IERS 조회 status는 모두 **0(IERS B)**였으며 범위 밖 끝값 근사를 사용하지 않았다.

## 시험 입력

최종 시험은 `01_two_body → 02_j2_frozen_cip → 03_original_500km → 04_changed_650km_v4` 순서다. 모두 UTC **2025-06-21T00:00:00Z**, **86400 SI초**, 합성 점 표적 **36°N·127°E / 36.5°N·128°E**, off-nadir ≤30°, 태양 고도 ≥30°, cloud_fraction=0의 **맑음 가정**이다.

- 2체·J2 격리 시험: 500 km·40°·위성 1기, RAAN/u=0/0°.
- 원래 500 km 대조군: 3기·40°, RAAN=0/120/240°, u=0/0/0°.
- 변경 650 km v4: 3기·40°, RAAN=0/1/2°, u=0/0/0°. 동결 v4의 실제 배열을 새 요청에 복사했으며, 원본의 오래된 설명 문자열만 교정한 내역과 원본 해시를 보존했다. 궤도 비교는 roll·ADCS·105초 노출의 재검증이 아니다.

`src/dynamics.py`의 실제 Cartesian 초기 상태를 사용한다. m·m/s는 각각 1000으로 나누고, GM=3.986004418e14 m³/s²는 398600.4418 km³/s²로 변환한다. 적도 반경 6378137 m, J2geo=1.082629821313e-3을 사용한다. GMAT 기본 JGM2/EGM2008 파일을 사용하지 않고, 정규화 C20=−J2/√5의 COF를 생성해 degree2/order0만 켠다. 양쪽 모두 항력·J3 이상·비축대칭항·제3체·SRP·조석·상대론을 제외한다.

UTC epoch는 Astropy의 두 부분 TAI JD에서 GMAT의 **JD−2430000.0** 형식으로 변환한다. 이 사례 값은 `30847.5004282407407407`이며 일반 MJD와 다르다. GMAT 내부 A1 변환은 GMAT가 수행한다. 실제 출력 `ElapsedSecs`를 그대로 비교하며 명목 격자로 몰래 반올림하지 않는다. 끝점의 10 µs 이하 수치 표현 차이만 명시적 Taylor 평가·보간 끝점 허용으로 처리한다.

GMAT 기본 `MJ2000Eq`를 GCRS와 동일시하지 않는다. 입력·보고 좌표는 ICRF 축을 쓰는 사용자 좌표계이고, 내부 FK5↔ICRF 처리는 GMAT에 맡긴다. 비상대론적 지구중심 설계 범위의 축 정합이며 상대론적 GCRS/BCRS 변환 검증은 아니다.

**고정 CIP J2 정합:** 자체 모델은 epoch의 `erfa.c2i06a(TT)[2]`를 고정한다. GMAT의 `FrozenEarth` custom Planet은 NAIF399와 공식 DE405 SPK를 쓰고, SPICE `J2000`/ICRF에 대한 고정 TK 프레임의 z축을 그 CIP로 생성한다. 입력·보고·중앙체의 원점은 모두 **FrozenEarth**로 맞춘다. 기본 Earth의 DE405 원점과 custom SPK 원점을 섞어 상태를 빼지 않는다. FK는 열 우선 행렬이며 축대칭장이라 x/y 회전 선택은 가속도에 영향을 주지 않는다. 상태·축을 결과에 맞춰 피팅하거나 자체 전파 코드를 바꾸지 않았다. 각 설정에 FK/SPK의 실제 해시를 기록한다.

지상 변환과 태양은 양쪽 궤적에 동일한 자체 IAU2006/2000A·UT1·극운동·WGS84·ERFA 정책을 적용한다. 번들 IERS 파일·윤초 파일 해시와 EOP 범위 상태를 summary에 기록한다. 선택한 2025년 사례와 범위 밖 2026년 끝값 정책을 혼동하지 않는다.

## 실행과 수렴

GMAT RungeKutta89, Accuracy=1e-12, 실제 최대 적분 간격 **5초 / 2.5초**로 별도 실행한다. 매 보고 시각마다 전파를 다시 시작하지 않고 **단일 Propagate**에서 ReportFile이 실제 적분 시각을 자동 기록한다. 파서는 실제 헤더·7개 열·좌표·단위·유한값·단조 시각·기간·최대 간격을 검사한다. 위치는 위치/속도 Hermite, 속도는 GMAT 속도의 cubic 보간을 사용한다. 위치 보간을 미분해 시각 양자화 잡음을 속도 오차로 증폭시키지 않는다. 1초 공통 평가 격자에서 5/2.5초 실행·보간 차이를 검사한다. 자체 DOP853의 최대 간격 120→60초 비교도 별도로 수행한다.

```powershell
cd C:\SPACE\methane_project\orbit
.venv/Scripts/python.exe -X utf8 tools/run_external_suite.py --output outputs/gmat_external_replay_NEW
.venv/Scripts/python.exe -X utf8 validate_external.py --input examples/external_validation/04_changed_650km_v4.json --output outputs/gmat_650_replay_NEW
.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests -v
.venv/Scripts/python.exe run.py --mode fixture --output outputs/fixture_NEW
.venv/Scripts/python.exe run.py --mode model --input examples/external_validation/03_original_500km_model.json --output outputs/model_500_NEW
```

매번 존재하지 않는 새 출력 경로를 사용한다. 선택 배포판은 요청의 `gmat.executable` 상대경로나 현재 프로세스의 `GMAT_EXECUTABLE`로 지정한다. 다른 네 분야 폴더를 import하거나 해당 절대경로에 의존하지 않는다. 독립 요청·동결 원본 사본·생성기·기준 파일은 모두 orbit 안에 있다. 의존성은 기존 고정 `requirements.txt`와 orbit `.venv`를 사용하며 새 패키지는 추가하지 않았다.

## 실패 기록과 해석

- 최초 반복 Propagate 방식의 1일 2체 결과는 위치 **8.504549 m**, 속도 **0.00941270 m/s**로 실패했다. 5→2.5초 반복 전파에서도 차이가 증가했다. 단일 연속 전파와 별도 해석적 원궤도 대조로 반복 초기 epoch의 부동소수 표현 누적 문제를 확인했다. 실패 원본은 `outputs/gmat_external_20261113/01_two_body_v1/`에 보존했다. 기존 orbit 전파의 오류로 단정하지 않았고 허용오차도 넓히지 않았다.
- 연속 전파이지만 native GMAT Earth 축을 사용한 J2는 위치 **1.429355 m**, 속도 **0.00158211 m/s**로 실패했다. 고정 epoch CIP와 시간별 지구축은 다른 힘 모델이다. 이 사례는 `02_j2_probe.json`과 `outputs/gmat_external_20261113/02_j2_probe_v2/`에 보존했다. 계수만 맞추고 동일 모델이라고 판정하지 않았다.
- 실행 파일 없음·권한·startup 누락은 blocked, 실행 실패·timeout·누락/손상 출력·좌표/단위/해시/시각 불일치는 failed로 검출한다. 0 종료코드라도 GMAT 오류 문구·출력 검사를 통과해야 한다. mock 테스트는 오류 경로 검사이며 GMAT 실행의 과학 근거로 사용하지 않는다.
- 현재 전체 unittest는 **50개 통과**했다. 기존 27개를 약화하지 않고 외부 오류 경로 23개를 추가했다. 최종 소스 실행 로그는 `outputs/gmat_external_20261113/unit_tests_release.log`다. 기존 fixture·500/650 km model CLI·독립 동역학/관측 기하 검사는 `outputs/gmat_regression_20261113T054746_950518Z/`에서 모두 종료 코드 0이다. 새 500/650 km CSV 4개는 대응 동결 v4와 바이트 SHA256이 동일했고 보호 파일 35개도 불변이었다.

## 독립 재감사와 orbit 단독 실행

`outputs/gmat_external_audit_20261113_v2/validation_summary.json`도 **passed**다. 주 비교 코드와 별도로 표준 라이브러리만 쓰는 `tools/audit_external_outputs.py`가 **363개 산출물 SHA256**, 사례별 보호 소스45개, **8개 실제 외부 실행·16개 원본 보고서·414,736개 상태 행**, 초기 상태·좌표/단위·시간·FK 축·지원 kernel 해시를 검사했다. 비교 CSV의 벡터 norm/RMS/최대차, 창 JSON↔CSV의 경계·지속시간을 다시 계산해 summary와 대조했다. 별도 해석적 2체 해와 GMAT 원본 상태의 최대차는 **0.007801943 m / 8.67855e-6 m/s**였다. J2 보존량은 독립 진단이며 또 하나의 전체 J2 궤적 기준으로 과장하지 않는다. 공식 model CLI의 반환 키 두 개, 5초 출력과 `science=not_assessed`도 다시 확인했다.

```powershell
.venv/Scripts/python.exe -X utf8 tools/audit_external_outputs.py --input outputs/gmat_external_final_20261113_v2 --output outputs/gmat_audit_NEW --regression outputs/gmat_regression_20261113T054746_950518Z
```

다른 네 분야·루트 SDK/contracts/config를 복사하지 않은 **새 orbit 소스/입력 사본**에서도 650 km 1일 검증 CLI를 실제 실행해 통과했다. `PYTHONPATH`를 제거하고 별도 공식 GMAT 설치 경로만 프로세스 환경으로 전달했다. 결과는 `outputs/gmat_standalone_20261113_v1/validation_summary.json`과 그 안의 `orbit/outputs/standalone_650km/validation_summary.json`에 있다. 기존 고정 Python 패키지와 GMAT 설치를 재사용했으며 새 PC의 패키지 설치 시험으로 표현하지 않는다.

```powershell
.venv/Scripts/python.exe -X utf8 tools/run_external_standalone_smoke.py --source-snapshot outputs/gmat_external_final_20261113_v2/01_two_body/source_snapshot --output outputs/gmat_standalone_NEW
```

## 그림과 발표 범위

각 최종 사례의 `figures/groundtrack.png`, `state_errors.png`, `observation_windows.png`와 SVG, `captions_ko.md`를 제공한다. 지상 궤적과 표적 표시는 같은 ITRS 지심 위도로 통일했다. 그림의 재생성은 새 경로로 수행해 원본 해시를 보존한다.

```powershell
.venv/Scripts/python.exe -m validation.gmat.plots --output outputs/gmat_external_final_20261113_v2/04_changed_650km_v4 --figures-output outputs/gmat_figures_NEW
```

관측창은 **GMAT 궤적을 같은 자체 관측 기하 함수에 넣은 전파 민감도 대조**다. 독립 GMAT 관측 기하·태양/가림 모델 검증은 **not_run**이다. 이 비교로 장기·계절 궤도 예측 정확도, 실제 시설의 2회/일 보장, 일반적 SSO 대비 2.5배, ADCS/105초 촬영·메탄 검출 성공을 주장하지 않는다. 세부 출처·논문 적용/비재현 범위는 [EXTERNAL_REFERENCES.md](EXTERNAL_REFERENCES.md), 통합 전달 범위는 [INTEGRATION_HANDOFF.md](INTEGRATION_HANDOFF.md)에 있다.
