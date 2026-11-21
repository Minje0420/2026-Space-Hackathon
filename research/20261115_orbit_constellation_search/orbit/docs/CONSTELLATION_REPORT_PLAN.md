# 최종 발행 전 준비 CLI

`tools/constellation_report_plan.py`는 실제 근거를 읽어 새 버전의 typed 입력·발행 계획·readiness를 만든다. 최종 `REPORT_KO.md`는 쓰지 않는다. 기존 Builder와 compact publisher의 해시를 확인하며 두 파일을 수정하지 않는다.

현재 v4는 다음을 반영한다.

- 계절 GMAT 초기조건: 연초부터 연속 전파한 J2 궤적의 해당 계절 상태에서 분기한다. 연초부터 추가 힘을 누적한 전체 힘 궤적과 구분한다. 실제 24개 FORCE 완료 원문의 초기상태 계보와 계절 상태 파일 해시를 확인했다. 이 문장은 본문에서 제외할 수 없다.
- 구름 범위: 목표 문서 두 버전의 구름 항목과 동결 S42를 대조했다. 원안·동결 후보의 2025 K63/N8 구름 분석은 의무다. 2024·SSO별 추가 구름 비교는 `optional_not_run`이며 의무 미완료로 세지 않는다. 실제 구름 확률·반복 수·통계 기준은 바꾸지 않는다.
- 분류: 실행 당시 source A를 보존하고 최신 reported B를 별도로 연결한다. 비120° 후보의 모든 보고 문장에는 “제안서와 다름”을 표시한다. 원안의 지점 기회 34,418회와 군집 통과 1,043회를 혼용하지 않는다.
- 수렴: 과거의 원래 500 km 구성 하루 단순역학 대조와 현재 연간 전체 힘 수렴 실패를 분리한다. 최종 고정 단계의 수치 실패를 `pending`으로 숨기지 않는다.
- 알려진 위반: 고도를 바꾼 후보의 특정 유지제어 조건에서 나온 높이 상한 위반은 실제 완료 JSON으로 연결한다. 실행 성공과 수용 조건 통과를 구분한다. 다른 제어기까지 불가능하다고 일반화하지 않는다.

각 실행은 새 `--version`을 사용한다. 기존 v2/v3/v4 파일을 덮어쓰지 않는다.

```text
python -B tools/constellation_report_plan.py --root <새 실행 루트> --version v4
python -B -m unittest tests.test_constellation_report_plan -v
```

현재 결과는 다음 파일에 있다.

- `control/report_input_final_preparation_v4.json`: 실제 수치와 JSON Pointer를 연결한 전체 준비 입력.
- `control/REPORT_PUBLICATION_PLAN_v4.json`: 핵심 문장 49개, 문제별 판정 5개 포함, critical 역할 10개와 추가 초기조건 설명, 보존 조건 63개 슬롯. 실제 값이 있는 행은 60개이며 수명 3개는 숫자를 채우지 않고 대기다.
- `control/REPORT_PROBLEM_DECISIONS_v4.json`: 현재 2025 근거의 잠정 평가와 최종 확인 대기를 구분한다. P2의 이미 확인된 미달을 일반적 불가능 증명으로 바꾸지 않는다.
- `control/REPORT_PREPARATION_READINESS_v4.json`: 과학 준비 상태다. 최종 전체 완료 감사나 봉인이 아니다.
- `control/REPORT_SCOPE_CORRECTIONS_v4.json`: 목표 원문·동결 S42·실제 계절 초기조건의 범위 대조.

전체 입력의 주장 수는 상세 근거용이다. 본문은 계획된 핵심 문장과 지표별 21개 guard 묶음으로 약 94줄이다. 수명 원자료가 대기인 동안 실제 최종 63행 비교를 통과했다고 말하지 않는다.

최종 원자료가 도착하면 `control/REPORT_COMPLETION_INDEX_TEMPLATE_V4.json`을 **새 파일**로 복사해 실제 상대경로·SHA를 넣는다. 아래 필드를 사용한다.

- `science_readiness`: 실제 공통·분야별 체크를 가진 과학 readiness JSON. 전체 보고서/봉인을 요구하는 최종 감사와 구분한다. S30/S31/S32 등 개별 실제 실행 체크를 그대로 검사한다.
- `confirmation2024`: 원안과 동결 후보 세 개의 완결된 2024 확인 JSON. 이 항목은 2025 동결 선택의 해시 확인 뒤에만 읽는다. 새 후보를 선택하지 않는다.
- `complete_guard_comparisons`: 실제 보존 조건 63행과 그 source 사전을 가진 JSON. `GUARD_COMPARISONS_2025_PREPARATION_V1.json`의 60행에 실제 수명 사건/검열 3행을 연결한다. 물리 높이 위반과 검열 상태도 숨기지 않는다. 실제 값이 없는 칸을 임의 숫자로 채우지 않는다.
- `final_problem_decisions`: `status="final_reviewed"`와 `problems.P1`부터 `P5`까지를 가진 JSON. 각 항목은 `outcome`, `reason_template`, typed `values`, `class`, `run`, `scope`를 제공한다. outcome은 `solved`, `improved`, `not_solved_tested_scope` 중 하나다. solved에는 고정 Builder가 요구하는 실제 `requires_true` 증거가 필요하다.
- `additional_sources`: 최종 실제 근거의 source 사전. 각 항목은 상대경로·SHA와 필요하면 `read_scope`를 제공한다.
- `additional_statements`: 실제 추가 결과를 source/JSON Pointer로 표현한 문장.
- `replacement_statements`: 기존 문장을 현재 완료 상태로 바꿀 때 사용한다. 사전의 key와 행의 `claim_id`가 같아야 하며 기존 ID 하나만 바꿀 수 있다. 원시 결과는 수정하지 않는다. 초기조건 설명과 필수 한계를 빼면 계획 검증에서 거부한다.

완료 입력으로 다시 준비한 뒤 메모리에서 최종 Builder와 publisher를 검증한다. 이 명령도 보고서를 발행하지 않는다. 대기나 실패가 남으면 `--require-ready`는 종료코드 2다.

```text
python -B tools/constellation_report_plan.py --root <새 실행 루트> --version v5 --completion-index control/<actual-completion-index>.json --require-ready
```

readiness가 실제로 `ready_to_publish_science_only`일 때 root가 별도 명령으로 발행한다.

```text
python -B tools/constellation_report_publish.py --root <새 실행 루트> --input control/REPORT_PUBLICATION_PLAN_v5.json
```

그 뒤 전체 목표 완료 감사와 전달 manifest/봉인을 수행한다. 과학 준비 → 본문·상세·CLAIMS 발행 → 전체 완료 감사 → 봉인 순서라 순환 의존이 없다.
