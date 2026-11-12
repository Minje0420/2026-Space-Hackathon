# 임무 제약을 만족하는105초 관측 설계와 실행 결과

2026-11-12. **두 합성 표적에 서로 다른 접근2회씩,총4회×105초**를 실제 일정에 배치하고 각 일정의 정확한 시작/끝을 다시 동역학 계산했다. 최대 보수적 body 각속도0.731244°/s는0.8°/s 이하다. 전력 verify도 feasible=true,requires_replan=false,위반0이다. 제한이나 보수계수를 완화하지 않았다.

## 무엇을 바꾸었나

| 항목 |500km 대조군|검증된 변경 설계|
|---|---|---|
| 위성 수/경사각 |3기/40°|3기/40° 유지|
| 고도 |500km|650km|
| RAAN |0/120/240°|0/1/2° 지역 집중 배치|
| 초기 u |0/0/0°|유지|
| roll 기준 |투영 GCRS 북극 고정|평행이동/rotation-minimizing 자유 roll|
| 추적 각속도 제한/계수 |0.8°/s,1.15|모두 유지|
| off-nadir/태양고도 |최대30°/최소30°|모두 유지|
| 실행 결과 |80초 가능0,일정0|두 표적 각각2회,총4회105초|

epoch2025-06-21T00:00:00Z,1일,위도36/36.5°·경도127/128°의 합성 점 표적2개,맑음 가정이다. sat-A는표적1,sat-B는표적2,sat-C는예비로 사전 지정했다. 동일 표적의 동시 중복 관측을 기회 수로 더하지 않았다. 한 위성에서 겹치는 창도 함께 배치하지 않았다. 이 설계는 원래500km·120° 간격 배치를 달성했다고 바꿔 말한 것이 아니다.

## 실제 실행·검증

궤도→동역학 검증된 명시적 부분 창→ADCS 재실행→power budget→스케줄링→같은 parameters의power verify를 실행했다. 공통 계약1.1.0·SDK·CSV열·science=not_assessed를 유지했다. 부분 구간을 기존 창에 최대시간 숫자만 달아 전달하지 않았다. 새 창ID·부모계보·입력/파일 해시를 생성하고,ADCS는 해당 창 전체와 늦은 진입 표본을 다시 검사한다.

| 위성 | 합성 표적 | 시작(s) | 종료(s) | 연속시간(s) |1.15 적용 최대각속도(°/s)|
|---|---|---:|---:|---:|---:|
| sat-A | handoff-syn-1 | 6941.592197 | 7046.592197 | 105.000 | 0.698365 |
| sat-A | handoff-syn-1 | 19316.540959 | 19421.540959 | 105.000 | 0.727871 |
| sat-B | handoff-syn-2 | 6940.548809 | 7045.548809 | 105.000 | 0.711968 |
| sat-B | handoff-syn-2 | 19313.057114 | 19418.057114 | 105.000 | 0.731244 |

사전 획득 상태와 지정 h0에서 위 일정의 정확한 시작/끝을 다시 simulate했다. bodyrate·지향/자세 오차·각속도 오차·휠 토크/운동량·가림/지향각·quaternion 검사가4건 모두 통과했다. 영상 센서·실물·실제 획득/연속 휠 이력 실증은 아니다. 최초 획득의 전력 가정은0.1Wh/15초를 별도 적용했다. power는이상적태양추적이며실제자세/패널결합은미모델링이다.

![실제4관측의각속도·지향오차](../outputs/qualified_design_isolated_v4/qualified_observation_v4_final_report/qualified_tracking.png)

![실제일정](../outputs/qualified_design_isolated_v4/qualified_observation_v4_final_report/qualified_schedule.png)

근거: [설계와5개실제CLI](../outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs/design_650km/qualified_observation_result.json), [정확한예정구간재실행](../outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs/exact_selected_replay/selected_observation_validation.json), [500km실패대조](../outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs/control_500km/qualified_observation_result.json), [테스트로그](../outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs/final_test_evidence/test_results.json).

## 재실행

ZIP의 methane_project에서 가상환경을 만들고 orbit/requirements.txt를 설치한다. 실행마다 새 output 폴더를 사용한다.

```powershell
python tools/run_qualified_observations.py --output outputs/new_design --altitude-km 650 --raan-deg 0 1 2 --roll-reference parallel_transport --balanced-tasking --exposure-s 105 --reference-step-s .5
python tools/validate_selected_observations.py --input outputs/new_design/qualified_observation_result.json --output outputs/new_exact_replay
```

718개 파일을 복사하고 해시를 고정한 실행 트리에서 대조군·변경 설계·정확한 관측 재실행을 완료했다. 실행 전후 소스 변경은 0개다. 같은 버전의 회귀 검사는 궤도 27개·ADCS 45개·공통 71개와 규격 동기화 검사가 모두 통과했다. 이전live실행에서는외부소스수정을감지해그결과를최종근거에서제외했다. 공개하는판정은동결된버전에대한것이다.

## 설계 비용과 남은 주장 범위

- 650km에서광학계를그대로두면기존25m@500km의nadir표본은약32.5m다.25m를유지하려면광학계재설계가필요하며이번계산은그성능을입증하지않는다.
- 자유roll은영상방향보정이가능한점표적추적가정이다.고정north-up/특정pushbroom방향이필수인탑재체호환성을검증하지않았다.이조건이필수라면고정roll대안이나탑재체설계변경을따로검증해야한다.
- RAAN0/1/2°는지역집중배치다.60초격자명목최소위성간거리약93.912km는충돌안전인증이아니다.장기궤도/접근/기상/하드웨어/운용성은추가검증대상이다.
- 105초는이두합성표적·하루·새설계에서실제로배치한연속노출시간이다.기존90일432창평균71.393초를105초로고쳐쓰지않았다.전국실제시설의하루2회보장,일반적인SSO대비2.5배,실제영상·메탄검출성공은주장하지않는다.
- 고정epochCIP/J2geo,항력·고차중력·제3체·SRP생략,완전자세정보/강체/예시관성·휠,사전획득/관측별휠상태재설정가정은유지한다.

최소회전법의방법근거: [Farouki의directed rotation-minimizing frame 논문](https://escholarship.org/content/qt8dk4s1kd/qt8dk4s1kd_noSplash_7431a14a28f28924f957eac9bc404eb3.pdf). 구현은이산shortest-rotation평행이동이며논문의rationalPH구성을재현한것은아니다.
