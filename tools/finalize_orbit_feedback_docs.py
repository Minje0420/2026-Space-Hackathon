"""Render accepted feedback and completed handoff evidence into local docs."""
import argparse
import hashlib
import json
from pathlib import Path
import math

ROOT=Path(__file__).resolve().parents[1]


def load(path):
    return json.loads(path.read_text(encoding='utf8'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--handoff',default='outputs/orbit_handoff_feedback_v2_ref01')
    args=parser.parse_args()
    folder=(ROOT/args.handoff).resolve()
    if not folder.is_relative_to(ROOT):
        raise ValueError('Evidence must stay within project')
    data=load(folder/'handoff_verification.json')
    if data['status']!='passed' or len(data['steps'])!=3:
        raise ValueError('Completed three-stage actual model run required')
    for name,digest in data['source_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:
            raise ValueError('Source changed since handoff: '+name)
    frame=data['frame_comparison']
    peak=max(r['peak_rate_rad_s'] for r in data['tracking']['rows'])*180/math.pi
    comparison=load(folder/'reference_convergence.json')
    raw_peak=max(r['fine_unpadded_peak_rate_deg_s'] for r in comparison['rows'])
    historic=data['historical_90day_duration_aggregation']['all_windows']
    rel=folder.relative_to(ROOT).as_posix()
    doc=f'''# 궤도 검증 피드백 반영 및 실제 연결 검증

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
| 관측창/ADCS |4창,추적4행 중{data['tracking']['nonzero_windows']}행 양의 추적시간,전환비용{data['tracking']['transition_rows']}행 |
| power budget |51,934행,3기 임무 전체 구간 |
| 지상점 비교 |시작·중앙·끝12점,최대차{frame['max_ground_position_difference_m']:.3g}m |
| off-nadir 비교 |최대차{frame['max_off_nadir_difference_deg']:.3g}도 |
| 현재 실행 비용 |{data['elapsed_s']:.2f}초 |
| 계약/출처 |mission/run/contract/parameters/파일 해시 확인,science=not_assessed 유지 |

같은 알고리즘·EOP 정책을 맞춘 구현 일치도이며 실제 지상 지향 정확도 인증이 아니다. 기존 대표 경계의 지상점38.339km/off-nadir30°대32.799° 차이는 제거됐다. [실제 요청·로그·출처와 결과](../{rel}/handoff_verification.json), [좌표 대조](../{rel}/frame_comparison.json)를 참조한다.

수치 연결 통과와 성능 목표는 분리한다. 이번4창 중80초 이상은1개이며105초 이상은0개다. 실제 ADCS 원시 최대 전체 자세 각속도는 **{raw_peak:.6f}°/s**,보수계수1.15를 적용한 tracking_capability의 출력은 **{peak:.6f}°/s**다. 원시4창 최대값도 약1.134–1.346°/s로 모두 mission의0.8°/s 설계 목표를 초과했다. 이는 +Z LOS 추적에 투영 북극 roll 기준을 더한 전체 body 각속도이며 LOS 방향 변화율만은 아니다. 추적행이0이 아니어도0.8°/s 목표 달성으로 표현하지 않는다. 기준 자세 표0.2→0.1초에서 추적시간 변화0초,최대 지향 오차 변화9.712e-7rad이며 목표 판정은 같다. 초기 획득은 acquired 가정이고 창 간 휠 상태를 계속 이어 비행 검증한 것이 아니다. power budget은 기본 부하 결과이며 실제 촬영 일정의 verify·패널 자세 결합은 검증하지 않았다.

## 성능 주장과 과거90일 기록

기존90일432개 위성별 창을 별도 재집계한 평균은 **{historic['mean_s']:.9f}초**, 최대는 **{historic['max_s']:.9f}초**,105초 이상은0개다. 평균105초는 이번 조건에서 재현되지 않았다. 합집합 기회는36/40°N에서1.866667/2.200000회·일, 주간 동일면SSO 대비2.301370/2.444444배다. 원 제안서의 시설목록·epoch·초기 상태가 없어 원계산 자체 오류로 단정하지 않는다. 전국 실제 시설의 하루2회·일반적2.5배·평균105초·실제 촬영/메탄 검출 성공을 보장하지 않는다.

사용자 LSODA 대조0.000162m는 두 계산의 일치도다. 참조 설정 강화 변화0.00255m가 있어 서브밀리미터 절대 정확도나 절대 오차 상한으로 주장하지 않는다. MATLAB 시작 실패·GMAT 미실행·SGP4 미사용, J2geo·고정CIP·항력/고차중력/제3체/SRP 생략, 기본2026epoch의 EOP 끝값 근사 한계를 유지한다. 레퍼런스 방법 사용과 원코드 실행 동등성을 구분한다.

## 인수 범위

수정 후 궤도→ADCS 및 궤도→power budget의 실제 계산 경계는 이 사례에서 통과했다. 전체6단계 모델 통합, 실물 하드웨어,실제 시설군,센서 관측·검출 성공은 미검증이다. Notion에는 기존04 세부 구현 계획의 하위 분야 문서와 해당 상태 항목에만 결과를 반영하고 목차·페이지·링크를 유지한다.
'''
    (ROOT/'docs/ORBIT_HANDOFF_FEEDBACK.md').write_text(doc,encoding='utf8')
    orbit=ROOT/'orbit'
    old=(orbit/'docs/history/VALIDATION_initial.md').read_text(encoding='utf8')
    notice='''> 2026-11-12 피드백 반영 후 현재 기본 ephemeris는5초이며 ADCS 좌표 변환이 수정됐다. 현재 수정·27개 궤도 검사·실제3단계 연결은 [FEEDBACK_REVISION.md](FEEDBACK_REVISION.md)와 프로젝트 docs/ORBIT_HANDOFF_FEEDBACK.md를 참조한다. 아래20사례·25개 검사·300초 연구 출력은 최초 실행 소스에 대한 **과거 보고서**이며 현재 코드의 새90일 실행으로 해석하지 않는다. 원본 보고서와 소스 해시는 docs/history에 보존했다.

'''
    (orbit/'docs/VALIDATION.md').write_text(notice+old,encoding='utf8')
    path=orbit/'docs/IMPLEMENTATION.md'
    text=path.read_text(encoding='utf8').replace('ephemeris_step_s(기본60, 연구사례300)','ephemeris_step_s(기본5, 과거 연구사례300)')
    text=text.replace('Notion 두 문서는 읽기에 성공했으며 사용자 요청에 따라 Notion 또는 공통 문서를 수정하지 않았다.','초기 작업에서는 Notion을 읽기만 했다. 이번 사용자 요청에 따라 기존 세부 구현 페이지의 상태·검증 기록을 갱신한다. 공통 계약/SDK/실행기는 유지한다.')
    path.write_text(text,encoding='utf8')
    path=orbit/'README.md'; text=path.read_text(encoding='utf8')
    marker='## 검증 피드백 반영'
    if marker not in text:
        text+='''\n## 검증 피드백 반영

기본 ephemeris는 **5초**다. 기존300초 연구 요청은 보존된 과거 연구이며 ADCS/전력에 전달할 때 새5초 요청·해시로 재실행한다. [현재 수정과검증](docs/FEEDBACK_REVISION.md), [과거 소스 보존](docs/history/source_snapshot_manifest.json)을 참조한다. 90일 평균105초·일반적2회/일·2.5배는 입증하지 않았다.

과거20사례를 다시 감사할 때에는 현재 소스로 재실행한 것처럼 취급하지 않고 보존 소스를 명시한다.

```powershell
.venv/Scripts/python.exe tools/audit_outputs.py --study outputs/studies_20261112_final --source-snapshot docs/history/initial_source_snapshot_v1.1.0.zip --output outputs/new_historical_audit
```
'''
    path.write_text(text,encoding='utf8')
    path=orbit/'docs/FEEDBACK_REVISION.md'; text=path.read_text(encoding='utf8')
    begin=text.index('이 문서 작성 시점의 본 담당 변경은') if '이 문서 작성 시점의 본 담당 변경은' in text else text.index('ADCS는 같은 IAU/ERFA')
    end=text.index('\n\n## 90일',begin)
    text=text[:begin]+f'''ADCS는 같은 IAU/ERFA·시간·EOP 정책으로 수정됐고 실제1일3단계 연결을 완료했다. {data['tracking']['nonzero_windows']}/4창의 ADCS 추적과4개 전환 비용,3기 power budget이 생성됐다. 지상점12점 최대차는{frame['max_ground_position_difference_m']:.3g}m였다. 원시 최대 자세 각속도{raw_peak:.6f}°/s와 보수계수1.15 적용 출력{peak:.6f}°/s는0.8°/s 설계 목표를 초과했으며, 전체6단계·촬영/검출 성공을 검증한 것은 아니다. 상세 명령·요청·새 해시는 프로젝트 docs/ORBIT_HANDOFF_FEEDBACK.md와 outputs/{folder.name}/handoff_verification.json에 있다.'''+text[end:]
    path.write_text(text,encoding='utf8')
    path=orbit/'docs/INTEGRATION_REQUESTS.md'; text=path.read_text(encoding='utf8')
    text=text.replace('이번 구현에 필요한 필수 규격 변경은 없다. `_interface/`, `run.py`, 공통 SDK와 다른 분야 소스는 수정하지 않았다. 반환 키와 CSV 열은 기존 계약 그대로다. 공통 result.json의 `validation.science=not_assessed`도 그대로 유지한다.',
       '필수 스키마 변경은 없다. 이번 피드백 수정에서는 orbit 기본5초 출력과 ADCS 독립 IAU/ERFA 좌표 변환을 적용해 실제3단계 전달을 검증했다. `_interface/`, `run.py`, 공통 SDK/통합 실행기는 유지했다. 다른 분야 소스를 직접 import하지 않으며, 사용자 요청에 따라 ADCS 내부 구현을 별도로 수정했다. 반환 키·CSV 열과 `validation.science=not_assessed`는 그대로다. 구체적인 수정·통합 결과는 FEEDBACK_REVISION.md를 참조한다.')
    text=text.replace('후속 분야의 단순 선형 보간 정확도를 보증하지 않는다.','후속 분야의 보간 정확도를 보증하지 않으며 현재 ADCS/전력은 Hermite 보간을 사용한다.')
    path.write_text(text,encoding='utf8')
    path=ROOT/'README.md'; text=path.read_text(encoding='utf8')
    text=text.replace('**이번 완료 범위는 공통 규격·실행기·정적 예제·연결 검증이다. 과학 모델은 각 분야 src/model.py에서 구현한다.**','각 분야 src/model.py에 실제 모델이 존재한다. 최신 궤도 피드백 수정과 orbit→ADCS·power budget 실제3단계 검증은 [ORBIT_HANDOFF_FEEDBACK.md](docs/ORBIT_HANDOFF_FEEDBACK.md)에 기록했다. 전체6단계 모델 통합·실측·하드웨어 인증은 별도다.')
    text=text.replace('실제 모델을 호출하는 명령은 아래와 같으며, 현재는 미구현 오류가 정상이다.','각 분야의 모델용 요청과 가상환경을 사용한다. 기존 run_pipeline.py의 기본 예제 parameters는 fixture용이므로 전체 model 실행에는 별도의 공통 임무 설정이 필요하다. 실제 궤도→ADCS·power budget 경계는 다음 명령으로 검증한다.')
    text=text.replace('python run_pipeline.py --mode model','orbit/.venv/Scripts/python.exe tools/verify_orbit_handoff.py --output outputs/new_handoff --reference-step-s .1')
    path.write_text(text,encoding='utf8')
    path=ROOT/'docs/IMPLEMENTATION_STATUS.md'; text=path.read_text(encoding='utf8')
    for name,state,verdict in [('궤도','2체/J2·좌표·연속창 구현,27개 회귀 검사','이번 실제3단계 통과; 일반 성능 미입증'),('자세제어','강체/휠/제어 및 IAU/ERFA 좌표 구현','이번 실제3단계 통과;0.8°/s 목표 초과'),('전력','budget/verify 모델 존재','이번 budget 전달 통과;일정 verify 별도'),('스케줄링','모델 코드·개별 보고서 존재','이번 재검증 범위 밖'),('메탄 탐지','모델 코드·개별 보고서 존재','이번 재검증 범위 밖')]:
        text=text.replace(f'| {name} | 예제 연결 검증 완료 | 미구현 | 미평가 |',f'| {name} | 계약1.1.0 | {state} | {verdict} |')
    text=text.replace('실제 모델은 각 src/model.py에서 구현한다.','실제 모델은 각 src/model.py에 존재한다. 최신 변경·조건·실패 목표·인수 범위는 [ORBIT_HANDOFF_FEEDBACK.md](ORBIT_HANDOFF_FEEDBACK.md)를 참조한다.')
    path.write_text(text,encoding='utf8')
    print('Updated current local docs; historical source/results retained')


if __name__=='__main__':
    main()
