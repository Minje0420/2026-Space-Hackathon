# 통합 인터페이스 명세

현재 계약 버전은 **1.1.0**이다. 파일 기반 입출력과 독립 CLI를 사용하며, 각 분야는 다른 분야의 Python 패키지를 import하지 않는다. 공통 계약 원본은 `contracts/`, 실행 보조 코드 원본은 `interface_sdk/`다. 각 폴더의 `_interface/`는 팀별 배포를 위한 동일 사본이다.

## 실행 순서

```text
orbit.analyze → adcs.analyze → power.budget → scheduling.plan → power.verify
                                                      └──→ methane.detect
power.verify의 불가 결과 → 선택적 scheduling.power_feedback
```

메탄의 enhancement_grid는 외부에서 제공되는 관측자료 또는 별도 합성 입력이다. 궤도·촬영 일정이 분광 영상을 자동 생성하는 것으로 연결하지 않는다. 통합 예제는 같은 관측 ID로 일정과 장면을 연결한다. 초기 실행기는 6단계를 한 번 실행하며 재계획 반복은 이후 구현한다.

## 공통 약속

| 항목 | 고정 규칙 |
| --- | --- |
| 언어 | Python 3.11 이상을 대상으로 작성, 표준 라이브러리로 실행 |
| 시간 | UTC ISO 8601 Z 기준 epoch, 표의 시간은 epoch 이후 초 |
| 시간창 | [start_s, end_s) 반개구간, duration = end_s − start_s |
| 위치와 속도 | GCRS, m 및 m/s; 지상 기준 ITRS, WGS84 위경도 deg |
| 자세 | Hamilton scalar-first wxyz, 오른손 좌표계, body→GCRS 능동 회전 |
| 각도와 각속도 | 출력 표는 rad·rad/s; `_deg`로 끝나는 필드는 도 |
| 기동 | 토크 N·m, 각운동량 N·m·s, 기동 에너지 Wh |
| 전력 | 순간 W, 에너지 Wh, SOC 0~1 비율 |
| 메탄 | 컬럼 증가량 ppm·m; 결측은 CSV의 빈 수치 셀(null) |
| 파일 | UTF-8 JSON/CSV, 입력 BOM 허용, CSV 열 이름과 순서 고정 |
| 식별자 | satellite_id, facility_id, window_id, observation_id, scene_id를 교환 |

GCRS와 TEME를 같은 ECI로 섞지 않는다. 실제 좌표 변환과 일조 계산은 궤도 모델에서 구현할 항목이다. 자세 규약은 향후 자세 로그·제어기에서도 유지한다.

## 요청 형식

각 모듈은 `--mode fixture|model --input request.json --output 새_결과_디렉터리`를 받는다. `--mode`는 필수다. 입력 경로는 요청 JSON 파일 위치를 기준으로 해석하며 절대경로도 허용한다. 출력 디렉터리는 새로 만들거나 비어 있어야 한다.

요청의 필수 필드는 schema_version, run_id, module, operation, mission, parameters, inputs다. mission은 실행별 공통 설정의 전체 스냅샷이다. parameters에 각 분야의 추가 가정을 넣는다. inputs는 이름별 파일 참조다.

각 입력 참조에는 path, artifact_type, source_kind가 필수다. 통합 실행기는 sha256, mission_sha256, contract_sha256, source_run_id도 넣어 다른 임무·실행·규격·파일의 혼용을 차단한다. 상대경로는 요청 파일의 디렉터리 기준이다. 독립 실행 예제의 모든 입력도 해당 분야 폴더 안에 들어 있다.

## 단계별 입출력

| 모듈과 작업 | 필수 입력 | 출력 |
| --- | --- | --- |
| orbit / analyze | mission | ephemeris, observation_windows |
| adcs / analyze | ephemeris, observation_windows | maneuver_estimates, tracking_capability |
| power / budget | ephemeris | energy_budget |
| scheduling / plan | observation_windows, maneuver_estimates, tracking_capability, energy_budget | observation_schedule, scheduling_decisions |
| power / verify | ephemeris, observation_windows, maneuver_estimates, observation_schedule | power_timeline, power_assessment |
| methane / detect | enhancement_grid, grid_metadata | plume_candidates, plume_mask, detection_summary |

scheduling은 power_feedback을, methane은 reference_mask와 observation_schedule을 선택 입력으로 받는다. 선택 입력을 제공했다면 필수 입력과 같은 방식으로 검증한다.

## 결과 봉투와 출처

각 모듈은 결과 파일과 `result.json`을 생성한다. result.json에는 버전·run_id·모듈·작업·모드·임무 해시·계약 해시·입력 출처·산출 파일 해시·검증 범위가 들어 있다. 산출 파일 경로는 result.json 기준 상대경로다.

`validation.interface=passed`는 형식·식별자·연결 검사를 통과했다는 뜻이다. `validation.science=not_assessed`는 이 인터페이스가 과학적 정확도를 판정하지 않았다는 뜻이다. 실제 모델을 채워 실행해도 과학 검증은 별도 근거로 관리한다.

fixture 모드는 `examples/fixtures/작업/`의 정적 예제를 내보내며 `implementation_status=scaffold`로 표시한다. 예제는 시뮬레이션 결과가 아니다. 전력 feasible과 탐지 성능 수치는 null이며, 이를 성공 수치로 바꾸면 예제 실행이 거부된다.

model 모드는 `src/model.py`의 `run_model(request, inputs)`를 호출한다. 현재 이 함수는 MODEL_NOT_IMPLEMENTED 오류를 내도록 두었다. 실제 모델 대신 예제로 자동 전환하지 않는다. 구현자는 모든 필수 출력을 Python 행 사전 목록 또는 JSON 사전으로 반환한다. CLI가 검증·저장을 수행한다.

