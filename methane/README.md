# 메탄 플룸 탐지 독립 개발 폴더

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

통계 기반 모델을 구현했다. 배경 평면·MAD 임계값·연결 성분과 최소 면적으로 후보를 분리한다. `run_model`은 세 개의 계약 출력만 반환하고 파일은 실행기가 작성한다. 자세한 계약은 docs/INTERFACE.md와 _interface/contract.json에 있다.

원래 `examples/request.json`은 보존된 fixture 요청이며 `threshold_method=to_be_implemented`를 유지한다. 실제 모델은 새 합성 요청을 사용한다. 매번 새 출력 경로를 지정한다.

```powershell
python run.py --mode model --input examples/model_cases/eval_multiple.json --output outputs/model_multiple_NEW
python scripts/validate_synthetic.py --output outputs/validation_NEW
python scripts/analyze_scene.py --input examples/model_cases/eval_multiple.json --result outputs/model_multiple_NEW --output outputs/analysis_NEW
```

검증은 조정 장면과 평가 장면을 분리하며 정답을 제거해도 예측이 같은지 확인한다. SVG 그림과 UTM 중심 좌표 진단은 별도로 생성한다. 실제 결과와 재현 절차, 분모가 0인 지표 처리, 실패 사례는 [docs/VALIDATION.md](docs/VALIDATION.md)에 있다. EMIT 공식 자료와 미완료 범위는 [docs/EMIT_SOURCES.md](docs/EMIT_SOURCES.md)에 있다.

기존 17장면은 같은 형상·영역을 반복한 잡음 회귀검사다. 새로운 평가에서는 기존 k=2.5를 고정하고 형상·공간·합성 시설 ID가 다른 자료를 사용한다. 14,400 m²의 물리 면적 설정은 [config/detection_physical_area.json](config/detection_physical_area.json)에 있다. `min_pixels=1`과 함께 사용하므로 25/60/120 m 격자에서 각각 최소 24/4/1픽셀이 필요하다. 이는 예제 면적 기준이며 센서 해상도나 탐지 한계를 뜻하지 않는다.

```powershell
python run.py --mode model --input examples/generalization_cases/new_rotated_ellipse.json --output outputs/physical_model_NEW
python scripts/validate_generalization.py --output outputs/generalization_NEW
```

넓은 플룸이 배경에 흡수될 수 있으므로 플룸 밖 배경을 포함하는 ROI를 사용한다. 독립적으로 확인한 청정 배경이 있다면 요청 parameters의 `background_regions`에 반개구간 행·열 사각형을 지정할 수 있다. 정답 마스크로 이 영역을 선택하지 않는다. 곡면/상관 artifact 또는 배경 오염을 확인한 장면은 추가 검토 없이 검출·무검출 판단으로 채택하지 않는다. 예제와 적용 조건은 [docs/FEEDBACK_UPDATES.md](docs/FEEDBACK_UPDATES.md)에 정리했다.

핵심 탐지·합성 검증은 Python 3.11 이상 표준 라이브러리로 실행한다. GeoTIFF 재투영에는 이 폴더의 가상환경에 `requirements.txt`의 선택 의존성을 설치한다. 현재 환경에서는 rasterio를 확보하지 못했으므로 실제 래스터 재투영 테스트가 명시적으로 skip된다. 실제 EMIT COG도 확보하지 못했고 관측 성능은 평가하지 않았다.

## 다시 모을 때

이 폴더의 이름 `methane`을 유지해 통합 프로젝트에 전달한다. 사용한 계약 버전 1.1.0, 실제 의존성, 검증 명령과 한계를 함께 기록한다. 기존 정적 입력은 examples/input/, 계산용 합성 입력은 examples/model_cases/와 examples/generalization_cases/에 있다. fixture는 정적 프로토콜 예제이며 새 합성 자료도 실제 위성 시뮬레이션이나 관측 성능을 뜻하지 않는다.

## Notion 구현 문서

[분야별 구현과 레퍼런스](https://app.notion.com/p/41637b33a10d817db257e8598ae3cf91?pvs=204) · [전체 구현 홈](https://app.notion.com/p/41637b33a10d81618bedc02d50abf4ac?pvs=204)

## PALM·EMIT 외부 검증과 반복 관측 근거

`validate_external.py`가 기존 run.py를 호출하고 추가 평가·품질·반복 관측 파일을 따로 작성한다. PALM 수직 적분/단위·픽셀 평균과 EMIT 제품 취득/정렬 adapter를 구현했으나, 현재 환경에서는 PALM·외부 수치 자료·Rasterio를 확보하지 못해 **실제 외부 검증은 blocked**다. 합성 기능 시험을 외부 검증 성공으로 대체하지 않는다.

```powershell
python validate_external.py --input examples/external_validation/external_sources.json --output outputs/external_NEW
python validate_external.py --input examples/external_validation/synthetic_pipeline_demo.json --output outputs/protocol_NEW
```

첫 명령은 실제 환경/자료 접근 결과와 blocked summary를 남기고 nonzero로 끝난다. 둘째는 명시적 합성 positive/negative/unknown 근거 시험이다. 각 관측의 `methane_observation_evidence.json`, 해시 index와 시간순 비교를 제공하며 수리/재발 상태 머신은 구현하지 않는다. [실행·검증 보고서](docs/EXTERNAL_VALIDATION.md), [출처](docs/EXTERNAL_REFERENCES.md), [스케줄링 전달 규약](docs/INTEGRATION_HANDOFF.md)을 참조한다. 이 단계에서는 Notion을 수정하지 않았다.
