# SPACE_ONE

`SPACE_ONE.py`로 궤도·자세제어·전력·스케줄링·메탄 탐지를 실행한다. 통합에 사용한 GitHub 기준 커밋과 기존 로컬·AI 자료의 출처는 `provenance/`에 있다. 연간 궤도 분석·군집 연구는 `research/`에 보존했다.

검증 기록은 `verification/`에 있다. 발표 재현은 합성 입력을 사용하며 실측 성능과 비행 인증은 검증 범위 밖이다.

## 실행

저장소 루트에서 Python 3.11 이상을 사용한다. 아래 6단계 fixture 데모는 표준 라이브러리만 필요하다. Windows / Python 3.13.9에서 실행을 확인했다.

```powershell
python -B SPACE_ONE.py status
python -B SPACE_ONE.py verify
python -B SPACE_ONE.py demo --output outputs/my_new_fixture_run
```

`demo` 결과의 `integration_status=passed`는 파일과 계약 연결이 정상임을 뜻한다. `scientific_status=not_assessed`는 정적 fixture의 검증 범위를 표시한다.

## 발표 재현과 모델 실행

궤도·자세 계산용 의존성을 설치한다. `orbit/requirements.txt`에는 통합 실행에 필요한 공통 수치 패키지와 자세 분석 도구의 의존성이 들어 있다.

```powershell
python -m venv .venv
$modelPython = '.\.venv\Scripts\python.exe'
& $modelPython -m pip install -r orbit/requirements.txt
& $modelPython -B SPACE_ONE.py present --output outputs/presentation
& $modelPython -B SPACE_ONE.py plan --request examples/space_one/plan_40s.json --output outputs/plan_40s
```

`present`는 500 km 첫 통과 합성 사례에서 40초 정밀 관측을 계획하고 전력을 재검증한다. 검증 실행은 40초 관측 2건과 전력 통과를 기록했다. 선택된 관측에는 별도 25 m 합성 농도 장면을 연결했고 `methane.detect`의 통계 검출에서 플룸 후보 1개를 얻었다. `plan`은 같은 요청으로 궤도→자세→전력 예산→일정→전력 재검증까지 실행한다. 40초 정밀 모드는 시작 후 0·16·32초 촬영을 설정한다. 새 임무에는 mission과 분야별 parameters를 명시한다.

80초 요청과 기존 실행 로그는 `verification/`의 과거 비교 자료다. 새 실행은 비어 있는 새 출력 경로를 지정한다. `--python-map`은 각 분야의 Python 실행 파일을 절대경로로 지정할 때 사용한다. `config/space_one_python.example.json`의 `null` 항목은 현재 Python을 사용하며 `root`는 fixture 실행기의 환경을 지정한다.

## 메탄 AI

봉인 추론에는 `provenance/CAPSULES.json`에 등록된 일반용·표적용 seed 7/17/27의 원본 캡슐 전체가 필요하다. 기본 경로는 `ai/sealed_les/capsules`다. 별도로 보관한 원본을 사용할 때는 `--capsule-root`에 `selected_*` 폴더의 상위 경로를 지정한다. 캡슐과 가중치는 배포 형태에 따라 별도 제공된다.

새 관측 요청의 형식은 `examples/space_one/precision_request.json`을 따른다. NPZ에는 **부호 있는 ppm*m 농도 지도 `maps` 배열 하나**를 둔다. 형상은 3×128×128이다. 실제 촬영 시각 3개, m/pixel, 누출원 행·열 좌표, 지상 정합 완료, 출처와 SHA256을 명시한다.

아래 명령은 원래 AI 환경과 같은 NumPy·SciPy·Torch 버전으로 CPU 추론 환경을 준비한다. `$modelPython`은 앞에서 만든 수치 모델 환경의 실행 파일이다. `C:\path\to\capsules`는 보관 중인 캡슐 경로로 바꾼다. 캡슐이 기본 경로에 있으면 `--capsule-root`를 생략할 수 있다.

```powershell
python -m venv .venv-ai
$aiPython = (Resolve-Path '.\.venv-ai\Scripts\python.exe').Path
& $aiPython -m pip install numpy==2.3.5 scipy==1.16.3
& $aiPython -m pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cpu
New-Item -ItemType Directory -Force outputs | Out-Null
@{ methane_ai = $aiPython } | ConvertTo-Json | Set-Content -Encoding UTF8 outputs/python-map.json
& $modelPython -B SPACE_ONE.py --python-map outputs/python-map.json precision --request examples/space_one/precision_request.json --purpose general --seed 7 --capsule-root 'C:\path\to\capsules' --output outputs/precision_test
```

