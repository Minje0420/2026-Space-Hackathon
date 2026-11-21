# 궤도 군집 검증 초안 — 전체 작업 완료 아님

- [공통] 상태: 초안이다. 대기 중인 실행을 완료로 표시하지 않는다.

## 원안 군집 결과와 제안서 문장

- [Class A·원안] 원안 군집 통과는 1,043회/365일 = 2.858회/일이다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: claims/ORIGINAL_AND_BOUNDS.json #/claims/0/number/days,#/claims/0/number/passes]
- [Class A·원안] 통과 가시시간의 합집합은 평균 102.463초, 중앙값 105.762초이다 [Class A·원안] 한 표적의 연속 응시시간과 다르다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: claims/ORIGINAL_AND_BOUNDS.json #/claims/1/number/mean_s,#/claims/1/number/median_s]
- [Class A·원안] 하루 통과가 있는 날은 354일/365일 = 96.986%, 하루 두 통과 이상인 날은 291일/365일 = 79.726%이다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: claims/ORIGINAL_AND_BOUNDS.json #/claims/2/number/at_least_one/denominator,#/claims/2/number/at_least_one/numerator,#/claims/2/number/at_least_two/denominator,#/claims/2/number/at_least_two/numerator]
- [Class A·원안] 절반 이상 지점을 보는 엄격한 통과의 비중은 500회/1,043회 = 47.939%이다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: claims/ORIGINAL_AND_BOUNDS.json #/claims/0/number/passes,#/claims/3/number/50_percent/passes]
- [Class A·원안] 신고 시각부터 다음 지점 기회 시작까지 대기 중앙값은 11.663시간, 상위 꼬리 분위수는 70.845시간이다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: claims/ORIGINAL_AND_BOUNDS.json #/claims/4/number/uniform_arrival_wait_hours/median,#/claims/4/number/uniform_arrival_wait_hours/p90]
- [Class A·원안] 같은 조건의 고정 SSO 비교군 중 가장 큰 분모에 대한 연간 지점·통과 비율은 각각 34,418회/15,568회 = 221.082%; 2.211배, 1,043회/469회 = 222.388%; 2.224배이다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: claims/ORIGINAL_AND_BOUNDS.json #/claims/5/number/pass_ratio/denominator,#/claims/5/number/pass_ratio/numerator,#/claims/5/number/point_ratio/denominator,#/claims/5/number/point_ratio/numerator]
- [Class A·원안] 통과당 점검을 가정한 연간 표시 용량은 4,172건부터 5,215건이다 [Class A·원안] 실제 스케줄이나 촬영 성공 건수가 아니다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: claims/ORIGINAL_AND_BOUNDS.json #/claims/6/number/illustrated_capacity/0,#/claims/6/number/illustrated_capacity/1]

## 태양이 허용하는 범위

- [Class A·원안] 태양 조건만으로 기회가 없는 지점·날짜 비중은 736지점·일/22,995지점·일 = 3.201%이다 [Class A·원안] 조명이 가능한 날에도 원안에 기회가 없는 비중은 2,696지점·일/22,259지점·일 = 12.112%이다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: claims/ORIGINAL_AND_BOUNDS.json #/claims/7/number/original_zero_on_solar_possible/denominator,#/claims/7/number/original_zero_on_solar_possible/numerator,#/claims/7/number/solar_ineligible/denominator,#/claims/7/number/solar_ineligible/numerator]
- [Class A·원안] 1월의 증명된 느슨한 통과 상한은 1,908회이다 [Class A·원안] 원안이 차지한 비중은 45회/1,908회 = 2.358%이다 [Class A·원안] 도달 가능한 최적값은 아니다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: stage1/SUMMARY.json #/winter_bounds/33/month,#/winter_bounds/33/upper_pass_count_total, stage0/cases/baseline__inc40/K68_origin_lat0.0_lon0.0/statistics.json #/m_01/tiers/any/passes/count]
- [Class A·원안] 11월의 증명된 느슨한 통과 상한은 2,199회이다 [Class A·원안] 원안이 차지한 비중은 41회/2,199회 = 1.864%이다 [Class A·원안] 도달 가능한 최적값은 아니다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: stage1/SUMMARY.json #/winter_bounds/34/month,#/winter_bounds/34/upper_pass_count_total, stage0/cases/baseline__inc40/K68_origin_lat0.0_lon0.0/statistics.json #/m_11/tiers/any/passes/count]
- [Class A·원안] 12월의 증명된 느슨한 통과 상한은 1,407회이다 [Class A·원안] 원안이 차지한 비중은 26회/1,407회 = 1.848%이다 [Class A·원안] 도달 가능한 최적값은 아니다. [범위: 이천이십오년 KST·합성격자·맑음 가정·고정 임무 조건] [근거: stage1/SUMMARY.json #/winter_bounds/35/month,#/winter_bounds/35/upper_pass_count_total, stage0/cases/baseline__inc40/K68_origin_lat0.0_lon0.0/statistics.json #/m_12/tiers/any/passes/count]

## 탐색의 실제 범위

- [공통] 상태: 실제 근거 대기.

## P1 겨울

- [공통] 판정: 판정 대기. 실제 탐색·확인 증거가 필요하다.

## P2 같은 고도 SSO 대비

- [공통] 판정: 판정 대기. 실제 탐색·확인 증거가 필요하다.

## P3 단일 지점과 신고 후 대기

- [공통] 판정: 판정 대기. 실제 탐색·확인 증거가 필요하다.

## P4 엄격한 통과

- [공통] 판정: 판정 대기. 실제 탐색·확인 증거가 필요하다.

## P5 궤도 유지와 수명

- [공통] 판정: 판정 대기. 실제 탐색·확인 증거가 필요하다.

## 동결된 최종 후보와 변경 비용

- [공통] 상태: 실제 근거 대기.

## 원안에서 달라지지 않은 것

- [공통] 상태: 실제 근거 대기.

## 유지제어 예산

- [공통] 상태: 실제 근거 대기.

## 추력 없는 수명

- [공통] 상태: 실제 근거 대기.

## 자세 분야 요구사항

- [공통] 상태: 실제 근거 대기.

## 전체 힘 모델과 J2의 차이

- [공통] 상태: 실제 근거 대기.

## 독립 관측 기하

- [공통] 상태: 실제 근거 대기.

## 가정한 구름

- [공통] 상태: 실제 근거 대기.

## 입증된 것

- [공통] 상태: 실제 근거 대기.

## 입증되지 않은 것

- [공통] 상태: 실제 근거 대기.

## 모델 한계

- [공통] 상태: 실제 근거 대기.

## 실행하지 못한 것과 실패한 것

- [공통] 상태: 실제 근거 대기.
