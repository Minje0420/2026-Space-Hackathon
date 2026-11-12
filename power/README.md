# 위성 전력계 독립 개발 폴더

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
python run.py --mode model --input examples/model_cases/request_24h_budget_baseline.json
```

`budget`과 `verify` 계산 모델이 구현되어 있다. 기존 `examples/request*.json`은 정적 fixture로 보존했으며 24시간 물리 검증에 사용할 수 없다. 실제 계산은 아래의 별도 입력으로 실행한다. 작업은 JSON의 operation으로 선택하며 CLI에 --operation은 없다.

입력을 생략한 `python run.py --mode model`은 기존 fixture 요청의 불완전한 하드웨어 설정을 거부한다. 별도 완전 설정은 `config/model_parameters.json`에 있으며 루트 통합기의 model 모드에서 budget/verify에 동일하게 사용한다. 통합기의 `--power-parameters` 옵션으로 다른 model 설정을 지정할 수 있다. 단독 CLI에는 해당 설정을 포함한 model 요청과 충분한 ephemeris를 `--input`으로 전달한다.

```shell
python scripts/generate_cases.py
python run.py --mode model --input examples/model_cases/request_24h_budget_baseline.json
python run.py --mode model --input examples/model_cases/request_24h_verify_sufficient.json
python run.py --mode model --input examples/model_cases/request_24h_verify_shortage.json
python scripts/analyze_cases.py --output outputs/analysis_NEW
```

기존 `model_cases`는 상시25 W에 추가 부하를 더한 합성 스트레스 사례이며, 충분 일정의 평균 소비는27.793519 W다. 제안서 표11의 **평균 소비25 W** 대응은 별도 `examples/proposal_cases/`와 `scripts/generate_proposal_cases.py`로 관리한다. 상시16 W와 촬영·S밴드·X밴드·열 부하의 가동률을 구분하며, 실제 임무 가시성·추적·부품 선정을 검증한 사례로 해석하지 않는다. 평균 발전44.994 W와 평균 소비25 W가 같아야 하는 것은 아니다.

```shell
python scripts/generate_proposal_cases.py
python run.py --mode model --input examples/proposal_cases/request_budget.json
python run.py --mode model --input examples/proposal_cases/request_verify.json
```

매 실행은 새 출력 폴더를 사용한다. 모델·테스트는 Python 표준 라이브러리만 필요하며, requirements.txt는 분석용 matplotlib/NumPy 버전을 고정한다. matplotlib 설치 없이도 분석 스크립트는 SVG 그래프를 생성한다. 재현 환경·실행 결과·Wh 수지·민감도·그래프는 [docs/VALIDATION.md](docs/VALIDATION.md), 식과 parameters는 [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md)에 있다. 이 모델은 이상적 태양 추적의 낙관적 기준이며 실제 자세·전류·전압 안정성 검증이 아니다.

## 다시 모을 때

이 폴더의 이름 `power`을 유지해 통합 프로젝트에 전달한다. 사용한 계약 버전 1.1.0, 실제 의존성, 검증 명령과 한계를 함께 기록한다. 기본 fixture 입력은 examples/input/, 계산용 합성 입력은 examples/model_cases/와 examples/proposal_cases/에 포함돼 있다. 기본 fixture는 위성 시뮬레이션 결과가 아니다.

전력 verify 독립 예제:

```shell
python run.py --mode fixture --input examples/request_verify.json
```

## Notion 구현 문서

[분야별 구현과 레퍼런스](https://app.notion.com/p/41637b33a10d816f8395d6a2acdec196?pvs=204) · [전체 구현 홈](https://app.notion.com/p/41637b33a10d81618bedc02d50abf4ac?pvs=204)
