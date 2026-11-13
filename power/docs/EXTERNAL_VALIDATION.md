# Basilisk 전력 런타임 외부 검증 기록

검증 시도일: 2026-11-13. **최종 상태는 `blocked`이며 실제 Basilisk 런타임 검증은 완료하지 못했다.** 별도 가상환경에 고정 버전 패키지를 설치하지 못해 4개 외부 전력 모듈의 실행 증거와 외부 원시 결과가 없다. 자체 모델의 계산값이나 단위 테스트 통과를 외부 시뮬레이터 성공으로 바꾸지 않았다.

[최종 집계](../outputs/basilisk_external_20261113_final/validation_summary.json)는 총 **13개 사례 중 11개 `blocked`, 2개 `not_run`**, `actual_runtime_completed_cases=0`, 실제 Basilisk 버전 목록은 빈 목록이다. 아래 내용은 작성한 실행 경로, 확인한 범위, 설치 차단 근거 및 후속 재현 방법을 기록한다.

## 변경·보존 범위

외부 검증은 기존 `run.py`와 별도인 `validate_external.py`로 실행한다. 추가 파일은 `validation/basilisk/`, 외부 검증 테스트, 이 문서와 [INTEGRATION_HANDOFF.md](INTEGRATION_HANDOFF.md), [EXTERNAL_REFERENCES.md](EXTERNAL_REFERENCES.md), 새 출력 폴더에 한정한다. 기존 `src/model.py`, `run.py`, `_interface/`, 설정, 입력, fixtures 및 기존 `docs/VALIDATION.md`를 수정하지 않았다. [보존 전 해시](../validation/basilisk/preserved_before.json)의 **57개 파일을 대조하여 변경 0개**를 확인했다. 루트 통합기·다른 분야 코드·기존 함수 분리 실행 감사 기록도 이 검증에서 변경하지 않았다. Notion 3개 참고 페이지는 읽기만 했으며 갱신하지 않았다. GitHub에 게시하지 않았다.

기존 v2.12.2 계산 함수를 분리 컴파일한 감사는 그 범위를 유지한다. 함수 분리 실행, import 성공, 어댑터 단위 테스트, 실제 task/process 실행은 서로 다른 증거다. R05 전체 열전기 모델을 실행·재현했다고 표현하지 않는다. 출처·고정 배포물·재현 범위의 근거는 [EXTERNAL_REFERENCES.md](EXTERNAL_REFERENCES.md)에 정리했다.

## 실행 구조와 현재 확인 수준

`validation/basilisk/runtime.py`에는 다음 실제 모듈을 `SimulationBaseClass`의 process/task에 등록하고 native 메시지를 연결하는 경로를 작성했다.

```text
prescribed spacecraft/Sun geometry ──→ eclipse.Eclipse
                  └────────────────→ simpleSolarPanel.SimpleSolarPanel
eclipse shadow factor ──────────────→ simpleSolarPanel.SimpleSolarPanel
requested baseline/events ──────────→ simplePowerSink.SimplePowerSink
panel/sink node messages ───────────→ simpleBattery.SimpleBattery
native eclipse/panel/sink/battery messages ──→ recorders
```

입력 어댑터는 위치·속도·태양 위치·자세·요구 부하만 공급하도록 작성했다. 자체 발전 W나 자체 SOC 시계열을 외부 모듈의 결과로 주입하는 경로는 사용하지 않는다. 태양 위치는 같은 저차 근사를 공유하는 통제 입력이며 독립 행성력 검증이 아니다. 기동 비용은 기존과 같이 baseline 위 추가 버스 Wh를 구간 W로 나눈 값이고 baseline을 중복해서 더하지 않는다.

다만 현재 실행은 `import Basilisk`에서 종료됐다. 실제 설치 환경에서 Python `SysModel` callback, 메시지 연결, `task.TaskData.TaskPeriod` 변경, native recorder 속성·호출 순서·실행 시각이 정상 작동하는지는 아직 확인하지 못했다. 어댑터 코드가 존재한다는 사실을 이 API 경로의 검증 성공으로 해석하지 않는다.

