# 메탄 반복 관측 근거 — 스케줄링 전달

기존 계약 1.1.0과 `run.py`/`run_model`의 세 산출물은 그대로다. 아래 근거는 wrapper가 별도로 작성하는 **schema_version="1.0"** 파일이다. `_interface`의 새 계약 산출물로 등록하지 않았다.

## 전달 파일

`outputs/<외부검증실행>/<case_id>/methane_observation_evidence.json` 한 파일이 한 관측을 나타낸다.

| 필드 | 의미 |
|---|---|
| schema_version | 문자열 1.0 |
| facility_id / observation_id / scene_id | 명시적 입력·제품·기존 요청에서 확인한 ID. 일정에 연결하기 위해 임의 생성하지 않음 |
| observed_at_utc | 제품/명시적 입력의 UTC, 확인 불가하면 null. 파일 생성/수정 시각으로 대체하지 않음 |
| assessment | positive / negative / unknown |
| reason_codes | 판정·보류 이유의 문자열 목록 |
| quality | 시각·정합·유효 셀·구름/품질·잡음/배경·출처 범위·해시 검증 근거 |
| evidence_refs | 원본/입력/품질/결과 파일의 path, sha256, source |
| detection | 후보 수·유효/선택 픽셀과 출력 일관성 근거 |
| interpretation | 해석의 조건과 미입증 범위 |

정확한 필드는 [methane_observation_evidence.schema.json](../validation/schemas/methane_observation_evidence.schema.json)에 있다. `validation/evidence.py::validate_evidence`는 구조와 파일 SHA256을 검증한다. source_scope=`synthetic_pipeline_demo`인 파일은 프로토콜 시험이며 실측 근거가 아니다. unacquired/requested ID가 있는 blocked 파일 역시 실제 관측이라고 처리하지 않는다.

`build_evidence`의 입력 전제는 같은 장면을 처리한 신뢰하는 기존 검출기 CLI의 계약 검증 완료 산출물이다. 다른 생성 경로를 쓰면 호출자가 후보와 마스크의 연결 성분·중심·면적·농도 통계 정합성을 따로 확인해야 한다. helper의 `outputs_consistent`는 마스크·개수 대조이며 전체 기하 검증을 뜻하지 않는다. 정상 `validate_external.py` 경로는 CLI 검증과 참조 제거/변경 재실행의 후보·마스크 동일성 대조를 수행한다. 검증되지 않은 임의 산출물을 helper에 직접 넣어 positive/negative 근거로 쓰지 않는다.

실제 예제:

- [양성 합성 예제](../outputs/external_pipeline_final_v3/demo_positive/methane_observation_evidence.json)
- [유효 조건의 미검출 합성 예제](../outputs/external_pipeline_final_v3/demo_negative/methane_observation_evidence.json)
- [구름/품질 미달 unknown 예제](../outputs/external_pipeline_final_v3/demo_cloud_unknown/methane_observation_evidence.json)
- [실제 EMIT 취득 실패 unknown](../outputs/external_sources_attempt_v1/emit_acquisition/methane_observation_evidence.json)

목록은 [observation_evidence_index.json](../outputs/external_pipeline_final_v3/observation_evidence_index.json)에 경로와 해시로 제공한다. 이름이 같은 근거 파일을 여러 관측으로 덮어쓰지 않는다. wrapper 결과의 루트에는 같은 이름의 단일 관측 객체 대신 index를 둔다.

## 판정 규칙

positive/negative에는 모두 확인 가능한 UTC 시각과 그 출처, 해시가 맞는 파일들, 입력/결과 ID 일치, 완전한 격자·출력 일관성, 좌표 정합 passed, 명시한 최소 유효 비율, cloud_or_quality passed, noise_background passed가 필요하다. 누락/불명/실패가 있으면 unknown이다. valid_fraction은 원래 enhancement의 null을 제외해 실제 계산한다. 최소 비율은 요청의 품질 정책으로 명시하며 하드웨어 검증값으로 주장하지 않는다.

