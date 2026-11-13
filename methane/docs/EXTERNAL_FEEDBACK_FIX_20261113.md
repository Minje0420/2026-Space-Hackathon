# 외부 검증 감사 피드백 한정 수정

대상은 `audit_20261113T080647Z`의 재현 결함 세 가지다. 검출 알고리즘·임계값·기존 합성 평가·실패 사례를 변경하지 않았다. 실제 PALM 실행·공개 PALM 원출력 평가·EMIT 수치 COG 취득·Rasterio 재투영은 여전히 미완료이며, 기존 외부 평가 0건과 Precision/Recall/F1/IoU=null 판정을 유지한다. 이번 검사는 입력 방어와 실행 경로의 회귀검사다.

## 반영한 수정

| 감사 항목 | 수정과 확인 범위 |
|---|---|
| EMIT-IDENTITY-UNIT | 재투영 전에 공급자 JSON과 원본 dataset/band 태그·units·scales·offsets를 선언과 대조한다. 제품·V002·장면·UTC·단위 모순을 거부한다. scale≠1 또는 offset≠0은 묵시적으로 보정하지 않고 거부한다. 실측 원본의 확인 근거가 부족하면 blocked, 취득시각 근거가 없으면 null/unknown이다. |
| EMIT-PARTIAL-DOWNLOAD | HTTP 상태·Content-Range·Content-Length·선언된 전체 크기·선택적 SHA256을 확인한 뒤에만 완전 파일로 승격한다. 부분 응답은 완전 취득 목록에서 제외하고 blocked/partial로 기록한다. 남긴 조각에는 부분 바이트 전용 해시를 붙인다. |
| PALM-RESOURCE-GUARD | 배열 값 접근 전에 원본 shape·dtype·선택 셀 수·추정 작업 메모리·manifest 격자를 검사한다. time/z/y/x 범위를 먼저 선택한 뒤 읽는다. 좌표·수직 프로필과 UTM 원점도 선택 범위에 맞추며, 수직 일부만 선택한 컬럼은 별도로 표시한다. |
| EVIDENCE-HELPER-DEFENSE | 정상 wrapper 산출물에서는 오류가 발견되지 않았으므로 실행 동작은 유지했다. helper docstring과 INTEGRATION_HANDOFF에 신뢰하는 동일 장면 CLI 산출물이라는 입력 전제, 다른 생성 경로의 독립 정합 검사 책임, 개수 검사의 한계를 명시했다. |

기존 `src/model.py`, `run.py`, `_interface`, 공통 규격, 기존 예제·출력·ZIP과 Notion은 수정하지 않았다. 새 신경망·검출 배경 모델·스케줄링 상태 머신은 추가하지 않았다.

## EMIT 입력 확인

각 기존 artifact descriptor에 선택적으로 `provider_metadata_path`를 지정할 수 있다. 요청 JSON 폴더 기준 경로이며, `provider_metadata_sha256`이 있으면 일치 여부를 검사한다. 실제 읽은 JSON의 해시는 항상 근거에 저장한다. `provider_metadata_source`는 출처 설명이다. 단일 STAC item, 단일 CMR granule/UMM 객체, 제품·버전·장면·획득 UTC·단위 등이 명시된 공급자 객체를 지원한다. 목록 응답은 정확히 한 장면을 선택해야 한다.

원본에 노출된 dataset/band 메타데이터는 공급자 정보와 별개로 검사하며, 모순을 무시하는 우회 옵션은 없다. 실측 ready에는 제품·버전·장면·시각·단위·배율·오프셋의 확인 근거가 필요하다. 임의로 쓴 descriptor만으로 확인 완료로 처리하지 않는다. 시각 근거는 실제 시각을 확인한 공급자 JSON 또는 원본 TIFF를 참조한다. 파일 해시와 메타데이터 대조가 공급자 진위 인증이나 현장 정답 검증을 뜻하지는 않는다.

