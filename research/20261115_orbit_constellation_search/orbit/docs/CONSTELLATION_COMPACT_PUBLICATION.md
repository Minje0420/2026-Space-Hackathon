# 짧은 본문과 전체 수치 근거의 분리

`tools/constellation_report_publish.py`는 기존 `constellation_report.py`를 수정하지 않는 출력 조립기다. 기존 `Builder.assemble('final')`을 먼저 메모리에서 실행한다. 모든 실제 과학 증거, 후보 동결, 문제별 판정, 전체 보존 조건과 필수 한계 검사를 그대로 통과해야 한다. 최종 보고서 작성은 전체 목표 완료 감사나 봉인을 기다리지 않는다. 반대로 아직 과학 실행이 미완료라면 보고서를 만들지 않는다.

- `REPORT_KO.md`: 명시한 `main_claim_ids`의 핵심 문장만 싣는다. 후보별 63개 보존 조건 행은 같은 21개 지표별로 묶는다. 각 후보의 명목값·위상 중앙값·필요한 물리값과 실제 실패를 그대로 보여 준다. 기본 상한은 비어 있지 않은 120줄이다.
- `REPORT_DETAILS_KO.md`: 기존 Builder가 검증한 전체 한국어 설명을 보존한다.
- `CLAIMS.json`: 전체 수치 근거와 추가 상세 주장을 보존한다. 같은 ID의 수치·실행·범위가 다르면 합치지 않고 오류로 중단한다.
- 분류: 원시 `source_class`와 최신 `reported_class`를 함께 남긴다. 비120° 간격 후보의 모든 보고 문장에는 `Class B·제안서와 다름`을 표시한다. 과거 실행 분류 A는 계보 정보이며 제안서 허용 범위를 뜻하지 않는다. 간격 교란 시험은 부모 분류와 시험 자체의 분류를 구분한다.
- 본문에서 숨길 수 없는 범위: 문제별 최종 판정, 원안 지점/군집 집계의 차이, 최신 분류, 하루의 동일 단순역학 검증과 연간 수렴 실패의 차이, 표현 검사 실패, 연간 우측 검열, 후보 무제어 연간 검사의 실행 상태, 위상 유지 한계, 합성 구름, 대표 초기 상태 수명, 실제 채택 상태다. 필수 과학 한계를 상세 부록으로만 옮기는 것도 거부한다.
- 보호: 기존 보고서나 CLAIMS가 있으면 덮어쓰지 않는다. 기존 Builder의 SHA와 입력 JSON의 SHA를 검증한다. 과학/선택 코드를 실행하거나 바꾸지 않는다.

입력은 실제 증거가 모두 도착한 뒤 준비한다. 다음 필드를 사용한다.

```json
{
  "extended_report_input": {"path": "control/<actual-final-typed-input>.json", "sha256": "..."},
  "classification_source": {"path": "control/CLASSIFICATION_REPORTING_MAP_2025_V1.json", "sha256": "..."},
  "frozen_builder_sha256": "...",
  "detail_claim_sources": [{"path": "report_fragments/CLAIMS_FINAL_PREPARATION_v2.json", "sha256": "..."}],
  "main_claim_ids": ["<actual-supported-core-claim>", "problem_P1", "problem_P2", "problem_P3", "problem_P4", "problem_P5"],
  "critical_roles": {
    "original_point_vs_region": "<main-claim-id>",
    "classification_latest": "<main-claim-id>",
    "valid_one_day_vs_annual_convergence": "<main-claim-id>",
    "representation_failures": "<main-claim-id>",
    "annual_right_censor": "<main-claim-id>",
    "S32_status": "<main-claim-id>",
    "phase_holding_limit": "<main-claim-id>",
    "synthetic_clouds": "<main-claim-id>",
    "representative_EOL": "<main-claim-id>",
    "adoption_status": "<main-claim-id>"
  },
  "maximum_main_nonblank_lines": 120
}
```

`critical_roles`가 가리키는 모든 문장은 본문에 있어야 한다. 과거 하루 약 8 mm 대조와 연간 전체 힘 수렴 실패를 하나의 정확도 인증으로 합치지 않는다. 실제 입력에는 고정 Builder가 요구하는 전체 `guard_comparisons`가 있어야 한다. `short_label`로 후보 이름만 짧게 만들 수 있으며 값·판정은 생략하지 않는다.

```text
python -B tools/constellation_report_publish.py --root <새 실행 루트> --input control/<actual-publication-input>.json
python -B -m unittest tests.test_constellation_report_publish -v
```

완료 순서는 실제 과학 증거 준비 → 고정 Builder의 과학 readiness → 본문·상세·CLAIMS 생성 → 전체 완료 감사 → 최종 전달 봉인이다. 이 문서는 실제 보고서 생성이나 전체 목표 완료의 증거가 아니다.
