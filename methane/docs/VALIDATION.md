# 메탄 탐지 검증 — 계약 1.1.0

2026-11-12, Windows / Python 3.13.9. 핵심 탐지와 합성 검증은 외부 패키지 없이 독립 실행된다. 인터페이스 통과와 합성 수치 검증을 완료했다. 아래 기존 17장면은 형상·UTM 영역이 반복되는 회귀검사이며 독립 시설·공간·형상 성능 검증으로 일반화할 수 없다. 피드백 후 변경과 별도 고정 파라미터 평가는 [FEEDBACK_UPDATES.md](FEEDBACK_UPDATES.md)를 참조한다. **실제 EMIT 관측 분석과 Rasterio 재투영 실행 검증은 미완료**다. 모든 result.json은 실행기가 생성했으며 science는 `not_assessed`를 유지했다.

## 입력 자료와 근거

- [분야 Notion](https://app.notion.com/p/41637b33a10d817db257e8598ae3cf91?pvs=204)과 [공통 인터페이스 Notion](https://app.notion.com/p/41637b33a10d819a834bd1cae8ae4c67?pvs=204)에 접근했다. 로컬 README, IMPLEMENTATION, INTERFACE, contract와 관련 schemas를 확인했다. 초기 검증은 읽기만 수행했고, 후속 요청에 따라 5번 분야와 연관 상태·발표 문서의 필요한 설명을 갱신했다. 프롬프트를 저장하지 않았다. 수정 범위는 [FEEDBACK_UPDATES.md](FEEDBACK_UPDATES.md)에 기록한다.
- [Varon et al. 2018 §5.1](https://amt.copernicus.org/articles/11/5673/2018/)의 통계적 배경 분리와 공간 필터링을 참고했다. 본 구현은 평면/MAD 기준안이며 논문의 5×5 Student t 검정, median/Gaussian 필터 또는 배출률 계산을 그대로 재현한 것은 아니다.
- [EMIT 공식 v02 가이드](https://lpdaac.usgs.gov/documents/2250/EMIT_L2B_GHG_User_Guide_V2.pdf)의 인쇄 11쪽 §1.4.2와 12쪽 §2를 확인했다. EPSG:4326, 적도에서 명목 60 m, CH4ENH의 단일 밴드 ppm·m를 확인했다. 자세한 제품·접근 기록은 [EMIT_SOURCES.md](EMIT_SOURCES.md)에 있다.
- 합성 자료는 `scripts/generate_synthetic.py`가 직접 만든 48×64 UTM 격자다. 픽셀 간격 60 m는 수학적 격자의 설정이다. 센서 시뮬레이션·관측 자료가 아니다. `examples/model_cases/suite.json`과 장면별 `generation.json`에 seed·신호·잡음·배경·결측 조건을 기록했다. 기존 examples/input, fixtures, request는 보존했다.
- 실제 COG는 확보하지 못했다. GHGC 두 주소와 CMR 접근은 ProxyError, DOI 웹 접근은 403이었다. 실제 장면 식별자·실측 성능·EMIT 마스크 일치도를 만들지 않았다. 관측 제품 버전 002는 목표 자료이며 분석 완료한 장면의 버전이라는 뜻이 아니다.

## 계산과 좌표

`src/model.py::analyze_grid`는 null을 제외한 유효 픽셀만으로 행·열을 정규화한 배경 평면을 적합한다. 반복 3σ clipping, 잔차 중앙값 보정, `1.4826022185 × MAD` noise scale을 사용한다. 잔차가 `max(threshold_sigma × noise, min_enhancement_ppm_m)`를 초과하면 픽셀을 선택한다. 이는 경험적 기준안이며 Gaussian/독립성 가정이 깨지면 정해진 오탐률을 보장하지 않는다.

4/8 연결 성분을 분리하고 최소 픽셀 수와 최소 투영 면적을 모두 적용한다. 기본은 threshold_sigma=3.5, min_pixels=4, connectivity=8이다. noise floor=0.000001 ppm·m, 배경 반복=8, min_area=0 m²이다. 후보별 raw enhancement 최대·평균, 픽셀 수, 면적, 비가중 centroid를 계산한다. row/column centroid는 인덱스이며 배출원 위치가 아니다. UTM 좌표는 분석 JSON에만 기록한다. 공식 반환은 `plume_candidates`, `plume_mask`, `detection_summary` 세 개뿐이다.

`validate_grid_geometry`, `pixel_center_m`, `pixel_area_m2`를 사용한다. 허용 CRS는 EPSG:32601~32660/32701~32760이고 grid_layout=north_up_square, origin_reference=upper_left_pixel_outer_corner, row_direction=south, column_direction=east를 검사한다.

```
x = origin_x_m + (column + 0.5) * pixel_size_m
y = origin_y_m - (row + 0.5) * pixel_size_m
area_m2 = selected_valid_pixel_count * pixel_size_m**2
```

분석적 2×2 플룸 검증은 픽셀 수 4, 면적 14,400 m², centroid=(row 4.5, column 6.5), UTM=(320420, 3999700) m를 독립적으로 확인한다. 한 셀을 결측으로 바꾸면 원래 위치는 유지되고 선택 면적은 10,800 m²가 된다. NoData는 배경·선택·평가에서 제외한다. boolean mask에서는 해당 위치를 false로 두므로 원래 enhancement의 null 유효성 정보를 함께 보존해야 한다. 모두 결측인 장면도 전체 행·열 mask를 반환한다.

`scripts/preprocess_emit.py`는 EPSG:4326 GeoTIFF의 실제 좌표 변환을 Rasterio/GDAL로 수행하도록 구현했다. 작은 ROI의 중심으로 UTM 구역·반구를 선택하며 구역/적도 횡단 ROI를 거부한다. 연속값은 bilinear 또는 average, 유효성/참조 마스크는 nearest로 재투영하고 원본 결측·ROI 밖 셀은 null로 유지한다. `source_crs`, `resampling_method` 및 별도 preprocessing.json에 원본/목표 CRS, ROI, 원본 deg 격자와 명목 공간 해상도, 목표 m 간격, NoData, 리샘플, 제품/버전/장면, 해시와 소프트웨어를 기록한다. **Rasterio 부재로 실제 래스터 경로의 성공은 입증하지 못했다.** 의존성 설치 후 실행할 지리 격자 oracle·마스크 정렬·average·CRS 거부 테스트를 제공한다.

## 정답 분리와 평가 규칙

정답은 잡음과 독립적인 타원 지지집합 또는 두 픽셀 지지집합이다. 관측 enhancement를 임계값 처리해 정답을 만드는 방식이 아니다. 조정 seed 101~104의 네 장면에서 k∈{2.5,3,3.5,4}만 비교하고, 정의된 F1의 장면 평균을 최대화한다. 동률이면 큰 k를 선택한다. 조정에서 선택된 k=2.5를 parameter_lock.json에 기록한 뒤 seed 201~213의 13개 평가 장면에 고정 적용했다. 다만 양성 정답 185픽셀 형상이 조정 3장면과 평가 6장면에 반복되며 모든 장면이 같은 UTM 영역이다. 난수 분리는 시설·공간·형상 독립성을 뜻하지 않는다. 정답 누출 방지와 평가 모집단의 독립성도 별개다. 네거티브 곡면 배경은 오탐의 범위를 확인하는 추가 스트레스 사례이며 무작위 모집단 추정이 아니다.

고정 원시 enhancement 임계값 기준안도 동일한 조정 장면에서 {80,100,120,150,200} ppm·m만 비교해 100을 선택했다. 두 방법은 동일한 4픽셀/8연결 면적 필터를 사용한다. 두 기준안에 대한 결과는 이 합성 장면 집합에서의 비교다.

모델은 reference_mask를 탐지 후 지표 계산에만 사용한다. 모든 17개 장면에서 정답을 제거한 예측이 동일함을 검증했다. 정답을 반전하는 별도 테스트에서도 mask와 후보가 동일하다. `scripts/validate_synthetic.py::assess`는 모델의 지표 함수를 호출하지 않고 TP/FP/FN/TN과 객체 대응을 별도로 계산하고 공식 summary와 대조한다.

| 지표 | 식 | 분모 0 |
|---|---|---|
| Precision | TP/(TP+FP) | null |
| Recall | TP/(TP+FN) | null |
| F1 | 2TP/(2TP+FP+FN) | null |
| IoU | TP/(TP+FP+FN) | null |

양쪽이 비면 네 지표 모두 null이다. 정답만 있으면 precision=null, 나머지=0이다. 예측만 있으면 recall=null, 나머지=0이다. reference_mask가 없으면 전부 null이다. accuracy는 공식 schema에 없어 반환하지 않는다. 평가 가능한 픽셀은 유효 enhancement와 완전한 참조가 있는 셀이다. NoData의 숨겨진 정답은 분모에서 제외한다. 모두 결측인 장면은 장면 검출/오탐률 분모에서도 제외한다.

객체는 유효 정답/예측의 8연결 성분이다. IoU 내림차순 탐욕적 일대일 대응, IoU≥0.1을 사용한다. 이는 약한 겹침을 검출로 세는 평가 규칙이며 위치/면적 정확도 보장이 아니다. 각 대응의 IoU, UTM centroid 거리, 부호 있는 면적 차이를 report.json에 보존한다. 장면 검출률은 유효 정답 양성 장면 중 예측이 하나 이상인 비율이며 해당 예측의 진위까지 보장하지 않는다.

## 기존 합성 회귀 결과 (형상·영역 반복)

기존 근거: [report.md](../outputs/synthetic_validation_v3/report.md), [report.json](../outputs/synthetic_validation_v3/report.json), [parameter_lock.json](../outputs/synthetic_validation_v3/parameter_lock.json). 조정 4개와 평가 13개의 난수만 분리했다. 원본 보고서·입력은 감사 근거로 보존하며 제목의 independent는 독립 지표 계산으로 한정한다. 새 평가의 근거는 [FEEDBACK_UPDATES.md](FEEDBACK_UPDATES.md)에 따로 기록한다.

| 평가 집계 | 평면/MAD k=2.5 | 고정 원시값 100 ppm·m |
|---|---:|---:|
| TP / FP / FN / TN | 1084 / 561 / 205 / 34338 | 1036 / 2296 / 253 / 32603 |
| Precision | 0.6590 | 0.3109 |
| Recall | 0.8410 | 0.8037 |
| F1 | 0.7389 | 0.4484 |
| IoU | 0.5859 | 0.2890 |

평면/MAD의 양성 장면 검출은 6/8=75%, 음성 장면 오탐은 1/4=25%다. 모두 결측 한 장면을 제외했다. 정답 성분은 9개, 대응 성분은 7개, 대응되지 않은 예측 성분은 2개다. 표본이 작고 의도적 실패를 포함하므로 모집단 확률이나 센서 성능으로 일반화하지 않는다.

| 주요 평가 장면 | F1 | IoU | 관찰 |
|---|---:|---:|---|
| strong | 1.0000 | 1.0000 | 185픽셀 모두 검출 |
| multiple | 0.9976 | 0.9953 | 두 플룸 분리, FP 1픽셀 |
| gradient | 0.9973 | 0.9946 | 선형 배경 경사 제거, FN 1픽셀 |
| missing | 0.9935 | 0.9870 | 유효 정답 152픽셀 검출, FP 2픽셀 |
| weak | 0 | 0 | 유효 정답 185픽셀 전부 미탐 |
| tiny | 0 | 0 | 두 픽셀 플룸은 최소 크기 필터로 제거 |
| curved_background | 0.5701 | 0.3987 | 비선형 표면 artifact에서 FP 279픽셀 |
| curved_blank | 0 | 0 | 플룸 없는 곡면 배경에 FP 278픽셀 |
| blank / blank_gradient / impulse_noise | null | null | 예측·정답 모두 비어 있음, 오탐 0 |
| all_missing | null | null | 전체 false mask, 유효 평가 픽셀 0 |

위 성능은 조정된 k=2.5 결과다. 보존된 새 기본 예제 `examples/model_cases/eval_multiple.json`은 모델 기본 k=3.5를 사용하며 별도 CLI 실행에서 후보 2개, F1=0.9880, IoU=0.9762였다. 조정된 요청은 `outputs/synthetic_validation_v3/eval_multiple/request.json`이다.

조정된 multiple 장면에서 첫 성분의 면적/중심 오차는 0이며 둘째 성분은 면적 +3,600 m²(한 픽셀), 중심 거리 3.9901 m였다. 이는 합성 격자 내 분할 중심 오차로, 위성 위치 정확도나 배출원 위치 오차를 뜻하지 않는다.

진단 그림은 각 평가 폴더의 `analysis/panels.svg`에 enhancement·정답·예측·TP/FP/FN 네 패널로 생성했다. [여러 플룸](../outputs/synthetic_validation_v3/eval_multiple/analysis/panels.svg), [곡면 배경 오탐](../outputs/synthetic_validation_v3/eval_curved_blank/analysis/panels.svg), [약한 신호 미탐](../outputs/synthetic_validation_v3/eval_weak/analysis/panels.svg), [결측](../outputs/synthetic_validation_v3/eval_missing/analysis/panels.svg)을 확인할 수 있다. 회색은 NoData다. 표시용 1~99 분위 색 범위는 계산값을 변경하지 않는다. coordinates.json은 UTM 중심과 배경 평면·noise·threshold를 저장한다. 분석 스크립트는 결과의 run/mission/parameters/입력/산출 해시가 해당 요청과 일치하는지도 확인한다.

## 재현 명령과 환경

작업 위치는 압축을 푼 `methane` 폴더다. 아래 NEW 이름은 매번 새로운 경로로 바꾼다. 테스트와 실행에는 이 폴더의 `.venv/Scripts/python.exe`를 사용했다.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python run.py --mode fixture --output outputs/fixture_NEW
python -m unittest discover -s tests -v
python run.py --mode model --input examples/model_cases/eval_multiple.json --output outputs/model_NEW
python scripts/validate_synthetic.py --output outputs/validation_NEW
python scripts/analyze_scene.py --input examples/model_cases/eval_multiple.json --result outputs/model_NEW --output outputs/analysis_NEW
```

합성 데이터를 재생성하려면 기존 폴더를 덮어쓰지 않고 `python scripts/generate_synthetic.py --output examples/model_cases_NEW`를 사용하고 검증기에 `--suite examples/model_cases_NEW`를 전달한다. 입력 파일 SHA256, canonical mission hash, contract+schemas hash, source_run_id를 로컬 SDK로 생성한다. 입력 해시·mission·run 불일치를 거부하는 테스트를 유지했다.

GeoTIFF 전처리와 독립 Draft202012 검증 패키지는 `python -m pip install -r requirements.txt`로 자기 가상환경에 설치한다. 현재 설치 환경은 기본 PIP_NO_INDEX=1이며, 이를 해제한 시도에서도 rasterio 배포 후보를 확보하지 못했다. 시스템/다른 분야에 패키지를 설치하지 않았다. `.venv` 생성 중 ensurepip의 Windows 임시 디렉터리 권한 문제가 있어 번들 pip wheel을 자기 venv에 풀어 bootstrap했으며 핵심 계산은 stdlib로 실행했다. 설치 성공을 주장하지 않는다. 시스템 Python에 이미 있는 jsonschema로 별도 독립 스키마 검사를 실행했다.

Initial release test results: **28개 중 23개 통과, 5개 skip, 실패 0**이다. skip은 Rasterio 관련 4개와 optional jsonschema 1개다. 기본 Python에서는 **28개 중 24개 통과, Rasterio 관련 4개 skip**으로 독립 Draft202012 검사도 통과했다. fixture와 기본 multiple 모델 CLI의 종료 코드는 모두 0이었다. 17개 SVG의 XML을 파싱했고, 보호된 원본 파일 37개에서 변경은 0개였다. 실행 로그는 `docs/EXECUTION_LOG.txt`에 기록했다.

테스트는 fixture와 기존 규격 검사를 유지하며 실제 모델 CLI·해시·분모·좌표·면적·순서/배경 경사 불변성·정답 누출 방지·일정 연결·잘못된 CRS와 설정·퇴화 격자를 검사한다. optional raster 테스트는 설치 부재를 명시한 skip이며 성공한 재투영 검사로 세지 않는다.

배포 ZIP은 가상환경·캐시·임시 디렉터리를 제외하고 소스, 기존 예제, 새 합성 자료, 최종 v3 검증 근거를 포함한다. 허용된 methane 폴더 안의 새 `dist/methane_implemented_v1.1.0.zip`으로 생성한다. 원래 상위 dist의 starter ZIP은 수정하지 않는다.

```powershell
python scripts/package_standalone.py --evidence outputs/synthetic_validation_v3 --output dist/methane_implemented_v1.1.0.zip
```

## 입증 범위, 실패 원인, 남은 작업

입증한 것은 계약 1.1.0을 만족하는 실제 수치 계산, 분석적 면적/중심, NoData 인덱스 보존, 합성 정답에 대한 독립 지표 대조와 탐지 입력으로 정답이 들어가지 않는 성질이다. 일정이 주어지면 observation_id/facility_id 일치를 확인하고, ID 일치가 실제 취득 검증을 뜻하지 않는다고 note에 기록한다. 외부 장면을 자체 임무의 관측으로 자동 연결하지 않는다.

평면 배경은 비선형·공간 상관 artifact를 설명하지 못하며 광범위 플룸이 배경 적합을 오염시킬 수 있다. 낮은 신호는 임계값에서 탈락하고 작은 플룸은 면적 필터에서 탈락한다. 극단적인 NoData, ROI 가장자리, 마스크 끊김은 성분 수와 centroid를 바꿀 수 있다. 합성 장면의 잡음 모델과 모양은 실제 역산 오차·기상·표면 분광 artifact를 충분히 재현하지 못한다.

실제 ENH/PLM 자료의 취득·출처·버전/장면 식별·취득시각 연결, 재투영 테스트 실행, 실제 비플룸 평가, 독립 현장 정답 검증은 남았다. EMIT PLM과 향후 비교하더라도 기관 제공 참조와의 일치도이며 독립 통제 방출 정답 성능과 구별해야 한다. 바람·질량 변환·배출량 검증을 구현하지 않아 kg/h를 산출하지 않는다. ppm·m는 지표면 ppm이 아니다. EMIT 분할이나 더 작은 픽셀 리샘플은 자체 센서의 25 m 또는 100~200 kg/h 탐지 성능을 입증하지 않는다.

반환 키와 공식 CSV 열은 확장하지 않았다. 부분 정답/유효성, 관측 취득 근거, 평가 분모와 진단 교환에 대한 후속 제안은 [INTEGRATION_REQUESTS.md](INTEGRATION_REQUESTS.md)에만 기록했다. `docs/PROTECTED_BASELINE.json`의 원본 실행기·인터페이스·기존 예제 37개 해시를 배포 전 대조한다.
