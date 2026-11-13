# 논문·기존 기술과 실제 구현의 연결

확인일: 2026-11-13. 이 문서는 저장소만 읽어도 **어떤 근거를 참고했고, 무엇을 실제 계산하며, 어떤 결과로 확인했는지** 추적할 수 있게 만든 중앙 참조문서다. 논문 원문은 외부 공식 링크로 제공한다. 논문 전체 알고리즘이나 성능을 재현했다고 간주하지 않는다.

먼저 [현재 구현 상태](IMPLEMENTATION_STATUS.md), [인터페이스](INTERFACE.md), [발표 자료 목록](PRESENTATION_RESULTS.md)을 읽는다. `fixture`는 정적 연결 예제이며 성능 검증 자료가 아니다. `model`의 별도 수치 검증은 아래 보고서에 있고, 공통 `result.json`의 `science=not_assessed`와 구분한다.

## 적용 위치 빠른 찾기

| 분야 | 주 근거 | 실제 구현 | 확인할 결과 |
| --- | --- | --- | --- |
| 궤도 | R01 Crisp 외, 2018: 관측 기하·재방문 문제 | Cartesian J2 전파, 좌표변환, 점 표적 접근창·공백 계산 | 500km 합성 설계 연구와 변경 설계 v4를 구분 |
| 자세제어 | R03 Grøtte 외, 2020: 시간 변화 기준 추적·휠 결합 | 쿼터니언 PD/피드포워드·4휠 gyrostat | 명목·실패·수렴 사례, 정확한 예정 구간 재실행 |
| 전력 | R05 Vega Martinez 외, 2021: 환경·부하·배터리 연계 | 저차 태양·식, 시간별 전력·Wh 회계 | 충분/부족 대조와 실제 일정 verify |
| 자율 표적 선정 | R06 Lemaître 외, 2002: 선택·시간창·전환·보상 | 탐욕 기준해·beam 탐색·소규모 exact 열거 | 동일 입력의 방법 비교·제약 감사 |
| 메탄 플룸 | R08 Varon 외, 2018 §5.1: 배경과 신호 분리 | 자체 평면 배경/MAD·연결 성분 분할 | 합성 성공·미탐·오탐과 단순 기준선 비교 |
| 자유 roll | M01 Farouki, 2016: rotation-minimizing frame | 이산 shortest-rotation 평행이동 | LOS·무회전·수렴 검사와 v4 105초 추적 |

R01~R11 및 D/T 자료의 전체 서지 목록은 [reference_sources.csv](reference_sources.csv)에 있다. 아래는 실제 구현과 직접 연결되는 주 근거를 먼저 설명한다. M01은 v4 변경 설계에 추가된 방법 근거다.

## 1. 궤도와 관측 기회 — R01

