# ADCS 지상점 좌표 정합 수정 검증

수정일: 2026-11-12. 공통 계약 1.1.0, `_interface/`, `run.py`, 기존 `examples/request.json`, `examples/input/`, `examples/fixtures/`는 유지한다. 다른 분야 소스를 import하지 않는다. 이 문서는 좌표 정합과 독립 ADCS 재검증에 대한 근거이며 전체 위성 운용·하드웨어 검증을 뜻하지 않는다.

## 변경 사항

- 새 기본값 `earth_rotation_model=iau2006_2000a`. WGS84 ITRS 위치에 ERFA c2t06a의 전치 행렬을 적용하여 GCRS로 옮긴다. UTC epoch에 SI초를 더하고 TT/UT1·IERS-A xp/yp를 사용한다. 명시적인 `gmst_z_only`는 GCRS 혼용을 막기 위해 거부한다.
- 자료는 astropy7.1.1 / pyerfa2.0.1.5 / astropy-iers-data0.2025.11.10.0.38.31로 고정하고 자동 다운로드를 끈다. 범위 밖 UT1-UTC·극운동 끝값 근사는 메타데이터에 공개한다. 관측 dX/dY, 지형, 굴절은 생략한다.
- 기준 자세를 만들 때 지상 GCRS 벡터를 최대60초 knot의 cubic spline으로 보간한다. 짧은 구간도 최소4개 knot를 사용하여2/3점 spline의 선형/이차 퇴화를 방지한다. 공개 `ground_position`과 `visible()`의 창 시각 판정은 직접 변환을 사용한다. off-nadir 선형 보간 때문에 정확한 경계가 거짓 실패하는 문제를 피한다. 타원체 선분 접선 판별식으로 가림을 검사한다.
- ephemeris는 위치·속도 Hermite 보간을 유지하고 **최대 간격5초**를 계속 검사한다. 벡터 시간 평가를 지원한다. Reference 시간 범위는 위성의 모든 입력 창과 그 사이 전환에 필요한 범위에 미분 padding을 더해 제한한다. 창 밖 임의의 외삽을 허용하지 않는다.
- 기존 명목 생성 스크립트는 2025-06-21 epoch의 정확한 GCRS 2체 원궤도와 IAU 표적 변환으로 갱신했다. 6개 model_cases의 mission/run_id는 v3이며 입력·mission·contract 해시를 실제 내용으로 다시 생성했다. 초기 위상도 실제 첫 ephemeris의 atan2(y,x)와 일치하게 기록한다. 과거 GMST-only 출력은 역사적 기록으로 보존한다.

## 실행과 결과

```powershell
.venv/Scripts/python.exe scripts/generate_cases.py
.venv/Scripts/python.exe -m unittest discover -s tests -v
.venv/Scripts/python.exe run.py --mode fixture --output outputs/fixture_frame_fix_20261112_v1
.venv/Scripts/python.exe run.py --mode model --input examples/model_cases/request_nominal.json --output outputs/model_frame_fix_20261112_v3
.venv/Scripts/python.exe scripts/validate_frames.py --output outputs/frame_alignment_20261112_v3
.venv/Scripts/python.exe scripts/validate_model.py --output outputs/validation_frame_fix_20261112_v4
```

출력 경로는 재실행 때 새 이름을 사용한다. 기존 규격 검사와 새 좌표 회귀 검사를 포함해 **25개 unittest가 통과**했다. fixture와 명목 모델 CLI도 `interface=passed`, `science=not_assessed`로 종료했다. 실행 환경은 ADCS `.venv`의 고정 의존성이다.

| 검사 | 실제 결과 |
|---|---:|
| t=6721.433670824474초 사건의 이전 GMST off-nadir | 32.79932984562029° |
| 수정된 IAU off-nadir | 30.000000000791683° |
| 이 사건의 이전/현재 지상 벡터 차이 | 약38.339km |
| 독립 Astropy ITRS→GCRS 대조 최대 위치차 | 2.1339281e-9m |
| 60초 지상 벡터 spline 대조 최대 위치차 | 4.8945787e-5m |
| 기준 시간 범위·벡터 ephemeris·과거 GMST 거부 | 통과 |
| 1/30/60/120초 짧은 구간의 spline 직접 변환 대조 | 최대1mm 미만 |
| 2026-11-12의 EOP 끝값 사용 메타데이터 | status=-2, 근사 사용을 명시 |

