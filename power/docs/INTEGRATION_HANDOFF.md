# 외부 전력 검증 통합 전달 사항

2026-11-13 기준 전달 상태는 **외부 실행 경로 구현, 실제 Basilisk 검증 `blocked`**다. `outputs/basilisk_external_20261113_final/validation_summary.json`의13개 사례는11 blocked/2 not_run, 실제 native runtime 완료0건이다. 기존 budget/verify 결과와 새 외부 검증 상태를 독립적으로 읽어야 한다. [EXTERNAL_VALIDATION.md](EXTERNAL_VALIDATION.md)에 원본 로그·기준·재현 명령·한계를 기록했다.

## 이번 전달 파일

| 경로 | 역할 | 통합 시 주의 |
| --- | --- | --- |
| `validate_external.py` | 단독 요청/13개 suite 실행, worker subprocess, 비교·그림·요약 저장 | 기존 `run.py`나 루트 통합기의 대체가 아님. 입력에는 완전한 새 wrapper JSON 지정 |
| `validation/basilisk/runtime.py` | 실제 SimulationBaseClass task/process와 eclipse/panel/sink/battery native 모듈 연결을 위한 어댑터 | 현재 import 단계에서 차단. 실제 설치 환경의 callbacks·TaskPeriod·메시지/recorder API는 미검증 |
| `validation/basilisk/worker.py` | 고정 별도 환경에서 실제 엔진을 실행하는 진입점 | 누락 엔진은 blocked, scenario/API 예외는 failed. 대체 Python 엔진으로 바꾸지 않음 |
| `validation/basilisk/mapping.py` | 1.1.0 입력, epoch/위성/시간/정책/해시와 별도 자세 파일 검사 | 원래 model parameters를 몰래 바꾸지 않음 |
| `validation/basilisk/comparison.py` | reserve/SOC·공통 forcing 적분·반영 밖 발전·수지·사전 물리 오차 예산 비교 | 자체 비교기의 성공과 실제 외부 실행 증거를 함께 확인 |
| `validation/basilisk/criteria.json` | 실행 전 고정한 기준과 범위 | SHA-256 `dcc8e81f91cea58c7c13eb65f5263273dace6c7bc0c6e15e642765cebd2ba3fe` |
| `validation/basilisk/cases/` | suite13개 wrapper,7개 model 요청 쌍, 새 자세 trace/metadata | 기존 입력을 참조하되 새 식별자/해시. 최초0..종료 시각을 실제 포함 |
| `validation/basilisk/setup_environment.py`, `requirements.txt` | `power/.venv-basilisk` 고정 버전 설치와 설치/probe/freeze 기록 | 전역·공유 환경 수정 없음. 지원 플랫폼 공식 wheel과 종속 파일 필요 |
| `validation/basilisk/environment/attempt_20261113/` | 실제 설치 차단 근거 | PyPI 연결 거부·offline 배포물 부재·Basilisk import 실패 로그를 보존 |
| `outputs/basilisk_external_20261113_final/` | 사례별 자체 진단·비교 빈 외부 열·PNG/SVG·요약·원본 오류 로그 | 외부 raw CSV가 없는 상태. `NO BASILISK DATA` 그림을 일치 검증 그림으로 사용 금지 |
| `outputs/external_regression_20261113/` | 기존 budget/충분 verify 새 실행 | 인터페이스 passed, science not_assessed 유지. 외부 성공을 의미하지 않음 |
| `validation/basilisk/preserved_before.json` | 기존57개 파일 변경 없음 확인 기준 | 기존 src/model.py/run.py/_interface/입력/문서/설정 보존 |

세부 참고 출처는 [EXTERNAL_REFERENCES.md](EXTERNAL_REFERENCES.md)에 있다. R05 원 실험 코드와 전체 열전기 재현은 확보·실행하지 않았으며, 과거 공식 함수 분리 실행 감사를 전체 Basilisk runtime 성공으로 이름 바꾸지 않는다.

## 별도 요약 파일을 읽는 방법

새 `validation_summary.json`은 외부 검증용 schema1.0이며 기존 계약1.1.0 `result.json`과 별개다. 기존 공통 계약/스키마/실행기에 필드를 추가하지 않았다. 소비자가 사용할 때 필요한 정보는 다음과 같다.

