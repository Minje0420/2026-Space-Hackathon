# 최종 보고 조립기

`tools/constellation_report.py`는 저장된 JSON과 JSON Pointer로 한국어 보고서와 CLAIMS를 조립한다. 전파·관측창·선택·가드·구름 코드를 실행하거나 수정하지 않는다. 기존 `claims/ORIGINAL_AND_BOUNDS.json`의 여덟 claim은 원문과 수치·증거를 그대로 병합한다. 새 claim의 숫자는 실제 source path/SHA와 JSON Pointer에 연결한다.

```powershell
python -B tools/constellation_report.py --root C:\SPACE\AI_server_runs\20261115_orbit_constellation_search --input control/REPORT_INPUT_DRAFT_V1.json --mode draft
python -B tools/constellation_report.py --root C:\SPACE\AI_server_runs\20261115_orbit_constellation_search --input control/REPORT_INPUT_FINAL.json --mode final
python -B -m unittest discover -s tests -p test_constellation_report.py -v
```

초안은 `REPORT_DRAFT_KO.md`, `CLAIMS_DRAFT.json`만 만든다. 완료되지 않은 범위는 판정 대기다. final은 `REPORT_KO.md`, `CLAIMS.json`과 `control/REPORT_SCIENCE_READINESS.json`, `control/REPORT_BUILD.json`을 만든다. 같은 이름이 이미 있으면 덮어쓰지 않는다.

완료 순서는 다음과 같다.

- 실제 과학 범위와 원시 증거를 감사한 science-only receipt를 고정한다. 보고서가 없어 전체 audit의 O 항목이 pending이어도 과학 체크는 독립적으로 통과할 수 있다.
- 조립기는 해당 체크와 동결된 최종 후보를 확인해 보고서를 만든다. 이 상태는 `not_goal_complete`다.
- root가 최종 보고서·CLAIMS·그림·소스·종료 회귀를 포함한 전체 완료 감사를 실행한다.
- 마지막으로 audit까지 포함해 전역 manifest를 봉인한다.

보고서 final이 전체 completion audit의 passed를 요구하지 않는다. 그 순환을 만들면 보고서를 영원히 만들 수 없기 때문이다. `science_readiness_source`는 completion audit의 부분 결과나 같은 체크 ID를 갖는 과학 전용 receipt다. 필수 체크는 D00/S00/S10/I00/S20/S21/S22/S23/S24/R00/R00b 및 원안·각 최종 후보의 S30/S31/S32/S33/S40/S41/S42다. 수치 목표 실패는 허용한다. 실제 실행/증거가 pending이면 final을 거부한다. 보고서·CLAIMS·overlay·봉인·종료 보고 회귀는 이 게이트의 입력이 아니다.

입력은 `report_input_schema_version="1.0"`과 다음 필드를 갖는다.

- `sources`: source ID별 `{path, sha256, read_scope}`. 경로는 NEW root 기준이다. `read_scope="2024_outcome"`은 동결된 2025 후보를 검증하기 전에는 파일을 열지 않는다.
- `base_claim_sources`: 기존 claim JSON의 source ID 목록.
- `frozen_finalists_source`, `science_readiness_source`: 해당 source ID.
- `audit_design_keys`: 동결 기록의 원안/최종 후보 case ID를 감사의 design key에 대응시킨다.
- `statements`: `claim_id, section, class, run, scope, status, text_template, values, scope_tags`.
- `problem_conclusions`: P1부터 P5까지 `{outcome, verdict_source, reason_template, values, class, run, scope}`. outcome은 solved/improved/not_solved_tested_scope/pending이다. solved에는 실제 참인 `requires_true` source/pointer 목록도 필요하다. 판정 문서의 값과 outcome이 같아야 한다.
- `guard_comparisons`: 원안과 후보의 실제 값을 나란히 보여 준다. 각 행에 `source_case_id, metric, label, class, scope, run, status, unit`과 nominal/median30/physical 중 해당 쌍을 넣는다. 각 쌍은 `{original:{source,pointer},candidate:{source,pointer}}`다. 손실은 음수 차이로 그대로 인쇄한다.

