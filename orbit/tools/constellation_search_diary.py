"""Readable evidence from completed scientific rounds; no candidate calculation."""
from pathlib import Path
import argparse,hashlib,json

def render(state,state_sha):
 lines=['# 반복 탐색 상세 기록','',f'- 원시 상태 SHA256: {state_sha}',
  f"- 완료한 과학 가설: {len(state['history'])}회",
  f"- 연속 무개선: {state['no_improvement_streak']}회",
  '- 모든 채택 판정은 유지·폐기·2024·추가 힘 대조 전까지 잠정이다.',
  '- 계산 실패 시도는 가설 완료 횟수와 무개선 횟수에 포함하지 않는다.','']
 for index,r in enumerate(state['history']):
  s=r['spec'];v=r['targets']['components'];g=r['guard'];cls=s['candidate_class']
  lines += [f"## 가설 {r['round_number']} — 부류 {cls}: {r['case_id']}",'',
   '- 실행 전 가설: '+s['hypothesis'],
   '- 설계 입력: '+json.dumps(s['architecture'],ensure_ascii=False,sort_keys=True),
   '- 입력 변화: '+json.dumps(s.get('perturbation',{}),ensure_ascii=False,sort_keys=True),
   f"- 명목 판정: {g['nominal']['status']}; 30개 짝 위상 판정: {g['median30']['status']}",
   '- 결과: '+r['provisional_decision'],
   '- 1·11·12월 통과 수: '+', '.join(f"{m}월 {v.get(f'm_{m:02d}_pass_count')}회" for m in [1,11,12]),
   '- 1·11·12월 지점 기회 수 합: '+', '.join(f"{m}월 {v.get(f'm_{m:02d}_point_count')}회" for m in [1,11,12]),
   '- 지점 50% 이상 통과: '+str(v.get('half_pass_count'))+'회/년',
   '- 하루 2회 이상인 지점·날짜 쌍: '+str(v.get('site_days_two'))+'개',
   '- 신고 대기시간 중앙값·90백분위: '+', '.join(f"{-v[k]/3600.:.6f}시간" if v.get(k) is not None else '미확인' for k in ['negative_latency_median_s','negative_latency_p90_s'])]
  for key,label in [('ratio_point','지점 기준'),('ratio_pass','통과 기준')]:
   d=r['targets'].get('SSO_point_denominator' if key=='ratio_point' else 'SSO_pass_denominator')
   ratio=v.get(key)
   lines.append('- '+label+' SSO 배수: '+(f'{ratio:.9f}배 ({100*ratio:.6f}%)' if ratio is not None else '동등 비교 불가')+(' / 분모 '+json.dumps(d,ensure_ascii=False,sort_keys=True) if d else ''))
  for scope,label in [('nominal','명목'),('median30','30개 짝 위상')]:
   guard=g[scope]
   for check in guard.get('checks',[]):
    if check['status']!='passed':lines.append(f"- {label} 미통과: {check['guard']}, 값 {check.get('actual')}, 기준 {check.get('comparison')} {check.get('threshold')}, 원안 {check.get('baseline')}, 상태 {check['status']}")
   if guard.get('failed'):lines.append('- '+label+' 실패 항목: '+', '.join(guard['failed']))
   if guard.get('reason'):lines.append('- '+label+' 생략/진단 사유: '+guard['reason'])
  lines += ['- 명목 개선 항목: '+json.dumps(r['improved_components']['nominal'],ensure_ascii=False),
   '- 30위상 중앙값 개선 항목: '+json.dumps(r['improved_components']['median30'],ensure_ascii=False),
   '- 해석: '+('보존조건을 통과한 기하학 후보이다. 수명·유지비·검증년 이득은 아직 별도 확인 대상이다.' if r.get('primary_archive_eligible') else '보존조건을 만족한 채택 후보가 아니다. 개선 수치를 보존조건 통과로 바꾸어 해석하지 않는다.'),
   '- 원시 점수: control/search_rounds/'+f"{r['round_number']:04d}"+'/MEASUREMENTS.json',
   '- 계보·해시·모든 판정: control/search_rounds/'+f"{r['round_number']:04d}"+'/RESULT.json']
  if index+1<len(state['history']):
   nxt=state['history'][index+1]['spec'];learn=nxt.get('learning',{})
   lines += ['- 다음 기록 가설: 부류 '+nxt['candidate_class']+' / '+nxt['family']+' / '+nxt['case_id'],
    '- 다음 제안의 측정 근거: '+json.dumps(learn,ensure_ascii=False,sort_keys=True)]
  lines += ['']
 if state.get('last_failure'):lines+=['## 완료 횟수에 넣지 않은 실행 실패','',json.dumps(state['last_failure'],ensure_ascii=False,indent=2),'']
 return '\n'.join(lines)+'\n'

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--output',default='control/SEARCH_DETAILS.md');a=p.parse_args()
 root=Path(a.root).resolve();source=root/'control/SEARCH_STATE.json';out=(root/a.output).resolve()
 if not out.is_relative_to(root) or '20261114_orbit_proposal_check' in out.parts or 'methane_project' in out.parts:raise ValueError('OnlyNEWstudyreport writable')
 data=source.read_bytes();state=json.loads(data);text=render(state,hashlib.sha256(data).hexdigest());out.write_text(text,encoding='utf-8')
 print(json.dumps({'completed_rounds':len(state['history']),'output':str(out)}))
if __name__=='__main__':main()
