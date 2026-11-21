# plume_wind mass v1

GPU에서 배치로 실행하는 질량 전용 패키지다. `from package import estimate_emission`으로 사용한다. `package`의 부모 경로를 Python 검색 경로에 넣는다. PyTorch가 있는 CUDA 환경을 사용한다. 별도 서버 경로·다른 프로젝트·자료 파일에 의존하지 않는다.

호출: `estimate_emission(maps, frame_times, gsd_m, source_rc, velocity)`.

`maps`는 CUDA float32 `[B,3,128,128]`, 정합된 세 장의 signed ppm·m이다. 관측값을 0으로 자르지 않는다. `frame_times`는 `[B,3]` 초 단위 실제 촬영시각이며 순서대로 입력한다. `gsd_m`은 `[B]`의 m 단위 픽셀 크기다. `source_rc`는 `[B,2]`의 누출원 행·열 좌표다. `velocity`는 m/s 동향·북향 `[B,2]` 또는 `[B,2,128,128]`다. 지도 행은 남향, 열은 동향이다.

반환은 `[B]` float64 kg/h다. NaN은 미출력이다. `return_diagnostics=True`일 때 `emission_kgph`, `noise_hat_ppm_m`, `reported`를 가진 dict를 반환한다. 유한 음수도 그대로 반환하며 성공으로 바꾸거나 양수로 자르지 않는다.

잡음은 누출원 상류와 풍하 sector 옆 영역의 첫째·셋째 지도 차이에 대한 MAD로 추정한다. frozen fixed variance fraction 0.08768450826221467의 보정을 적용한다. 정답 잡음·참영역·clean 지도·참 배출량은 받지 않는다. 배경 중앙값/평균/평면 비교와 motion warp, flux/shape 후보 중 calibration 자료에서 선택한 규칙은 config.json에 있다. 잡음 보정계수는 추정 잡음 25~400 구간에서 로그 선형 보간하며 밖에서는 끝값을 쓴다.

보정된 픽셀 크기는 2.5, 5, 10, 25, 32.5 m다. 그 사이 입력은 로그 거리로 가장 가까운 규칙을 사용하지만 중간 크기 성능은 검증하지 않았다. 속도 field 입력의 plume-wide 축은 관측 양수 질량(선택 규칙에 M1이 있으면 그 확률)으로 집계하며, flux 후보는 제공된 field의 수직 속도를 사용한다. warp는 집계 속도로 역샘플링하는 근사다.

자료 역할과 제한: main cal의 보관된 3프레임 snapshot에서 촬영 간격 8~40초인 것들을 재사용해 회전·방출량 스케일을 바꾼 target500, 추가 v4 합격 cal target500 및 les_cal_rb300으로 선택했다. main의 원시 2D 배열이 없어 새로운 독립 시각을 추출하지 못했다. snapshot base 수와 상세 provenance는 반환 폴더 data/tcal_main/PROVENANCE.json을 본다. 500장은 독립 물리 LES 500회 또는 독립 시각 500개를 뜻하지 않는다. reporting 자료는 선택·보정에 사용하지 않았다. 시험/보호 자료는 열지 않았다.

모든 결과는 시뮬레이션이다. 시차와 영상 정합 오차는 모델링되지 않았으며 실제 위성 성능을 뜻하지 않는다. FROZEN_HASHES.json이 코드·설정·필요 가중치의 동결 목록과 aggregate SHA256을 제공한다. 동결 후 파일을 수정하지 않는다.
