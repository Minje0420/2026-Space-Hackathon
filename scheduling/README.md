# 자율 표적 선정과 관측 스케줄링 독립 개발 폴더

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

모델은 관측창·추적 지속시간·방향별 기동·정착 시간·추가 에너지를 제약으로 사용한다. 기본 전환 비용 기반 beam 탐색은 같은 입력의 고정 순서·우선순위 탐욕 후보도 비교해 두 기준 방법보다 낮은 보상을 반환하지 않는다. 작은 문제의 전수탐색도 지원한다. `run_model`은 `observation_schedule`, `scheduling_decisions`만 반환하고 공통 실행기가 파일을 저장한다. 산출 일정은 전력 재검증이 필요한 후보이며 전체 자세 실행 가능성을 보증하지 않는다.

## 독립 개발 환경과 비교 검증

기존 모델과 기존 합성 분석 도구는 Python 3.11+ 표준 라이브러리만 사용한다. 추가 패키지 설치 없이 자신의 가상환경으로 실행할 수 있다. 새 OR-Tools 외부 대조만 별도 환경과 고정 의존성을 사용하며 기존 런타임과 분리한다. 가상환경 자체는 배포하지 않는다.

```powershell
python -m venv --without-pip .venv
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -X utf8 scripts/generate_synthetic.py
.\.venv\Scripts\python.exe -X utf8 run.py --mode model --input synthetic/transition_trap/request.json --output outputs/trap_run
.\.venv\Scripts\python.exe -X utf8 scripts/compare.py --output outputs/comparison_run --repeats 3
.\.venv\Scripts\python.exe -X utf8 scripts/package_standalone.py
```

출력 경로는 새 디렉터리를 사용한다. 비교 보고서는 JSON/CSV와 독립 SVG 그래프이며 모델 반환 키를 확장하지 않는다. 생성기는 기존 예제와 별도로 `synthetic/`에 고정 시드 자료와 실제 내용 기반 입력·mission·계약 해시를 생성한다. 비교 결과와 해석 범위는 [검증 기록](docs/VALIDATION_RESULTS.md), 설정과 에너지 계산은 [구현 문서](docs/IMPLEMENTATION.md)에 있다.

Linux/macOS에서는 `python3 -m venv --without-pip .venv` 후 `.venv/bin/python`으로 같은 명령을 실행한다. 압축을 풀면 포함된 `scheduling` 폴더 안에서 실행한다. 새 ZIP과 SHA-256는 이 폴더의 `dist/`에 생성한다.

## OR-Tools 대조와 운영 환류 추가

기존 `run.py`와 모델은 유지했다. `validate_external.py`는 같은 정수화 문제의 자체 탐색·CP-SAT·독립 검사와 원래 입력의 Decimal 대조를 별도 파일로 저장한다. OR-Tools는 `validation/ortools/requirements.txt`의 고정 버전을 별도 `.venv_ortools`에 설치한다.

```powershell
python -m venv --without-pip .venv_ortools
python validation/ortools/install_local.py
.\.venv_ortools\Scripts\python.exe -B validate_external.py --input validation/ortools/cases/small_exact/verification.json --output outputs/ortools_one_new
.\.venv_ortools\Scripts\python.exe -B validation/ortools/run_suite.py --output outputs/ortools_suite_new
python -B operations_demo/generate_fixture.py --output operations_demo/fixtures/my_demo_new
python -B operations_demo/run.py --input operations_demo/fixtures/my_demo_new/ops_request.json --output operations_demo/fixtures/my_demo_new/outputs/first
python -B operations_demo/generate_fixture.py --causal --output operations_demo/outputs/causal_demo_new
```

운영층의 통신·현장 조치·수리와 분석 fixture는 모의 자료이며 실제 통합 성공과 구분한다. 사건 이력·품질·출처를 검증한 뒤 기존 시설 우선순위로 변환해 실제 스케줄러 CLI를 호출한다. 누락 근거는 pending이며 단일 미검출이나 수리 직후 양성으로 수리 성공·재발을 확정하지 않는다.

[외부 검증 보고서](docs/EXTERNAL_VALIDATION.md) · [레퍼런스](EXTERNAL_REFERENCES.md) · [다른 담당 인계 파일·프로토콜](INTEGRATION_HANDOFF.md)

## 다시 모을 때

이 폴더의 이름 `scheduling`을 유지해 통합 프로젝트에 전달한다. 사용한 계약 버전 1.1.0, 실제 의존성, 검증 명령과 한계를 함께 기록한다. 배포본의 모든 입력은 examples/input/에 포함돼 있다. 예제 파일은 정적 합성 데이터이며 위성 시뮬레이션 결과가 아니다.

## Notion 구현 문서

[분야별 구현과 레퍼런스](https://app.notion.com/p/41637b33a10d8119ab3efd7c5fdab8b4?pvs=204) · [전체 구현 홈](https://app.notion.com/p/41637b33a10d81618bedc02d50abf4ac?pvs=204)