| 필드 | 의미 |
| --- | --- |
| `module`, `run_id`, `case_id`, `validation_schema_version` | 별도 외부 검증 요청·실행 식별 |
| `status` | passed/failed/blocked/not_run. Import·skip·함수 분리 실행을 passed로 대신하지 않음 |
| `tool_versions` | 요청한 버전과 실제 실행한 버전. 현재 basilisk는not_executed, actual 목록은빈값 |
| `input_hashes`, `source_hashes` | 요청·기준·parameters·mission·입력·자세·실행 코드의 정확한 해시 |
| `comparison_settings`, `battery_mapping` | 외부 step, ideal/trace, reserve-window, finite-sun, 명목SOC/J 변환 |
| `criteria` | 본 실행 전 기준 snapshot와 source SHA-256 |
| `metrics`, `checks` | 자체/외부/공통 forcing 결과와 오차·물리 예산·판정. 외부 값 부재는 null/빈셀이지0이 아님 |
| `runtime_evidence` | 실제 task 실행,4개 native 모듈, 호출 횟수·tick·기록 시각·출력의 근거. 차단 사례에서는 없음 |
| `execution`, `reason`, `limitations` | worker 명령·returncode·실패/제외 이유·검증 범위 |
| `artifacts` | 원본 로그·요청 snapshot·CSV·그림의 상대 경로와 SHA-256 |
| suite의 `cases`, `metrics.status_counts`, `metrics.actual_runtime_completed_cases` | 각 사례 요약으로 연결하며 실제 완료 건수를 별도로 집계 |

실제 runtime 통과를 읽으려면 status뿐 아니라 `runtime_evidence.full_runtime_executed`,4개 모듈 class, 양수 호출 횟수, 전체 시간범위 native recorder 출력, 실제 `bsk_distribution=2.12.2`, 원본 실행 로그와 artifacts를 확인해야 한다. 외부 수치가 없는데 자체 진단만 보이는 경우는 외부 검증 완료가 아니다. 전체 suite가 의도적으로 not_run인 정책 사례를 포함하므로 후속 설치 성공 후에도 사례별 범위와 제외 이유를 유지해야 한다.

## 정책·단위·초기 상태 전달

기존 모델의 네1.1.0 정책은 유지한다. 기준 모델의 발전은 이상적 추적/입사계수1, 실제 자세 결합은not_modelled다. maneuver Wh는 baseline을 제외한 추가 버스 전기에너지이고 usable Wh는 floor 위의 시점별 전달 가능 잔량이다. 시간행 잔량을 합산하지 않는다.

공통 배터리 비교는 효율1과 reserve-window 좌표 변환을 함께 사용한다. 명목용량120 Wh·floor .3·ceiling .95·초기 .8이면 외부 capacity78 Wh, 초기60 Wh를J로 설정하고 floor36 Wh를 더해 nominal SOC를 복원한다. `E_BSK=E_actual-floor`, `SOC_nominal=(E_BSK+floor)/C_nominal`이다. 외부 자체 저장률을 명목SOC로 오해하지 않는다.

초기SOC가floor 미만인 사례는 이 매핑에 음수 저장량을 요구하므로not_run이며 초기값을올려 맞추지 않는다. 효율.9 사례 역시 native SimpleBattery가 같은 정책을 제공하지 않아not_run이다. 기존 효율 손실·미공급 결과는 별도로 남아 있다. 배터리 RC/전압/전류/열/수명·순간 전력 한계는 확인하지 못했다.

외부 finite-Sun 가림과 기존 point-Sun 가림은 서로 다른 환경 모델이다. 발전 비교는 반영 밖의 공통구간과 반영 차이 예산을 나누고, 외부 발전 W를 자체 적분기에 넣는 배터리 검사는 조건부 적분 대조로 표시한다. 외부 식·발전·저장 값 대신 자체 CSV를 주입하는 통합은 허용되는 외부 검증으로 보지 않는다.

## 자세 파일 전달

선택 wrapper의 `attitude_mode=trace`는 별도 실험이다. 현재 trace는 독립 해석적45° 회전이며 실제 ADCS 출력이 아니다. 향후 실제 파일을 받을 경우 metadata에 epoch, satellite_id, 전체 평가시간, Hamilton wxyz 능동 body→GCRS, 각속도rad/s, 출처와 trace 해시를 명시해야 한다. wrapper는 trace와metadata의 정확한 파일SHA를 함께 지정한다. validator는 규약·단위·위성·epoch, 증가시간·범위, 유한값·quaternion norm도 검사한다.