본 실행 당시 기록된 소스5개의 SHA와 정확히 일치하는 바이트를 [실행 버전 보관](../validation/basilisk/environment/source_at_main_run_20261113/source_versions.json)에 보존했다. 이후 현재 CLI에는 중단된 집계만 마무리하는 helper를, 입력 어댑터에는 ADCS 공통 ephemeris/mission 해시 바인딩 호환을 추가했다. 원본 실행 기록의 해시를 현재 소스 해시로 바꾸지 않았다. 두 보완을 포함한 현재 소스의 단위 테스트54개를 별도로 실행했으며 외부 계산을 다시 수행한 것으로 표현하지 않는다.

## 환경 설치 시도와 원본 로그

| 항목 | 확인 내용 |
| --- | --- |
| 환경 | Windows x86-64, Python 3.13.9, `power/.venv-basilisk` 별도 환경 |
| 고정 요구 | `bsk==2.12.2`, NumPy 2.3.5, matplotlib 3.10.6; [별도 requirements](../validation/basilisk/requirements.txt) |
| 공식 배포물 확인 | `bsk-2.12.2-cp39-abi3-win_amd64.whl`, 공식 metadata상 Python 3.9 이상·3.15 미만 지원 |
| 공식 wheel SHA-256 | `db43095b1bf3fdc484289eeca8fa2798cefae54b2200ae2aa5539c3d941027a4` — 실제 다운로드 파일은 확보하지 못함 |
| 설치 차단 | 공식 PyPI metadata 요청이 `[WinError 10061]` 연결 거부로 실패. `PIP_NO_INDEX=1` 상태의 offline wheel 디렉터리에 필요한 배포물이 없어 설치 실패 |
| import probe | `ModuleNotFoundError: No module named 'Basilisk'` |
| 전역 환경 | 변경하지 않음. 프록시·네트워크 정책 우회나 전역 설치를 하지 않음 |

[installation_summary.json](../validation/basilisk/environment/attempt_20261113/installation_summary.json), [download.log](../validation/basilisk/environment/attempt_20261113/download.log), [install.stderr.txt](../validation/basilisk/environment/attempt_20261113/install.stderr.txt), [probe.stderr.txt](../validation/basilisk/environment/attempt_20261113/probe.stderr.txt), [freeze.stdout.txt](../validation/basilisk/environment/attempt_20261113/freeze.stdout.txt)를 보존했다. 설치 실패의 `No matching distribution found`는 이 offline 검색 범위에 설치 파일이 없다는 뜻이며, 해당 공식 버전이나 지원 wheel이 존재하지 않는다는 결론이 아니다. Python 버전 지원 metadata 확인도 실제 설치·실행 성공을 뜻하지 않는다.

## 사례와 실행 결과

새 wrapper 요청은 [cases/suite.json](../validation/basilisk/cases/suite.json)에 모았다. 1궤도의 실제 전체 기간을 포함하는 기존 합성 ephemeris와 일정은 보존하고 새 요청의 파일·mission·contract·parameters 해시 및 run ID를 다시 생성했다. 7개 budget/verify 요청 쌍은 각각 동일 parameters를 사용한다. 외부 step 설정은 검증 wrapper에 두어 기존 model의 parameters를 바꾸지 않는다.

