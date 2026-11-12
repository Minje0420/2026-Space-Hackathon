# 후속 통합 요청 (현재 규격 변경 없음)

현재 반환 키와 `_interface/`는 1.1.0 그대로다. 아래는 후속 버전 검토 제안이며 구현 완료를 뜻하지 않는다.

피드백 반영 시 기본 전력 설정 연결은 완료했다. 루트 `run_pipeline.py`의 model 모드는 `power/config/model_parameters.json`을 기본으로 읽고, 선택 `--power-parameters`로 같은 형식의 JSON을 지정할 수 있다. fixture는 기존 두 예제 설정의 일치 검사를 유지한다. 선택 `periodic_loads`는 허용된 parameters 안의 가정이며 새로운 계약 입력/출력을 추가하지 않는다. 실제 통신/열 일정·하드웨어/자세 결합을 제공받는 아래 후속 요청은 여전히 남아 있다.

| 제안 | 필드·단위·기본값 제안 | 제공자 / 소비자 / 영향 |
| --- | --- | --- |
| 실제 자세·패널·그림자 발전 결합 | `attitude_history`: satellite_id, time_s, Hamilton body→GCRS q_wxyz; `panel_state`: panel_id, body 법선, 면적 m², 구동각 rad·한계 rad/s, 자체그림자/식 계수 0..1. 미제공시 실제 자세 검증 상태는 미평가로 유지. | ADCS·구조·열 → power. 먼저 프레임·보간·구간 범위와 데이터 출처 합의. 기존 `not_modelled` 정책을 같은 1.1.0에서 바꾸지 않는다. |
| 시간별 기동 및 초기 포착 | `maneuver_power_profile`: 실제 start_s/end_s, 추가 버스 W 또는 구간 Wh, 초기 자세/포착 비용과 validity interval. 미제공시 현재 균등 배분·초기 포착 parameters 가정을 명시. | ADCS → scheduling/power. 현재 한 방향 창쌍당 비용 1행과 별도 버전에서 공존/전환 규칙 필요. reference_time_s를 시간별 비용 조회에 전용하지 않는다. |
| 통신·히터·관측 준비 일정 | 계획 부하 이벤트의 위성, start_s/end_s, 종류, baseline 위 추가 W, 중복 합산 규칙. 현재 통신은 parameters, 관측은 schedule 사용. | 통신·열·payload → power/scheduling. 준비/냉각·다운링크/히터 부하의 실측 자료 필요. |
| 전류·전압·전력 처리 한계 | 버스/배터리 전압 V, 전류 A 한계, OCV-SOC-온도 곡선, 내부 저항 Ω, PDU/MPPT 한계·응답, 모드/기동의 고속 부하 W. 기본값 없이 자료 없으면 미평가. | 전력 하드웨어·ADCS → power. 구간 평균 W 한계와 전기적 과도 피크 판정을 구분. |
| 열·수명 결합 | 셀/배터리 온도 K, 용량·효율·열화 모델/표와 유효 범위, 환경/히터 모델. 현재는 상수와 민감도 가정. | 열/부품 담당 → power. R05 전체 모델 및 열진공·수명 시험 대조는 별도 검증. |
| 에너지 진단 교환 | 구간 [start_s,end_s), generated/load/curtailed/unserved/loss Wh, 누적값 구분, 적용 SOC floor·평가 범위·모델 상태. 기본 제공 강제 여부는 후속 합의. | power → scheduling/운용. 현재는 `simulate`/분석 JSON에만 저장하고 계약 반환 키에는 추가하지 않는다. |
| 보다 정밀한 환경 | 검증된 GCRS 태양 행성력과 시간척도, 유한 태양 원반/반영, 지구 타원체·대기. 정밀도 목표와 오차 예산부터 합의. | orbit/환경 → power. 지금의 저차 태양 및 구형 점태양 식 계산을 정밀 궤도 검증으로 해석하지 않는다. |

각 변경은 통합 담당자가 원본 계약/스키마, 필수·선택 여부, 식별자, 예제, 소비자, 버전을 승인·동기화한 뒤 적용한다. budget/verify 설정 일치 검사와 기존 사례를 함께 유지해야 한다. 최소 SOC 위의 시점별 가용 Wh를 시간 합산하는 방식은 제안하지 않는다.
