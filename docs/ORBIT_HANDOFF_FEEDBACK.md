# 궤도 검증 피드백 반영 및 실제 연결 검증

> 이 문서는 제약 강화 전 전달 검증의 과거 기록이다. 아래4/4 양의 추적시간을 현재500km 임무 적합 근거로 사용하지 않는다. 최신 대조군은80초 일정0이며, [v4의650km/RAAN0/1/2°/자유roll 변경 설계](QUALIFIED_OBSERVATIONS.md)는 각각 두 합성 표적에2회씩,총4회105초를 검증했다.

2026-11-12. 독립 검증 피드백의 궤도 구현 유효·기본 연결 부적합·제안서 일반 성능 미입증 판정을 수용했다. 이번 수정은 출력 간격과 좌표 불일치를 해결한다. 스키마/공통 SDK/run.py/run_pipeline.py를 수정하지 않았으며 계약은 1.1.0이다.

## 변경과 원인

- orbit의 기본 ephemeris 출력을60초에서5초로 변경했다. ADCS 기본5초·power 기본120초 입력 제한을 완화하지 않았다. 연구용 명시적300초 입력은 과거 조건으로 보존하며 통합에는5초 요청을 새로 실행한다.
- ADCS ground_position은 GMST 단독 회전에서 독립 구현한 ERFA c2t06a IAU2006/2000A로 교체했다. UTC epoch+SI초, TT/UT1, xp/yp, 오프라인 IERS/윤초 자료와 범위 밖 끝값 정책을 orbit과 맞췄다. 다른 분야 코드를 import하지 않는다. 명시적 gmst_z_only 설정은 GCRS 혼용을 막기 위해 거부한다.
- ADCS는 기준 자세의 필요한 시간 범위를 제한하고 Hermite 위치를 벡터화했다. 지상점 보간은60초 이하이며 짧은 범위도 최소4개 knot를 써 선형 퇴화 오차를 막는다. 창 경계의 가림/off-nadir는 실제 좌표에서 다시 검사한다. 창을 통과시키려고 지향 제한이나 하드웨어를 조절하지 않았다.
- 과거 연구 CSV/result.json/요청은 수정하지 않았다. 초기 실행 소스8개를 원본 배포ZIP에서 추출해 해시를 검증한 docs/history/initial_source_snapshot_v1.1.0.zip으로 보존했다. 과거20사례 재감사는 historical_snapshot 범위다. 수정 후 코드의90일 전파를 재실행했다고 주장하지 않는다.

## 실제 실행 조건

2025-06-21T00:00:00Z,1일,3기·500km·GCRS i40°·RAAN0/120/240°·u0/0/0°. 위도36/36.5°, 경도127/128°의 합성 점 표적2개, off-nadir30°/태양고도30°/맑음 가정이다. 궤도 적분 rtol1e-10/atol1e-5/max120초와 관측 탐색60초는 유지했다. 전달 경계 수치 오차를 줄이려고 event_tolerance_s=1e-5, frame_interpolation_step_s=10을 사전 설정했다. 물리적 관측 조건을 완화하지 않았다. ADCS는 기존 명목 모델의 예시 관성/휠과 full_ff, power는 기존24h 예시 하드웨어의 baseline budget이다. 비행 사양을 선정했다는 뜻이 아니다.

```powershell
orbit/.venv/Scripts/python.exe -X utf8 tools/verify_orbit_handoff.py --output outputs/new_handoff --reference-step-s .1
orbit/.venv/Scripts/python.exe -X utf8 -m unittest discover -s orbit/tests -v
orbit/.venv/Scripts/python.exe -X utf8 -m unittest discover -s adcs/tests -v
orbit/.venv/Scripts/python.exe -X utf8 tools/sync_interfaces.py --check
```

필드 테스트는 각 필드 폴더에서 실행해도 된다. 실행마다 새 output 폴더를 사용한다. 전체6단계 run_pipeline.py의 예제 parameters는 fixture용이며 자동으로 실제 공통 임무 설정을 제공하지 않는다. 이번 도구는 실제3단계 경계 검증용이고 full pipeline 완료를 뜻하지 않는다.

