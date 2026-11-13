# 운영 상태·근거·계보 검토 피드백 반영

대상은 `.review/external_validation/scheduling/20261113T080750Z_9cc2a726`의 검토 결과다. 원본 검토 보고서와 증거는 수정하지 않는다. OR-Tools 모델, 정수화·Decimal 대조, 기존 스케줄러와 계약 1.1.0은 변경하지 않는다.

## 수정 대상과 경계

| 검토 ID | 재현된 문제 | 수정 방향 |
| --- | --- | --- |
| OPS-01 | 새 분석 사건이 과거 관측 근거를 전달하면 최신 양성 상태·관측 시각이 후퇴 | 사건 수신/발생 순서와 관측 시각을 별도로 검사. 과거 근거는 이력에 보존하되 최신 판정·관측 시각·계획 기준을 덮어쓰거나 재발 판정의 새 근거로 쓰지 않음 |
| OPS-02 | 명시적 failed·not_implemented·실패 검증 결과를 유효 미검출로 인정 | 실제 model 결과 봉투와 제한된 fixture 근거 형식을 구분해 검사. 실패·미구현·비통과 생산자는 unknown/pending |
| REP-01 | 생산자 입력의 잘못된 ephemeris/window 해시나 fixture 계보를 승인 | 입력 종류·중복·필수 집합·실제 파일 해시·derived 출처와 전달한 입력을 대조 |
| REP-02 | power.verify의 fixture 입력·산출물 출처를 승인 | 완료·구현·검증 상태, 전체 입력과 산출물 출처를 검사한 뒤 전력 판정 사용 |
| REP-03 | 새 일정 실행 결과가 요청 parameters·입력 계보에 묶이지 않음 | 새 계획의 전체 입력과 요청 parameters 해시까지 확인 |
| REP-04 | 검증 미평가 exit 2를 일정 실패로 표시 | blocked/not_run은 pending으로 구분. 존재하는 응답의 잘못된 nonce·해시·내용은 통과시키지 않음 |
| REP-05 | 미래 생성 시각도 fresh로 인정 | 실행 시작과 응답 수신 시각 범위를 모두 검사하며 초 단위 시각의 작은 반올림 여유만 허용 |

핵심 코드는 operations_demo/core.py와 external_runner.py의 해당 검사·상태 전이로 제한한다. 회귀 테스트와 필요한 로컬 근거 형식 정의를 함께 갱신한다. 정상적인 fixture 메시지, 기존의 유효한 이력 재생, 원래 계획·메탄·전력 계약은 유지한다.

승인 경로 재현에는 모의 subprocess 응답을 사용한다. 그 검사의 통과를 ADCS·Basilisk·실제 운영 실행으로 기록하지 않는다. 새로운 근거 검사가 통과해도 수리 성공·누출 종료·재발 확정 또는 전체 물리 통합 완료를 주장하지 않는다.

## 검증 기록

새 결과는 `outputs/review_feedback_fix_20261113/`과 `outputs/review_feedback_20261113_independent/`에 저장한다. 원본 검토기의 정상·결함 재현 사례를 현재 코드에 다시 적용하고, 보호 대상 파일 해시와 전체 회귀를 대조한다. 최종 실행 명령·개수·결과는 새 validation_summary.json을 기준으로 한다.

수정 후 전체 회귀 **133개가 skip 없이 통과**했다. 운영 전용 32개와 재생 어댑터 34개에 각각 8개·17개의 새 회귀를 포함한다. 실제 운영 CLI를 사용하는 상태 후퇴·실패 생산자 재현도 추가했다.

원래 독립 검토의 **54개 운영 사례가 모두 통과**했다. 기존 정상 49개가 유지됐고 이전 실패 5개도 해결됐다. 승인 경로의 모의 probe 12개에서는 위험 승인 10개를 모두 차단했으며 정상 control 1개와 미평가 exit 2의 pending 1개를 유지했다. 현재 모듈의 실제 import 경로와 소스 해시를 기록하고 검사 전후 동일함을 확인했다. 재현기의 판정 조건은 유지하고 현재 모듈·새 출력 경로와 과거 finding 메타데이터만 분리했다.

정상 모의 환류와 기존 유효 이력 6개 항목의 재개도 통과했다. 실제 power/run.py 재생은 새 폴더에서 다시 실행해 feasible=true와 requires_replan=false를 확인했다. 이 결과를 공동 ADCS/Basilisk 또는 실제 운용 통과로 확대하지 않는다.

보호 대상 125개(기존 모델·OR-Tools·공통 런타임·예제·기존 모델 테스트)의 해시는 모두 유지됐다. 원본 검토 보고서·판정·실행 증거의 해시도 동일하다. 기능 수정은 core.py와 external_runner.py 두 파일뿐이며 관련 테스트와 설명을 갱신했다.

실제 실행한 전체 회귀 명령:

```powershell
.\.venv_ortools\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v
.\.venv_ortools\Scripts\python.exe -B outputs/review_feedback_fix_20261113/collect_feedback.py
```

결과와 소스 차이:

- [수정 종합 판정](../outputs/review_feedback_fix_20261113/validation_summary.json)
- [원래 검토 사례의 독립 재검증](../outputs/review_feedback_20261113_independent/validation_summary.json)
- [전체 회귀 로그](../outputs/review_feedback_fix_20261113/regression.log)
- [수정 코드·테스트 diff](../outputs/review_feedback_fix_20261113/source_changes.patch)
- [정상 수치 전력 재생](../outputs/review_feedback_v4_power_replay/validation_summary.json)

공동 물리 재생과 전체 실제 운영은 여전히 pending/미실행이다. 이번 판정 passed는 보고된 재현 사례의 수정과 정상 동작 보존에 대한 범위이다.
