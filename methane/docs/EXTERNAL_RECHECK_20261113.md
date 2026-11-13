# PALM·EMIT·반복 관측 근거 추가 점검

2026-11-13 재요청에 따라 기존 구현·외부 환경·데이터·전달 근거를 재점검했다. 기존 보고서·입력·실패·ZIP은 보존했다. 통계 검출기, run.py, _interface와 다른 분야는 수정하지 않았다. Notion 세 문서는 다시 읽었으며 쓰지 않았다. 추가 계획은 2026-11-13T05:22:06Z, 메탄 문서는 2026-11-13T00:58:08Z, 공통 규격은 2026-11-12T14:00:31Z 편집 상태를 대조했다.

## 실제 외부 실행과 자료

외부 가상환경에는 여전히 PALM reader/Rasterio 등의 패키지가 없고, 사용 가능한 native PALM·EMIT 수치 원본도 찾지 못했다. 새 공개 접근 시도 [external_sources_recheck_v2](../outputs/external_sources_recheck_v2/validation_summary.json)는 PALM/EMIT 모두 blocked였다. 기존과 같은 네트워크 연결 거부가 기록됐다.

최신 [external_sources_recheck_v3/validation_summary.json](../outputs/external_sources_recheck_v3/validation_summary.json)은 PALM 직접 실행 모드를 명시하고 공개 자료 fallback을 금지한 요청이다. PALM은 Linux/palmrun 부재로 실행을 시작하지 못했고, EMIT 수치 자료 취득도 차단됐다. PALM 실제 실행 완료=false, 유효 외부 평가=0건, 외부 precision/recall/F1/IoU=null이다. 이 상태를 합성 시험으로 대체하지 않는다.

## 수정한 재현 가능한 문제

1. **관측 출처 범위:** 임의의 비어 있지 않은 source_scope가 통과할 수 있었다. 관측 판정은 명시적으로 지원하는 범위만 허용한다. unverified_external·잘못된 범위는 원문을 보존하면서 unknown이다. 합성 demo가 관측 제품 범위를 주장하거나 합성 EMIT adapter 시험이 실제 EMIT 평가로 집계되는 경로도 거부한다. PALM 수송 시뮬레이션이 observed-product 근거로 표시되지 않도록 검사한다.
2. **반복 관측의 유효 영역:** 격자 외곽만 같고 실제 관측 가능한 부분이 달라도 비교할 수 있었다. 새 `quality.valid_pixels.coverage_sha256`은 실제 물리 격자와 유효 행·열 집합의 SHA256이다. 부분 결측 관측은 같은 등록 격자와 같은 fingerprint가 있을 때만 비교한다. fingerprint가 없는 과거 부분 관측·다른 부분 격자·달라진 유효 영역은 unknown이다. 완전 유효한 기존 근거의 비교와 기존 JSON 검증은 유지한다. 필드는 선택 항목이며 공통 계약은 바꾸지 않았다.
3. **EMIT NoData 보간 오염:** -9999 원값이 다른 NoData tag 아래에서 보간되면 음의 혼합값이 유효하게 남을 수 있었다. V002 ENH의 유한한 NoData=-9999를 warp 전에 검사한다. 유효한 농도 0은 그대로 유지한다. 단위/역할 선언의 variable·source_role 중 어느 하나라도 ENH/UNCERT/SENS 역할과 모순되면 거부한다. 새 검사는 header/mock 회귀이며 실제 GDAL 성공으로 세지 않는다.
4. **PALM 직접 실행과 공개 결과:** 직접 실행 실패/차단 뒤 기존 파일이 조용히 사용될 수 있었다. execution_mode는 direct_execution/public_result로 구분하며, allow_public_fallback=true가 있어야만 대체 경로를 허용한다. 요청 모드·실제 모드·실행 완료·fallback 여부를 provenance.execution_origin에 기록한다. `criteria.require_direct_execution=true`는 공개 결과로 충족할 수 없다. 실패는 failed, 차단은 blocked로 보존한다.
5. **PALM 원출력 대조:** manifest.native_grid의 shape_zyx·dx_m·dy_m·z_edges_m을 추출한 배열/간격/매핑 경계와 대조한다. native 버전이 제공되면 선언 버전과 대조하고 시각은 rel_tol=0, 절대 오차 1e-6초만 허용한다. 빈 parameters={}도 기본값으로 대체하지 않는다. HTTP 206 부분 응답은 완전 원자료와 구별하고 부분 바이트의 해시임을 표시한다.

## NoData 비교 재현 결과

