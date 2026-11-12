# 자세제어와 표적 전환 독립 개발 폴더

> 최신 동결 검증 v4는 ADCS45개 회귀 검사와 실제 일정4회×105초의 정확한 구간 재실행을 통과했다. 새 선택 기능은 roll_reference=parallel_transport 및 위치가 명시된 적격 부분 구간이다. 기본 북극 고정 roll과0.8°/s 하드 제약은 유지하며 원래500km 대조는 부적격이다. [설계 변경·근거·한계](../docs/QUALIFIED_OBSERVATIONS.md)를 참조한다.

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
python run.py --mode model --input examples/model_cases/request_nominal.json
```

`src/model.py`에 이동 지상 표적 LOS 유도, 쿼터니언 PD/피드포워드 및 반작용휠 강체 모델을 구현했다. `run_model`은 두 CSV 행 목록만 반환하며 파일은 실행기가 저장한다. 기본 `examples/request.json`의 두 시점 fixture는 물리 입력이 아니므로 model 모드에는 `examples/model_cases/request_*.json`을 사용한다. 자세한 계약은 docs/INTERFACE.md와 _interface/contract.json에 있다.

기본 지상점 변환은 `earth_rotation_model=iau2006_2000a`다. 독립 `src/frames.py`가 ERFA IAU2006/2000A와 오프라인 IERS-A의 TT/UT1·극운동을 사용하며, `gmst_z_only` 입력은 GCRS 혼용을 막기 위해 거부한다. ephemeris 최대 간격 5초 조건은 유지한다. 관측창 경계는 저장된 off-nadir 샘플의 선형 보간 대신 실제 창 시각에서 지향·타원체 가림을 다시 검사한다. [좌표 수정 검증](docs/FRAME_ALIGNMENT_VALIDATION.md)을 참조한다.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python scripts/generate_cases.py
python run.py --mode fixture
python -m unittest discover -s tests -v
python run.py --mode model --input examples/model_cases/request_nominal.json
python scripts/validate_model.py --output outputs/validation_new
```

출력 경로는 새 디렉터리를 사용한다. 기본 CLI 출력은 실행시각별로 생성된다. 검증식·실제 수치·그래프·재현 명령은 [docs/VALIDATION.md](docs/VALIDATION.md), 참고 자료는 [docs/REFERENCES.md](docs/REFERENCES.md), 규격 보완은 [docs/INTEGRATION_REQUESTS.md](docs/INTEGRATION_REQUESTS.md)에 있다. 완전 자세 정보와 사전 획득 상태를 가정한 수치 모델이며 하드웨어·추정 정확도·지터 검증은 포함하지 않는다.

## 다시 모을 때

이 폴더의 이름 `adcs`을 유지해 통합 프로젝트에 전달한다. 사용한 계약 버전 1.1.0, 실제 의존성, 검증 명령과 한계를 함께 기록한다. 배포본의 모든 입력은 examples/input/에 포함돼 있다. 예제 파일은 정적 합성 데이터이며 위성 시뮬레이션 결과가 아니다.

## Notion 구현 문서

[분야별 구현과 레퍼런스](https://app.notion.com/p/41637b33a10d81689633f39a80e8ab98?pvs=204) · [전체 구현 홈](https://app.notion.com/p/41637b33a10d81618bedc02d50abf4ac?pvs=204)
