# 외부 검증 출처와 사용 범위

확인일: 2026-11-13. Notion은 읽기만 했으며 이 단계에서 수정하지 않았다. 최신 계획은 [추가 구현 계획](https://app.notion.com/p/41737b33a10d819397dcfa2ac6f9eea3), [메탄 분야](https://app.notion.com/p/41637b33a10d817db257e8598ae3cf91), [공통 규격](https://app.notion.com/p/41637b33a10d819a834bd1cae8ae4c67)을 대조했다.

## 논문

1. Maronga et al. (2020), *Overview of the PALM model system 6.0*, Geoscientific Model Development 13, 1335–1372. [DOI 10.5194/gmd-13-1335-2020](https://gmd.copernicus.org/articles/13/1335/2020/). 외부 LES의 구성과 모델 가정을 설명하는 근거다. 6.0 논문과 현재 25.04 문서의 버전을 혼동하지 않는다. 이 논문의 검증 이력이 우리 설정의 메탄/센서 검증 완료를 뜻하지 않는다.
2. Gronemeier et al. (2021), *Evaluation of the dynamic core of the PALM model system 6.0 in a neutrally stratified urban environment: comparison between LES and wind-tunnel experiments*. [DOI 10.5194/gmd-14-3317-2021](https://gmd.copernicus.org/articles/14/3317/2021/). 독립 외부 실험과 유동 모델을 대조하는 방식의 근거다. 특정 도시 중립 유동의 동역학 코어 평가를 메탄 분할·센서 전체 인증으로 전용하지 않는다.
3. Varon et al. (2018), *Quantifying methane point sources from fine-scale satellite observations of atmospheric methane plumes*. [DOI 10.5194/amt-11-5673-2018](https://amt.copernicus.org/articles/11/5673/2018/). LES 의사관측과 배경 분리/플룸 마스크를 검토하는 근거다. 현재 평면/MAD 검출기는 논문의 국소 t 검정·공간 필터와 다르며 저자 코드나 kg/h 계산 재현을 완료하지 않았다.

## PALM 공식 규격과 실제 접근

- [PALM 25.04 설치·시작 문서](https://docs.palm-model.org/25.04/Get_Started/): Linux·bash·컴파일러·MPI와 일치하는 NetCDF 환경이 필요하다. 현재 Windows에서 PALM·Fortran·MPI·NetCDF 개발 도구가 없고 WSL 조회는 E_ACCESSDENIED다. C++ 실행기 하나가 발견된 것이 전체 환경 충족을 뜻하지 않는다.
- [PALM 25.04 출력 변수](https://docs.palm-model.org/25.04/Reference/LES_Model/Output_quantities/): 수동 스칼라 s는 설정에 따라 ppm 또는 kg m⁻³이므로 단위를 추정하지 않는다. 수직 셀 경계, 시간/축 단위와 배경을 명시적으로 매핑한다. 질량농도 변환에 PALM의 섭동 압력 p를 절대압처럼 쓰거나 잠재온도 θ를 실제 기온 T처럼 쓰지 않는다.
- 공개 자료 후보 [FMI B2SHARE DOI](https://doi.org/10.57707/fmi-b2share.aa26887f3a584d0e965e42fd73e7707f)는 원출력 확보 후보로만 기록했다. 실제 native NetCDF·설정·버전·방출/경계조건을 확보·검증하지 못했으므로 공개 PALM 결과를 사용했다고 집계하지 않는다.

`outputs/palm_acquisition_20261113_v1/acquisition_attempts.json`과 wrapper의 `outputs/external_sources_attempt_v1/palm_acquisition/prepared/acquisition/acquisition_attempts.json`은 실제 명령·HTTPS 시도를 기록한다. 네 주소 GET 모두 URLError/WinError 10061이었다. 웹 문서 열람과 실행 프로세스의 수치 자료 다운로드는 다른 경로이며, 문서 접근 성공을 원출력 확보로 계산하지 않는다.

## EMIT 공식 제품

- [CH4ENH V002 제품](https://doi.org/10.5067/EMIT/EMITL2BCH4ENH.002): ENH·UNCERT·SENS 수치 COG를 구분한다. ENH/UNCERT는 ppm·m, SENS는 무차원이며 fill 값 -9999와 실제 NoData를 처리한다. PNG·RGB 그림은 사용하지 않는다.
- [EMIT L2B GHG User Guide v02](https://lpdaac.usgs.gov/documents/2250/EMIT_L2B_GHG_User_Guide_V2.pdf), 인쇄 8~12쪽: 원본은 EPSG:4326이고 60 m는 적도에서 명목 해상도다. PLM 복합체는 여러 ENH 장면에 걸칠 수 있으므로 PLM global ID를 ENH scene ID와 같다고 가정하지 않는다. PLM 시각은 포함 장면의 가장 이른 시각일 수 있다.
- [EMIT GHG ATBD v0.2](https://lpdaac.usgs.gov/documents/2251/EMIT_GHG_ATBD_V2.pdf), §4.2.2, §4.2.4, §5, §6.2: 민감도/불확실도와 검토된 PLM의 역할을 구분한다. PLM 윤곽은 배경 buffer를 포함할 수 있고 검토 대상은 포괄적 현장 정답이 아니다. 따라서 유한한 양의 PLM support는 proxy 일치도이며 완전한 0/1 플룸 정답으로 사용하지 않는다.

adapter는 양수 SENS와 유한한 UNCERT를 확인하고 명시한 cut-off만 적용한다. 민감도 나눗셈을 자동 적용하지 않는다. UNCERT/SENS만 있다고 cloud·배경 적합성까지 통과로 만들지 않는다. 검토된 라벨과 review_coverage가 모든 유효 ENH 셀을 덮을 때만 공식 reference_mask를 전달한다.

CMR ENH/PLM과 현재/이전 GHGC 실제 조회 네 건은 모두 WinError 10061로 실패했다. 근거는 `outputs/emit_acquisition_20261113/acquisition_report.json` 및 wrapper의 EMIT preparation/acquisition 로그다. 인증에 성공했거나 자료가 없음을 확인한 것은 아니다. 실제 제품 ID·취득 시각·ROI·실측 성능은 확보된 자료에서만 기록하며 현재 만들어내지 않았다.

## 구현과 출처의 관계

| 구현 | 출처를 적용하는 부분 | 이번에 입증한 범위 |
|---|---|---|
| validation/palm/acquire.py | 공식 실행 환경·native 출력·실행 로그 수집 | 환경/접근 실패 기록, 직접 실행 경로의 거부/로그 처리 |
| validation/palm/adapter.py | 명시한 s 단위·수직 적분·셀 평균 | 수학적 변환 oracle, 실제 PALM 외부 실행은 미완료 |
| validation/emit/acquire.py | 공식 제품 탐색·다운로드·출처 기록 | 실패·잘못된 다운로드·비밀정보 제외 처리 |
| validation/emit/adapter.py | 수치 COG·실제 UTM·UNCERT/SENS·부분 PLM | 비래스터 방어 검사, 실제 Rasterio/관측 경로는 미실행 |
| validation/evidence.py | 명시적 시각·해시·품질·좌표 비교 | 관측별 증거/보수적 unknown 처리, 실제 수리·재발 판정 없음 |

추가 패키지는 `validation/requirements-external.txt`에 고정했다. 별도 `.venv_external` 설치 시도는 numpy 배포 후보를 확보하지 못해 실패했다. PALM은 Python 패키지 설치로 대체하지 않으며 전역/다른 분야 환경을 변경하지 않았다.
