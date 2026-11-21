# 장기간 GMAT 적분의 수치 대조 범위

이번 비교는 원안 500 km·40°·3기, RAAN 0/120/240°, 초기 위상 0/0/0°, 2025-01-01 UTC의 동일한 Cartesian 상태를 사용했다. 질량은 50 kg으로 고정했다. EGM96 20×20, 태양·달, MSISE90, 항력 면적 0.25 m², F107=F107A=150, Kp=3, SRP 조건을 유지했다. 실제 기상 자료를 사용한 궤도 예측이 아니다.

적분기는 GMAT R2026a RungeKutta89, Accuracy=1e-12, MinStep=1e-6초다. 동결된 생성기는 `max_step_s` 한 인자를 `InitialStepSize`와 `MaxStep` 양쪽에 넣는다. 따라서 아래 분기는 초기 step과 최대 step이 함께 바뀐 시험이다. 초기 step까지 동일했다고 주장하지 않는다.

비교 전 `stage3/original/continuous_convergence_nominal/CRITERIA.json`에 최대 위치 차이 1 m, 속도 차이 0.001 m/s, 30→15→7.5→3.75초 순서와 마지막 분기 뒤 종료 규칙을 고정했다. 결과에 맞춰 기준이나 Accuracy를 늘리지 않았다.

- 30→15초 연속 joint3: 최대 위치 차이 33.8482 m, 속도 차이 0.0377431 m/s. 기준 미달.
- 15→7.5초 연속 joint3: 최대 위치 차이 23.1707 m, 속도 차이 0.0258377 m/s. 기준 미달.
- 7.5→3.75초 연속 joint3: 최대 위치 차이 21.7964 m, 속도 차이 0.0243144 m/s. 기준 미달.

마지막 인접 비교는 더 거친 실제 native 시각 약 422만 개를 위성별로 대조했다. 더 촘촘한 자료의 표현에는 동결된 `NativeHermite5`를 사용했다. 첫 실제 상태는 일치했다. 마지막 sat-B의 보간하지 않은 실제 상태 차이도 위치 21.79639 m, 속도 0.0243014 m/s였다. 종료 elapsed 차이 0.62585 μs에서 얻은 별도 위치 불확실성 상한은 약 0.004783 m다. 이 값을 오차에서 빼거나 시각·위상을 맞추지 않았다.

최종 상태는 **not_converged**다. `FIXED_SEQUENCE_ASSESSMENT.json`에 원본 수치와 입력 해시가 있다. 추가 step이나 정밀도 변경을 이어서 실행하지 않는다. 실제 GMAT 종료·파싱 성공과 이 정밀 수렴 기준 통과는 서로 다른 판정이다.

## 출력 시각의 별도 진단

다른 조합인 면적 0.5 m²·F107=200의 15초 자료에서는 연말의 짧은 적응 간격에 표현 검사가 실패했다. 실제 이웃 28개 출력 시각이 약 0.314321 μs 격자에 놓였고, 0.075~0.134초 구간의 위치 차분 속도와 평균 native 속도 사이에는 약 0.004~0.009 m/s 잔차가 있었다. 실제 자료는 `control/NATIVE15_A05_F200_FAILURE_NEIGHBOURHOOD_V2.json`, 추가 진단은 `control/NATIVE15_A05_F200_PRINTED_TIME_DIAGNOSTIC.json`에 있다. 위치 차분 비교에는 물리적인 사다리꼴 근사 오차도 포함된다.

NASA의 고정 커밋 08c2a2…에서 `ElapsedSecs::Evaluate`는 `GetElapsedTimeReal(SECS)`를 호출하고, 해당 함수는 Real A1 MJD 차이를 초로 바꾼다. 이 구현은 관측한 출력 시각 격자와 정합한다. [NASA TimeData.cpp](https://github.com/nasa/GMAT/blob/08c2a2aae0b5fed077b2e7b4fda992ff54386c60/src/base/parameter/TimeData.cpp#L466), [NASA TimeParameters.cpp](https://github.com/nasa/GMAT/blob/08c2a2aae0b5fed077b2e7b4fda992ff54386c60/src/base/parameter/TimeParameters.cpp#L1844).

이는 실행 파일 내부를 계측한 결과가 아니며, 365일 수렴 차이나 국소 표현 실패의 유일한 원인을 증명하지 않는다. 공식 소스 사본·버전·SHA는 `control/GMAT_PRINTED_TIME_PRIMARY_REFERENCES.json`에 보존했다. 출력 시각 수정, phase fit, epoch shift, 오차 차감, 보간기의 최소 간격 변경은 하지 않았다.

## 성능·수명 해석의 한계

이 시험은 한 가지 명목 365일 full-force 사례의 step 민감도다. 앞선 단순 힘 모델의 하루 교차 검증, 관측 기하 구현 검사, 연속창 집계를 같은 범위의 시험으로 취급하지 않는다. 반대로 그 단기 검증 이력을 이 365일 결과나 25년 수명 계산의 정밀도 인증으로 확대하지 않는다.

장기 EOL은 실제 120 km 사건 또는 원래 25역년 검열까지 실행한 모형 결과다. 고정 미래 기상·EOP, 공력·중력 근사와 위 수렴 한계를 함께 제시해야 한다. JSON의 많은 소수 자릿수는 수명 예측 정확도를 뜻하지 않는다. 5년·25년은 비교 벤치마크이며 법적 인증이 아니다.

실제 원본 출력·명령·종료 코드·입력·계보 감사는 `control/CONTINUOUS_CONVERGENCE_ACTUAL_RAW_AUDIT.json`, 보존 archive의 상대경로·member SHA는 `control/FIXED_SEQUENCE_CONVERGENCE_RAW_ARCHIVE.json`에 기록한다. 15초 참조 원문은 이미 별도 검증한 `ANNUAL15_RAW_ARCHIVE.json`을 명시적으로 참조한다. 과거 자료를 새 실행으로 이름만 바꾸지 않았다.
