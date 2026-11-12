# 후속 규격 제안 (현재 계약 1.1.0 유지)

아래는 제안이며 구현된 교환 필드가 아니다. `_interface/`, run.py, 공통 문서는 변경하지 않았다.

| 제안 | 필드·단위·기본 정책 | 예제 | 영향 소비자 / 버전 |
| --- | --- | --- | --- |
| 초기 자세 획득/실행 prefix | 현재 자세 시각·quaternion, 진행 중/완료 관측 ID, initial acquisition의 시간 s·추가 Wh; 미제공 시 미평가 | sat-A의 now=300에서 첫 후보 w7까지 18s/0.2Wh | ADCS, scheduling, power.verify; 후속 버전 협의 |
| 기동 평가 상태와 정착 계약 | pair별 status=feasible/infeasible/not_assessed, duration_s에 settling 포함 여부를 명시; 상태 미제공은 보수적 해석 | w1→w2 status=infeasible, 비용 숫자 없음 | ADCS·scheduling·power, schema 변경 버전 필요 |
| 시간별 기동 상한 | 비용 적용 출발/도착 시간 범위와 상한; 현 1.1.0의 reference_time_s 의미는 변경하지 않음 | departure[100,180),arrival[220,300) | ADCS·scheduling·power, 후속 버전 협의 |
| power_feedback의 일정 바인딩 | 검증한 schedule_sha256와 power parameters_sha256·mission·run, 진단 영향 관측 ID; 기본 미바인딩은 후보 미검증 | feasible=true가 특정 일정 해시만 검증 | power.verify·scheduling·통합기, 후속 버전 협의 |
| 일정 상태/가정 | candidate/requires_power_verify/deferred/verified 상태와 가정 목록, 검증 provenance | candidate + initial_acquisition_unassessed | scheduling·통합기·소비자, JSON schema 변경 필요 |
| 잔량 하한/추적 구간 | 예산 샘플 사이 하한 보장 또는 구간 최솟값, 추적 유효 start/end와 센서 모드별 한도 | [100,200) usable_lower_bound_wh=2 | power·ADCS·scheduling, 후속 버전 협의 |

필요한 단위·고유 키·기본값·예제를 합의한 뒤 통합 담당자가 계약 원본을 버전 변경하고 배포해야 한다. 이 구현은 제안을 기존 규격에 몰래 추가하지 않는다.