## 오류 처리

오류는 stderr에 JSON으로 출력하며 CLI 종료 코드는 인터페이스/미구현 오류 2, 예기치 않은 모델 예외 3이다. 통합 실행은 실패 단계에서 멈추고 integration_failure.json을 남긴다. 결과 디렉터리에 이전 결과가 있으면 덮어쓰지 않는다.

VERSION_MISMATCH, CONTRACT_MISMATCH, MISSION_MISMATCH, RUN_MISMATCH, INPUT_HASH_MISMATCH, MODULE_MISMATCH, OUTPUT_EXISTS, MODEL_NOT_IMPLEMENTED를 구분한다. 잘못된 열·비유한 수·중복 ID·시간창 밖 일정·같은 위성의 중복 일정·누락된 전환 비용도 거부한다.

power_assessment.feasible=false 또는 requires_replan=true이면 통합 결과의 schedule_status는 needs_replan이고 종료 코드는 1이다. fixture의 feasible=null은 전력 적합성을 미평가했다는 뜻이다.

## 변경과 동기화

필드·단위·식별자 약속을 바꾸려면 공통 계약을 먼저 수정하고 버전을 명시적으로 갱신한다. 현재는 정확히 같은 버전과 계약/스키마 해시만 연결한다. 같은 버전 이름을 유지한 채 서로 다른 스키마를 배포하지 않는다.

```shell
python tools/sync_interfaces.py
python tools/sync_interfaces.py --check
python tools/package_modules.py
```

분야별 `_interface/`를 직접 수정하지 않는다. 팀의 `src/`, 모델용 파일·추가 의존성·설명은 해당 분야 폴더 안에서 수정한다. 각 팀이 수정한 분야 폴더를 같은 이름으로 다시 모으면 통합 실행기가 해당 CLI를 호출한다. 별도 가상환경은 `--python-map config/module_python.example.json` 형식으로 실행 파일 경로를 지정한다.

## 범위

현재 공통 런타임은 저장된 스키마에서 사용하는 제한된 JSON Schema 어휘를 검증한다. 범용 JSON Schema 엔진은 아니다. 내보낸 스키마는 Draft 2020-12 형식이며, 개발 환경에 jsonschema가 있으면 독립 검증 테스트도 실행한다. 원시 GeoTIFF 전체 장면·자세 시계열·그래프 등 추가 교환 산출물은 별도 규격 변경으로 확장한다.

기술 근거: [JSON Schema Draft 2020-12](https://json-schema.org/draft/2020-12/json-schema-core), [Python subprocess](https://docs.python.org/3/library/subprocess.html), [Python unittest](https://docs.python.org/3/library/unittest.html).

## 1.1.0 규격 보완

기동 비용은 (satellite_id, from_window_id, to_window_id)마다 하나의 보수적 비용만 교환한다. 같은 쌍의 시간별 행은 순서와 무관하게 거부한다. reference_time_s는 보수적 비용을 산출한 대표 시각을 설명하며 조회·선택·보간에 사용하지 않는다. 시간별 계산은 ADCS 내부 분석에 보존하고 유효 후보 구간 전체에 대한 상한을 교환한다. 불가·미평가 전환을 가짜 비용으로 채우지 않는다.

전력 기준 모델은 solar_pointing_model=ideal_sun_tracking, attitude_power_coupling=not_modelled다. 일조 중 패널 입사계수 1을 두되 태양 거리와 식은 계산한다. 이는 입사 손실을 제거한 낙관적 기준이며 실제 촬영 자세·패널 구동·자체 그림자에 따른 발전 손실을 검증하지 않는다. budget과 verify는 같은 하드웨어·부하·정책 parameters를 사용하며 통합 실행기가 해시로 일치 여부를 확인한다.

maneuver_estimates.energy_wh는 기본 대기 부하를 제외한 버스 측 추가 기동 전기에너지다. energy_budget.usable_energy_wh는 최소 SOC 위에서 방전효율을 고려해 전달 가능한 버스 Wh의 시점별 잔량이며 시간행을 합산하지 않는다. 요청 parameters와 parameters_sha256를 result.json에 보존해 가정을 재현한다.

메탄 입력은 실제로 WGS84 UTM 미터 좌표계(EPSG:32601~32660 또는32701~32760)로 재투영한 북향 정사각 관심 영역이다. 원본 EMIT의 EPSG:4326 격자를 메타데이터만 바꿔 넣지 않는다. grid_layout=north_up_square, origin_reference=upper_left_pixel_outer_corner, row_direction=south, column_direction=east가 필수다.

픽셀 중심은 x=origin_x_m+(column+0.5)*pixel_size_m, y=origin_y_m-(row+0.5)*pixel_size_m이다. 면적은 유효 선택 픽셀 수 N*pixel_size_m^2의 투영 평면 면적이다. 결측 위치는 유지하며 연속값의 리샘플 방식·마스크 최근접 리샘플·원본 CRS·결측 처리를 전처리 기록에 남긴다. source_crs와 resampling_method 메타데이터를 사용할 수 있다.

공식 근거: [EMIT v02 사용자 가이드 11쪽 §1.4.2](https://lpdaac.usgs.gov/documents/2250/EMIT_L2B_GHG_User_Guide_V2.pdf), [Basilisk simpleSolarPanel](https://avslab.github.io/basilisk/Documentation/simulation/power/simpleSolarPanel/simpleSolarPanel.html).