- positive: 위 조건에서 남은 후보가 하나 이상이다. 실제 배출원·원인·배출량 확정이 아니다.
- negative: 위 조건에서 평가 가능한 유효 부분에 남은 후보가 없다. 해당 감도·임계값·면적 조건의 미검출이며 누출 부재·수리 성공이 아니다.
- unknown: 시각·정합·유효성·구름/품질·잡음/배경·파일/출력 근거 등이 부족하다. NoData=false mask를 청정 관측으로 승격하지 않는다. blocked/failed/not_run 처리 상태도 unknown이다.

요청의 품질 선언은 자동 측정/인증이 아니다. 외부 장면에서 passed를 선언하려면 해당 품질 판정의 원본/검토 파일을 evidence_refs로 연결한다. EMIT adapter는 실제 warp 후 좌표 정합만 자동 passed로 만들고, UNCERT/SENS 확인만으로 구름·배경까지 통과시키지 않는다. 평가 reference_mask는 품질 판정이나 검출 parameter 선택에 사용하지 않는다.

## 여러 관측 비교

`repeated_observation_comparison.json`은 같은 시설끼리 실제 UTC 순서로 정렬한 관측 요약과 인접 관측 비교를 제공한다. 현재 합성 예제에서는 positive→negative 쌍은 comparable, negative→품질 부족 unknown 쌍은 unknown이다.

같은 facility_id만으로 정합을 인정하지 않는다. 정합된 같은 CRS/footprint 또는 파일 근거가 있는 명시적 공통 comparison_geometry가 필요하다. 관측 ID/장면 ID/시각 중복, 시각 불명, 서로 다른 출처 범위, 다른 시설, 비교 불가능한 ROI는 unknown으로 남긴다. 미래의 비관측 구간을 보간하지 않는다.

후속 보완에서는 부분 결측의 유효 영역도 대조한다. `quality.valid_pixels.coverage_sha256`은 물리 격자와 실제 유효 좌표 집합의 선택적 fingerprint다. 부분 관측은 같은 등록 격자와 같은 fingerprint가 있어야 비교 가능하다. 과거 근거에 fingerprint가 없거나 이전 플룸 위치가 후속 NoData가 되면 unknown이다. 관측 자체의 조건부 negative가 관측 간 비교의 유효성을 보장하지 않는다. [재현 결과와 최신 index](EXTERNAL_RECHECK_20261113.md)를 함께 전달한다. 지원하지 않는 source_scope도 positive/negative로 승격하지 않는다.

스케줄링 소비자는 다음을 수행한다.

1. index와 각 파일의 SHA256·로컬 schema를 검증한다. 상대 경로는 해당 evidence 파일 폴더 기준이다.
2. source_scope와 ID가 실제 수신한 관측에 연결되는지 확인한다. 합성·외부 시뮬레이션을 실제 자체 위성 관측과 섞지 않는다.
3. assessment와 reason_codes/quality를 함께 사용한다. unknown을 negative로 바꾸지 않는다.
4. 수리 사건 수신·중복/늦은 사건·재관측 요청·재발 의심 상태 머신은 scheduling에서 구현한다.

이 분야는 수리 사건을 받거나 일정·우선순위·재발 상태를 생성하지 않는다. positive_to_negative는 수리 성공, negative_to_positive는 재발 확정이 아니다. 통합 전에 이 로컬 schema와 의미를 scheduling 담당과 합의해야 하며 공통 SDK/계약을 조용히 수정하지 않는다.

## 확인 명령

```powershell
python validate_external.py --input examples/external_validation/synthetic_pipeline_demo.json --output outputs/handoff_NEW
python -m unittest discover -s tests -p test_observation_evidence.py -v
```

합성 실행의 시각·구름 상태·배경은 명시적으로 만든 테스트 입력이다. 실제 EMIT 관측 시각이나 실제 현장 수리 이력이 아니다.