## 실행 결과

| 검사 | 결과 |
|---|---|
| 실제CLI | orbit analyze → ADCS analyze 및 power budget 모두 성공 |
| ephemeris | 51,843행,3기 모두 정확히0..86400초,최대 간격5초 |
| 관측창/ADCS |4창,추적4행 중4행 양의 추적시간,전환비용4행 |
| power budget |51,934행,3기 임무 전체 구간 |
| 지상점 비교 |시작·중앙·끝12점,최대차9.31e-10m |
| off-nadir 비교 |최대차6.39e-14도 |
| 현재 실행 비용 |86.08초 |
| 계약/출처 |mission/run/contract/parameters/파일 해시 확인,science=not_assessed 유지 |

같은 알고리즘·EOP 정책을 맞춘 구현 일치도이며 실제 지상 지향 정확도 인증이 아니다. 기존 대표 경계의 지상점38.339km/off-nadir30°대32.799° 차이는 제거됐다. [실제 요청·로그·출처와 결과](../outputs/orbit_handoff_feedback_v2_ref01/handoff_verification.json), [좌표 대조](../outputs/orbit_handoff_feedback_v2_ref01/frame_comparison.json)를 참조한다.

수치 연결 통과와 성능 목표는 분리한다. 이번4창 중80초 이상은1개이며105초 이상은0개다. 실제 ADCS 원시 최대 전체 자세 각속도는 **1.345952°/s**,보수계수1.15를 적용한 tracking_capability의 출력은 **1.547845°/s**다. 원시4창 최대값도 약1.134–1.346°/s로 모두 mission의0.8°/s 설계 목표를 초과했다. 이는 +Z LOS 추적에 투영 북극 roll 기준을 더한 전체 body 각속도이며 LOS 방향 변화율만은 아니다. 추적행이0이 아니어도0.8°/s 목표 달성으로 표현하지 않는다. 기준 자세 표0.2→0.1초에서 추적시간 변화0초,최대 지향 오차 변화9.712e-7rad이며 목표 판정은 같다. 초기 획득은 acquired 가정이고 창 간 휠 상태를 계속 이어 비행 검증한 것이 아니다. power budget은 기본 부하 결과이며 실제 촬영 일정의 verify·패널 자세 결합은 검증하지 않았다.

## 성능 주장과 과거90일 기록

기존90일432개 위성별 창을 별도 재집계한 평균은 **71.392818516초**, 최대는 **88.712857796초**,105초 이상은0개다. 평균105초는 이번 조건에서 재현되지 않았다. 합집합 기회는36/40°N에서1.866667/2.200000회·일, 주간 동일면SSO 대비2.301370/2.444444배다. 원 제안서의 시설목록·epoch·초기 상태가 없어 원계산 자체 오류로 단정하지 않는다. 전국 실제 시설의 하루2회·일반적2.5배·평균105초·실제 촬영/메탄 검출 성공을 보장하지 않는다.

사용자 LSODA 대조0.000162m는 두 계산의 일치도다. 참조 설정 강화 변화0.00255m가 있어 서브밀리미터 절대 정확도나 절대 오차 상한으로 주장하지 않는다. MATLAB 시작 실패·GMAT 미실행·SGP4 미사용, J2geo·고정CIP·항력/고차중력/제3체/SRP 생략, 기본2026epoch의 EOP 끝값 근사 한계를 유지한다. 레퍼런스 방법 사용과 원코드 실행 동등성을 구분한다.

## 인수 범위

수정 후 궤도→ADCS 및 궤도→power budget의 실제 계산 경계는 이 사례에서 통과했다. 전체6단계 모델 통합, 실물 하드웨어,실제 시설군,센서 관측·검출 성공은 미검증이다. Notion에는 기존04 세부 구현 계획의 하위 분야 문서와 해당 상태 항목에만 결과를 반영하고 목차·페이지·링크를 유지한다.