| 사례 | 목적 | 외부 상태 |
| --- | --- | --- |
| normal_budget / normal_verify | 동일 하드웨어·상시/통신 수요, 확정 촬영·기동 포함 여부 대조 | 각각 `blocked` |
| eclipse_load | 초기 식 중 `[100,400)` s의 합성 추가80 W 부하 | `blocked` |
| imaging_maneuver_concentrated | 두 번의1500 s quantification과 추가 전환 비용 집중 | `blocked` |
| capacity_shortage | 명목20 Wh, 기존 SOC .3.. .95 및 초기.8로 용량 부족 | `blocked` |
| initial_low_soc | SOC .31로 reserve 위의 적은 잔량 | `blocked` |
| initial_below_floor | 초기SOC .2가 floor .3 미만; reserve-window 외부 표현 불가 | `not_run` |
| native_efficiency | 원래 충·방전 효율.9; native SimpleBattery와 정책 불일치 | `not_run` |
| attitude_independent | 독립 합성 quaternion에 따른 별도 고정 패널 실험 | `blocked` |
| normal_step4 / normal_step1 | normal 외부4/1초 대조, 기본2초와 수렴 확인 예정 | 각각 `blocked` |
| shortage_step4 / shortage_step1 | 부족 외부4/1초 대조, 기본2초와 수렴 확인 예정 | 각각 `blocked` |

자체 모델 진단은 13개 모두 계산해 저장했다. 예를 들어 eta1 normal_verify의 자체 발전71.970375 Wh·소비43.634570 Wh, capacity_shortage의 자체 미공급3.527623 Wh는 **자체 모델 결과**다. 대응 외부 값과 차이는 없다. 이 값들을 외부 계산 또는 외부 일치 결과로 사용하지 않는다.

마지막 shortage_step1은 보고서/그림 저장 도중 실행 세션이 끊겼다. 이미 저장된 원본 런타임 실패 로그와 자체 진단으로 보고서를 복구했고, 이를 위해 외부 엔진이나 에너지 계산을 재실행하지 않았다. 복구 사실은 해당 사례의 reason에 명시했다. 설치 실패를 성공으로 바꾸는 복구가 아니다.

## 배터리 정책의 동등화와 제외 조건

공통 시험은 충·방전 효율을1로 맞추고, 기존 명목용량 `C`, 하한 `F=C×SOC_floor`, 상한 `U=C×SOC_ceiling`을 다음과 같이 외부 배터리의0..capacity 좌표로 옮긴다.

```text
E_BSK[J] = (E_actual[Wh] - F[Wh]) × 3600
capacity_BSK[J] = (U[Wh] - F[Wh]) × 3600
E_actual[Wh] = E_BSK[J]/3600 + F[Wh]
SOC_nominal = E_actual[Wh]/C[Wh]
```

120 Wh·SOC .3.. .95·초기.8이면 외부 용량은78 Wh=280800 J, 초기 외부 에너지는60 Wh=216000 J다. 복원할 때 floor36 Wh를 더해야 명목SOC .8이 된다. 효율1만 맞추고 floor/ceiling을 무시하거나 외부의60/78 저장률을 명목SOC로 사용하면 같은 조건이 아니다.

초기 에너지가 floor 미만인 경우 외부 초기값을0으로 올려 가짜 에너지를 만들지 않고 `not_run`으로 남긴다. 원래 모델의 초기 위반·미공급은 그대로 보존한다. native SimpleBattery에는 배터리 충방전 손실 모델이 없으므로 효율.9 사례도 `not_run`이다. 자체 모델의 효율 손실을 외부 native 모델이 확인한 것으로 해석하지 않는다. 전압·전류·열·노화·전력 처리 피크는 이 매핑의 검증 범위가 아니다.

## 비교 기준과 독립성

[criteria.json](../validation/basilisk/criteria.json)은 본 사례 실행 전에 고정했으며 SHA-256은 `dcc8e81f91cea58c7c13eb65f5263273dace6c7bc0c6e15e642765cebd2ba3fe`다. wrapper와 각 결과 snapshot에 같은 해시를 남기고 결과를 본 뒤 허용오차를 키우지 않는다.

