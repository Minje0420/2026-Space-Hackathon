# PALM·EMIT 외부 검증과 반복 관측 근거

감사 `audit_20261113T080647Z`의 세 가지 입력·자원 방어 결함에 대한 한정 수정과 회귀검사는 [EXTERNAL_FEEDBACK_FIX_20261113.md](EXTERNAL_FEEDBACK_FIX_20261113.md)에 정리했다. 실제 외부 평가 0건·성능 지표 null 판정은 유지한다.

후속 재점검의 추가 수정·102개 시험·최신 전달 파일은 [EXTERNAL_RECHECK_20261113.md](EXTERNAL_RECHECK_20261113.md)를 참조한다. 아래 최초 실행 기록과 실패·79개 시험 로그는 과거 근거로 보존한다.

확인일 2026-11-13. 계약 1.1.0과 기존 통계 검출기를 보존한 상태로 외부 adapter, 실행/자료 접근 로그, 평가 wrapper, 별도 관측 근거 schema를 추가했다. **PALM 외부 실행·공개 원출력 사용·EMIT 실측 분할·실제 재투영 검증은 완료하지 못했다.** 기능/수학적 oracle 시험의 통과로 이를 대신하지 않는다.

## 현재 결과

| 항목 | 실제 수행 결과 | 근거 |
|---|---|---|
| PALM 직접 소규모 실행 | 미실행, 실행 환경 blocked | PALM·Fortran·MPI·NetCDF 도구 부재, WSL 조회 E_ACCESSDENIED |
| 공개 PALM 결과 | 미확보/미사용 | 공식/공개 후보 4곳 실제 GET 모두 URLError/WinError 10061 |
| EMIT ENH/UNCERT/SENS/PLM | 수치 COG 0개, 실제 장면 없음 | CMR ENH/PLM·현재/이전 GHGC 네 요청 모두 WinError 10061 |
| 실제 Rasterio 재투영 | 미실행 | 기존/외부 환경 모두 Rasterio 미확보 |
| 수학적 변환 oracle·wrapper | 별도 시험 통과 | 수직 적분·질량 단위·면적 평균·NoData·CLI·품질 gate·해시/시각 검사 |
| 반복 관측 프로토콜 | 합성 positive/negative/unknown 생성·비교 | 실제 취득·수리 이력·재발 실증이 아님 |

실제 외부 시도의 종합 파일은 [validation_summary.json](../outputs/external_sources_attempt_v1/validation_summary.json)이다. PALM/EMIT 모두 `blocked`, 완전한 외부 평가 0건, 외부 Precision/Recall/F1/IoU는 모두 null이다. 실제 관측의 제품 ID·획득 시각·풍속·방출 설정·성능을 만들지 않았다. blocked 사례의 requested/unacquired ID는 요청 구분자이며 실제 일정이나 촬영에 연결하지 않는다.

실제 접근 로그:

- [PALM wrapper 실행환경·접근 시도](../outputs/external_sources_attempt_v1/palm_acquisition/prepared/acquisition/acquisition_attempts.json)
- [PALM 직접 실행 미시작 근거](../outputs/external_sources_attempt_v1/palm_acquisition/prepared/direct_execution/direct_execution.json)
- [EMIT CMR/GHGC 조회](../outputs/external_sources_attempt_v1/emit_acquisition/prepared/acquisition/acquisition_report.json)
- [외부 의존성 설치 시도](../validation/environment/pip_install.log): 별도 `.venv_external`을 만들었지만 numpy 배포 후보를 확보하지 못했다. 기존 가상환경/전역 환경은 바꾸지 않았다.

## 실행 구조와 고정 조건

```powershell
python validate_external.py --input examples/external_validation/external_sources.json --output outputs/external_NEW
python validate_external.py --input examples/external_validation/synthetic_pipeline_demo.json --output outputs/protocol_NEW
python -m unittest discover -s tests -v
```

외부 시도 명령은 현재 환경에서 blocked JSON을 저장하고 nonzero(논리 종료 코드 2)로 종료한다. 합성 protocol 명령은 별개의 기능 시험으로 passed/종료 0이다. 기존 `python run.py --mode model --input <request> --output <새 폴더>`도 그대로다. 입력은 validation request JSON 기준 상대 경로로 읽으며 모든 출력은 methane 안의 새/빈 폴더만 허용한다.