statement 예시는 다음과 같다. 임의 숫자 literal을 template에 넣지 않는다. `{n}` 같은 이름만 사용한다.

```json
{
  "claim_id": "winter_count",
  "section": "P1",
  "class": "A",
  "run": "actual-case-id",
  "scope": "KST·합성격자·맑음 가정·명목",
  "status": "supported_in_stated_scope",
  "text_template": "겨울 통과는 {n}이다.",
  "values": {
    "n": {
      "format": "scalar",
      "value": {"source": "actual_statistics", "pointer": "/m_12/tiers/any/passes/count"},
      "unit": "회"
    }
  }
}
```

typed format은 scalar/text/ratio/rate/difference다. ratio는 numerator/denominator를 실제 포인터로 받고 원값·분모·%·배수를 함께 인쇄한다. 분모가 없으면 비율 미정이다. 횟수/일 같은 단위 있는 rate는 분자 횟수·정규화 일수·단위 있는 속도를 인쇄한다. 이를 성공 확률로 오해할 %로 바꾸지 않는다. difference는 원안/후보/부호 있는 차이를 모두 인쇄한다. null 또는 검열 수치를 정확값으로 바꾸지 않는다.

최종 보고의 section 순서는 원안→Sun→탐색→P1..P5→동결 후보/비용→보존값→유지/수명→자세/전체 힘/독립 기하/구름→입증/미입증/한계→실패 목록이다. 모든 후보 문장에 Class를 붙인다. Markdown 표를 금지한다. 전역 불가능 증명·모든 실제 시설 매일 두 번·일반적 배수·실제 촬영/검출 성공·하드웨어 인증 주장을 차단한다.

guard metric은 point_year/point_spring90/point_summer90/pass_year/days_one/days_two/zero_run/mean_pass_time/share60/body_rate/altitude_min/altitude_max/lifetime25와 각 N8 ID다. 실제 최종 후보가 없으면 원안 값만 보존한다. 최종 후보가 있으면 각각의 모든 보존 지표를 나란히 제시한다. 자세한 명목/위상 중앙값/물리 가드의 판정 범위는 별도 실제 근거를 유지한다.

다음 `scope_tags`를 최종 입력에 명시한 실제 문장으로 모두 채운다. 태그만으로 사실이 입증되는 것은 아니며 해당 문장도 source/pointer를 인용해야 한다.

- free_j2 / free_fullforce / controlled_budget: 무제어 J2, 무제어 전체 힘, 유지 예산 추적을 분리한다.
- gcrs_elements_cip_diagnostic: GCRS 요소와 epoch-CIP 진단의 축·범위를 설명한다.
- wet50_five_year_ideal: 일정 습윤 질량의 실제 연간 계산과 연간 Δv를 적용한 이상적인 장기 로켓식을 구별한다.
- native30_coarse_failed / native15_actual_separate: 원래 coarse 경로의 실패와 별도의 실제 refinement를 구별한다. 원본을 소급 재명명하지 않는다.
- phase_population_invariance: 고정 위상 이동의 iid uniform 모집단 불변성과 유한 표본의 한계를 적는다.
- representative_eol_not_maintained_terminal: 대표 운용상태 수명과 장기 유지 종료상태의 폐기를 구별한다.
- synthetic_clouds / loose_bound / shared_geometry / independent_geometry_backend_limit: 기상 가정, 느슨한 증명 상한, 공통 기하, 독립 기하의 공유 천문 backend 한계를 적는다.

최종 source/schema가 아직 없으면 config 경로를 지정하지 않거나 missing pointer로 남긴다. 조립기가 그 값을 추측하거나 결과를 조작하지 않는다. 원본과 과거 결과, 생산 14개 파일, 선택 결과와 2024 성능은 이 준비 작업에서 수정하거나 조회하지 않는다.
