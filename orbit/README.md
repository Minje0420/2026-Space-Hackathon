# 군집 궤도와 관측 빈도 독립 개발 폴더

> 최신 실제 임무 제약 검증은 [변경 설계 v4](../docs/QUALIFIED_OBSERVATIONS.md)다. 원래500km의0초 판정을 유지하면서650km·지역 집중 궤도면·자유 roll의 새 설계에서4회105초 일정을 검증했다. 지상 해상도32.5m 절충과 합성 표적/사전 획득 가정을 명시한다.

이 디렉터리 하나로 예제를 실행하고 src/model.py를 수정할 수 있다. 부모 폴더와 다른 분야의 코드는 필요하지 않다. Python 3.11 이상을 대상으로 하며 인터페이스는 표준 라이브러리만 사용한다.

```shell
python run.py --mode fixture
python -m unittest discover -s tests -v
```

결과는 outputs/fixture_실행시각/에 만들어진다. 원하는 새 결과 경로는 --output으로 지정한다. 입력은 기본 examples/request.json이며 --input으로 바꿀 수 있다. mode는 필수다.

## 수정할 곳

- src/model.py: 실제 과학 모델 run_model(request, inputs)
- examples/request.json: 독립 실행의 임무·parameters·입력 파일 참조
- requirements.txt: 과학 모델 구현 시 추가한 의존성과 고정 버전
- docs/IMPLEMENTATION.md: 레퍼런스 사용·구현 단계·최종 목표·현재 한계
- tests/: 모델별 검증을 추가할 곳

_interface/와 run.py는 공통 실행·검증 약속이다. _interface를 개별 수정하면 전체 재통합 시 규격 차이가 검출된다. 규격 변경은 통합 담당자와 버전·단위·필드를 먼저 합의한다.

## 실제 모델 실행

```shell
python run.py --mode model
```

2체/J2 전파와 WGS84 시설의 연속 관측 기회 모델이 구현되어 있다. run_model은 ephemeris와 observation_windows 행 목록만 반환한다. 자세한 계약은 docs/INTERFACE.md와 _interface/contract.json에 있다. 과학적 검증 근거와 제약은 [docs/VALIDATION.md](docs/VALIDATION.md)에 별도로 기록한다.

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
.venv/Scripts/python.exe -m unittest discover -s tests -v
.venv/Scripts/python.exe run.py --mode model --input examples/model_cases/baseline_40_7d.json
.venv/Scripts/python.exe tools/run_studies.py --convergence
```

이 환경은 패키지 설치 네트워크와 ensurepip 임시 디렉터리 접근이 제한되어, `.venv`를 `python -m venv --without-pip --system-site-packages .venv`로 만들고 이미 설치된 **동일한 고정 버전**을 사용했다. 독립 배포 환경에서는 위의 일반 설치 명령을 사용한다. `.venv`와 캐시는 ZIP에 포함하지 않는다. 기존 examples/request.json과 fixtures는 연결 예제로 보존했다. 새 계산 요청의 실제 해시는 examples/model_cases/provenance.json에 있다. 재생성은 tools/generate_cases.py이며, 이미 있는 요청은 명시적 --force 없이는 덮어쓰지 않는다.

모델 기본값은 J2, 적분 rtol=1e-10, atol=1e-5, 최대 적분 간격 120초, 관측 탐색 60초, 경계 허용치 0.001초다. 출력 ephemeris 간격과 관측 탐색 간격은 서로 독립적이다. parameter 상세와 통계 정의는 docs/IMPLEMENTATION.md를 참조한다. 맑음 가정의 기하학적 기회는 촬영·메탄 검출 성공을 뜻하지 않는다.

## 다시 모을 때

이 폴더의 이름 `orbit`을 유지해 통합 프로젝트에 전달한다. 사용한 계약 버전 1.1.0, 실제 의존성, 검증 명령과 한계를 함께 기록한다. 배포본의 모든 입력은 examples/input/에 포함돼 있다. 예제 파일은 정적 합성 데이터이며 위성 시뮬레이션 결과가 아니다.

## Notion 구현 문서

[분야별 구현과 레퍼런스](https://app.notion.com/p/41637b33a10d8169a721ec4fd14b8cd4?pvs=204) · [전체 구현 홈](https://app.notion.com/p/41637b33a10d81618bedc02d50abf4ac?pvs=204)

## 검증 피드백 반영

기본 ephemeris는 **5초**다. 기존300초 연구 요청은 보존된 과거 연구이며 ADCS/전력에 전달할 때 새5초 요청·해시로 재실행한다. [현재 수정과검증](docs/FEEDBACK_REVISION.md), [과거 소스 보존](docs/history/source_snapshot_manifest.json)을 참조한다. 90일 평균105초·일반적2회/일·2.5배는 입증하지 않았다.

과거20사례를 다시 감사할 때에는 현재 소스로 재실행한 것처럼 취급하지 않고 보존 소스를 명시한다.

```powershell
.venv/Scripts/python.exe tools/audit_outputs.py --study outputs/studies_20261112_final --source-snapshot docs/history/initial_source_snapshot_v1.1.0.zip --output outputs/new_historical_audit
```

## GMAT 실제 외부 검증

기존 모델·계약을 유지하는 별도 `validate_external.py`를 추가했다. 공식 GMAT R2026a에서 2체→고정 CIP J2→500 km→650 km v4의 실제 1일 대조를 실행했고 네 사례가 모두 통과했다. native GMAT 지구축을 그대로 쓴 실패 사례와 반복 전파 시계 문제도 보존했다. [실제 수치·설치·범위](docs/EXTERNAL_VALIDATION.md), [레퍼런스 대응](docs/EXTERNAL_REFERENCES.md), [통합 인계](docs/INTEGRATION_HANDOFF.md)를 참조한다. 독립 관측 기하·실제 촬영/메탄 검출 검증과 구분한다.

```powershell
.venv/Scripts/python.exe tools/run_external_suite.py --output outputs/gmat_suite_NEW
.venv/Scripts/python.exe validate_external.py --input examples/external_validation/04_changed_650km_v4.json --output outputs/gmat_650_NEW
```