요청에는 validation_schema_version="1.0", 명시적 run_id, parameters_path, baseline_threshold_ppm_m, cases를 둔다. cases는 case_id, kind(palm/emit/contract_grid), facility_id/observation_id/scene_id, 원본 경로·설정과 품질 근거를 지정한다. contract_grid는 synthetic_pipeline_demo로 명시한 경우만 허용한다. `validation_lock.json`은 profile·요청·기준안·판정 기준·split 검사를 계산 전에 고정한다. 새 tuning 루프는 없다. 현재 profile은 기존 k=2.5, min_area_m2=14400/min_pixels=1이다.

조정 사례가 함께 주어지면 평가 사례와 emission_source_id, wind_direction_deg, scene_group의 누락·재사용을 거부한다. 풍향 0°와 360°는 같은 방향으로 취급한다. 실제 외부 자료가 없으므로 외부 방출원·풍향·장면의 독립적인 평가 분리를 입증했다고 주장하지 않는다. 고정 조건에 따른 실제 외부 평가를 수행하는 기능만 준비됐다.

`examples/external_validation/palm_local_template.json`, `palm_provenance_template.json`, `emit_local_template.json`은 원본/설정/제품 경로를 명시하는 미실행 입력 양식이다. `__REPLACE__`뿐 아니라 예시 ROI·좌표 anchor·수직 bounds·truth threshold도 실제 출처/사전 기준으로 바꿔야 한다. template 값을 실제 장면·설정으로 집계하지 않는다. EMIT의 complete-reference 기준은 검토 라벨/coverage가 없으면 PLM만으로 통과할 수 없다.

wrapper는 adapter가 만든 1.1.0 요청을 검증한 뒤 기존 run.py를 별도 프로세스로 실행한다. 모델과 파일 작성 책임은 기존 실행기에 남긴다. reference를 제거/반전한 후보·mask가 같은지 비교하며 추가 파일은 공식 model 폴더 밖에 저장한다. 모든 result.json의 science=not_assessed를 유지한다. summary의 passed는 기재한 실행·일관성·선언 기준의 통과일 뿐 과학·센서 인증이 아니다. 성능 기준이 명시됐는데 낮으면 failed, 필요한 참조가 없으면 blocked다.

## PALM 변환과 실행 경로

`validation/palm/acquire.py`는 Linux/palmrun 및 도구를 확인한다. 명시적인 execution.command 배열, config SHA256, 작업 폴더, 새 native 출력 경로가 있으면 작은 PALM 작업을 shell 없이 실행하도록 구현했다. timeout은 최대 60초이며 stdout/stderr·실행기/config 해시·종료 코드·새 NetCDF 바이트/해시를 수집한다. 실행 성공과 과학 설정 검증은 분리한다. 현재 환경에서는 실행기를 시작하지 못했다.

기존 공개 결과를 사용하려면 source에 native NetCDF 경로/sha256/provenance_manifest를 제공한다. manifest는 model="PALM", data_origin="external_simulation", 실제 version, HTTPS source_url, original_file·config_file 경로/해시, simulation의 case_id/emission/wind/turbulence/boundary_conditions/time_s/native_grid를 요구한다. 공개 결과와 직접 실행 여부는 provenance로 구분한다. 정규화 JSON은 native 파일과 mapping 해시를 연결하고 native에서 재추출한 배열과 정확히 일치해야 한다. 임의 배열에 PALM 라벨만 붙인 JSON은 받지 않는다. 해시는 파일 일관성 근거이며 작성자·물리 정확성의 독립 인증이 아니다.

mapping에는 tracer_variable, time/z/y/x dimension 이름, time_index, x/y coordinate, native units, z_edges_m, background_scalar, 축 방향을 명시한다. 현재 native reader는 정확히 매핑한 4개 축, 미터 단위 좌표/수직 경계, simulation seconds 형태를 요구한다. 다른 staggered/CF 시간 형식은 명시적 export/매핑 확대와 검증이 필요하다. 실제 PALM 파일 호환성을 이번 시험으로 입증하지 못했다.

수동 희석 추적자는 메탄 수송의 대리 변수이며 반응 화학·복사전달·위성 촬영 시뮬레이터가 아니다. 변환은 다음과 같다.

```
column_ppm_m = sum((chi_layer_ppm - background_layer_ppm) * dz_layer_m)
delta_chi_ppm = (delta_rho_ch4 / rho_air) * (M_air / M_ch4) * 1e6
rho_air = P_absolute * M_air / (R * T_actual)
```

kg/m³ 변환에는 명시적인 공기 밀도 또는 절대압·실제 기온과 공기/메탄 몰질량을 기록한다. PALM 섭동 압력과 잠재온도를 그대로 사용하지 않는다. 수직 bounds는 셀 중심으로 추정하지 않는다. 한 층이 결측이면 전체 column을 null로 둔다. 미터 단위 평균 coarsening은 정사각 격자를 유지하며 원래 footprint 일부가 결측이면 coarse cell도 null이다. 행 방향이 북쪽인 원본은 위치를 유지하며 남향 row 순서로 바꾼다. 지리 anchor/변환 근거가 없는 local 격자를 UTM이라고 부르지 않는다.

