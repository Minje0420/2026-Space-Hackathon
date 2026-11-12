"""Render the completed study evidence into the local validation report."""
import argparse
import json
import hashlib
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def number(x,precision=3):
    return '—' if x is None else f'{x:.{precision}f}'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study',default='outputs/studies_20261112_final')
    parser.add_argument('--audit',default='outputs/audit_studies_20261112_final/audit.json')
    args=parser.parse_args()
    folder=(ROOT/args.study).resolve()
    if not folder.is_relative_to(ROOT):
        raise ValueError('Evidence must be within orbit')
    summary=read(folder/'summary.json')
    for name, digest in summary['source_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:
            raise ValueError('Historical study uses older executed source. Preserve docs/history/VALIDATION_initial.md and use FEEDBACK_REVISION.md for the current revision; do not relabel old results as current-source runs.')
    convergence=read(folder/'convergence.json')
    cases={c['case']:c for c in summary['cases']}
    if len(cases)!=20 or (folder/'failure.json').exists():
        raise ValueError('All16 model cases +4 convergence cases must complete first')
    dyn=read(ROOT/'outputs/dynamics_validation_20261112_v2/dynamics_validation.json')
    access=read(ROOT/'outputs/access_validation_20261112_v2/access_validation.json')
    audit_file=(ROOT/args.audit).resolve()
    if not audit_file.is_relative_to(ROOT):
        raise ValueError('Audit must be within orbit')
    audit=read(audit_file)
    if audit['status']!='passed' or audit['passed_case_count']!=20:
        raise ValueError('Completed independent output audit required')
    if audit['summary_sha256']!=hashlib.sha256((folder/'summary.json').read_bytes()).hexdigest():
        raise ValueError('Audit does not match this study summary')
    rel=folder.relative_to(ROOT).as_posix()
    lines=['# 궤도 및 관측 기회 검증 결과', '',
      '실행일: 2026-11-12. 계약/schema_version **1.1.0**. 모델 구현·실행·수치 검증을 완료했다. '
      '모든 결과는 기하학적 관측 기회이며 촬영 성공·메탄 검출 성공이 아니다. 실제 시설·기상 자료는 사용하지 않았다.', '',
      '## 실행 조건과 재실행', '',
      '작업 루트는 이 독립 orbit 폴더다. Windows Python3.13.9에서 requirements.txt의 고정 버전으로 실행했다. '
      '이 환경은 패키지 설치 네트워크 및 ensurepip 임시 디렉터리 접근이 제한되어 '
      '`python -m venv --without-pip --system-site-packages .venv`로 생성한 환경에서 기존의 동일 버전 패키지를 사용했다. '
      '독립 환경은 `python -m venv .venv` 후 `pip install -r requirements.txt`로 설치한다. 가상환경은 배포 ZIP에서 제외한다.', '',
      '```powershell',
      '.venv/Scripts/python.exe -X utf8 run.py --mode fixture',
      '.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests -v',
      '.venv/Scripts/python.exe -X utf8 run.py --mode model --input examples/model_cases/baseline_40_1d.json',
      '.venv/Scripts/python.exe -X utf8 tools/validate_dynamics.py --output outputs/new_dynamics_check',
      '.venv/Scripts/python.exe -X utf8 tools/validate_access.py --output outputs/new_access_check',
      '.venv/Scripts/python.exe -X utf8 tools/run_studies.py --output outputs/new_study --convergence',
      '.venv/Scripts/python.exe -X utf8 tools/audit_outputs.py --study outputs/new_study --output outputs/new_audit',
      '.venv/Scripts/python.exe -X utf8 tools/write_validation_report.py --study outputs/new_study --audit outputs/new_audit/audit.json',
      '```', '',
      '출력 경로는 실행마다 새 이름을 사용한다. fixture와 기본 예제 model CLI도 실행했고, '
      '실제 요청 baseline_40_1d.json은 outputs/baseline_40_1d_cli_20261112_v1에 CLI로 실행했다. '
      '본 연구 도구는 같은 변경 없는 공통 run_module을 호출해 20개 요청의 result.json과 CSV를 생성했다. '
      'fixture는 정적 연결 예제다. 기존 3개 규격 검사와 새 과학 검사를 포함해 **unittest 25개가 모두 통과**했다. '
      '보존된 run.py, _interface 전체, 기존 request.json, fixtures, 공통 INTERFACE.md, 기존 규격 테스트는 원본 starter ZIP과 34개 파일의 SHA256이 일치한다.', '',
      '각 요청은 schema 검증과 실제 파일·mission·parameters·contract 해시를 확인했다. orbit.analyze는 파일 입력이 없으므로 '
      '가짜 입력 파일 해시를 만들지 않았다. examples/model_cases/provenance.json과 각 result.json을 참조한다. '
      '각 analysis.json에 소스·IERS 파일 해시 및 예측 사용 상태를 보존했다. 공통 **validation.interface=passed, '
      'validation.science=not_assessed**를 변경하지 않았다. 과학 검증은 아래 별도 근거로 제시한다.', '',
      '장기 계산은 실행 시간을 줄이기 위해 분할 병렬 실행한 뒤 tools/assemble_studies.py로 새 최종 폴더에 모았다. '
      '완료된 CSV와 공통 result.json 바이트는 보존하고, 수렴 사례의 별도 analysis.json 요청 경로만 복사 위치로 옮겼다. '
      'assembly.json에 원래 실행 위치를 기록했다. 독립 jsonschema Draft202012·실제 해시·초기 상태·시간 범위·중복/관측 조건 '
      f"감사도 **20개 모두 통과**했다. [감사 기록](../{audit_file.relative_to(ROOT).as_posix()})을 참조한다.", '',
      '## 입력과 모델 범위', '',
      '기준은 3기·500km·GCRS 경사각40°·RAAN0/120/240°·초기 u0/0/0°, '
      '2025-06-21T00:00:00Z다. 비교는45° 및 SSO, 계절은3/6/9/12월, 위상은0/0/0,60/60/60,120/120/120,0/120/240°다. '
      '모든 표적은 경도127°, 위도20/36/40/50/70°, 고도0m의 **합성 시설**이다. '
      '최대 off-nadir30°, 지상 태양고도30°, 같은 위성의 목표 연속시간80초, **cloud_fraction=0은 맑음 가정**이다. '
      '센서 순간 시야10–12km는 지향 가능 영역과 구분하며 본 계산은 점 표적 접근이다.', '',
      '2체에서 시작해 Cartesian J2를 적분한다. WGS84 GM/반경/J2geo, epoch CIP 고정 중력축, DOP853 '
      'rtol1e-10·atol1e-5·max_step120s를 쓴다. 출력 ephemeris는300s, 관측 탐색은60s, 경계 허용치는0.001s다. '
      'GCRS/ITRS는 ERFA IAU2006/2000A, UT1 지구자전 및 xp/yp 극운동, WGS84 지오데틱 좌표, '
      'Astropy get_sun을 일관되게 쓴다. 단순 자전 모델이 아니다. 반복 이벤트 계산은60s 이하 cubic 보간의 근사를 포함하며 아래에서 직접 변환과 대조했다.', '',
      'IERS-A 배포자료는 astropy-iers-data0.2025.11.10.0.38.31, MJD41684–61351이다. '
      '기본 예제2026-11-12는 범위 밖이라 끝 EOP 값 근사를 사용했고, 이를 정확한 EOP라고 주장하지 않는다. '
      '연구 사례2025년은 범위 안이지만 후기2025년 EOP에는 배포 당시 예측값도 포함된다. 자동 다운로드를 끄고 각 사례 status를 기록했다. '
      'TT 세차·장동/UT1 회전/UTC epoch+SI초를 사용하며 뉴턴 적분의 상대론적 시간 스케일 효과는 생략한다.', '',
      '시설별 공백은 합집합 종료→다음 시작이며 시작 간격과 다르다. 평균·최대 내부 공백과 분석 양 끝의 검열 공백을 분리했다. '
      '0·1개 창의 내부 공백은 null이다. 7일 확보율은 해당 시설에 기회가 하나라도 있는지이며, '
      '90일에서는 가능한 연속7일 시작시각(83일) 중 창과 겹치는 시간 비율도 계산했다. '
      '위성별 창 개수와 합집합 개수는 별개다. 합집합80초는 여러 위성의 인계 가능성이나 한 위성의 연속 촬영을 보증하지 않는다.', '',
      '## 궤도·좌표·이벤트 수치 검증', '',
      '| 검사 | 실제 수치 | 해석 |', '|---|---:|---|',
      f"| 500km 2체 주기 | {dyn['two_body']['period_s']:.9f}s | 약94.62분 |",
      f"| 1주기 위치 폐합 | {dyn['two_body']['period_closure_position_m']:.3g}m | 해석 원궤도 대조 |",
      f"| 1일 2체 에너지 상대 범위 | {dyn['two_body']['energy_relative_range']:.3g} | 보존 검사 |",
      f"| 2체 각운동량 벡터 상대 변화 | {dyn['two_body']['angular_momentum_vector_relative_max']:.3g} | 보존 검사 |",
      f"| J2 전체 에너지 상대 범위 | {dyn['j2']['total_energy_relative_range']:.3g} | J2 퍼텐셜 포함 |",
      f"| J2 축 각운동량 상대 범위 | {dyn['j2']['axial_angular_momentum_relative_range']:.3g} | 고정 CIP축 성분 |",
      f"| J2 RAAN/1차 평균식 | {dyn['j2']['fitted_raan_rate_deg_day']:.6f}/{dyn['j2']['first_order_raan_rate_deg_day']:.6f}°/일 | 단주기·평균/순간 요소 차이 약0.40% |",
      f"| J2−2체 1일 최종 위치차 | {dyn['j2']['j2_minus_two_body_final_position_m']/1000:.3f}km | J2 생략 영향, 예측 오차 아님 |",
      f"| 독립 RK4 4s→2s 위치차 | {dyn['independent_rk4']['coarse_vs_dop853_position_m']:.6f}→{dyn['independent_rk4']['fine_vs_dop853_position_m']:.6f}m | DOP853와 같은 초기 상태·상수 |",
      f"| 직접 Astropy GCRS/ITRS 대조 | {dyn['frames']['astropy_gcrs_itrs_max_position_difference_m']:.3g}m | 같은 ERFA 이론의 구현 교차검사 |",
      f"| 프레임 보간 최대 위치차 | {access['max_interpolated_probe_position_error_m']:.3g}m | 132개 난수·경계 표본 |",
      f"| 태양 벡터 보간 최대 위치차 | {access['max_interpolated_sun_position_error_m']:.3g}m | 태양 벡터 알고리즘 오차와 구분 |",
      f"| 직접 프레임의 이벤트 경계 잔차 | {access['max_direct_frame_boundary_time_residual_s']:.3g}s | 0.001s 허용치 이내 |", '',
      'RK4는 힘과 적분을 별도로 작성한 대조다. 독립 중력장·EOP 진실값의 검증은 아니다. '
      '**GMAT 실행 파일이 없어 GMAT 대조는 수행하지 않았다.** 실제 TLE를 쓰지 않으므로 SGP4 검증도 수행하지 않았다. '
      '신규 설계 요소를 임의 TLE로 변환하지 않았다.', '',
      '야간/주간, 지구 뒷면 가림, 고도가 있는 표적의 정확한 타원체 접선, 극지 표적0기회, '
      '샘플 사이의 스침 접근, 첫·끝 격자 구간, 임무 경계 잘림,0시간 접촉,중첩·접촉 창 합집합, '
      '위성별80초와 합집합80초의 차이,0기회의 공백/null,7일 지표를 검사했다. '
      '구름값을 자료 없이 임의 지정하거나120초 초과 이벤트 간격을 주는 입력도 명시적으로 거부했다.', '',
      '## 시간 간격 수렴', '',
      '| 탐색 간격(s) | 3일 전체 창 수 | 위성·시설별 개수 일치 | 10s 기준 최대 경계차(s) | 비용(s) |',
      '|---:|---:|---|---:|---:|']
    for c in convergence['comparisons']:
        lines.append(f"| {c['event_step_s']:.0f} | {c['window_count']} | {c['same_counts_per_satellite_facility']} | {number(c['max_boundary_difference_from_10s_s'],8)} | {c['elapsed_wall_s']:.2f} |")
    lines+=['','동일 적분 오차 설정에서 탐색 간격만 변경했다. 60초 프레임 보간은 별도 직접 변환 검증 대상이다. '
            '수렴 결과는 제공된 LEO 사례의 근거이며 임의 궤도/표적의 완전성 보장이 아니다.', '',
            '## 기준 1·3·7·90일 계산', '',
            '| 기간(일) | 위도 | 위성별 창/합집합 창 | 기회/일(합집합) | 평균/최대 내부 공백(h) | 검열 포함 최대 공백(h) | 같은 위성80s 창 | 7일 확보율 |',
            '|---:|---|---:|---:|---:|---:|---:|---:|']
    for day in [1,3,7,90]:
        for m in cases[f'baseline_40_{day}d']['metrics']:
            avg=m['mean_internal_gap_s']; mx=m['max_internal_gap_s']
            lines.append(f"| {day} | {m['facility_id']} | {m['satellite_opportunities']}/{m['union_opportunities']} | {m['union_opportunities_per_day']:.3f} | {number(None if avg is None else avg/3600)}/{number(None if mx is None else mx/3600)} | {m['max_gap_with_censored_edges_s']/3600:.3f} | {m['single_satellite_stare_opportunities']} | {number(m['rolling_7day_access_fraction'])} |")
    lines+=['','## 동일 자원 조건의 40°/45°/SSO 비교', '',
      'SSO는 평균 J2 세차식에서500km 경사각97.401786°를 정하고 기준 LTAN10:30을 사전에 선택했다. '
      '평균 날짜 좌표계에서 태양 적경과 노드 차이로 LTAN을 근사한 뒤 궤도면을 GCRS로 변환했다. '
      '따라서 저장된 GCRS 경사각은 약97.29–97.53°다. RAAN120° 간격의 세 면은 LTAN10:30/18:30/02:30으로 '
      '일조 조건에 불리할 수 있어, 같은10:30 면에 초기 위상0/120/240°를 둔 대안도 함께 공개한다. '
      '후자는 배치·위상까지 다른 비교다. 평균/순간 요소 보정과 station keeping을 하지 않았으므로 '
      'SSO가 정확히 같은 LTAN이나 초기 등간격을90일 유지한다고 주장하지 않는다. '
      '같은 순간 반장축이라도 다른 초기 위도에서 J2 총에너지가 달라 장기 위상 간격이 변할 수 있다.', '',
      '아래 비율은 명시한 시설·epoch·기간·초기 배치의 시설별 합집합 기회 비다. 경사각만의 인과 효과나 '
      '최적화된 운용 SSO 대비 성능으로 일반화하지 않는다. LTAN은 상승교점의 시각으로, 하강교점은 약12시간 후이므로 '
      '특정 면을 항상 야간이라고 단정하지 않고 실제 표적 태양고도 조건으로 평가했다.', '',
      '| 기간 | 시설 | 40° 기회/일 | 45° | SSO 3면 | SSO 같은 면 | 40°/SSO 3면 | 40°/SSO 같은 면 |',
      '|---:|---|---:|---:|---:|---:|---:|---:|']
    for day in [7,90]:
        groups=[cases[f'{prefix}_{day}d']['metrics'] for prefix in ['baseline_40','comparison_45','sso_three_plane','sso_same_plane']]
        for ms in zip(*groups):
            rates=[m['union_opportunities_per_day'] for m in ms]
            ratios=[None if b==0 else rates[0]/b for b in rates[2:]]
            lines.append(f"| {day} | {ms[0]['facility_id']} | "+' | '.join(number(x) for x in rates+ratios)+' |')
    lines+=['','—인 배수는 SSO 분모0이므로 정의하지 않았다. 양쪽0을 임의의 배수로 계산하지 않는다. '
      '고위도 접근 가능성은 저경사각 설계와 SSO에서 다르며 위도별 수치를 모두 제시했다. '
      '**하루2회·SSO 대비2.5배를 일반적 성능으로 입증하지 않았다.** 일부 표적·기간에서 목표 이상의 숫자가 '
      '나오더라도 다른 표적·계절·위상·SSO 배치에는 적용되지 않는다. 실제 시설군의 성능 판정에는 권위 있는 시설 목록과 운용 조건이 필요하다.', '',
      '## 계절·초기 위상 민감도 및 비용', '',
      '| 사례 | syn36 기회/일 | syn40 기회/일 | 5시설 중 기회 확보 비율 | 같은 위성80s 총 창 | 실행 비용(s) |',
      '|---|---:|---:|---:|---:|---:|']
    names=['baseline_40_7d','seasonal_march_7d','seasonal_september_7d','seasonal_december_7d','phase_staggered_7d','phase_60_7d','phase_120_7d']
    for name in names:
        c=cases[name]; ms=c['metrics']; byid={m['facility_id']:m for m in ms}
        lines.append(f"| {name} | {byid['syn36']['union_opportunities_per_day']:.3f} | {byid['syn40']['union_opportunities_per_day']:.3f} | {sum(m['union_opportunities']>0 for m in ms)}/{len(ms)} | {sum(m['single_satellite_stare_opportunities'] for m in ms)} | {c['elapsed_wall_s']:.2f} |")
    lines+=['',f"20개 사례 누적 실행 비용은 **{summary['total_case_wall_s']:.1f}초**다. 각 사례 비용과 상태는 summary.json/CSV에 있다. "
      '실행 비용을 고려해90일은 기준40°/45°와SSO 두 배치4개, 계절·위상은7일 사례로 제한했다. '
      '이 표는 사전 입력의 민감도 실험이며 최적 설계 탐색이나 위상 최적화가 아니다.', '',
      '## 수치·그래프 및 출처', '',
      f'- [전체 수치 JSON](../{rel}/summary.json) · [CSV](../{rel}/summary.csv) · [시간 간격 수렴](../{rel}/convergence.json)',
      f'- [7일 비교](../{rel}/comparison_7d.png) · [90일 비교](../{rel}/comparison_90d.png)',
      f'- [80초와 시간창 길이](../{rel}/access_durations_7d.png) · [계절·초기 위상](../{rel}/season_phase_sensitivity.png)',
      '- [동역학 그래프](../outputs/dynamics_validation_20261112_v2/dynamics_validation.png) · [이벤트 검증 그래프](../outputs/access_validation_20261112_v2/access_validation.png)',
      '- [레퍼런스 원문과 적용](REFERENCES.md) · [구현 상세](IMPLEMENTATION.md) · [통합 요청](INTEGRATION_REQUESTS.md)', '',
      'Crisp2018의 관측 기하·J2·접근 시작/끝·공백 정의를 참고했다. 논문의 평균식이나 STK 대조 결과를 그대로 복제했다고 '
      '주장하지 않는다. Vallado/SGP4는 실제 TLE에 한정하는 원칙을 준수했다. NGA WGS84, Astropy/IERS/ERFA, '
      'SciPy의 공식 자료와 NASA GMAT 문서를 확인했다. Notion 분야 및 공통 문서는 둘 다 접근 가능했으며 읽기만 했다. '
      '사용자 프롬프트 저장·공통 문서 수정은 하지 않았다.', '',
      '## 실패 사례·가정·남은 문제', '',
      '- 초기 위상0의 짧은 기간, 높은 위도의 접근 불가, 겨울철30° 태양고도 조건에서0개 기회가 나오는 사례를 결과 그대로 유지했다.',
      '- 일반적 목표 배수 달성을 확인하지 못했다. 시설 목록·경도·계절·운용 LTAN·구름·센서 면적·실제 추적/촬영 자원에 따라 다시 검증해야 한다.',
      '- GMAT·실제 TLE 대조, 독립 정밀 EOP/태양 ephemeris 진실값 대조는 수행하지 않았다. 독립 RK4와 해석해는 수치 구현 검증 범위다.',
      '- 고정 epoch CIP축, 정상 타원체 J2geo, 항력/고차 중력/제3체/SRP 생략, mean↔osculating 및 SSO 유지 제어 생략 때문에90일 실험은 정밀 궤도 예보가 아니다.',
      '- LEO120초 이하 탐색 가정,0.001초 이하 수치 창 제외,60초 cubic 보간, 지형/굴절/차폐 구조물 생략을 포함한다. 임의 궤도·표적의 이벤트 탐색 완전성은 보증하지 않는다.',
      '- 실제 시설·기상·메탄 관측은 사용하지 않았다. cloud_fraction0은 맑음 가정이다. 관측 기회는 촬영 성공이나 메탄 검출 성공이 아니다.',
      '- 필수 계약 변경은 없다. 통계·자료 출처 메타데이터의 선택적 교환 및 센서/지형 자료 확장은 INTEGRATION_REQUESTS.md에 제안했다.', '']
    (ROOT/'docs/VALIDATION.md').write_text('\n'.join(lines),encoding='utf8')
    print('Wrote docs/VALIDATION.md from completed numerical evidence')


if __name__=='__main__':
    main()