다운로드 descriptor의 `size_bytes`와 `sha256`은 선택적인 공급자 전체 크기·체크섬이다. HTTP 206은 시작 0·끝 total−1·실제 전체 길이가 모두 일치할 때만 완전 파일로 인정한다. 부분 응답을 자동 재조립하지 않는다. HTTP 200이라도 길이 또는 사전 체크섬 근거가 전혀 없으면 완전 취득으로 기록하지 않는다. TIFF 접두부·전송 완전성 검사는 수치 COG/GDAL 검증과 별개다.

## PALM 읽기 범위

```json
{
  "mapping": {
    "roi": {"z": [0, 8], "y": [10, 50], "x": [20, 60]},
    "read_limits": {"max_cells": 1000000, "max_bytes": 134217728}
  }
}
```

기존 mapping에 추가하는 옵션 예시이며, 독립 실행 요청 전체가 아니다. ROI는 native 인덱스의 0 기반 `[start, stop)` 범위다. 생략한 축은 전체이며 stride를 지원하지 않는다. NoData 위치에 따라 행·열을 압축하거나 당기지 않는다. 원래 georeference는 전체 native 격자의 좌상단 외곽을 가리킨다. 기본 한도는 100만 선택 셀과 추정 작업 메모리 128 MiB이며, 초과하면 값 배열을 읽기 전에 거부한다. 추정에는 decoded 배열·Python 객체·2D 변환 공간을 반영하지만 프로세스 RSS의 절대 상한을 보증하지는 않는다. 명시적으로 한도를 바꿀 수 있으나 자동 재시도로 한도를 우회하지 않는다.

`preprocessing.processing.native_read`에 원본/선택 shape·범위·셀 수·dtype·추정 바이트·한도를 기록한다. `partial_vertical_column`과 `selected_vertical_bounds_m`은 부분 높이 적분을 구분한다. 이 기록은 별도 전처리 진단이며 공식 grid_metadata/detection_summary에 키를 추가하지 않는다.

## 재현과 근거

최종 전체 검사 126개에서 시스템 Python은 **120개 통과·6개 Rasterio skip**, 모듈 가상환경은 **117개 통과·9개 skip**이다. 가상환경의 추가 skip은 선택 NetCDF 검사 1개와 jsonschema 검사 2개다. 실패는 두 환경 모두 0개다. [시스템 로그](../outputs/feedback_fix_20261113/tests_system_final.txt)와 [가상환경 로그](../outputs/feedback_fix_20261113/tests_venv_final.txt)에 실제 명령·결과를 남겼다.

합성 [정상 wrapper 재실행](../outputs/feedback_fix_20261113/protocol_demo/validation_summary.json)은 passed다. 세 관측의 positive·negative·unknown 판정과 근거 파일 해시를 확인하며 외부 평가 건수는 0, 외부 지표는 전부 null이다. 14바이트 부분 응답 [재현 기록](../outputs/feedback_fix_20261113/http206_partial_reproduction/download_manifest.json)은 blocked/partial, 완전 취득 목록은 비어 있다. 이는 네트워크 mock이며 외부 다운로드 실행이 아니다.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
python -m unittest discover -s tests -v
python validate_external.py --input examples/external_validation/synthetic_pipeline_demo.json --output outputs/feedback_protocol_NEW
```

작업 전 해시, 회귀 로그, 14바이트 HTTP 206 재현 결과와 보존 검사는 [outputs/feedback_fix_20261113](../outputs/feedback_fix_20261113)에 저장한다. HTTP·래스터 header mock과 자체 생성 tiny NetCDF는 실제 외부 자료가 아니다. Rasterio가 없는 환경의 조건부 검사는 skip이며 재투영 성공으로 집계하지 않는다. 기존 약한 신호·넓은 플룸 누락 및 곡면·줄무늬 오탐의 성능 수치는 변경하지 않았다.