`input_hashes`에는 `model_request_sha256` 또는 공통 `ephemeris_sha256`/`ephemeris`, `mission_sha256`/`mission` 중 적어도 하나의 일치하는 바인딩이 있어야 한다. 제공된 인식 가능 해시는 모두 검사한다. ADCS가 downstream power 요청 파일을 모르는 경우 공통 ephemeris/mission 바인딩을 사용한다. 알 수 없는 출처 해시는 형식과 provenance만 보존하므로 원본 내용까지 검증한 것으로 해석하지 않는다. 현재 합성 metadata는 model_request 바인딩을 그대로 사용한다.

동일한 파일 규약만으로 실제 자세 제어·패널 구동·자체 그림자를 검증했다고 주장하지 않는다. 현재 자세별 외부 발전 실험도 설치 실패로blocked다. 실제 ADCS 결과를 얻지 못한 부분을 허구의 출처나 임의 자세 성공값으로 채우지 않는다.

## 후속 실행과 남은 확인

실행 당시 소스와 현재 소스의 차이는 `validation/basilisk/environment/source_at_main_run_20261113/source_versions.json`에서 확인한다. 그 폴더의 보관 소스는 기존 summary에 기록된 SHA와 바이트 단위로 일치한다. 현재 버전은 보고서 재개와 ADCS 입력 해시 호환을 보완한 버전이며, 현재54개 테스트 기록과 과거 차단된 런타임 시도를 구분한다.

1. 공식 고정 wheel 및 requirements 종속 파일을 확보한다. 현재 환경은 ordinary PyPI 연결이 거부되고 offline 저장소에 wheel이 없어 실제 설치가 차단됐다. 별도 환경 설치와 파일SHA 확인을 완료한다.
2. 정상 단일 요청으로 native4모듈, task tick, 배터리 초기J, 시간·메시지 연결을 실제 확인한다. 현재 untested callbacks/TaskPeriod/native recorder 경로에서 API 문제가 있으면 어댑터만 보완하고 원래 모델/정책은 유지한다.
3. 전체13개 wrapper와 정상/부족4·2·1초 사례를 매번 새 출력 폴더에서 실행한다. 사전 criteria를 결과에 맞춰 변경하지 않고, 실패·차단·정책제외를 그대로 남긴다.
4. `basilisk_raw_outputs.csv`, `basilisk_geometry_load_inputs.csv`, native runtime evidence와 비교 수치가 실제 생긴 뒤 기존 자체 모델 결과와 차이를 평가한다. PNG/SVG는 그 실제 값으로 다시 생성한다.
5. 실제 ADCS trace가 있으면 별도metadata로 검증하고 자세별 발전실험을 추가한다. 실제 하드웨어 전류·전압·열·자체 그림자·장기 지속성·R05 전체 재현은 별도 자료/모델을 확보해야 한다.

```powershell
cd C:\SPACE\methane_project\power
python -B validation/basilisk/setup_environment.py --wheel-dir validation/basilisk/vendor --output validation/basilisk/environment/offline_NEW
python -B validate_external.py --input validation/basilisk/cases/normal_verify.json --output outputs/external_NORMAL_NEW
python -B validate_external.py --input validation/basilisk/cases/suite.json --output outputs/external_SUITE_NEW
```

기존 core 회귀는 별도 명령으로 재현한다. 매번 새 `--output`을 지정하고 science는 실행기가 기록한 `not_assessed`를 유지한다.

```powershell
python -B run.py --mode model --input examples/model_cases/request_24h_budget_baseline.json --output outputs/regression_BUDGET_NEW
python -B run.py --mode model --input examples/model_cases/request_24h_verify_sufficient.json --output outputs/regression_VERIFY_NEW
python -B -m unittest discover -s tests -v
```

이번에는 기존57개 파일 불변과 회귀 budget/verify의parameters SHA 일치를 확인했고 단위 테스트54개가 통과했다. [최종 명령·종료코드](../validation/basilisk/environment/regression_final_20261113/command.json)와 [테스트 원본 로그](../validation/basilisk/environment/regression_final_20261113/unittest.stderr.log)를 보존했다. 이 확인은 core 보존 및 검증 코드의 국소 동작 근거이며, 차단된 실제 외부 runtime나 임무 전력 성능의 성공 근거가 아니다.