비교 표본은 고정 seed20261112의100개 난수와4개 경계/사건 표본이다. 사건 초기 위치는 수용한 검토 기록의 GCRS 벡터를 상수로 보존한 회귀 사례이며 독립 궤도 진실값을 재검증하는 시험은 아니다. Astropy 대조 역시 같은 ERFA 이론을 쓰는 별도 변환 경로의 구현 비교다.

[상세 수치·자료/소스 해시](../outputs/frame_alignment_20261112_v3/frame_validation.json) · [명목 CLI 결과](../outputs/model_frame_fix_20261112_v3/result.json)

## 현재 소스의 6개 독립 사례 재실행

최종 좌표 코드와 위상 메타데이터 v3 입력으로 전체 분석 도구를 다시 실행했다. [최신 전체 수치](../outputs/validation_frame_fix_20261112_v4/summary.json)에 6개 사례,59개 CSV 시계열,19개 PNG를 저장했다. 출력만 저장한 명목 CLI와 달리 이 도구는 feedforward 모드·정적 전환·적분 간격·기준 간격·출발 표본 간격·최초 획득 실험도 포함한다.

| 사례 | 각 창의 내보낸 추적 시간 | 내보낸 전환 시간 |
|---|---|---|
| nominal | 80/80초 | 18.155초 |
| high_inertia_weak_wheels | 80/80초 | 없음: 전환 조건 미충족 |
| saturated | 0/0초 | 없음 |
| sequential | 80/80초 | 18.155초 |
| short_windows | 2/2초 | 없음 |
| slow_gains | 80/80초 | 없음: 전환 조건 미충족 |

nominal 공유 출력의 최대 각속도는0.01156438rad/s(약0.663°/s)다. 이는700km 합성 벤치마크의 결과이며500km 실제 연결의 요구 각속도를 대신하지 않는다. 적분 간격0.2/0.1/0.05초의 전환 안정화 시각은15.8/15.7/15.65초였고,0.05초 기준 최종 자세 차이는 약2.5e-8rad 이하였다. 이 수치 수렴은 센서/유연체/지터를 포함한 자세 정확도나 하드웨어 검증이 아니다.

같은 2025-06-21 기준의 실제 500km orbit→ADCS·power budget 연결은 루트 `outputs/orbit_handoff_feedback_v2_ref01`에서 최종 좌표 소스로 통과했다. 4개 관측창과 추적 결과가 연결됐고 12개 좌표 probe의 지상점 차이는 최대 약9.3e-10m였다. 원시 최대 body 각속도는 약1.345952°/s이며, 보수계수1.15를 적용한 tracking_capability의 출력은 약0.027015rad/s(1.547845°/s)다. 원시4창의 최대값도1.134–1.346°/s로 모두 임무의0.8°/s **설계 목표를 초과**했다. 이 값은 LOS 방향 변화와 projected-GCRS-north roll을 포함한 전체 자세 각속도이며 단순 LOS 각속도와 같지 않다. 기준 자세 표0.2→0.1초에서 추적시간과 목표 판정은 같았다. 유한 추적 능력이나 좌표 정합 통과를0.8°/s 목표 달성으로 해석하지 않는다. controller/휠 제한에 대한 수치 추적 판정과 설계 목표 판정을 분리하고 값을 맞추는 조정은 하지 않았다.

## 남은 범위

좌표·입력 간격 정합은 실제 자세 추적 성능, 최초 획득 비용, 휠 상태 이력, 전력 또는 스케줄 적합성을 자동 보장하지 않는다. 명목 50kg 표기와 휠/관성은 예시 가정이다. 기존 지터·센서 추정·유연체·교란·탈포화 생략은 유지한다. 90일 기하학적 관측 기회를 실제 촬영 성공으로 해석하지 않는다. 루트 통합 실행은 같은 mission/입력 해시를 가진 결과로 별도 판정해야 한다.