**Nicholas H. Crisp, Sabrina Livadiotti, Peter C. E. Roberts (2018). _A Semi-Analytical Method for Calculating Revisit Time for Satellite Constellations with Discontinuous Coverage_.** arXiv:1807.02021. DOI: [10.48550/arXiv.1807.02021](https://doi.org/10.48550/arXiv.1807.02021). [저자 제출본·서지](https://arxiv.org/abs/1807.02021), [공개 본문](https://arxiv.org/html/1807.02021v1)에서 제목·저자·연도와 방법을 확인했다. 이 링크는 프리프린트다.

**가져온 방법:** §2.1의 관측 기하, §2.2의 J2·지구 자전에 따른 접근 변화, §2.3의 군집 배치, §2.4의 접근 구간과 재방문 문제를 설계 근거로 삼았다. 시설별 관측 가능 구간과 그 사이 공백을 분리해 비교한다.

**실제 코드:** [orbit/src/dynamics.py](../orbit/src/dynamics.py)의 `Propagator`, `acceleration`, `sso_inclination_deg`; [orbit/src/frames.py](../orbit/src/frames.py)의 `FrameContext.rotation/ground/sun_itrs`; [orbit/src/model.py](../orbit/src/model.py)의 `AccessAnalysis.geometry/windows/ephemeris`, `continuous_windows`; [orbit/src/metrics.py](../orbit/src/metrics.py)의 `union_intervals`, `facility_metrics`.

**검증·발표:** [분야 근거](../orbit/docs/REFERENCES.md), [수치 검증과 집계표](../orbit/docs/VALIDATION.md), [최신 피드백·역사 결과 구분](../orbit/docs/FEEDBACK_REVISION.md). [90일 비교 그림](../orbit/outputs/studies_20261112_final/comparison_90d.png), [창 길이 그림](../orbit/outputs/studies_20261112_final/access_durations_7d.png)을 사용할 수 있다. 해석 원궤도·보존량·별도 RK4·좌표변환·창 경계와 탐색 간격을 검사했다.

**논문과 다른 점:** 논문의 타원 투영 반해석 알고리즘이나 STK 검증을 복제하지 않았다. 자체 3차원 Cartesian J2 수치 적분과 시설별 연속 조건을 계산한다. 고정 epoch CIP 중력축·J2geo를 쓰며 항력·고차 중력·제3체·SRP는 생략한다. 최대 off-nadir 30°와 논문의 최소 지상 고도각 30°는 다르다. 합성 점 표적·맑음 조건의 기회 수는 실제 촬영·메탄 검출 성공률이 아니다.

## 2. 자세 추적과 반작용휠 — R03

**Mariusz Eivind Grøtte, Jan Tommy Gravdahl, Tor Arne Johansen, Jesper Abildgaard Larsen, Edgard Martinez Vidal, Egidijus Surma (2020). _Spacecraft Attitude and Angular Rate Tracking using Reaction Wheels and Magnetorquers_.** IFAC-PapersOnLine 53(2), 14819–14826. DOI: [10.1016/j.ifacol.2020.12.1924](https://doi.org/10.1016/j.ifacol.2020.12.1924). [저자 소속 대학의 출판 기록](https://vbn.aau.dk/da/publications/spacecraft-attitude-and-angular-rate-tracking-using-reaction-whee/), [저자 제공 출판본](https://torarnj.folk.ntnu.no/3763_Groette.pdf)에서 서지와 방법을 확인했다.

**가져온 방법:** 시간에 따라 변하는 기준 자세·각속도와 기체/휠 결합 운동량을 함께 다뤄야 한다는 구성, 휠 작용·반작용 부호 검토에 사용했다.

**실제 코드:** [adcs/src/geometry.py](../adcs/src/geometry.py)의 `Ephemeris`, `Reference`; [adcs/src/dynamics.py](../adcs/src/dynamics.py)의 `rhs`, `control`, `simulate`, `angular_momentum_inertial`, `bus_power`; [adcs/src/model.py](../adcs/src/model.py)의 `analyze`, `settling_time`, `acquired_state`. [adcs/src/frames.py](../adcs/src/frames.py)는 별도 IAU 좌표변환을 제공한다. [adcs/src/qualification.py](../adcs/src/qualification.py)의 `sampled_intervals`, `validate_tracking_interval`은 가능한 부분 구간의 **실제 시작/끝**을 보존한다.

**검증·발표:** [분야 근거](../adcs/docs/REFERENCES.md), [검증·반례](../adcs/docs/VALIDATION.md), [좌표 정합](../adcs/docs/FRAME_ALIGNMENT_VALIDATION.md). [PD/피드포워드 비교](../adcs/outputs/validation_frame_fix_20261112_v4/plots/feedforward_comparison.png), [명목 전환](../adcs/outputs/validation_frame_fix_20261112_v4/plots/nominal_transition.png), [전체 수치](../adcs/outputs/validation_frame_fix_20261112_v4/summary.json)가 있다. 명목 700km 합성 사례는 80/80초 추적과 18.155초 보수 전환 비용을 산출했다. 이는 겹친 두 창에 80초 관측을 동시에 배치했다는 뜻은 아니다.

**논문과 다른 점:** 능동 body→GCRS Hamilton wxyz 규약의 자체 PD/피드포워드·4휠 gyrostat다. 논문의 6U 파라미터·제어기·안정성 증명, 자기토커·모터 속도 조절기·운동량 기준 갱신을 재현하지 않았다. 완전 자세 정보·강체·예시 관성/휠을 가정하며 MEKF·센서 오차·외란·노출 지터는 미구현이다. 각 시험의 진입 자세/각속도는 사전 획득, 휠은 설정 h0다. 창쌍별 단일 비용은 표본과 여유에 따른 추정이며 임의 시각·휠 이력의 상한이 아니다. 초기 획득·연속 휠 상태·추적 전력의 공유 한계는 [통합 요청](../adcs/docs/INTEGRATION_REQUESTS.md)에 남아 있다.

### 추가 방법: 자유 roll — M01

**Rida T. Farouki (2016). _Rational rotation-minimizing frames—Recent advances and open problems_.** Applied Mathematics and Computation 272, Part 1, 80–91. DOI: [10.1016/j.amc.2015.04.122](https://doi.org/10.1016/j.amc.2015.04.122). [UC Davis 기관 저장소](https://escholarship.org/uc/item/8dk4s1kd), [저자 원고](https://escholarship.org/content/qt8dk4s1kd/qt8dk4s1kd_noSplash_7431a14a28f28924f957eac9bc404eb3.pdf)에서 서지와 directed frame을 포함한 최소회전 개념을 확인했다.

**가져온 방법과 코드:** LOS를 유지하면서 광축 주위의 불필요한 회전을 줄이는 기하학적 기준이다. [adcs/src/geometry.py](../adcs/src/geometry.py)의 `rotation_minimizing_quaternions`가 연속 LOS 사이 최단 회전으로 횡축을 운반하고 `Reference(roll_reference='parallel_transport')`가 이를 선택한다. 기본 `projected_gcrs_north`는 별도로 유지한다.

**검증·발표:** [최소회전 검사](../adcs/tests/tests_minimum_roll.py)는 광축 일치·직교성·이산 LOS spin 부재·해석 각속도·격자 수렴을 검사한다. [v4 설계와 정확 구간 검증](QUALIFIED_OBSERVATIONS.md), [4개 관측 추적 그림](../outputs/qualified_design_isolated_v4/qualified_observation_v4_final_report/qualified_tracking.png)을 연결한다.

**다른 점:** 논문의 rational Pythagorean-hodograph 곡선 구성이나 보간 알고리즘을 구현한 것이 아니다. 이산 평행이동 근사이며 연속시간 극값의 증명도 아니다. 실제 센서가 자유 영상 roll을 허용한다는 조건이 필요하다. 고정 north-up·pushbroom 촬영 호환성, 기동 후 roll/휠 상태 연속성은 별도 검증 대상이다.

## 3. 전력과 배터리 — R05

**Sara Vega Martinez, Edemar Morsch Filho, Laio Oriel Seman, Eduardo Augusto Bezerra, Vicente de Paulo Nicolau, Raúl García Ovejero, Valderi Reis Quietinho Leithardt (2021). _An Integrated Thermal-Electrical Model for Simulations of Battery Behavior in CubeSats_.** Applied Sciences 11(4), 1554. DOI: [10.3390/app11041554](https://doi.org/10.3390/app11041554). [MDPI 공식 본문](https://www.mdpi.com/2076-3417/11/4/1554)에서 서지와 열전기 통합 모델의 범위를 확인했다.

**가져온 방법:** 궤도 환경·시간별 부하·배터리 상태를 함께 평가하는 모델 구성을 참고했다. 아래 자체 Wh 모델을 논문의 열전기 전체 수식 구현으로 해석하면 안 된다.

**실제 코드:** [power/src/model.py](../power/src/model.py)의 `solar_vector`, `_environment`, `_events`, `_mesh`, `integrate_energy`, `simulate`, `run_model`. 발전/기본 부하와 관측·기동의 추가 수요를 시간축에서 평가하고 충방전 효율·저장 상한·SOC 하한·폐기/미공급 에너지를 계산한다. 태양 근사식의 직접 근거는 [JPL의 저차 행성 위치 요소](https://ssd.jpl.nasa.gov/planets/approx_pos.html)다.

**검증·발표:** [분야 근거](../power/docs/REFERENCES.md), [검증 보고서](../power/docs/VALIDATION.md), [부하 검증 그림](../power/outputs/proposal_feedback_validation/proposal_verify_sat-model-A.png), [원시 trace](../power/outputs/proposal_feedback_validation/proposal_verify_sat-model-A_trace.csv), [전력 부족 대조](../power/docs/figures/24h_verify_shortage_sat-model-A.png). 표11 부하 검증용 일정은 가시성/ADCS 적합 일정과 구분하며, 실제 v4 일정의 verify는 [통합 사례](QUALIFIED_OBSERVATIONS.md)에 있다.

**논문과 다른 점:** 현재는 이상적 태양 추적 입사계수 1, 상수 효율·열화, 구형 지구/점태양 식과 Wh 저장량 모델이다. 열망·PV 다이오드·배터리 전압/전류·온도 제어·실제 촬영 자세와 패널의 결합은 미구현이다. CubeSat 논문의 부품값을 50kg 비행 하드웨어 검증값으로 전용하지 않았다. `feasible=true`는 선언한 수요·저장량 제약의 통과이며 실제 전압 안정성·센서 냉각·돌입전류 보증이 아니다.

## 4. 자율 표적 선정과 일정 — R06

**Michel Lemaître, Gérard Verfaillie, Frank Jouhaud, Jean-Michel Lachiver, Nicolas Bataille (2002). _Selecting and scheduling observations of agile satellites_.** Aerospace Science and Technology 6(5), 367–381. DOI: [10.1016/S1270-9638(02)01173-2](https://doi.org/10.1016/S1270-9638(02)01173-2). [Elsevier 공식 색인](https://www.sciencedirect.com/science/article/pii/S1270963802011732)의 서지·초록에서 문제 구성과 비교 방법을 확인했다. 직접 본문 조회는 접근 제한이 있었으며 원문 알고리즘과의 실행 동등성을 확인한 것은 아니다.

**가져온 방법:** 관측 보상을 높이면서 시간창·지속시간·표적 전환을 만족시키는 선택/순서 문제다. 기준 방법과 탐색 방법을 동일 조건에서 비교하는 구성을 사용했다.

**실제 코드:** [scheduling/src/model.py](../scheduling/src/model.py)의 `Planner._candidate`, `extend`, `_baseline`, `solve`, `run`. 고정 순서·보상 탐욕 기준해, 기준해를 보존하는 beam 탐색, 작은 문제의 exact 순서 열거를 구현했다. 창 전체 추적 능력, 전환 공백, 위성별 시간 중복과 추가 Wh 상한을 확인한다.

**검증·발표:** [구현·근거](../scheduling/docs/IMPLEMENTATION.md), [검증 보고서](../scheduling/docs/VALIDATION_RESULTS.md), [12개 합성 사례 방법 비교](../scheduling/outputs/analysis_feedback/comparison.svg), [보상·관측 수·위반 원시표](../scheduling/outputs/analysis_feedback/comparison.csv), [v4 실제 일정](../outputs/qualified_design_isolated_v4/qualified_observation_v4_final_report/qualified_schedule.png). 자체 exact와 별도 순열 oracle로 작은 사례를 대조하며 beam 결과를 일반적인 최적해라고 부르지 않는다.

**논문과 다른 점:** 논문의 동적계획·제약계획·지역탐색을 그대로 구현하지 않았다. 고정 관측시간, 위성별 독립 가산 보상, 창쌍당 시간불변 단일 전환 비용을 쓴다. 스트립·입체촬영·비선형 부분면적 보상, 통신/저장 자원, 연속 자세·휠 이력은 미모델링이다. `reference_time_s`는 설명용 대표 시각이며 비용 선택/보간 키가 아니다. 재계획은 새 입력 스냅샷으로 미래 후보 일정을 만드는 계산이며 비행 중 실행·통신까지 검증한 것은 아니다.

## 5. 메탄 플룸 분할 — R08

**Daniel J. Varon, Daniel J. Jacob, Jason McKeever, Dylan Jervis, Berke O. A. Durak, Yan Xia, Yi Huang (2018). _Quantifying methane point sources from fine-scale satellite observations of atmospheric methane plumes_.** Atmospheric Measurement Techniques 11, 5673–5686. DOI: [10.5194/amt-11-5673-2018](https://doi.org/10.5194/amt-11-5673-2018). [Copernicus 공식 본문](https://amt.copernicus.org/articles/11/5673/2018/)에서 서지와 §5.1을 확인했다.

**가져온 방법:** 잡음까지 무조건 플룸에 포함하지 않도록 배경과 유의한 증가량을 분리하고, 공간적 마스크를 평가한다는 아이디어다.

**실제 코드:** [methane/src/model.py](../methane/src/model.py)의 `_fit_plane`, `_background`, `analyze_grid`, `_components`, `evaluate_mask`, `run_model`. 반복 sigma clipping으로 affine 배경을 적합하고 잔차의 `1.4826022185×MAD`를 잡음 척도로 쓴다. `max(threshold_sigma×noise, min_enhancement_ppm_m)`보다 큰 **배경 대비 잔차**를 선택한 뒤 연결 성분·최소 픽셀/물리 면적을 적용한다. 정답은 탐지 후 지표 계산에만 사용한다. 선택적 `background_regions`는 외부 근거로 지정하는 사각형이며 정답으로 자동 청정 배경을 찾지 않는다.

**검증·발표:** [구현·근거](../methane/docs/IMPLEMENTATION.md), [회귀 검증](../methane/docs/VALIDATION.md), [분리된 일반화 평가·한계](../methane/docs/FEEDBACK_UPDATES.md), [종합 보고서](../methane/outputs/generalization_validation_v1/report.md). [회전 타원 성공](../methane/outputs/generalization_validation_v1/new_rotated_ellipse/analysis/panels.svg), [넓은 플룸 미탐](../methane/outputs/generalization_validation_v1/stress_broad_allgrid/analysis/panels.svg), [곡면 배경 오탐](../methane/outputs/generalization_validation_v1/stress_curve_blank/analysis/panels.svg)을 함께 본다. 합성 성공 일부만으로 모든 장면에서 단순 기준선보다 우수하다고 주장하지 않는다.

**논문과 다른 점:** Varon §5.1은 바람 상류 배경과 각 픽셀의 5×5 이웃을 Student t 검정으로 비교하고 median/Gaussian 필터를 적용한다. 현재 구현은 **평면/MAD 기준안**이며 t 검정·해당 필터·IME·단면 플럭스·풍속/배출률 역산을 구현하지 않았다. `threshold_sigma`를 유의확률이나 보장된 오탐률로 해석하지 않는다. 넓은 플룸이 배경에 흡수되거나 비선형 배경이 오탐되는 제한이 있다. ppm·m는 지상 ppm이나 kg/h가 아니며 합성 격자의 60m 간격은 센서 성능이 아니다.

## 보조 논문 · 임무 구상과 기존 기술의 근거

아래는 기존 자료 목록에서 함께 참고한 논문이다. 구현된 알고리즘의 직접 근거, 운영 구상의 근거, 타 센서의 성능 근거를 구분한다.

| ID | 논문 | 참고한 내용 | 현재 구현과의 구분 |
| --- | --- | --- | --- |
| R02 | Vallado 외 (2006), [Revisiting Spacetrack Report #3](https://celestrak.org/publications/AIAA/2006-6753/), DOI 10.2514/6.2006-6753 | TLE/SGP4와 기존 위성 전파 검증 | 현재 신규 설계 궤도는 2체/J2 수치 모델이며 SGP4를 실행하지 않음 |
| R07 | Chien (2006), [Integrated AI in Space: The Autonomous Sciencecraft on Earth Observing One](https://cdn.aaai.org/AAAI/2006/AAAI06-238.pdf) | 관측 분석·우선순위 변경·재계획·실행의 운영 구조 | 자체 새 스냅샷 스케줄러가 CASPER나 온보드 자율 운용 전체를 재현한 것은 아님 |
| R09 | Varon 외 (2021), [High-frequency monitoring of anomalous methane point sources with multispectral Sentinel-2 satellite observations](https://amt.copernicus.org/articles/14/2771/2021/), DOI 10.5194/amt-14-2771-2021 | 반복 관측을 통한 배출 중단·재발 확인과 차분 방법 | SBMP/MBSP/MBMP와 지속·중단·재발의 시계열 판정은 현재 5개 부문 구현 밖 |
| R10 | Jervis 외 (2021), [The GHGSat-D imaging spectrometer](https://amt.copernicus.org/articles/14/2127/2021/amt-14-2127-2021.html), DOI 10.5194/amt-14-2127-2021 | 소형 SWIR 센서의 실제 구성·운용 오차와 기존 기술 | 타 센서의 성능을 제안 센서의 25 m·100~200 kg/h 성능으로 전용하지 않음 |
| R11 | Sherwin 외 (2023), [Single-blind validation of space-based point-source detection and quantification of onshore methane emissions](https://www.nature.com/articles/s41598-023-30761-2), DOI 10.1038/s41598-023-30761-2 | 독립 통제 방출·블라인드 검증과 불확실성 평가 | 자체 통제 방출 시험이나 실측 kg/h 검증을 수행한 근거가 아님 |

## 참고 기술과 실제 의존성 구분

### Basilisk — R04: 구조·수식 검토용, 미실행

**Patrick W. Kenneally, Scott Piggott, Hanspeter Schaub (2020). _Basilisk: A Flexible, Scalable and Modular Astrodynamics Simulation Framework_.** Journal of Aerospace Information Systems 17(9), 496–507. DOI: [10.2514/1.I010762](https://doi.org/10.2514/1.I010762). [저자 소속 CU Boulder 출판 기록](https://experts.colorado.edu/display/pubid_248430)에서 서지를 확인했다.

모델·환경·탑재 알고리즘의 분리, 검증 구조를 참고했다. [locationPointing](https://avslab.github.io/basilisk/Documentation/fswAlgorithms/attGuidance/locationPointing/locationPointing.html), [mrpFeedback](https://avslab.github.io/basilisk/Documentation/fswAlgorithms/attControl/mrpFeedback/mrpFeedback.html), [reactionWheelStateEffector](https://avslab.github.io/basilisk/Documentation/simulation/dynamics/reactionWheels/reactionWheelStateEffector.html)는 `adcs/src/geometry.py`·`dynamics.py` 검토에, [simpleSolarPanel](https://avslab.github.io/basilisk/Documentation/simulation/power/simpleSolarPanel/simpleSolarPanel.html)·[simpleBattery](https://avslab.github.io/basilisk/Documentation/simulation/power/simpleBattery/simpleBattery.html)는 `power/src/model.py` 검토에 사용했다. **현재 모델은 Basilisk를 설치/import/실행하지 않으며 Basilisk 결과와 수치 일치를 입증하지 않았다.** MRP 제어기와 자체 쿼터니언 PD, Basilisk 배터리와 자체 효율/SOC/미공급 회계를 동일 구현으로 설명하지 않는다. 해당 검토·검증·그림은 위 ADCS/전력 항목에 연결했다.

### OR-Tools — T11: 제약 모델링 참고, 미사용

Google의 [OR-Tools Job Shop 공식 예제](https://developers.google.com/optimization/scheduling/job_shop)는 작업 구간·선행조건·자원 비중복 제약의 표현을 참고하기 위한 자료다. 현재 `scheduling/src/model.py`는 자체 탐색이며 `ortools` 설치/import 또는 CP-SAT 실행을 하지 않는다. 작은 문제의 최적성 대조는 자체 exact/독립 순열 oracle 범위다. 검증과 PPT 경로는 위 스케줄링 항목과 같다.

### 실제 사용하는 수치·좌표 기술

| 공식 근거 | 코드에서의 사용 | 검증과 한계 |
| --- | --- | --- |
| [SciPy solve_ivp/DOP853](https://docs.scipy.org/doc/scipy/reference/generated/scipy.integrate.solve_ivp.html) | `orbit/src/dynamics.py::Propagator._solution` | `orbit/docs/VALIDATION.md`의 해석해·RK4·수렴 대조. 국소 허용오차가 전체 절대오차 상한은 아님 |
| [IERS Conventions 2010, Chapter 5](https://iers-conventions.obspm.fr/content/chapter5/icc5.pdf), [Astropy IERS](https://docs.astropy.org/en/stable/utils/iers.html) | `orbit/src/frames.py`와 `adcs/src/frames.py`: ERFA IAU2006/2000A·TT/UT1·극운동 | 패키지/EOP·윤초 파일 해시와 범위를 기록. 범위 밖 끝값 사용은 정밀 EOP가 아님 |
| [NGA WGS84](https://earth-info.nga.mil/index.php?action=wgs84&dir=wgs84) | `orbit/src/dynamics.py`의 GM·반경·J2geo, 각 분야 지상 좌표 | 정상 타원체 J2geo이며 관측 EGM2008 중력장 전파가 아님 |
| [JPL 저차 위치 요소](https://ssd.jpl.nasa.gov/planets/approx_pos.html) | `power/src/model.py::solar_vector` | 저차 태양 방향과 구형 식 기준. 촬영 자세·실제 패널 입사각 결합은 미구현 |

실제 설치 의존성은 각 분야 `requirements.txt`를 따른다. orbit/ADCS의 NumPy·SciPy·Astropy·ERFA 사용과 위의 참고 도구를 구분한다.

### EMIT — D01: 입력 형식·향후 관측 비교용

**Andrew Thorpe 외, NASA LP DAAC (2025). _EMIT L2B Methane Enhancement Data 60 m V002_.** DOI: [10.5067/EMIT/EMITL2BCH4ENH.002](https://doi.org/10.5067/EMIT/EMITL2BCH4ENH.002). [NASA Earthdata 공식 제품 설명](https://www.earthdata.nasa.gov/data/catalog/lpcloud-emitl2bch4enh-002)과 [공식 v02 가이드](https://lpdaac.usgs.gov/documents/2250/EMIT_L2B_GHG_User_Guide_V2.pdf)가 단위·제품 구조의 근거다.

[methane/scripts/preprocess_emit.py](../methane/scripts/preprocess_emit.py)는 EPSG:4326 ROI를 UTM 격자로 재투영하는 별도 경로이며 [접근·형식 기록](../methane/docs/EMIT_SOURCES.md)에 범위를 남겼다. **실제 EMIT 장면 분석과 Rasterio 재투영 실행 검증은 미완료**다. 현재 발표 그림은 자체 합성 자료이며 EMIT 실측 성능 검증 결과가 아니다. 이미 역산된 증가량 제품은 우리 SWIR 원시 복사역산·25m·100~200kg/h 감도의 입증이 아니다.

## 원래 500km 구상과 v4 변경 설계의 구분

| 항목 | 500km 대조·기존 연구 | 검증된 v4 변경 설계 |
| --- | --- | --- |
| 구성 | 3기·40°·RAAN0/120/240° | 3기·40°·650km·RAAN0/1/2° |
| roll | 투영 GCRS 북극 기준 | 자유 roll 평행이동 |
| 결과 범위 | 90일 기하학 연구와 최신 80초 적합 일정0 | 두 합성 표적·하루·맑음·각각2회, 총4회105초 일정 |
| ADCS | 추종 가능성과0.8°/s 목표 충족을 구분 | 정확한 예정 시작/끝의4개 구간을 재계산, 1.15 여유 포함 최대0.731244°/s |
| 전력·획득 | 선언한 시나리오·사전 획득의 한계 | 전력 verify 통과. 이상적 태양 추적·획득0.1Wh/15초 가정·관측별h0 재설정 유지 |
| 미입증 사항 | 전국 실제 시설 하루2회·일반적 SSO 대비2.5배·평균105초 | 원래500km 설계 달성·실제25m 영상·탑재체 자유roll 호환·연속휠운용·센서/비행성능 |

판정과 재현 명령은 [QUALIFIED_OBSERVATIONS.md](QUALIFIED_OBSERVATIONS.md), [정확 구간 재실행 자료](../outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs/exact_selected_replay/selected_observation_validation.json), [동결 실행 ZIP](../dist/qualified_observation_v4_final.zip)을 따른다. 광학계를 그대로 두면 25m@500km의 표본 크기는 650km에서 약32.5m다. 논문의 방법 근거, 자체 수치 모델의 통과, 실제 관측/운용 성능을 서로 대체하지 않는다.



## 2026-11-13 external validation references

The earlier references remain applicable. New adapter references, versioned official documentation, code mappings and non-reproduced scope are documented here:

- [orbit](../orbit/docs/EXTERNAL_REFERENCES.md)
- [adcs](../adcs/docs/EXTERNAL_REFERENCES.md)
- [power](../power/docs/EXTERNAL_REFERENCES.md)
- [scheduling](../scheduling/EXTERNAL_REFERENCES.md)
- [methane](../methane/docs/EXTERNAL_REFERENCES.md)