- 반영 밖 발전 절대 오차1e-6 W, 부하·수지·공통 외부 forcing 저장량 절대 오차1e-6 Wh, SOC 절대 오차1e-8, 부하 경계시각1e-6 s, 미공급 검출 기준1e-6 Wh를 선언했다.
- 기존 모델의 점태양 이진 식과 Basilisk의 유한 태양 원반 식은 반영에서 물리적으로 다르다. 태양·지구의 겉보기 각반경 `a,b`와 중심각 `c`에 대해 `abs(c-b)<=a` 접촉 영역을 입력 기하에서 먼저 정하고 그 구간의 무가림 발전 Wh 상한을 구한다. 여기에 `1e-6 + Pmax×Ntransition×dtmax/3600`의 수치 예산을 더한다. 저장·최저SOC·미공급/폐기 차이를 그 사전 예산과 함께 보고하도록 작성했다. 현재 외부 결과가 없어 실제 차이와 예산 판정은 미평가다.
- 외부가 계산한 발전 W를 자체 적분기에 동일하게 넣는 검사는 **조건을 맞춘 배터리 적분 비교**이며 독립 발전 검사가 아니다. 반영 밖 발전 비교, point/finite 물리 차이, 저장 적분 비교를 구분한다.
- normal/부족 각각 외부4/2/1초 수렴을 준비했으나, 실제 외부 실행이0건이므로 [convergence_comparison.json](../outputs/basilisk_external_20261113_final/convergence_comparison.json)의 상태는 `not_run`이다. 자체 모델의 반복 수치를 외부 수렴 결과로 읽으면 안 된다.

## 별도 자세 입력 실험

[attitude_independent.csv](../validation/basilisk/cases/attitude_independent.csv)는 Hamilton wxyz 능동 body→GCRS quaternion과 body 각속도 rad/s다. 0..5676.978028526 s를30초 표본과 끝점으로 포함하는191행이며, identity에서 body-z축45°로 바뀌는 독립 해석 입력이다. 실제 ADCS 출력이나 폐루프 자세 제어 결과가 아니다.

[metadata](../validation/basilisk/cases/attitude_independent.metadata.json)의 epoch, satellite, 단위, 규약과 trace hash를 검사하고 시간 증가·전체 범위·유한값·quaternion norm도 검사한다. 공통 입력 연결은 model_request SHA 또는 ephemeris/mission SHA 중 적어도 하나로 확인하고, 제공한 인식 가능 해시는 모두 검사한다. 실제 ADCS가 downstream power 요청의 해시를 모를 수 있으므로 공통 ephemeris/mission 바인딩도 허용한다. 인식하지 못하는 출처 해시는 형식과 provenance만 보존하며 내용 일치를 확인한 것으로 표현하지 않는다. 현재 합성 metadata는 기존 model_request 해시 바인딩을 사용한다.

외부 자세 실험은 설치 실패로 `blocked`이므로 실제 발전 변화는 아직 측정하지 못했다. 이 파일의 존재가 현재1.1.0의 `ideal_sun_tracking`/`attitude_power_coupling=not_modelled`를 변경하거나 실제 자세·패널 구동·자체 그림자 검증을 완료하지 않는다.

## 보존 산출물과 발표용 그림

사례별 폴더에는 요청·기준 snapshot, 입력/소스 hash, `runtime_context.json`(지원 정책), 원본 stdout/stderr, `original_model_trace.csv`, `original_model_diagnostics.json`, `comparison.csv/json`, `power_comparison.png/svg`, `validation_summary.json`이 있다. **실제 외부 출력인 `basilisk_raw_outputs.csv`, `basilisk_geometry_load_inputs.csv`, `basilisk_runtime_evidence.json`, `runtime_result.json`은 생성되지 않았다.** 이 파일을 자체 값으로 채워 넣지 않았다.

현재 비교 CSV는 `project_value`만 있고 `basilisk_value`·`difference`는 빈 셀이다. PNG/SVG는 자체 발전·부하·SOC만 표시하며 **`NO BASILISK DATA`**를 명시한다. 외부 일치 그래프로 발표할 수 없다. 실제 실행 성공 후에는 같은 경로가 native 외부 시계열과 함께 그려지도록 작성했다.