[coverage_recheck 요청](../examples/external_validation/coverage_recheck/request.json)은 별도의 합성 프로토콜 사례다. 최초 400셀 장면의 플룸 20픽셀을 포함하는 사전 지정 사각형이 후속 장면에서 NoData가 된다. 정답으로 영역을 선택하는 탐지 기능이 아니며 탐지 parameter/background에는 정답을 전달하지 않는다. 후속 장면에는 완전 참조도 전달하지 않는다.

| 결과 | 판정 |
|---|---|
| 최초 관측 | positive |
| 후속 유효 부분 | negative, 유효 비율 380/400=0.95 |
| 관측 간 비교 | **unknown: valid_pixel_coverage_mismatch_or_unknown** |

후속 negative는 관측 가능한 부분에서의 미검출이다. 이전 플룸 위치는 전부 관측하지 못했으므로 수리 성공·배출 종료로 해석할 수 없다. 파일은 [관측 근거 index](../outputs/external_coverage_recheck_v1/observation_evidence_index.json), [시간순 비교](../outputs/external_coverage_recheck_v1/repeated_observation_comparison.json)에 있다.

일반 positive/negative/구름 unknown 시연도 새 경로 [external_pipeline_recheck_v4](../outputs/external_pipeline_recheck_v4/validation_summary.json)에 재실행했다. 완전 유효한 positive→negative 쌍은 조건부 비교가 가능하고, 구름 unknown 쌍은 계속 unknown이다. 모두 synthetic_pipeline_demo이며 실제 PALM/EMIT·취득·수리 근거가 아니다.

## 시험과 성능 범위

- 가상환경: **102개 중 94개 통과, 8개 skip, 실패 0**. [로그](EXTERNAL_RECHECK_TESTS_VENV.txt)
- 시스템 Python: **102개 중 97개 통과, 5개 skip, 실패 0**. [로그](EXTERNAL_RECHECK_TESTS_SYSTEM.txt)
- Rasterio 5개는 계속 미실행이다. venv에서는 추가로 NetCDF reader oracle 1개와 독립 jsonschema 2개가 skip이며, 시스템에서는 이 3개가 실행됐다. 수학적 reader oracle은 실제 PALM 실행이 아니다.
- 보존한 기존 소스·계약·예제 249개의 SHA256 변경은 0개다. 기존 외부 ZIP SHA256도 `1f17b77b6960e20736d5b0188d21246bf8a60bd5e9432186c0539496fea82ce3`로 유지한다.

기존 합성 성능과 넓은 플룸/곡면/줄무늬 실패는 변경하지 않았다. 스트레스와 면적 경계 포함 21장면의 모델 F1=0.4234, 원시값 기준 F1=0.7802는 과거 합성 평가다. 새로운 외부 성능은 미평가/null이다. NoData·출처·실행 경로의 의미를 고친 것이 약한 신호나 비선형 배경의 검출 성능을 개선했다는 뜻은 아니다.

## 재현과 전달

```powershell
python validate_external.py --input examples/external_validation/external_recheck.json --output outputs/external_recheck_NEW
python validate_external.py --input examples/external_validation/synthetic_pipeline_demo.json --output outputs/protocol_recheck_NEW
python validate_external.py --input examples/external_validation/coverage_recheck/request.json --output outputs/coverage_recheck_NEW
python -m unittest discover -s tests -v
```

첫 명령은 현재 환경에서 blocked/nonzero로 종료하며 summary와 unknown 근거를 남긴다. 뒤의 합성 실행은 프로토콜/회귀 검사다. 새 native provenance 양식의 숫자·축·버전·원자료/설정 해시·실제 단위를 확인한 뒤에만 실제 사례를 넣는다. 직접 실행 모드에는 명시적 작업 명령/config/새 출력 경로가 추가로 필요하다.

스케줄링은 [최신 근거 index](../outputs/external_pipeline_recheck_v4/observation_evidence_index.json), [NoData 비교 근거](../outputs/external_coverage_recheck_v1/repeated_observation_comparison.json), [실측 취득 실패 unknown](../outputs/external_sources_recheck_v3/emit_acquisition/methane_observation_evidence.json)을 구분해 받는다. 수리 사건·재관측 요청·재발 상태 머신은 계속 구현하지 않는다.

새 ZIP은 `dist/methane_external_validation_v1.0_recheck.zip`이다. 기존 산출물과 새 재점검 근거를 함께 포함하고 환경·캐시·접근 불가 임시 폴더는 제외한다. PALM 외부 실행·공개 산출물·EMIT 수치 제품·실제 재투영·독립 현장 정답·자체 센서 25 m/100~200 kg/h는 여전히 미완료다.
