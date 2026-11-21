# SPACE_ONE 메탄 감시 통합본

실행 방법은 [SPACE_ONE 시작 가이드](SPACE_ONE_시작.md)에 있다. `SPACE_ONE.py`로 궤도·자세제어·전력·스케줄링·메탄 탐지를 연결한다. 현재 발표 재현은 합성 500 km 첫 통과, 40초 정밀 계획, 전력 재검증과 통계 메탄 탐지를 실행한다.

과거 650 km·RAAN 0/1/2° 자유 roll의 105초 관측 검증과 500 km·80초 대조 결과는 [임무 적합 관측 설계 v4](docs/QUALIFIED_OBSERVATIONS.md)에 있다. 분야별 외부 검증 및 운용 인계는 [2026-11-13 업데이트](docs/UPDATE_2026_11_13.md)에 있다.

각 분야는 자체 `src/model.py`와 파일 계약으로 독립 실행할 수 있다. 궤도 전달 피드백과 단계별 검증은 [ORBIT_HANDOFF_FEEDBACK.md](docs/ORBIT_HANDOFF_FEEDBACK.md)에 기록했다.

## GitHub에서 바로 작업을 이어받기

AI와 개발자는 [AGENTS.md](AGENTS.md)의 읽기 순서를 따른다. 분야별 논문·공식 문서·코드 적용·단순화 범위는 [레퍼런스 통합 문서](docs/REFERENCES.md)에 정리했다. Notion은 실행·이해의 필수 조건이 아니다.

## 발표용 결과와 재현 자료

[분야별 결과 자료](docs/PRESENTATION_RESULTS.md) · [동결 실행본](dist/qualified_observation_v4_final.zip)

## 바로 실행

Python 3.11 이상으로 저장소 루트에서 실행한다. 6단계 정적 fixture와 규격 동기화 검사는 표준 라이브러리만 사용한다. 모델 계산에는 [시작 가이드의 수치 패키지 설치](SPACE_ONE_시작.md#발표-재현과-모델-실행)가 필요하다. 검증 환경은 Windows / Python 3.13.9다.

```shell
python -B SPACE_ONE.py demo --output outputs/fixture
python -B tools/sync_interfaces.py --check
```

`integration_status=passed`는 정적 예제의 연결 성공을 뜻한다. fixture의 수치 검증 범위는 `scientific_status=not_assessed`로 표시한다.

## 폴더

```text
SPACE_ONE/
  orbit/             군집 궤도와 관측 빈도
  adcs/              자세제어와 표적 전환
  power/             전력 예산과 촬영 일정 재확인
  scheduling/        표적 선정과 관측 스케줄
  methane/           메탄 플룸 탐지
  contracts/         공통 규격과 JSON Schema 원본
  interface_sdk/     공통 실행·검증 코드 원본
  config/            공통 임무 설정
  examples/scene/    별도 제공되는 합성 입력 장면
  docs/              인터페이스·협업·진행 기록
  tests/             통합과 잘못된 입력 테스트
  tools/             공통 규격 동기화와 팀별 배포
  SPACE_ONE.py       통합 진입점
  verification/      검증 기록과 탑재·전력 재현 입력
  run_pipeline.py    fixture/model 통합 실행
```

## 팀원에게 전달

`python -B tools/package_modules.py`로 `dist/orbit_starter_v1.1.0.zip` 등 분야별 ZIP을 생성한다. ZIP 안에는 src, 실행기, 입력, 정적 출력 예제, 공통 규격 사본, 레퍼런스·목표 문서와 독립 테스트가 포함된다.

팀원은 압축을 푼 분야 폴더에서 다음을 실행한다.

```shell
python run.py --mode fixture
python -m unittest discover -s tests -v
```

팀원은 src/model.py의 run_model 구현을 수정·확장하고 필요한 의존성을 requirements.txt에 고정한다. run.py와 _interface는 같은 규격으로 유지한다. 다시 모을 때 각 분야 폴더를 동일 이름으로 합친 뒤 공통 규격 검사와 전체 연결을 실행한다. 각 분야의 모델용 요청과 가상환경을 사용한다. 기존 run_pipeline.py의 기본 예제 parameters는 fixture용이므로 전체 model 실행에는 별도의 공통 임무 설정이 필요하다. 실제 궤도→ADCS·power budget 경계는 다음 명령으로 검증한다.

```shell
orbit/.venv/Scripts/python.exe tools/verify_orbit_handoff.py --output outputs/new_handoff --reference-step-s .1
```

## 자료

- [통합 인터페이스 명세](docs/INTERFACE.md)
- [산출 파일과 열 정의](docs/ARTIFACTS.md)
- [협업과 재통합 방법](docs/TEAMWORK.md)
- [구현 상태](docs/IMPLEMENTATION_STATUS.md)
- [검증 기록](docs/TEST_REPORT.md)

분야별 docs/IMPLEMENTATION.md에는 레퍼런스 사용 위치·구현 단계·최종 목표가 있다. 노션 구현 페이지 주소는 docs/notion_pages.json에 기록한다.

## Notion 구현 문서

[메탄감시 구현 개발](https://app.notion.com/p/41637b33a10d81618bedc02d50abf4ac?pvs=204)