정답은 잡음 없는 외부 column의 픽셀 평균 후 사전 고정한 truth_threshold_ppm_m로 정의한다. 이후에만 seed가 고정된 관측 잡음을 추가한다. threshold는 모델 출력/장면별 최고 F1로 고르지 않는다. NoData는 null/빈 CSV로 남긴다. PALM 제품의 metadata.source_kind는 synthetic이다.

## EMIT 수치 제품과 부분 참조

`validation/emit/acquire.py`는 실제 제품 탐색/다운로드 manifest를 지원한다. optional Earthdata token은 NASA 대상으로만 전송하고 로그에 값을 남기지 않는다. `adapter.py`는 enhancement/uncertainty/sensitivity 역할의 별도 수치 COG, version 002, scene_id, acquired_utc, timestamp_source, source_url, SHA256을 기록한다. 공통 collection 이름으로 품질 자료를 지정하면 variable 또는 source_role로 UNCERT/SENS를 식별해야 하며 동일 물리 파일의 세 역할 재사용을 거부한다.

PLM은 여러 ENH 장면을 포함할 수 있으므로 associated_enhancement_scene_ids와 association_source를 요구한다. 명시한 장면 ID/획득 시각이 원본 메타데이터와 다르면 조용히 덮어쓰지 않고 실패시킨다. PNG·로그인 HTML·비수치 display TIFF는 받지 않는다.

실제 Rasterio 경로는 기존 전처리 함수를 사용해 EPSG:4326에서 WGS84 UTM 북향 정사각 ROI로 warp하고 UNCERT/SENS/PLM/검토 coverage를 같은 transform/shape에 정렬한다. 원본/목표 CRS·ROI·원래 명목 해상도·목표 픽셀 간격·각 리샘플·NoData를 기록한다. 유한한 음이 아닌 UNCERT, 양수 SENS와 명시한 cutoff만 적용하며 탈락 셀은 null이다. 이 정렬 경로는 현재 실행하지 못했다.

CH4PLM이 없으면 음성 정답이 아니다. PLM에는 검토/윤곽 buffer가 있으므로 양의 support는 부분 proxy다. 완전한 review_labels/review_coverage가 모든 유효 ENH 셀을 덮을 때만 공식 reference_mask를 제공한다. 그 외에는 공식 지표를 null로 유지하고, is_evaluable 범위와 유효 ENH에 겹치는 양의 proxy만 product_support_coverage로 비교한다. 이를 precision/recall/F1/IoU 또는 독립 현장 성능으로 이름 바꾸지 않는다.

## 평가·그림·실패 보존

완전한 참조가 있는 경우 TP/FP/FN/TN, Precision/Recall/F1/IoU, 8연결 플룸 대응·오탐/미탐, UTM 중심 거리와 부호 있는 면적 오차를 별도 계산한다. 대응은 기존 evaluator의 IoU≥0.1 탐욕적 일대일 규칙이다. 원시값 100 ppm·m 기준안도 동일한 입력·최소 픽셀/물리 면적 필터로 비교한다. 분모 0/참조 부재는 null이다. 전체 결측은 성공한 음성으로 세지 않는다.

`external_comparison.svg`는 enhancement, 정답/부분 proxy, 예측, 원시값 기준 mask, 완전 참조에서만 오류, 유효/미검토 범위를 보여준다. baseline_plume_mask.csv는 공식 모델 산출물이 아닌 wrapper 파일이다. [합성 양성 비교 그림](../outputs/external_pipeline_final_v3/demo_positive/external_comparison.svg)은 작은 기능 oracle이며 외부 결과 그림이 아니다. 외부 파일을 확보하지 못했으므로 PALM/EMIT 비교 그림을 합성 이미지로 대신 만들지 않았다.

합성 기능 예제에서 양성·품질 미달 입력은 TP=20/FP=0/FN=0, F1=1이었고 음성은 양쪽 mask가 비어 F1=null이었다. 품질 미달 예제는 지표가 높아도 assessment=unknown이다. 이는 대규모 성능 통계가 아닌 wrapper/품질 gate 시험이다. root summary에서 complete_external_evaluation_cases=0과 외부 지표 null을 유지한다.

