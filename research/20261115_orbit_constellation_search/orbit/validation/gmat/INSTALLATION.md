# NASA GMAT R2026a 로컬 설치와 실행 확인

이 폴더의 GMAT는 NASA가 지정한 공식 SourceForge 배포판을 orbit 내부에 압축 해제한 포터블 설치이다. 시스템 PATH, 레지스트리, 전역 Python 환경은 변경하지 않았다. 배포 ZIP을 다운로드한 것은 설치 목적이며 프로젝트 공용 배포 ZIP을 생성한 것이 아니다.

## 공식 출처와 설치 파일

- [NASA 소프트웨어 카탈로그 GSC-19640-1](https://software.nasa.gov/software/GSC-19640-1)
- [NASA GMAT R2026a 릴리스](https://github.com/nasa/GMAT/releases/tag/R2026a): 공식 바이너리 배포 위치로 SourceForge를 안내한다.
- [공식 R2026a Windows ZIP](https://sourceforge.net/projects/gmat/files/GMAT/GMAT-R2026a/gmat-win-R2026a.zip/download)
- 로컬 원본: `vendor/gmat-win-R2026a.zip`, 403,517,137 bytes
- 원본 SHA256: `f7b00bdeb51e75f5f0a93380a97109f0505e75396f69a43cd5583c21f5fed9fc`
- 실행 파일: `vendor/bin/GmatConsole.exe`
- 실행 파일 SHA256: `36c880ad6c3f5e69b2e7e90c9d9cec4086eced9c1073fc5b289966d54db15f5f`
- 실행 파일 자체 표시: `Build Date: Mar 26 2026 15:02:55`. `--version`은 이 배포판에서 빌드 날짜만 출력한다. R2026a 식별은 공식 배포 URL 및 동봉 README와 함께 기록한다.

SHA256은 이 작업에서 계산한 무결성 식별자이다. 독립적으로 배포자가 서명한 체크섬이라는 뜻은 아니다. 원본 ZIP의 CRC 검사도 통과했으며 압축 해제 경로가 orbit 내 vendor를 벗어나지 않는지 확인했다.

## 다운로드와 설치

공식 ZIP을 위 주소에서 다운로드하여 `validation/gmat/vendor/` 아래 압축 해제한다. R2026a ZIP은 최상위 `bin/`, `data/`, `docs/`, `plugins/`, `samples/` 등을 직접 포함하므로 추가 R2026a 하위 디렉터리를 가정하면 안 된다. 기존 배포 파일을 덮어쓰지 않도록 새 설치 디렉터리를 사용한다.

현재 환경의 기본 curl은 연결할 수 없는 `127.0.0.1` 프록시를 사용했고, Windows Schannel의 직접 TLS 시도는 자격 증명 오류를 반환했다. Python 표준 `urllib.request`의 프로세스 한정 `ProxyHandler({})`와 기본 TLS 인증서 검증으로 공식 HTTPS 다운로드에 성공했다. 전역 프록시 설정과 인증서 검증은 변경하지 않았다. 실제 리디렉션 URL, HTTP 헤더, 크기, 경과 시간은 `install_evidence/download.json`에 있다.

## 실제 확인한 명령

orbit 루트에서 PowerShell로 다음 명령을 재현할 수 있다. 실행 시 작업 디렉터리를 GMAT `bin`으로 두어 기본 startup 파일의 상대 경로를 해석한다.

```powershell
Push-Location validation/gmat/vendor/bin
./GmatConsole.exe --help
./GmatConsole.exe --version
./GmatConsole.exe --run ../../install_evidence/smoke_two_body.script --exit --logfile ../../install_evidence/smoke_gmat.log
Pop-Location
```

실제 실행은 Python `subprocess.run`에서 절대 경로와 `cwd=exe.parent`를 사용했다. 정확한 인자 배열, 작업 경로, 종료 코드는 `install_evidence/execution_probe.json`과 `smoke_execution.json`에 보존했다. 재현 시 로그 경로는 새 경로로 바꾸어 이전 원본을 보존하는 것을 권장한다. smoke 스크립트 내부 ReportFile 경로는 해당 실행 당시 설치 위치를 기록하므로 다른 위치로 옮기면 새 파일로 생성해야 한다. 정식 외부 검증 CLI는 실행마다 경로를 생성한다.

동봉 매뉴얼 `vendor/docs/help/html/CommandLine.html`과 실제 `--help`를 모두 확인했다. `--run/-r <script>`는 스크립트를 실행하고, `--startup_file/-s`와 `--logfile/-l`는 설정과 로그 파일을 지정한다. 콘솔은 실행 후 종료가 기본이며 `--exit/-x`도 지원한다. GUI의 인자 없는 스크립트 처리와 콘솔 처리는 서로 다를 수 있으므로 `--run`을 명시한다.

## 실제 실행 결과와 범위

`--help`, `--version`은 모두 종료 코드 0이었다. 2025-06-21 UTC, 지구 점질량, 60초의 설치 smoke도 종료 코드 0과 `Mission run completed.`를 확인했고, GMAT가 실제로 출력한 Cartesian 위치·속도 행을 보존했다. 이 smoke는 설치와 실행 경로 확인이며 궤도 모델의 과학적 외부 검증을 대신하지 않는다.

선택 Python 3.12, MATLAB, Fmincon 플러그인은 로드되지 않는다는 경고가 있었다. 이 검증에 사용하는 핵심 전파 엔진과 ReportFile은 정상 실행됐다. 해당 경고를 숨기지 않고 원본 stdout에 남겼다.

ReportFile의 `Add` 자동 구독 출력과 명시적 `Report` 명령을 함께 사용하면 중복 행 및 반복 헤더가 생긴다. 실제 smoke에서 확인했다. 비교용 생성기는 한 방식만 사용하거나 출력 파서에서 일치하는 중복만 엄격히 처리해야 한다. GMAT의 `ElapsedSecs`는 epoch 수치 표현으로 약 10^-7초의 편차가 있을 수 있으므로 실제 출력 시각에 자체 궤도를 평가한다.

추가 실행한 `smoke_explicit.script`는 `Add`를 지정하지 않고 `WriteHeaders=false`와 명시적 `Report`만 사용했다. 종료 코드 0으로 시각 0 및 `59.99999988125637`초의 숫자 행 두 개만 출력해 중복 방지 방법을 확인했다. 두 smoke의 원본은 모두 보존한다.

## 설치 증거

- `install_evidence/download.json`: 공식 다운로드 및 원본 해시
- `install_evidence/distribution_manifest.json`: 원본 ZIP 파일 목록의 로컬 SHA256, CRC, 크기
- `install_evidence/execution_probe.json`, `help.stdout.log`, `version.stdout.log`
- `install_evidence/smoke_execution.json`, `smoke_two_body.script`, `smoke_two_body.txt`
- `install_evidence/smoke.stdout.log`, `smoke.stderr.log`, `smoke_gmat.log`
- `install_evidence/CommandLine.html`, `ForceModel.html`, `README.txt`: 배포판의 해당 문서 원본 사본
