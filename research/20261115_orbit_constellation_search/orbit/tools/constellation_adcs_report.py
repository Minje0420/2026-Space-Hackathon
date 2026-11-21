"""Create a short Korean requirement sheet from verified saved orbit kinematics."""
from pathlib import Path
import argparse,csv,hashlib,json

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def run(root,output):
    root=Path(root).resolve();out=Path(output).resolve()
    if not out.is_relative_to(root):raise ValueError('New root output only')
    if out.exists():raise FileExistsError('Use a new publication folder')
    folder=root/'stage3/adcs_original_server_v1';summary=json.loads((folder/'SUMMARY.json').read_text())
    audit=json.loads((root/'control/ADCS_REQUIREMENTS_AUDIT_V1.json').read_text())
    convergence=json.loads((root/'stage3/adcs_original_peak_convergence_v1/SUMMARY.json').read_text())
    if summary['status']!='completed' or audit['status']!='passed':raise ValueError('Verified actual execution required')
    with (folder/'target_transitions.csv').open(encoding='utf-8',newline='') as stream:transitions=list(csv.DictReader(stream))
    lines=['# 원안의 궤도측 자세 요구량','',
           '- [원안 A_original] 2025년, 위성3기·500 km·40도·RAAN0/120/240도다. 합성63점과 근사 N8 지역, 맑음 가정이다.',
           '- [원안 A_original] Linux 서버16worker 실제 실행은 종료코드0이었다. 38,630접근과36,524표적 전이를 저장했다.',
           '- [원안 A_original] 기존 quality 숫자 전열의 전수 대조 차이는0이다. 새 값은 각가속도와 고정 순서의 전이 요구량이다.','',
           '## 추적 중 요구량','']
    names={'K68_origin_lat0.0_lon0.0':'합성63점','N8_sites':'근사 N8 지역'}
    for name,data in summary['site_sets'].items():
        n=data['access_count'];q=data['tracking_distributions'];label=names[name]
        for roll,korean in [('fixed_north','북쪽 고정 roll'),('min_rotation','최소 회전 roll')]:
            rate=q['peak_'+roll+'_body_rate_deg_s'];alpha=q['peak_'+roll+'_angular_acceleration_deg_s2']
            lines.append(f"- [원안 A_original] {label} {n:,}접근의{korean}: 접근별 최대 각속도의 중앙값{rate['median']:.6f}, 90백분위{rate['p90']:.6f}, 최댓값{rate['maximum']:.6f}도/초다.")
            lines.append(f"- [원안 A_original] {label} {korean}: 접근별 최대 각가속도의 중앙값{alpha['median']:.6f}, 90백분위{alpha['p90']:.6f}, 최댓값{alpha['maximum']:.6f}도/초²다.")
    lines.extend(['- [원안 A_original] 위 값은 원시값이다. 1.15배 보고값도 원본 CSV와 SUMMARY에 보존했다. 2.5도/초 탐색 guard는 원시 추적 각속도에 적용한다.',
                  '- [원안 A_original] 각가속도는 GCRS 각속도 벡터를 미분한 크기다. 각속도 크기만 미분한 값이 아니다.',
                  f"- [원안 A_original] 최악8접근의0.5/0.25/0.125초 수렴 대조에서 각가속도 최대차는{convergence['maximum_absolute_acceleration_difference_deg_s2']:.8f}도/초², 최대상대차는{convergence['maximum_relative_acceleration_difference_percent']:.5f}%다.",
                  '- [원안 A_original] 별추적기·휠 토크/모멘텀·제어기·지터·노출 안정성을 계산한 결과는 아니다.','',
                  '## 표적 전이의 고정 순서 예시','',
                  '- [원안 A_original] pass의 모든 고유 지점을 처음 보이는 시각·지점 ID 순으로 이었다. 4~5개만 선별한 실제 검사 스케줄이 아니다.',
                  '- [원안 A_original] 검사를 시작 시각의 순간 동작으로 가정했다. 시작→시작 가용 시간과 전체 창 종료→다음 시작의 부호 있는 gap을 나란히 보존했다.'])
    for name,data in summary['site_sets'].items():
        d=data['transition_distributions'];n=data['transition_count'];label=names[name]
        fixed=d['fixed_north_start_attitude_slew_deg'];free=d['free_optical_roll_minimum_alignment_deg'];dt=d['available_start_to_start_s']
        overlap=data['overlapping_full_window_transitions'];near=sum(float(r['available_start_to_start_s'])<.001 for r in transitions if r['site_set']==name)
        lines.append(f"- [원안 A_original] {label} {n:,}전이의 북쪽 고정 태도각: 중앙값{fixed['median']:.3f}, 90백분위{fixed['p90']:.3f}, 최대{fixed['maximum']:.3f}도다.")
        lines.append(f"- [원안 A_original] {label} 자유 광학 roll의 최소 정렬각 하한: 중앙값{free['median']:.3f}, 90백분위{free['p90']:.3f}, 최대{free['maximum']:.3f}도다.")
        lines.append(f"- [원안 A_original] {label} 시작 간격 중앙값은{dt['median']:.3f}초다. 전체 창은{n:,}전이 중{overlap:,}전이({100*overlap/n:.3f}%)에서 겹친다.")
        lines.append(f'- [원안 A_original] {label} 시작 간격1ms 미만은{n:,}전이 중{near:,}전이({100*near/n:.3f}%)다. 이 구간의 각도/시간 최대값은 이벤트 시각 오차에 민감하다.')
    lines.extend(['- [원안 A_original] 최소 정렬각은 자유 광학 roll을 허용한 기하학적 하한이다. 고유한 실제 roll 이력이나 기동 프로파일이 아니다.',
                  '- [원안 A_original] 전체 창이 겹쳐도 짧은 검사 일부를 선택할 수 있는지는 별도 문제다. 이 순서를 실제로 실행 가능·불가능하다고 판정하지 않는다.',
                  '- [원안 A_original] 각도/시간 하한을 추적 각속도 guard나 예시 하드웨어 정격과 직접 비교해 원안을 부적격으로 판정하지 않는다.','',
                  '## 전달할 자료','',
                  '- access_requirements.csv: 접근별 기존 quality와 양roll 각가속도, 원시값/1.15배.',
                  '- target_transitions.csv: 고정 순서·부모 pass/window ID·태도각·LOS각·가용 시간·overlap.',
                  '- SUMMARY.json 및 INPUT_PROVENANCE.json: 분포·입력/캐시 해시·방법·소스 계보.',
                  '- ADCS_REQUIREMENTS_RETURN_RECEIPT_V1.json과 ADCS_REQUIREMENTS_AUDIT_V1.json: 실제 서버 종료 및 전수 대조 근거.',''])
    out.mkdir(parents=True);(out/'REQUIREMENTS_KO.md').write_text('\n'.join(lines),encoding='utf-8')
    provenance={'candidate_class':'A_original','source_summary_sha256':sha(folder/'SUMMARY.json'),
                'source_quality_sha256':sha(folder/'access_requirements.csv'),'source_transition_sha256':sha(folder/'target_transitions.csv'),
                'document_sha256':sha(out/'REQUIREMENTS_KO.md'),'generator_sha256':sha(__file__)}
    (out/'PUBLICATION_PROVENANCE.json').write_text(json.dumps(provenance,indent=2)+'\n')
    return provenance

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args();print(json.dumps(run(args.root,args.output)))
