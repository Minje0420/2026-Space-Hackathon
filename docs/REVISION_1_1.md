# 인터페이스 1.1.0 수정 기록

## 1.1.0 규격 보완

기동 비용은 (satellite_id, from_window_id, to_window_id)마다 하나의 보수적 비용만 교환한다. 같은 쌍의 시간별 행은 순서와 무관하게 거부한다. reference_time_s는 보수적 비용을 산출한 대표 시각을 설명하며 조회·선택·보간에 사용하지 않는다. 시간별 계산은 ADCS 내부 분석에 보존하고 유효 후보 구간 전체에 대한 상한을 교환한다. 불가·미평가 전환을 가짜 비용으로 채우지 않는다.

전력 기준 모델은 solar_pointing_model=ideal_sun_tracking, attitude_power_coupling=not_modelled다. 일조 중 패널 입사계수 1을 두되 태양 거리와 식은 계산한다. 이는 입사 손실을 제거한 낙관적 기준이며 실제 촬영 자세·패널 구동·자체 그림자에 따른 발전 손실을 검증하지 않는다. budget과 verify는 같은 하드웨어·부하·정책 parameters를 사용하며 통합 실행기가 해시로 일치 여부를 확인한다.

maneuver_estimates.energy_wh는 기본 대기 부하를 제외한 버스 측 추가 기동 전기에너지다. energy_budget.usable_energy_wh는 최소 SOC 위에서 방전효율을 고려해 전달 가능한 버스 Wh의 시점별 잔량이며 시간행을 합산하지 않는다. 요청 parameters와 parameters_sha256를 result.json에 보존해 가정을 재현한다.

메탄 입력은 실제로 WGS84 UTM 미터 좌표계(EPSG:32601~32660 또는32701~32760)로 재투영한 북향 정사각 관심 영역이다. 원본 EMIT의 EPSG:4326 격자를 메타데이터만 바꿔 넣지 않는다. grid_layout=north_up_square, origin_reference=upper_left_pixel_outer_corner, row_direction=south, column_direction=east가 필수다.

픽셀 중심은 x=origin_x_m+(column+0.5)*pixel_size_m, y=origin_y_m-(row+0.5)*pixel_size_m이다. 면적은 유효 선택 픽셀 수 N*pixel_size_m^2의 투영 평면 면적이다. 결측 위치는 유지하며 연속값의 리샘플 방식·마스크 최근접 리샘플·원본 CRS·결측 처리를 전처리 기록에 남긴다. source_crs와 resampling_method 메타데이터를 사용할 수 있다.

공식 근거: [EMIT v02 사용자 가이드 11쪽 §1.4.2](https://lpdaac.usgs.gov/documents/2250/EMIT_L2B_GHG_User_Guide_V2.pdf), [Basilisk simpleSolarPanel](https://avslab.github.io/basilisk/Documentation/simulation/power/simpleSolarPanel/simpleSolarPanel.html).

## 검증과 호환성

사용자가 재현한 125초 간격·20/200초 비용의 순서 의존 오류에 회귀 테스트를 추가했다. 이전 1.0.0 요청은 VERSION_MISMATCH로 거부한다. 이 릴리스의 공통 테스트는 68개 통과했으며 ZIP 독립 실행과 재조합 결과는 docs/DELIVERY_REPORT.json에 기록한다. 기존 논문 선정과 과학 모델 미구현 상태는 유지했다.