[normal 그림 PNG](../outputs/basilisk_external_20261113_final/case_01_normal_verify/power_comparison.png) · [normal 그림 SVG](../outputs/basilisk_external_20261113_final/case_01_normal_verify/power_comparison.svg) · [부족 그림 PNG](../outputs/basilisk_external_20261113_final/case_04_capacity_shortage/power_comparison.png) · [자세 실험 상태 그림](../outputs/basilisk_external_20261113_final/case_08_attitude_independent/power_comparison.svg).

## 기존 모델 회귀와 단위 테스트

기존 요청을 바꾸지 않고 24h budget/충분 verify를 각각 새 [external_regression_20261113](../outputs/external_regression_20261113/) 폴더에서 실행했다. 두 result 모두 `implementation_status=implemented`, `interface=passed`, `science=not_assessed`이며 parameters SHA-256은 원래 `46144a746a07f164be45f70022dc268cbc734ac95882234642af0f8bf6e93203`로 일치한다. 외부 요약 파일을 위해 계약 result의 science 상태를 수동 변경하지 않았다.

[최종 테스트 명령 기록](../validation/basilisk/environment/regression_final_20261113/command.json)과 [stderr 원본](../validation/basilisk/environment/regression_final_20261113/unittest.stderr.log)에 `Ran 54 tests ... OK`, 종료코드0을 확인했다. 기존33개와 비교기9개, runtime/input12개 검사다. 이 결과는 기존 모델 및 새 매핑·비교기·런타임 어댑터의 단위 테스트이며 실제 Basilisk task 실행 증거를 대체하지 않는다.

## 재현 명령과 다음 검증

PowerShell에서 `power` 폴더를 기준으로 실행한다. 출력 폴더는 매번 새 이름이어야 한다.

```powershell
cd C:\SPACE\methane_project\power
python -B validation/basilisk/generate_cases.py
python -B validation/basilisk/setup_environment.py --download --output validation/basilisk/environment/attempt_NEW
python -B validate_external.py --input validation/basilisk/cases/suite.json --output outputs/external_NEW
python -B -m unittest discover -s tests -v
```

`setup_environment.py`는 전역 환경을 바꾸지 않고 `.venv-basilisk`에 설치하며 설치/probe/freeze 원본 로그를 새 폴더에 남긴다. 외부 검증 driver는 일반 프로젝트 Python에서 실행하고 worker는 기본 `.venv-basilisk` Python을 사용한다. wrapper의 선택 `basilisk_python` 경로로 별도 고정 환경을 지정할 수도 있다. 외부 CLI는 비교 통과0, 실패1, 차단/미실행2를 반환한다. 설치/probe 성공은 설치 상태일 뿐 이 CLI의 runtime 검증 성공이 아니다.

현재와 같이 네트워크 연결이 거부되는 환경에서는 공식 wheel과 위 requirements의 모든 종속 wheel을 `validation/basilisk/vendor/`에 확보한 뒤 해시를 확인하고 다음 offline 설치 경로를 사용할 수 있다. 이 기록에서 wheel을 실제 취득했다는 뜻은 아니다.

```powershell
Get-FileHash -LiteralPath validation/basilisk/vendor/bsk-2.12.2-cp39-abi3-win_amd64.whl -Algorithm SHA256
python -B validation/basilisk/setup_environment.py --wheel-dir validation/basilisk/vendor --output validation/basilisk/environment/offline_NEW
python -B validate_external.py --input validation/basilisk/cases/suite.json --output outputs/external_INSTALLED_NEW
```

설치가 가능한 환경에서 먼저 정상 단일 사례의 native module/tick/recorder 증거를 확인하고 API 문제를 해결한 다음 전체 사례·수렴을 실행해야 한다. 동일 criteria를 유지하며 수정된 어댑터와 실제 사용 버전·소스 hash를 새 실행에 남긴다. 기대한 값에 맞추려고 자체 발전·SOC를 외부 결과로 복사하거나 기존1.1.0 모델 정책을 변경해서는 안 된다.
