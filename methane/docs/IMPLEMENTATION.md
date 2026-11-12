# 메탄 플룸 탐지 구현

## 목적과 현재 상태

관측 기반 컬럼 증가량 지도에서 플룸 후보를 배경과 구분하고 반복 관측 임무에 연결할 검출 결과를 만든다.

`src/model.py`에 표준 라이브러리 기반 실제 계산을 구현했다. `run_model`은 배경 경사 추정·통계 임계값·연결 성분·면적 필터를 수행하며 계약 1.1.0 출력 세 개만 반환한다. 합성 검증 결과와 실패 사례는 `docs/VALIDATION.md`에 기록한다. 실제 EMIT COG 접근과 래스터 재투영의 실행 검증은 미완료다.

## 레퍼런스 사용

R08 §5.1의 배경 검정·필터·플룸 마스크를 구현 기준으로 삼는다. R09는 중단·재발 확인의 임무 근거다. R10/R11은 센서 세대·독립 방출 시험의 성능 근거로 구분한다. 실제 입력은 D01의 EMIT V002를 우선 검토하고 D02와 참조 일치도를 비교한다.

- **R08 [Quantifying methane point sources from fine-scale satellite observations of atmospheric methane plumes](https://amt.copernicus.org/articles/11/5673/2018/)** — D. J. Varon 외, 2018.
  적용: 배경 분포와 통계 검정을 이용한 플룸 마스크, 필터링, IME·단면 플럭스 방법과 풍속 오차.
  한계: 농도지도 분할과 배출률 산정은 별도 단계이며 합성 플룸으로 실제 센서 탐지 한계를 입증할 수 없음.

- **R09 [High-frequency monitoring of anomalous methane point sources with multispectral Sentinel-2 satellite observations](https://amt.copernicus.org/articles/14/2771/2021/)** — D. J. Varon 외, 2021.
  적용: SBMP·MBSP·MBMP 차분 방법과 반복 관측으로 배출 중단·재발을 확인한 사례.
  한계: Sentinel-2의 광대역 SWIR와 우리 분광기 대역·감도는 다르며 국내 소규모 배출 성능을 전용할 수 없음.

- **R10 [The GHGSat-D imaging spectrometer](https://amt.copernicus.org/articles/14/2127/2021/amt-14-2127-2021.html)** — D. Jervis 외, 2021.
  적용: 소형위성의 고분광 SWIR 시설 단위 관측, Fabry–Pérot 분광기 및 실제 운용 오차.
  한계: 초기 GHGSat-D의 약 50 m·1,000~3,000 kg/h 수준과 후속 GHGSat 성능을 구분.

- **R11 [Single-blind validation of space-based point-source detection and quantification of onshore methane emissions](https://www.nature.com/articles/s41598-023-30761-2)** — E. D. Sherwin 외, 2023.
  적용: 통제 방출·블라인드 시험을 통한 탐지·정량 검증, 배출 유무와 추정 오차 평가.
  한계: 후속 GHGSat의 0.20 t/h 정량 사례는 특정 시험 조건의 결과이며 보편적 탐지 한계가 아님.

- **D01 [EMIT L2B Methane Enhancement Data 60 m V002](https://doi.org/10.5067/EMIT/EMITL2BCH4ENH.002)** — A. Thorpe 외 NASA LP DAAC, 2025 V002.
  적용: 실측 기반 60 m 메탄 컬럼 증가량과 불확실도·민감도 COG, 비플룸 장면을 포함한 입력 자료.
  한계: 이미 복사역산된 제품으로 우리 센서의 원시 SWIR 복사역산 또는 25 m 성능 검증이 아님.

- **D02 [EMIT Methane Point Source Plume Complexes](https://us-ghg-center.github.io/ghgc-docs/user_data_notebooks/emit-ch4plume-v2_User_Notebook.html)** — NASA 미국 온실가스센터, V002.
  적용: 공개 플룸 복합체 자료와 탐색·접근 예제, 분할 결과 비교의 참조 자료.
  한계: 운영기관의 검토·추정 산출물이며 독립적인 통제 방출 정답이 아님.

- **D03 [EMIT Level 2B Greenhouse Gas Data Product User Guide](https://lpdaac.usgs.gov/documents/2250/EMIT_L2B_GHG_User_Guide_V2.pdf)** — NASA JPL LP DAAC, 2025 v02.
  적용: 제품 구분·단위·GeoTIFF 및 GeoJSON 파일 구조.
  한계: 시각화 PNG를 분석 입력 농도 데이터로 대체하지 않음.

## 구현 단계와 남은 검증

1. `scripts/preprocess_emit.py`가 EPSG:4326 단일 밴드 GeoTIFF의 명시적 ROI를 실제 UTM 격자로 재투영한다. 연속값과 마스크의 리샘플 방식을 분리하고 전처리 기록을 남긴다. Rasterio 부재로 이 래스터 경로의 실행 검증은 남아 있다.
2. `analyze_grid`가 유효한 전체 인덱스 격자에서 반복 sigma clipping으로 배경 평면을 적합하고, 잔차의 Gaussian-consistent MAD로 noise scale을 추정한다. 잔차가 `max(threshold_sigma * sigma, min_enhancement_ppm_m)`보다 큰 픽셀을 선택한다. 후자의 설정도 배경 대비 증가량이다.
3. 4/8 연결 성분과 `min_pixels`, `min_area_m2`를 적용한다. 후보의 최대/평균은 원래 ppm·m 값이며 centroid는 선택된 픽셀의 비가중 행·열 중심이다. UTM 좌표는 별도 진단에만 저장한다.
4. 정답은 탐지 계산 후 유효 픽셀의 지표 산출에만 사용한다. 합성 조정 장면과 평가 장면을 분리하고 고정 원시값 임계값 기준안과 비교한다. 비플룸·약한 신호·작은 면적·곡면 배경·NoData 사례의 성공과 실패를 함께 보존한다. 관측 참조 비교와 독립 현장 검증은 남아 있다.

Varon §5.1은 통계적 배경 분리와 공간 후처리의 근거다. 본 모델은 바람 상류 표본의 5×5 t 검정과 median/Gaussian 필터를 그대로 재현하지 않는 평면/MAD 기준안이다. threshold_sigma를 유의확률이나 보장된 오탐률로 해석하지 않는다.

## 피드백 반영

기존 17장면은 noise seed가 다르지만 양성 185픽셀 형상과 UTM 영역이 반복되므로 회귀검사로 한정한다. 새 `generate_generalization.py`/`validate_generalization.py`는 기존 k=2.5와 원시값 100 ppm·m를 고정하고 다른 형상·영역·합성 시설 그룹을 평가한다. 실측 시설/촬영 분리가 입증됐다는 뜻은 아니다.

`config/detection_physical_area.json`은 min_area_m2=14400, min_pixels=1을 명시한다. 반대로 기본값 min_pixels=4, min_area_m2=0은 기존 실행의 호환성을 위해 유지한다. 사용한 설정을 반드시 함께 보고한다. 작은 픽셀에서 물리 면적을 고정하려면 새 설정을 사용한다.

`parameters.background_regions`는 선택적 사각형 목록이며 각 사각형은 row_start, row_end, column_start, column_end의 정수 반개구간이다. 원래 enhancement에서 해당 영역의 유효 셀만 배경 적합·clipping·MAD 추정에 사용하고 모든 유효 셀의 잔차를 평가한다. 중복 영역은 합집합으로 처리한다. 범위 밖/빈 영역, 유효 표본 부재, 목표 격자의 평면 축을 추정할 수 없는 배경 표본은 거부한다. 설정이 없으면 기존 전체 유효 픽셀 적합이다. 자동으로 청정 배경을 추론하거나 정답으로 선택하지 않는다.

배경 오염·곡면 artifact가 확인되면 해당 장면을 품질 보류하고 ROI 또는 외부 배경 근거를 확인한다. 이 제한을 summary.note와 별도 진단에도 남긴다. 새 기능은 넓은 플룸의 특정 합성 실패를 완화하지만 비선형 배경 오탐을 해결한 것은 아니다. 결과와 재현 근거는 [FEEDBACK_UPDATES.md](FEEDBACK_UPDATES.md)에 기록한다.

## 입출력 계약

| 작업 | 필수 입력 | 출력 |
| --- | --- | --- |
| detect | enhancement_grid, grid_metadata | plume_candidates, plume_mask, detection_summary |

enhancement_grid와 grid_metadata는 필수다. reference_mask와 observation_schedule은 선택이다. 실제 GeoTIFF 전체 장면은 모듈 내부에서 처리하고, 필요하면 대용량 교환 형식의 별도 버전을 합의한다.

출력 파일은 공통 실행기가 저장한다. 표의 열·타입·고유 키는 _interface/contract.json, JSON 세부 필드는 _interface/schemas/에서 확인한다. 공통 규격 사본은 docs/INTERFACE.md에도 포함했다.

## 최종 목표와 완료 기준

- plume_candidates, plume_mask, detection_summary를 공통 형식으로 생성한다.
- 정밀도·재현율·F1·IoU와 장면/플룸 단위 검출·오탐, 위치·면적 오차를 보고한다.
- 관측 ID·시설 ID·장면 ID를 유지해 실제 촬영 기록과 검출 결과를 연결한다.

완료 판정에는 실제 실행 명령·입력 조건·사용 데이터·가정·그래프/수치·대조 결과·실패 사례를 남긴다. 목표 미달을 확인한 결과도 검증 근거로 보존한다.

## 해석 범위

ppm·m 컬럼 증가량은 지상 ppm 또는 kg/h가 아니다. EMIT 60 m 자료 분할이 우리 25 m 센서·100~200 kg/h 성능의 입증은 아니다. 정답 마스크와 촬영 일정은 선택 입력이며, 제공되지 않은 정답의 성능 수치를 만들지 않는다.

## 실행과 기록

```shell
python run.py --mode fixture
python -m unittest discover -s tests -v
python run.py --mode model --input examples/model_cases/eval_multiple.json --output outputs/model_NEW
python scripts/validate_synthetic.py --output outputs/validation_NEW
```

fixture는 정적 연결 예제이며 성능 결과가 아니다. model은 실제 계산을 호출한다. 변경과 실행 근거는 로컬 문서에 기록했다. 후속 사용자 요청에 따라 세부 구현 5번 Notion과 연관 문서의 필요한 메탄 상태·발표 설명을 갱신했다. 공통 계약·로컬 SDK·실행기·schemas는 수정하지 않았다. 원래 fixture 요청의 미구현 parameter는 보존하므로 model 실행에는 새 요청을 사용한다. result.json의 science는 실행기가 생성하는 not_assessed 상태를 유지하며 별도 과학 검증 보고서와 구별한다.

## Notion 구현 문서

[분야별 구현과 레퍼런스](https://app.notion.com/p/41637b33a10d817db257e8598ae3cf91?pvs=204) · [전체 구현 홈](https://app.notion.com/p/41637b33a10d81618bedc02d50abf4ac?pvs=204)

## 1.1.0 적용 사항

EMIT 원본 EPSG:4326을 실제로 WGS84 UTM 미터 좌표계로 재투영한다. 북향 정사각 격자·왼쪽 위 외곽 모서리 원점·동쪽 열 증가·남쪽 행 증가를 따른다. 좌표와 면적은 _interface/grid_geometry.py의 pixel_center_m 및 pixel_area_m2 약속을 사용한다. NoData는 위치를 유지한다.
