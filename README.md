> **part1,5 · 2026-11-16:** [Current orbit and methane AI source/results](docs/UPDATE_PART1_5_20261116.md). The representative orbit is500km. LES methane scores are provisional validation results; protected final testing is incomplete. Datasets, weights and raw outputs are intentionally omitted.

> **2026-11-13 update:** [5-module external validation and operations handoff](docs/UPDATE_2026_11_13.md). Read the current per-module reports before interpreting historical v4 results.

# 메탄감시 5개 분야 통합 인터페이스

> 최신 검증 버전은 [임무 적합 관측 설계 v4](docs/QUALIFIED_OBSERVATIONS.md)다. 650km·RAAN0/1/2°·자유 roll 변경 설계에서 두 합성 표적에 각각 하루2회,총4회105초 일정을 계산하고 정확한 예정 구간의 ADCS 및 전력 verify를 통과했다. 원래500km 대조는80초 일정0이다. 재실행 소스·요청·해시는 dist/qualified_observation_v4_final.zip의 동결 실행 트리에 있다.

각 팀이 분야 폴더 하나를 받아 독립적으로 수정·실행하고, 같은 폴더 이름으로 모아 연결하는 초기 구조다. 각 분야 src/model.py에 실제 모델이 존재한다. 최신 궤도 피드백 수정과 orbit→ADCS·power budget 실제3단계 검증은 [ORBIT_HANDOFF_FEEDBACK.md](docs/ORBIT_HANDOFF_FEEDBACK.md)에 기록했다. 전체6단계 모델 통합·실측·하드웨어 인증은 별도다.

## GitHub에서 바로 작업을 이어받기

AI와 개발자는 [AGENTS.md](AGENTS.md)의 읽기 순서를 따른다. 분야별 논문·공식 문서·코드 적용·단순화 범위는 [레퍼런스 통합 문서](docs/REFERENCES.md)에 정리했다. Notion은 실행·이해의 필수 조건이 아니다.

## 발표용 결과와 재현 자료

[분야별 결과 자료](docs/PRESENTATION_RESULTS.md) · [동결 실행본](dist/qualified_observation_v4_final.zip)

## 바로 실행

Python 3.11 이상을 대상으로 한다. 인터페이스 자체는 추가 패키지 설치 없이 실행된다. 현재 검증 환경은 Windows와 Python 3.13.9이며 macOS/Linux 및 Python 3.11 실행은 아직 직접 확인하지 않았다.

```shell
python run_demo.py
python -m unittest discover -s tests -v
python tools/sync_interfaces.py --check
python tools/package_modules.py
```

run_demo는 합성 예제로 6개 작업을 연결한다. 결과는 outputs/실행ID/에 저장된다. integration_status=passed는 연결 성공이며 scientific_status=not_assessed로 표시된다. 실제 수치 검증 결과로 발표하지 않는다.

## 폴더

```text
methane_project/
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
  run_demo.py        합성 예제의 연결 확인
  run_pipeline.py    fixture/model 통합 실행
```

## 팀원에게 전달

dist/orbit_starter_v1.1.0.zip 등 각 분야 ZIP 하나를 전달한다. ZIP 안에는 src, 실행기, 입력, 정적 출력 예제, 공통 규격 사본, 레퍼런스·목표 문서와 독립 테스트가 포함된다. 부모 디렉터리와 다른 분야는 필요하지 않다.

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