예제 NPZ는 합성 입력이다. CPU가 기본이고 CUDA 환경에서는 `--device cuda`를 지정한다. 실제 실행의 general/target은 사용 목적에 맞춰 선택한다. 결과의 미출력 배출량은 `null`로 기록된다.

`analyze`는 `plan` 결과와 별도로 준비한 관측 manifest를 연결한다. observation_id·satellite_id·facility_id·window_id·mission 해시·UTC epoch·촬영 시각을 확인한다. 봉인 추론 경로는 정밀 관측의 지도 3장을 받는다. 신속 관측의 단일 장면은 `module methane`의 통계 검출기를 별도로 실행한다.

## 탑재 경로와 전력 연결

아래 예제는 `verification/fixtures/onboard_orbit/`에 보존한 합성 궤도 요청·결과를 사용한다. 탑재 결과의 `handoff.json`과 부하 CSV가 이어지는 전력 진단의 입력이다. 명령을 다시 실행할 때는 새 출력 경로와 이에 대응하는 전력 요청의 `handoff` 경로를 지정한다.

```powershell
& $modelPython -B SPACE_ONE.py onboard --request verification/onboard_smoke_request.json --output outputs/onboard_smoke
& $modelPython -B SPACE_ONE.py handoff-power --request verification/handoff_power_smoke_request.json --output outputs/handoff_power_smoke
```

`onboard`는 지정된 업링크·SOC·정책으로 기존 탑재 모델을 실행하고 자세·휠·초별 부하를 내보낸다. `handoff-power`는 CSV 해시를 확인하고 지정 통과의 부하와 `all_sunlit` 가정으로 SOC를 계산한다. 전체 일정의 전력은 `plan`의 `power.verify` 단계에서 평가한다.

## 개별 기능 보존

```powershell
& $modelPython -B SPACE_ONE.py module orbit --mode model --input orbit/examples/model_cases/baseline_40_1d.json --output outputs/new_orbit
& $modelPython -B SPACE_ONE.py tool adcs scripts/run_bdot_study.py -- --help
& $modelPython -B SPACE_ONE.py tool adcs scripts/run_safe_mode.py -- --help
& $modelPython -B SPACE_ONE.py tool power scripts/segment_analysis.py -- --output ../outputs/new_segments
& $modelPython -B SPACE_ONE.py tool scheduling scripts/landfill_targets.py -- --output ../outputs/new_targets.json
```

`module`은 원래 run.py 규격을 보존한다. `tool`은 각 분야 안의 기존 Python 도구를 별도 프로세스에서 실행한다. 도구 인수의 상대경로는 원래 분야 폴더 기준이다. 새 출력 경로를 사용한다. 궤도 연구는 `tool orbit_local ...`, 봉인 AI의 전체 학습·평가 소스는 `tool methane_ai ...`, v4 연구는 `tool velocity_v4 ...`로 접근한다. 일부 대규모 연구는 원래의 명시적 외부 원자료·서버 환경을 필요로 하며 데이터·캐시·외부 엔진 전체가 포함된 것은 아니다.

## 검증과 원본 보존

`verification/test_results`에는 이전 검증의 원문 로그와 요약이 있다. 현재 인터페이스 검사는 `python -B tools/sync_interfaces.py --check`로 다시 확인할 수 있다. Windows 관리 환경에서 권한 문제가 나는 임시 폴더는 `tools/space_one_test_runner.py`로 실행할 때 검사 프로세스 전용 경로를 사용한다.

`verify`는 `provenance/SPACE_ONE_MANIFEST.json`의 Git blob 해시로 배포 소스의 무결성을 검사한다. `provenance/GITHUB_TREE.json`과 `LOCAL_SOURCES.json`은 조립 당시 기준 커밋과 로컬 자료의 기록이다. `CAPSULES.json`은 봉인 모델의 기준 해시다.

발표 기준은 `스페이스해커톤2026/궤도이탈/궤도이탈_발표자료_v9.pptx`다. 파일 ID와 조회한 버전은 `provenance/PPT_V9_REFERENCE.json`, 확인한 31장 텍스트는 `docs/PPT_v9_원문텍스트.txt`에 있다. Google Drive 파일은 변경하지 않았다.
