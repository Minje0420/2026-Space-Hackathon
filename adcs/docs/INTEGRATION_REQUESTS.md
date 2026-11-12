# 통합 요청: 1.1.0으로 표현할 수 없는 조건

아래는 후속 규격 제안이다. `_interface/`, `run.py`, 공통 SDK는 변경하지 않았다. 현 출력의 수치·적용 범위는 `VALIDATION.md`, `FRAME_ALIGNMENT_VALIDATION.md` 및 로컬 분석 진단과 함께 읽어야 한다. 규격 확장 시 통합 담당자가 영향받는 소비자와 합의하고 버전을 갱신해야 한다.

## IR-01: 초기 획득 비용과 진입 상태

현재 `maneuver_estimates`에는 초기 상태를 나타내는 `from_window_id`가 없다. 초기 자세·각속도·휠 상태로부터 첫 관측의 LOS와 기준 각속도를 획득하는 시간/에너지를 무상으로 처리하면 일정과 전력 예산을 낙관한다.

제안: 후속 1.2.0에 `initial_acquisition` JSON 산출물 추가. 위성별 `initial_time_s` [s], `initial_quaternion_wxyz`, `initial_body_rate_rad_s`, `initial_wheel_momentum_nms`, 관측창별 `acquisition_duration_s` [s], `energy_wh` [Wh], `feasible` [bool], `reason` 및 `valid_entry_intervals_s` [s]를 전달한다. 필수 명시값으로 두고 누락을 0으로 기본 처리하지 않는다. `scheduling.plan`, `power.verify`가 소비한다. 예: 시작 0 s에서 획득 18 s이면 10 s에 시작하는 관측은 초기 획득 관점에서 불가다.

현재 해석: 관측 추적 능력에는 해당 LOS와 각속도에 이미 획득된 진입 상태를 가정한다. 사용자 지정 초기 상태는 별도 초기 획득 진단에서만 평가하며 공유 비용에 숨겨 넣지 않는다.

## IR-02: 시간·휠 상태를 가진 전환 비용

1.1.0에서는 `(satellite_id, from_window_id, to_window_id)`당 비용 한 행만 가능하며 `reference_time_s`는 설명용이다. 여러 출발/도착 시각의 행을 내보내거나 이를 보간 좌표로 쓰면 안 된다. 휠 운동량은 앞선 추적과 기동에서 이어지므로 동일 창 쌍도 이력에 따라 가능 여부와 비용이 달라진다. 휠 상태를 매 기동마다 임의 초기화한 표는 장시간 일정의 보증이 될 수 없다.

제안: 후속 1.2.0에 비용의 `valid_departure_intervals_s`, `valid_arrival_intervals_s`, `entry_state_bounds`, `exit_state_bounds`, `uncertainty_margin`, `evaluation_step_s`, `method` 및 `status=feasible|infeasible|not_evaluated`를 JSON으로 전달한다. `entry_state_bounds`에는 자세 오차 [rad], 각속도 오차 [rad/s], 휠별 운동량 [N·m·s] 구간을 포함한다. 기본값은 `not_evaluated`; 미평가 비용에 0이나 유한 대체값을 두지 않는다. `scheduling.plan`, `power.verify`가 소비한다.

현재 비용은 문서에 명시한 시각/진입 상태 표본과 안전 여유를 사용한 수치적 보수 추정이다. 표본 최대값은 연속 시각·모든 상태에 대한 수학적 상한이 아니다. 입력 범위 밖 전환 및 평가 불가능 쌍은 생략하고 로컬 진단에 사유를 남긴다. 반대 방향은 별도 쌍이다.

독립 검증 피드백을 수용했다. 휠 운동량 한계를 0.025 N·m·s로 둔 순차 사례에서 설정 h0=0의 비용은 18.155초지만, 같은 자세/각속도에 h=(0.015,0.015,-0.015,-0.015) N·m·s로 진입하면 정착은 18.8초다. 이는 임의 진입 상태에 대한 비용 상한을 반박하며, 명목 0.4 N·m·s 설정의 실패나 20초 목표 초과를 뜻하지 않는다. 기존 계산을 임의로 늘리거나 실제 덤핑을 가정하지 않고, 현 행의 유효 진입 상태를 `parameters.initial_wheel_momentum_nms`(또는 초기 speed에서 계산한 h0), source의 획득된 q/ω로 한정한다. 실제 연속 일정에는 해당 진입 상태 확인 또는 상태를 승계한 재검증이 필요하다. 공통 규격의 상태 전달 확장은 미해결이다.

