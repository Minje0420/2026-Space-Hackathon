# 7970 검증 피드백 · 외부 참조 계보 보완

2026-11-13. 서버 검토 `20261113T084535Z_7970_review`의 **F-source-run-id**를 수용했다. 올바른 파일 SHA256만 있으면 `source_run_id="WRONG-RUN"`도 수락하던 누락을 로컬에서 재현한 뒤 해당 검사만 수정했다.

## 수정 범위

- `validation/gmat/io.py`: `source_run_id`를 제공하면 비어 있지 않은 문자열인지 확인하고, 기존 strict JSON 로더로 읽은 **참조 대상의 `run_id`**와 정확히 비교한다. 불일치·잘못된 타입·대상 ID 누락은 외부 도구 실행 전에 거부한다.
- 필드를 생략한 기존 참조의 경로 해석·SHA 검사·반환값은 유지한다. 외부 검증 요청 ID와 참조 모델 요청 ID는 서로 다를 수 있으므로 둘을 같게 만들지 않는다.
- `validation/gmat/reference.schema.json`: 이 선택 필드와 파일 참조 형식을 정의한 orbit 전용 스키마다. 파일 간 ID 동등성은 `reference()`가 검사한다. `run_id`가 없는 criteria에는 `source_run_id`를 지정할 수 없다. 공통 계약 1.1.0의 변경이 아니다.
- `tests/test_external_validation.py`: 일치·불일치·잘못된 타입·대상 ID 누락·criteria·외부 실행 전 거부·별도 외부 요청 ID의 정상 수용 검사를 추가했다.

## 검증과 보존

관련 검사 **29개**, 기존 독립 수치·기하·인터페이스 회귀를 포함한 전체 검사 **56개**가 통과했다. 올바른 SHA와 잘못된 `source_run_id`를 가진 실제 CLI 입력은 `failed`로 종료하며 GMAT 실행 시도·완료 횟수는 모두 0이다. 피드백 보완 기록과 명령·로그·전후 해시는 `outputs/lineage_feedback_20261113T091912863982Z/`에 보존한다.

```powershell
.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests -v
```

궤도 전파·좌표·관측창·집계 구현, GMAT 설정·파서·비교기, 기준값, 정상 입력, 공통 SDK·계약, 기존 실행 결과와 서버 검토 원본은 변경하지 않았다. 이전 실행 manifest와 소스 사본은 당시 버전의 기록으로 보존하고 이번 수정의 전후 해시는 별도 기록한다. Notion도 수정하지 않았다.

7970 서버의 동일 역학 조건 전파 통과 판정과 독립 관측 기하·제안서 성능 목표 미확인 판정을 그대로 수용한다. 이번 작업은 계보 검사 보완이며 GMAT 전파를 새로 실행한 결과가 아니다. PPT 주장은 “동일한 단순 역학 조건에서 하루 궤도 전파를 GMAT와 교차 검증했다” 범위로 유지한다.