기존 [17장면 회귀](../outputs/synthetic_validation_v3/report.json)와 [22장면 고정 형상·영역 평가](../outputs/generalization_validation_v1/report.json)를 보존했다. 기존 새 형상 12장면 F1=0.8926이지만 넓은 플룸·비선형 배경·면적 경계 포함 21장면은 F1=0.4234(원시값 기준 0.7802)다. 넓은 플룸 전체 미탐과 곡면/줄무늬 오탐을 해결했다고 주장하지 않는다. 자세한 실패는 [FEEDBACK_UPDATES.md](FEEDBACK_UPDATES.md)에 있다.

## 반복 관측과 스케줄링 전달

[INTEGRATION_HANDOFF.md](INTEGRATION_HANDOFF.md)의 별도 schema 1.0을 사용한다. 각 case의 methane_observation_evidence.json에 ID·실제/명시적 UTC·assessment·reason_codes·quality·원본/결과 해시를 둔다. 같은 시설 관측을 실제 UTC 순서로 정렬하고 등록된 footprint/공통 비교 영역이 확인될 때만 비교한다.

시각·정합·유효 셀·구름/품질·잡음/배경·근거 파일이 부족하거나 처리가 blocked/failed이면 unknown이다. negative는 해당 유효 관측 조건의 미검출이다. mask의 NoData=false, 단일 negative, positive→negative를 청정·누출 종료·수리 성공으로 해석하지 않는다. 수리 사건 수신·재관측 요청·재발 상태 머신은 구현하지 않았다.

## 시험과 보존

최종 시험 건수와 로그는 [EXTERNAL_TESTS_VENV.txt](EXTERNAL_TESTS_VENV.txt), [EXTERNAL_TESTS_SYSTEM.txt](EXTERNAL_TESTS_SYSTEM.txt)에 보존한다. PALM 질량/수직적분·평균·NoData·원본 provenance, EMIT 역할/장면/부분 정답 방어, wrapper/품질/반복 관측/해시 검사를 포함한다. 시스템 Python의 수학적 NetCDF reader oracle도 실제 PALM 결과가 아니다.

최종 가상환경은 **79개 중 71개 통과·8개 skip·실패 0**, 시스템 Python은 **79개 중 74개 통과·5개 skip·실패 0**이다. venv의 skip은 실제 래스터 경로 5개, 선택 NetCDF reader oracle 1개, 독립 jsonschema 2개다. 시스템 Python에서는 reader/독립 schema가 실행돼 통과했고 래스터 5개는 계속 미실행이다. 완성 산출물의 summary 7개와 관측 근거 5개는 독립 Draft202012 및 실제 파일 해시로 검증했고, SVG 6개 XML을 파싱했다. 근거는 [EXTERNAL_ARTIFACT_AUDIT.json](EXTERNAL_ARTIFACT_AUDIT.json)이다.

소스·기존/신규 입력·로그·실패·근거를 묶은 로컬 ZIP은 `dist/methane_external_validation_v1.0.zip`이다. schema 1.0은 wrapper/근거 규격이며 메탄 모델 계약은 계속 1.1.0이다. 전역 환경·공용 호스팅에는 배포하지 않았다.

`docs/EXTERNAL_BASELINE.json`에 기록한 기존 source/계약/예제 249개에서 변경은 0개다. 통계 모델·_interface·run.py·기존 전처리·기존 입력과 실패 결과는 수정하지 않았다. Notion/GitHub/공용 배포/전역 환경에도 쓰지 않았다. 테스트에서 만든 빈 임시 폴더의 정리는 자동 승인 검토에서 거부됐으며 자료 묶음에서는 제외한다.

## 남은 작업과 주장 범위

실행 가능한 Linux/PALM/MPI/NetCDF 환경과 작은 versioned 설정, 검증 가능한 native 원출력/방출·바람·난류·경계조건, EMIT ENH/UNCERT/SENS/PLM 수치 제품·제품 metadata·검토 coverage, Rasterio 환경을 확보한 뒤 같은 wrapper를 실행해야 한다. 실제 source/scene 분리와 취득 시각·좌표·품질을 확인한 외부 평가가 필요하다.

평가 코드를 구현한 것과 실제 외부 검증 완료는 다르다. PALM은 확산 모델이며 위성 촬영 시뮬레이터가 아니다. EMIT proxy 일치도도 독립 현장 정답이 아니다. 자체 센서 25 m·100~200 kg/h, 원시 분광 역산, 바람/질량 기반 배출률, 실제 수리·배출 저감·재발 실증은 완료하지 않았다. 문헌과 공식 규격의 사용 범위는 [EXTERNAL_REFERENCES.md](EXTERNAL_REFERENCES.md)에 기록했다.