## IR-03: 추적 가능 구간과 조건부 능력

`tracking_capability.max_tracking_s` 하나로는 실패 이후의 회복 구간, 휠 상태에 따른 제한, 특정 시작 시각에서만 가능한 연속 추적을 전달할 수 없다. 관측창 일부의 좋은 80 s 구간을 창 전체 능력처럼 내보내면 일정이 잘못된다.

제안: 후속 1.2.0에 `valid_start_intervals_s`, `max_duration_by_interval_s`, `required_entry_state_bounds`, `required_entry_quaternion_wxyz`, `required_entry_body_rate_rad_s`, `reason` 추가. 시작 구간은 `[start_s,end_s)`로 정의하고, 구간 경계를 포함한 평가 방법을 전달한다. 기본값은 빈 구간(미평가). `scheduling.plan`에서 해당 구간과 진입 상태를 확인한다.

현재 공유 능력은 창 전체를 평가하여 보수적으로 작성한다. 특정 구간만 성공한 결과를 창 전체 성공으로 내보내지 않는다. 완전 자세/각속도 정보와 사전 획득 상태를 가정한다. 센서 추정 오차나 노출 중 지터의 보증이 아니다.

독립 검증에서 500 km 사례의 LOS 약0.820°/s 및 전체 body 약1.019°/s가 목표0.8°/s를 초과해도 80초 일정이 생성되는 경로를 확인했다. 1.1.0 열을 늘리지 않고 ADCS가 공유 `max_tracking_s`를 **임무 목표까지 만족하는 보수적 능력**으로 제공하도록 수정했다. 공유 `peak_rate_rad_s`와 같은 15% 여유를 포함한 body-rate norm(지정 roll 포함)을 목표와 비교하며, 초과한 창은 `max_tracking_s=0`을 반환한다. 기존 duration 소비자는 이를 거부할 수 있다. 로컬 진단의 `physical_tracking_pass`는 물리 추종과 임무 요구 판정을 구분한다. 이 정책은 추적창에만 적용하며 기동 최고속도를 제한하지 않는다. LOS-only/roll/body rate를 별도 전달하는 후속 규격과 연속 휠 상태 문제는 여전히 남아 있다.

## IR-04: 추가 버스 전기에너지와 baseline 분담

`maneuver_estimates.energy_wh`는 대기 부하 위의 추가 기동 전기에너지다. 몸체의 토크×몸체 각속도로 휠 전기에너지를 대신하지 않는다. 휠 토크×휠 회전속도, 모터 효율, 손실, 회생 정책을 사용하며 감속 때 회수되지 않는 에너지는 버스 공급의 음수 크레딧으로 넣지 않는다.

제안: 후속 1.2.0에 `adcs_electrical_policy`로 `baseline_includes_wheel_idle` [bool], `motor_efficiency` [0..1], `regeneration_efficiency` [0..1], `incremental_loss_model`, `tracking_power_timeline` [W] 또는 `tracking_energy_wh` [Wh]와 적용 구간을 전달한다. 정책은 필수이며 가정 출처를 기록한다. `power.budget`의 `baseline_load_w`와 중복되지 않게 baseline에는 휠 전자부/유지 전력 중 합의한 부하만 포함한다. 현재 공유 비용에는 연속 관측 추적의 추가 전력이 별도 산출물로 없으므로 전력 모듈에 그 잔여 항목을 알린다.

## IR-05: 기준 좌표변환 정확도

초기 GMST-only 근사와 GCRS 위성 상태의 혼용은 구현에서 해결했다. 현재는 독립 `src/frames.py`의 ERFA c2t06a IAU2006/2000A, TT/UT1·IERS-A xp/yp를 사용한다. 위성 GCRS와 표적 GCRS를 일치시키며 관측된 dX/dY·지형·굴절은 생략한다. 같은 고정 패키지/EOP 정책을 사용해야 하고, 범위 밖 끝값을 정밀 EOP로 표현하지 않는다. `diag.frames`에 자료 해시·범위·예측/끝값 상태를 기록한다.

후속 규격에서 표적 GCRS 위치·속도·가속도 또는 EOP/변환 식별자를 선택적으로 교환하는 제안은 유지한다. 현재 수정에 CSV 열이나 공통 schema 변경은 필요하지 않다. ephemeris 출력은 소비자 기본 제한에 맞게 **5초 이하**로 새 요청·새 해시를 생성하여 전달한다. 60/300초 입력을 통과시키기 위해 소비자 검사를 완화하지 않는다.
