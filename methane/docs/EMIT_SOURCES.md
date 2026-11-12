# EMIT 자료 확인과 전처리 범위

2026-11-12 확인. 실제 관측 COG는 이 환경에서 내려받지 못했다. 다음 코드는 실제 재투영을 구현하지만 Rasterio가 설치되지 않은 현재 실행환경에서는 래스터 경로를 실행 검증하지 못했다. 실행된 합성 탐지 검증과 아래의 미실행 래스터 검증을 구분한다.

## 공식 자료 확인

- [EMIT L2B GHG User Guide v02, April 2025](https://lpdaac.usgs.gov/documents/2250/EMIT_L2B_GHG_User_Guide_V2.pdf), 인쇄 11쪽 §1.4.2: 원본 COG는 EPSG:4326 경위도 격자이고 정사보정 과정에서 최근접 리샘플을 사용한다. 표의 명목 60 m는 적도 기준이다. 인쇄 12쪽 §2 및 §2.2: CH4ENH는 단일 밴드 matched-filter 컬럼 증가량 ppm·m이고 CH4PLM은 검토된 플룸 복합체 제품이다. 원시 복사휘도나 독립 현장 정답으로 해석하지 않는다.
- [EMIT L2B Methane Enhancement Data 60 m V002, DOI](https://doi.org/10.5067/EMIT/EMITL2BCH4ENH.002): 목표 관측 입력 제품. DOI 웹 요청은 403으로 실패했다. 버전·장면 ID는 내려받은 관측을 확보한 뒤 기록해야 하므로 현재 관측 장면 ID를 만들지 않았다.
- [NASA U.S. GHG Center V002 notebook](https://us-ghg-center.github.io/ghgc-docs/user_data_notebooks/emit-ch4plume-v2_User_Notebook.html): 현재 문서는 STAC `https://earth.gov/eic/api/stac/ghgc`, `emit-ch4plume-v2` collection을 사용한다. PLM은 검토된 농도 플룸 제품이며 독립적인 0/1 정답 마스크가 아니다. 시각화 PNG·타일은 농도 입력으로 사용하지 않았다.
- [Varon et al. 2018 §5.1](https://amt.copernicus.org/articles/11/5673/2018/amt-11-5673-2018.html): 논문은 바람 상류 배경 표본과 5×5 주변 분포의 t 검정, 3×3 중앙값 필터와 Gaussian 필터로 마스크를 구성한다. 본 탐지 모델의 평면 배경·MAD 임계값·연결 성분은 통계적 배경 분리 원리를 적용한 별도 기준안이다. 논문의 알고리즘 전체나 배출량 추정을 재현했다고 주장하지 않는다.

## 관측 자료 접근 시도

Python `requests.get(..., timeout=15)`로 아래 세 주소에 접근했다. 세 주소 모두 네트워크 프록시 연결의 `ProxyError`로 실패했다. HTTP 인증 결과나 자료 부재를 확인한 것은 아니다. 자격증명·승인 우회는 시도하지 않았다.

1. `https://earth.gov/eic/api/stac/ghgc/collections/emit-ch4plume-v2/items?limit=1`
2. `https://data.ghg.center/api/stac/collections/emit-ch4plume-v2/items?limit=1` (이전 서비스 주소)
3. `https://cmr.earthdata.nasa.gov/search/granules.json?short_name=EMITL2BCH4ENH&version=002&page_size=1`

따라서 실제 관측 분할, EMIT 마스크 일치도, 실제 비플룸 오탐률, 독립 현장 성능은 미완료다. 연결된 임무 관측의 결과라고 표현할 자료도 없다.

## 구현된 전처리

`scripts/preprocess_emit.py`는 로컬 단일 밴드 EPSG:4326 GeoTIFF와 명시한 ROI를 받아 GDAL 좌표 변환을 수행한다. 단순 CRS 이름 변경은 허용하지 않는다. ROI 중심으로 WGS84 UTM 구역과 반구를 선택하며, 구역·적도를 가로지르는 ROI와 UTM 범위 밖 ROI를 거부한다. 출력은 북향 정사각 격자이며 원점은 좌상단 픽셀 바깥 모서리다.

연속값은 bilinear(기본) 또는 average, 원본 유효성 마스크와 선택적인 0/1 참조 마스크는 nearest로 재투영한다. NoData·원본 마스크·비유한 수는 NaN으로 리샘플에서 제외한다. 재투영한 원본 유효성 마스크와 교차하고 ROI 바깥 픽셀 중심도 null로 둔다. 유효한 농도 0은 0으로 유지한다. 모든 행·열 위치를 CSV에 남긴다. 참조 마스크가 유효한 enhancement 셀에서 결측이면 부분 정답으로 성능을 꾸미지 않고 거부한다. 농도 PLM raster는 0/1 참조 마스크로 받지 않는다.

원본과 참조 raster는 전체 파일을 배열로 읽지 않고, 패딩까지 포함한 목표 격자의 전체 픽셀 외곽을 원본 CRS로 역변환(densify 21)하여 읽기 window를 만든다. 그 범위에 원본 두 셀의 보간 halo를 더하고 원본 범위로 제한한다. 따라서 거친 average 픽셀의 면적이 ROI를 넘어가더라도 필요한 원본 지지 영역을 작은 고정 ROI halo로 잘라내지 않는다.

`preprocessing.json`에는 입력 SHA256·실제 원본 CRS·원본 픽셀 크기(deg)·명목 공간 해상도(m)·제품/버전/장면·ROI·UTM 선택·목표 픽셀 크기·각 리샘플 방식·NoData 정책·소프트웨어 버전을 남긴다. `source_crs`, `resampling_method`는 공식 grid_metadata에도 기록한다. 새 `request.json`의 입력 파일/mission/contract/run 해시는 로컬 SDK 함수로 생성한다. template의 schedule·reference·미구현 parameters는 복사하지 않으며 실제 관측 연결을 추론하지 않는다.

검증한 탐지 설정은 `--parameters <parameters.json>` 또는 `write_case(..., parameters={...})`로 명시적으로 전달한다. JSON 객체를 그대로 요청에 보존하며, 생략하면 빈 parameters로 모델 기본값을 사용한다. template에 남아 있는 scaffold 설정을 자동 복사하지 않는다.

## 재현 명령

루트 담당자가 관리하는 이 폴더의 가상환경/requirements에 Rasterio 의존성을 설치한 다음 아래를 실행한다. 현재 Rasterio 부재로 실제 래스터 테스트는 명시적으로 skip된다. `choose_utm`과 출력 경로 방어는 의존성 없이 실행된다.

현재 전처리 테스트 8개 중 4개 통과, 4개 Rasterio 필요 테스트 skip. 실행된 검사는 UTM 선택·거부 조건·출력 경로 방어·명시 설정 보존과 입력 해시 연결이다. 선택 래스터 검사는 알려진 투영 좌표, 내부 NoData의 실제 투영 위치, 참조 mask 정합, 거친 average window 결과와 전체 원본 warp의 일치, 잘못된 CRS·부분/비이진 정답 거부를 포함한다. skip된 항목의 통과를 주장하지 않는다.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_preprocess.py -v
.\.venv\Scripts\python.exe scripts/preprocess_emit.py --source <local_ENH.tif> --roi <west> <south> <east> <north> --pixel-size-m 60 --scene-id <actual_scene_id> --facility-id <mission_facility_id> --observation-id <external_unlinked_id> --product EMITL2BCH4ENH --product-version 002 --native-resolution-m 60 --source-kind observed --units ppm_m --output examples/observed_cases/<new_case>
.\.venv\Scripts\python.exe run.py --mode model --input examples/observed_cases/<new_case>/request.json --output outputs/<new_run>
```

원본의 명목 공간 해상도와 재투영 후 픽셀 간격은 다르다. 작은 출력 픽셀은 센서 해상도 향상이 아니다. 이 전처리·분할은 자체 센서 25 m 또는 100~200 kg/h 성능, 지표면 ppm, kg/h 배출량을 입증하지 않는다.
