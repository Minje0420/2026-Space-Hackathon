"""Plain Korean whole-project report from audited metadata and stored reports.

No model/array imports. In partial mode only actually completed component
performance is presented; missing future work is stated explicitly.
"""
from __future__ import annotations
import argparse,csv,json,math,statistics
from collections import Counter,defaultdict
from datetime import datetime,timezone,timedelta
from pathlib import Path
from audit_v4_completion import atomic,inside,read

def number(value,digits=4):
 return '미측정'if value is None else f'{value:.{digits}f}'
def successes(record):
 return '/'.join(str(record['success'][str(t)])for t in(10,15,20,25,30,40,50))+f"건 / {record['n']}건, 미출력 {record['n']-record['reported']}건"
def csv_rows(path):
 with path.open(newline='',encoding='utf-8-sig')as f:return list(csv.DictReader(f))
VELOCITY_SPREAD_METRICS=(('mass_weighted_vector_epe_mps_mean','질량 가중 픽셀 벡터 EPE','m/s'),
 ('mass_weighted_speed_error_mps_mean','질량 가중 픽셀 속력 MAE','m/s'),
 ('global_speed_within_10_pct','전역 평가 속도 ±10% 성공 수','건'),
 ('global_speed_within_20_pct','전역 평가 속도 ±20% 성공 수','건'),
 ('global_speed_within_30_pct','전역 평가 속도 ±30% 성공 수','건'),
 ('direction_error_deg_mean','전역 평가 속도 방향 오차','도'))
SEED_SPREAD_FIELDS=['set','role','subset','metric','unit',
 *[f'n_seed{s}'for s in(7,17,27)],*[f'reported_seed{s}'for s in(7,17,27)],
 'seed7','seed17','seed27','minimum','maximum','population_sd','finite_seeds','selection_eligible']

def velocity_seed_spread(datasets):
 """Summarise only saved velocity aggregates; never choose a seed or reopen data."""
 rows=[]
 for name,result in sorted(datasets.items()):
  for group in('all','gsd_25m'):
   aggregates={seed:result['velocity_metrics']['seed'+str(seed)][group]for seed in(7,17,27)}
   for metric,_,unit in VELOCITY_SPREAD_METRICS:
    values={seed:record.get(metric)for seed,record in aggregates.items()}
    finite=[value for value in values.values()if value is not None and math.isfinite(value)]
    rows.append({'set':name,'role':result['role'],'subset':group,'metric':metric,'unit':unit,
     **{f'n_seed{seed}':record['n']for seed,record in aggregates.items()},
     **{f'reported_seed{seed}':record.get('reported')for seed,record in aggregates.items()},
     **{f'seed{seed}':value for seed,value in values.items()},
     'minimum':min(finite)if finite else None,'maximum':max(finite)if finite else None,
     'population_sd':statistics.pstdev(finite)if finite else None,'finite_seeds':len(finite),'selection_eligible':False})
 return rows

def diagnostic_shadow_paragraphs(shadow):
 summary=shadow.get('summary',{})
 if summary.get('status')!='pass':return[]
 phases=summary['ordinary_raw_pipeline_observed_phase_seconds'];payload=summary['disk_payload']
 paragraphs=[f"예정된 TRAIN635 한 유동의 STORE에 출력만 추가하는 관측기를 붙여 {summary['frames']:,}시각 전체를 확인했다. 세 추적자의 기존 물리 QA와 MethaNet 검사를 통과했고 native_path {summary['native_path_agreement']['samples']:,}개도 비교했다. {summary['maps_compared']:,}개 지도 중 {summary['maps_byte_identical']:,}개는 바이트가 같았으며, 차이가 난 원소는 {summary['total_different_elements']}개, 최대 peak 정규화 절대 오차는 {summary['maximum_peak_normalized_abs_error']:.3g}였다.",
  f"이 TRAIN635 실행은 원시 3차원 덤프·전체 D2H·CPU 통계·native_path·restart와 기존 변환·공개·QA를 모두 유지한 이중 출력 조건이다. 공개한 배열은 원래 Torch CUDA 변환기의 결과다. STORE {phases['run_store']:.3f}초와 변환기 {phases['convert_gpu']:.3f}초는 겹쳐 실행됐으므로 합산하지 않는다. 관측기 payload는 {payload['observer_payload_bytes_measured']/1024**3:.3f}GiB, 기존 경로가 소비한 원시 payload의 논리량은 {payload['native_3d_payload_bytes_consumed_exact_from_601_verified_file_sizes']/1024**3:.3f}GiB였다. 실제 하드웨어 I/O나 원시 출력 억제에 따른 속도 향상을 측정한 값은 아니다. 이 관측기 자체에는 원시 출력 억제를 적용하지 않았으며, 별도 native2D 실제 publisher의 실행 이력과 구분한다."]
 selected=[row for row in shadow.get('phase_records',[])if row['flow_run_id']==summary['case_id']]
 speeds=[row['QA_bulk_speed_mps']for row in selected if row.get('QA_bulk_speed_mps')is not None]
 closure=[value for row in selected for value in(row.get('QA_flux_closure_by_distance')or{}).values()]
 if speeds and closure:paragraphs.append(f"TRAIN635의 세 추적자 QA 수송 속도는 {min(speeds):.4f}~{max(speeds):.4f}m/s, 거리별 플럭스/방출량 비율은 {min(closure):.4f}~{max(closure):.4f}였다. STORE 관측기 실행파일과 다른 단계의 기존 실행파일을 나누어 기록했으며, 단계별 메타데이터와 기존 QA 바인딩의 일치를 확인했다.")
 return paragraphs
def output_backend_paragraphs(history):
 """Report accepted backend history from audited metadata, never run inference."""
 if not history:return[]
 counts=history.get('counts_physical_runs',{})
 labels={'original_Torch_CUDA':'기존 Torch CUDA publisher','Torch_CUDA_shadow_publisher':'Torch publisher를 유지한 이중 출력 shadow',
  'native2D_production':'실제 native2D publisher','other_or_undeclared':'기타 또는 선언이 없는 publisher'}
 paragraphs=['출력 backend별 합격 물리 흐름 수는 '+', '.join(labels.get(key,key)+' '+str(value)+'개'for key,value in sorted(counts.items()))+'다. 같은 흐름의 세 추적자는 한 번만 세며, 원래 Torch 출력·관측기 shadow·native2D 실제 공개를 구분한다.']
 trial=history.get('native2D_trial',{})
 if trial.get('status')=='pass':
  agreements=list(trial.get('native_path_agreement',{}).values())
  peak=max([r.get('maximum_peak_normalized_abs_error',0)for r in agreements]or[0]);l1=max([r.get('maximum_relative_l1_error',0)for r in agreements]or[0])
  phases=trial.get('observed_phase_seconds',{})
  paragraphs.append(f"TRAIN651 한 건은 shadow가 아니라 실제 native2D publisher 시험이었다. {trial.get('frames')}시각과 세 추적자 각각의 직접 native_path 검사, 원래 세 QA와 정상 catalog 공개가 통과했다. 최대 peak 정규화 절대 오차는 {peak:.3g}, 상대 L1 오차는 {l1:.3g}였다. scratch·packing·D2H·CPU 통계와 초기/최종 전체 restart를 보존하고 중간 원시 payload fwrite만 생략했다.")
  paragraphs.append(f"TRAIN651 STORE {phases.get('run_store',0):.3f}초와 native2D publisher {phases.get('native_2d_publish',0):.3f}초는 겹친 시간이다. 생략한 중간 3D payload의 논리량 {trial.get('logical_nonrestart_3D_payload_bytes_omitted',0):,}byte는 하드웨어 I/O 카운터나 동일 장면의 생산 속도향상 측정이 아니다. 다른 바람의 TRAIN635와 직접 비교해 속도향상률을 계산하지 않았다.")
 adoption=history.get('future_adoption',{})
 records=history.get('native2D_phase_records',[]);future=sorted({r['flow_run_id']for r in records if r.get('workflow')=='future_native2d_v1'})
 if adoption.get('enabled')is True:
  stamp=adoption.get('activation_unix');clock=datetime.fromtimestamp(stamp,timezone.utc).astimezone(timezone(timedelta(hours=9))).isoformat(timespec='seconds')if type(stamp)in(int,float)else'기록 없음'
  paragraphs.append('native2D 확대는 '+clock+' 이후 새 launcher로 시작하는 명시적 허용 목록에만 적용하도록 승인했다. 이미 실행 중인 흐름과 서버 제어기는 중단·재시작하지 않았다. 이 감사에서 실제 합격한 확대 적용 흐름은 '+str(len(future))+'개이며, 허용 목록의 예정 수를 실제 적용 수로 세지 않았다. 승인 기록은 les/native_diag_prototype/native2d_future_v1/ADOPTION.json이다.')
  if future:paragraphs.append('새 native2D publisher로 합격한 흐름: '+', '.join(future)+'.')
 elif trial.get('status')=='pass':paragraphs.append('TRAIN651 한 건의 성공과 향후 확대 승인은 별개다. 이 감사에는 활성화된 미래 적용 승인 기록이 없다.')
 isolated=history.get('native2D_isolated_qualification',{})
 if isolated.get('status')=='PASS_ISOLATED_QUALIFICATION_ONLY':
  paragraphs.append('별도 격리 검증은 네 입력군, configured/벽시계 restart, 물리 timestep과 CPU 통계 보존을 확인했다. 이는 생산 실험 전체의 동일 장면 속도향상 측정으로 확대 해석하지 않는다. 원래 합격 검사와 동결 배열의 QA 바인딩은 유지했으며, 최종 감사에서 배열이나 실행파일을 다시 열어 계산하지 않았다.')
 return paragraphs

def copy_text(root,out,source,destination):
 path=inside(root,source)
 if not path.is_file():return None
 target=out/'appendices'/destination;target.parent.mkdir(parents=True,exist_ok=True)
 target.write_text(path.read_text(encoding='utf-8-sig'),encoding='utf-8')
 return str(target.relative_to(root))

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--partial',action='store_true')
 p.add_argument('--audit',default='report/AUDIT_V4.json');p.add_argument('--output',default='report');a=p.parse_args()
 root=a.root.resolve();audit=read(inside(root,a.audit))
 if audit is None:raise RuntimeError('Run audit_v4_completion.py first; report writer never creates or rewrites the scientific audit snapshot')
 if not a.partial and not audit['scientific_complete']:raise RuntimeError('Full scientific evidence is incomplete; use explicit --partial for current state')
 out=inside(root,a.output);out.mkdir(parents=True,exist_ok=True);facts=audit['facts'];stages=audit['stage_complete']
 status='전체 과학 실험 완료'if audit['scientific_complete']else'진행 중인 부분 보고서'
 report=['플룸 속도장 AI 및 촬영 간격 실험 보고서','근거 감사 시각: '+audit['time_utc'],'',
  status+'. '+('PC 반환 여부는 별도의 FINAL_RETURN_VERIFIED.json과 DELIVERY_AUDIT_V4.json으로 판정한다.'if audit['scientific_complete']else'PC 전체 반환 검증은 아직 완료하지 않았다. 전체 목표 완료를 주장하지 않는다.'),
  '모든 수치는 실제 배경을 더한 시뮬레이션 결과이며 위성 성능이 아니다. 시차와 영상 정합 오차는 모형에 넣지 않았다.',
  '본 과제의 폴더·잠금·프로세스와 보호 시험은 수정하거나 재실행하지 않았다. 본 과제의 test 역할 자료는 읽지 않았다.',
  '훈련은 train 역할만, 체크포인트와 설계 선택은 새 cal2의 속도 지표만 사용한다. 검증·촬영 간격·배출량 성공 수·시험 결과로 모델을 고르지 않는다.',
  '주 시드 7과 반복 시드 17·27은 사전에 정했다. 모든 미출력은 실패로 분모에 포함하며 7허용치는 ±10/15/20/25/30/40/50%다.','']
 report.append('완료 단계: '+(', '.join(audit['completed_components'])or'아직 없음')+'.')
 report.append('아직 검증되지 않은 단계: '+(', '.join(audit['pending_components'])or'없음')+'.')
 les=facts.get('LES',{});tracers=les.get('tracers',[]);counts=les.get('counts_physical_runs',{});les_ceiling=les.get('authorized_LES_card_hours',50)
 report.extend(['','새 LES 물리 흐름 수는 '+', '.join(role+' '+str(counts.get(role,0))+'개'for role in('train','cal','val','test'))+f"이며, 공개된 합격 추적자는 {len(tracers)}개다."])
 if les.get('valid24user_fixed_training_pool'):
  admission=les.get('user_fixed_training_authority',{});reference=admission.get('reference',{})
  report.append('사용자의 별도 지시에 따라 완료한 checkpoint24의 정확한 24개 물리 흐름·72개 추적자를 최종 학습 원천으로 동결하고, 남은 val/test LES와 병행해 seed7/17/27을 각각 24,000 optimizer step 학습하도록 승인했다. 실제 완료 여부는 아래 모델별 완료 기록으로 판정한다. 이후 추가 합격한 train 흐름은 이 세 모델의 원천에 포함하지 않는다. 실제 LES 합격 재고 '+str(counts.get('train',0))+'개와 승인한 학습 원천 24개를 구분하며, 전체 LES 완료 여부는 실제 campaign 종료 표시와 필수 cal6/val12/test6로 별도 판정한다. 48개 학습·48개 검증 체크포인트를 수행했다고 주장하지 않는다. 근거 pool은 '+str(reference.get('train_pool'))+', SHA256 '+str(reference.get('train_pool_sha256'))+'다.')
 elif les.get('valid24budget_exception'):
  report.append('4종 물리 입력군의 측정 처리량으로 48개 훈련 흐름의 LES 비용이 승인 상한 '+str(les_ceiling)+' card-hours를 넘는 예측이 기록되어, 완료한 24개 예산 체크포인트 예외를 적용했다. 이미 합격한 추가 흐름도 유지하여 최종 훈련 흐름은 '+str(counts.get('train',0))+'개다. 48개 훈련이나 48개 검증 체크포인트를 수행했다고 주장하지 않는다.')
 elif counts.get('train',0)>=48 and counts.get('train',0)<60:
  report.append('훈련 흐름은 정상 최소 48개 이상이며 목표 60개에는 못 미쳤다. 예산 축소 이유와 실제 수는 감사 JSON의 최종 LES 표시에 보관했다.')
 if not stages['stage1']:report.append('LES 캠페인은 아직 전체 요건을 충족한 것으로 검증되지 않았다. 현재 합격 수를 최종 수량으로 해석하면 안 된다.')
 final_pool=les.get('final_pool_marker',{})
 if final_pool:
  report.append('최종 LES 중단·완료 이유: '+str(final_pool.get('stop_reason'))+'. 학습 24/48/60개와 필수 보정·검증·시험을 포함한 전체 LES 카드 시간 예측은 '+json.dumps(final_pool.get('forecast_pool_card_hours',{}),ensure_ascii=False)+'.')
 for role in('train','cal','val','test'):
  selected=[r for r in tracers if r['role']==role]
  if not selected:continue
  families=Counter((r['tier'],r['stability'])for r in selected);speeds=[r['transport_mps']for r in selected]
  report.append(role+' 추적자의 격자·안정도 수: '+', '.join(tier+'/'+stability+' '+str(n)+'개'for(tier,stability),n in sorted(families.items()))+'.')
  report.append(role+f"의 실측 질량 가중 수송 속도는 {min(speeds):.4f}~{max(speeds):.4f} m/s, 중앙값 {statistics.median(speeds):.4f} m/s다. 강제 바람값을 정답으로 대체하지 않았다.")
  bins=[sum(x<2 for x in speeds),sum(2<=x<4 for x in speeds),sum(4<=x<7 for x in speeds),sum(x>=7 for x in speeds)]
  report.append(role+'의 수송 속도 2 미만/2~4/4~7/7 이상 m/s 추적자 수는 '+ '/'.join(map(str,bins))+'개다.')
 report.append('각 추적자는 기존 LES 물리 검사와 MethaNet 비교를 거친 뒤에만 합격 원천으로 공개한다. 추적자 3개를 독립 물리 흐름 3개로 세지 않는다.')
 for mismatch in les.get('MethaNet_flagged',[]):
  report.append('MethaNet 2배 불일치 표시 '+mismatch['run_id']+': 비율 '+str(mismatch['ratio'])+', 설명 '+str(mismatch['explanation'])+'.')
 history=les.get('failure_and_publication_history',[])
 report.append(f"별도 독립 입력으로 대체한 물리 실행은 {les.get('replacement_count',0)}개다. 보존된 실패·공개 복구 기록은 {len(history)}개이며, 원래 실패 기록을 합격으로 덮어쓰지 않았다.")
 if any(x.get('publication_recovered_without_resimulation')for x in history):
  report.append('처음 물리 검사 합격 뒤 메타데이터 공개 단계에서 생긴 오류는 원래 합격 배열을 유지한 채 수정했다. 이 공개 오류의 수정에는 재시뮬레이션이나 평가 장면 변경이 없었다.')
 recovery=les.get('timeout_and_STORE_recovery',{})
 if recovery.get('records'):
  recovered=recovery['records'];timeouts=sum('elapsed/budget stop'in x.get('preserved_failure',{}).get('error','')for x in recovered)
  store_race=sum('FileNotFoundError'in x.get('preserved_failure',{}).get('error','')for x in recovered)
  report.append(f"별도로 단일 LES 실행에 임의로 둔 2시간 벽시계 한도 때문에 {timeouts}건이 중단됐고, STORE 파일을 변환기가 정상 삭제하는 순간의 파일 크기 조회 경쟁으로 {store_race}건이 중단됐다. 단일 실행의 잘못된 한도와 파일 조회 오류를 수정했으며, 그 복구 당시 LES 50·프로젝트 80 card-hours 상한은 유지했다. 이후 사용자 승인 예산의 변경은 자원 기록에서 별도로 구분한다.")
  for item in recovered:
   if item['recovery_stage']=='store':
    report.append(item['run_id']+': 이미 완료한 spinup과 FILL은 유지하고 완료하지 못한 STORE만 완전한 FILL 체크포인트에서 다시 실행하도록 복구했다.')
   else:
    report.append(item['run_id']+': 중단된 모의 시각 약 4,047초에 대응하는 0이 아닌 3차원 체크포인트가 없어, 보존한 초기 native 상태에서 끝나지 않은 spinup을 다시 시작했다. 중단 시각에서 정확히 이어 실행한 것으로 제시하지 않는다.')
  report.append('세 실행의 원래 부분 출력과 실패 로그는 보존했고, 중단·재실행에 사용한 실제 GPU 시간도 모두 자원 원장에 포함했다. 물리 설정·난수 시드·합격 검사 기준은 이 복구 때문에 바꾸지 않았다. 근거는 les/TIMEOUT_RECOVERY_v1.json이다.')
 report.extend(diagnostic_shadow_paragraphs(les.get('diagnostic_dual_output_shadow',{})))
 report.extend(output_backend_paragraphs(les.get('output_backend_history',{})))
 les_append=['새 LES의 실제 합격 추적자 목록. 강제 바람과 실측 수송 속도를 구분한다.','']
 for r in tracers:
  les_append.append(f"{r['flow_run_id']}, {r['tracer_id']}, 역할 {r['role']}, {r['tier']}/{r['stability']}, seed {r['seed']}, 강제 바람 {r['forcing_mps']} m/s, 실측 수송 {r['transport_mps']:.6f} m/s, QA {r['QA_pass']}, MethaNet 비율 {r['MethaNet_ratio']}, 출력 {r.get('output_backend_category','미기록')}, backend {r.get('integration_backend','미기록')}.")
 for item in history:les_append.append('보존된 실패·복구: '+json.dumps(item,ensure_ascii=False)+'.')
 (out/'appendices').mkdir(exist_ok=True);(out/'appendices/LES_ACCEPTED_KO.txt').write_text('\n'.join(les_append)+'\n',encoding='utf-8')
 report.extend(['','새 진실값은 중간 프레임의 픽셀 영역에서 수직 적분 플럭스 합을 농도 적분 합으로 나눈 동·북 속도다. 셀별 속도 평균이나 한 고도 바람이 아니다.',
  '훈련 합성은 GPU 상주장으로 수행하며 대용량 CPU npz 훈련 캐시를 만들지 않는다. 학습 간격은 2~40초, 절대 잡음은 25~400 ppm·m이며 통계적 잡음 모드도 섞는다.',
  '학습 배치의 최소 3분의 1을 100~200 kg/h에 배정한다. 나머지 배출량 범위는 50~3000 kg/h다. 배경의 원래 공간 해상도를 우리 픽셀 해상도로 간주하지 않고 텍스처로 사용한 가정이다.',
  f"동결 평가 설명서 {len(facts.get('datasets',[]))}/29개가 현재 있다(cal2 1개·검증11개·무작위/고정 간격 시험17개). 실제 배열은 이 보고서 작성이나 감사에서 다시 열지 않았다."])
 model=facts.get('model',{});choice=model.get('choice',{});weights=model.get('weights',[])
 if model.get('training_guards_deployment'):
  report.append('훈련 시작 전에 두 후보 설계가 완전히 같은 순서의 학습 추적자 목록과 동결 파일 바인딩을 쓰도록 고정하는 보호 장치를 추가했다. 뒤늦게 합격한 다른 LES가 한 후보의 학습 풀만 바꾸지 못하게 했다.')
  report.append('훈련 재개는 원래 미완료 출력 안에서만 허용하며 학습 설정, 원천·배경·cal2 동결 기록과 누적 optimizer step을 확인한다. Python·NumPy·Torch 및 합성기의 난수 상태, 학습 원천 순서·합성 step도 저장 시점대로 복구한다. CPU 합성 상태 테스트에서 다음 난수 출력의 일치와 변경된 설정의 거부를 확인했으며 실제 신경망 재실행으로 이 검사를 대신하지 않았다.')
 rule=model.get('predeclared_selection_rule',{})
 if rule:
  report.append('결과를 보기 전에 선언한 cal2 선택 우선순위는 질량 가중 픽셀 벡터 EPE, 전체 속도 ±20% 성공 수, ±10% 성공 수, 질량 가중 픽셀 속력 MAE, 방향 오차의 사전식 순서다. 단면 플럭스에는 크기와 방향이 함께 필요하므로 벡터 EPE를 첫 기준으로 정했다. 나머지는 앞 기준이 같을 때 순서대로 적용하며 배출량·검증·시험 성공 수로 선택하지 않는다. 선언 기록은 model/CAL2_SELECTION_RULE.json이다.')
 report.extend(['','속도 모델은 두 프레임 쌍의 RAFT-Large 운동 특징과 세 농도장·촬영 간격·픽셀 크기를 이용하는 보정망으로 중간 프레임의 픽셀별 동·북 속도를 낸다.',
  '훈련 손실은 유효 픽셀의 질량 가중 속도 오차, 플룸 전체 속도 오차와 단면 플럭스 오차를 합친다. 설계·가중치·체크포인트 선택에는 cal2 속도 지표만 사용하도록 고정했다.'])
 if choice:
  report.append('실제로 비교한 설계는 '+', '.join(x['design']for x in choice.get('comparisons',[]))+'이며, cal2에서 선택한 설계는 '+str(choice.get('chosen_design'))+'다.')
 else:report.append('두 설계의 실제 cal2 선택 결과는 아직 없다. 소프트웨어 합성 점검을 모델 훈련 성능으로 제시하지 않는다.')
 if stages['stage3']:
  for r in sorted(weights,key=lambda x:x['seed']):
   args=r.get('training_arguments',{});report.append(f"시드 {r['seed']}: 실제 학습 {r['completed_steps']} step, 선택 {r['selected_step']} step, batch {args.get('batch_size')}, RAFT 학습률 {args.get('raft_lr')}, 보정망 학습률 {args.get('refine_lr')}, bf16 학습 {args.get('bf16')}. 최종 평가 수치는 FP32다.")
   report.append('선택 지표: '+json.dumps(r.get('cal2_velocity'),ensure_ascii=False)+'.')
 else:report.append(f"최종 20,000 step 훈련의 실제 완료 메타데이터는 현재 {len(weights)}/3개이며, 세 시드 최종 훈련 전체는 아직 검증 완료가 아니다.")
 for count in('24','48'):
  checkpoint=model.get('run_count_checkpoint_reports',{}).get(count)
  if checkpoint:
   training_complete=read(inside(root,'model/checkpoints/checkpoint'+count+'/COMPLETE.json'),{})
   report.append(count+'개 훈련 흐름 체크포인트는 단축 일정으로 실제 '+str(training_complete.get('optimizer_steps'))+'회 학습했고, cal2로 선택한 가중치는 '+str(checkpoint.get('optimizer_steps'))+'회 시점이다.')
   report.append(count+'개 훈련 흐름 체크포인트의 val2 속도 결과: '+json.dumps(checkpoint['subsets']['all'],ensure_ascii=False)+'.')
   report.append(count+'개 체크포인트의 val2 25m 결과: '+json.dumps(checkpoint['subsets']['gsd_25m'],ensure_ascii=False)+'.')
  elif count=='48'and les.get('valid24user_fixed_training_pool'):report.append('48개 체크포인트: 사용자가 최종 학습 원천을 완료한 checkpoint24의 24개 흐름으로 동결하도록 승인해 수행하지 않았다.')
  elif count=='48'and les.get('valid24budget_exception'):report.append('48개 체크포인트: 문서화한 24개 예산 예외로 수행하지 않았다.')
  else:report.append(count+'개 체크포인트의 실제 val2 속도 보고서는 아직 없다.')
 report.append('24개·48개 수집 체크포인트는 동일한 단축 학습 예산으로 비교한다. 최종 세 시드는 더 긴 학습 일정을 사용하므로, 단축 체크포인트와 최종 모델 사이의 차이를 LES 개수만의 효과로 해석하지 않는다.')
 stage4=facts.get('stage4',{}).get('datasets',{})
 seed_spread=velocity_seed_spread(stage4)if stages['stage4']else[]
 if stages['stage4']:
  report.extend(['','FP32 최종 평가는 검증11세트와 무작위/고정 간격 새 시험17세트에서 모두 완료했다. 각 시험 세트는 동결된3개 시드·31개 방법을 한 번의 세트 작업에 묶어 실행했다.',
   '원래 세 질량 경로에서 배출량 계산에 넣는 새 모델의 대표 속도는 탐지·가림 후 양의 관측 중간 프레임 column으로 예측 속도장을 가중 평균한 벡터다. 일반 배출량 계산에는 참 column을 넣지 않는다. 원래 blend·IME_p95 보정 계수는 재적합하지 않았으며 직접 단면 플럭스에는 새 보정 계수를 넣지 않았다.',
   '추가 mass_v1·mass_v1_recalibrated·mass_hybrid는 동결 mass_v1, 속도 소스별 잔차 보정, 추정 잡음·픽셀 크기에 따른 기존/새 경로 선택이다. 보정·경로 선택은 cal2·tcal·les_cal_rb에서만 정했다. 새 속도 체크포인트 선택과 독립이며 검증·시험에서 다시 맞추지 않는다. 속도와 질량 설정을 함께 묶은 stage6d/NEW_MODEL_COMPOSITE_SEAL.json을 최초 시험 전에 만들었다.',
   '새 모델의 속도 평가에서 전역 벡터는 깨끗한 참 중간 프레임 column으로 예측 픽셀 속도장을 질량 가중 평균한 값이다. 아래 전역 속도 ±10/20/30% 성공 수와 방향 오차는 이 평가 벡터와 저장된 참 전역 속도를 비교한다. 참 column은 이 속도 평가의 가중치로만 쓰며 일반 모델 추론이나 배출량 입력에 주지 않았다.',
   '기존 4방법의 픽셀 지표는 실제 대표 속도 벡터의 균일 확장이다. 원래 조밀한 예측장으로 해석하지 않는다. true_field 3경로는 정확한 중간 속도장만 주는 별도 진단이며 정답 질량을 일반 추정에 넣지 않았다.'])
  for name,result in sorted(stage4.items()):
   report.append(name+f" ({result['role']}, {result['N']}건):")
   for method in result['emission_records']:
    rec=result['emission_records'][method];report.append(method+' 전체 '+successes(rec['subsets']['all'])+'; 25m '+successes(rec['per_pixel_size']['25'])+'.')
   for path in('blend_cal','ime_p95_cal','direct_flux','mass_v1','mass_v1_recalibrated','mass_hybrid'):
    spread=[result['emission_records']['seed'+str(s)+'_'+path]['subsets']['all']['success']['20']for s in(7,17,27)]
    report.append(path+f"의 시드 7/17/27 ±20% 성공 수는 {'/'.join(map(str,spread))}건이다. 이 수로 시드를 선택하지 않았다.")
   for group,label in(('all','전체'),('gsd_25m','25m')):
    selected=[row for row in seed_spread if row['set']==name and row['subset']==group]
    populations=selected[0]
    report.append(label+' 속도 시드 7/17/27 비교, 각 분모 '+ '/'.join(str(populations[f'n_seed{s}'])for s in(7,17,27))+'건:')
    labels={metric:title for metric,title,_ in VELOCITY_SPREAD_METRICS}
    for row in selected:
     display=lambda value:str(int(value))if value is not None and row['unit']=='건'else number(value)
     values='/'.join(display(row[f'seed{s}'])for s in(7,17,27))
     report.append(labels[row['metric']]+' '+values+' '+row['unit']+', 최소~최대 '+display(row['minimum'])+'~'+display(row['maximum'])+' '+row['unit']+', 모집단 표준편차 '+number(row['population_sd'])+' '+row['unit']+f" (유효 시드 {row['finite_seeds']}/3).")
  report.append('세 시드의 속도 분산은 반복 훈련에 따른 민감도를 보여주는 보고용 수치이며 모델·시드 선택에 사용하지 않았다. 전체와 25m의 모든 값을 SEED_SPREAD.csv에도 보관했다.')
 else:report.append(f"\nStage4는 현재 {len(stage4)}/28개 결과가 있으나 전체 검증·시험 완료가 아니다. 미완료 모델 성능을 최종 수치로 제시하지 않는다.")
 appended=[]
 history_base='report/appendices/stage6_mass_history/'
 history=read(inside(root,history_base+'HISTORY_READY.json'),{})
 if history.get('complete')is True:
  import hashlib
  for filename,record in history['outputs'].items():
   path=inside(root,history_base+filename)
   if path.stat().st_size!=record['bytes']or hashlib.sha256(path.read_bytes()).hexdigest()!=record['sha256']:
    raise RuntimeError('Frozen historical mass report binding differs: '+filename)
  report.extend(['',inside(root,history_base+'MASS_STAGE6_HISTORY_SUMMARY_KO.txt').read_text(encoding='utf-8-sig').strip()])
  for filename in ('MASS_STAGE6_HISTORY_SUMMARY_KO.txt','STAGE6A_DIAGNOSTIC_NOISE_PIXEL_KO.txt','STAGE6_HISTORY_TRUE_AREA_GAPS_KO.txt'):
   appended.append(copy_text(root,out,history_base+filename,filename))
  report.append('Stage6a–c 및 기존 Stage6d 원문·cal 선택·진단 scalar와 원본 경로/SHA는 report/appendices/stage6_mass_history/originals 및 SOURCE_DOCUMENTS.json에 보존했다. 이 완료 자료의 부록 연결은 새로운 계산·선택이 아니다.')
 elif not a.partial:raise RuntimeError('Completed Stage6a–d historical documents are not bound for final reporting')
 else:report.append('기존 Stage6a–d 완료 문서와 noise/pixel 진단 부록의 반환 연결은 아직 검증되지 않았다.')
 extension=read(inside(root,history_base+'FINAL_REPORTING_ADDENDUM_MANIFEST.json'),{})
 if extension.get('schema')=='stage6_final_reporting_addendum_preparation_v1':
  import hashlib
  for filename,record in extension['files'].items():
   path=inside(root,history_base+filename)
   if path.stat().st_size!=record['bytes']or hashlib.sha256(path.read_bytes()).hexdigest()!=record['sha256']:
    raise RuntimeError('Final reporting addendum binding differs: '+filename)
  execution=read(inside(root,history_base+'EXECUTION_PROVENANCE.json'))
  for record in execution['records']+[dict(copy_relative=execution['summary']['path'],sha256=execution['summary']['sha256'],bytes=execution['summary']['bytes'])]:
   path=inside(root,record['copy_relative'])
   if path.stat().st_size!=record['bytes']or hashlib.sha256(path.read_bytes()).hexdigest()!=record['sha256']:
    raise RuntimeError('Historical execution document binding differs: '+record['copy_relative'])
  report.extend(['',inside(root,history_base+'FINAL_REPORTING_ADDENDUM_KO.txt').read_text(encoding='utf-8-sig').strip(),inside(root,execution['summary']['path']).read_text(encoding='utf-8-sig').strip()])
  appended.append(copy_text(root,out,history_base+'FINAL_REPORTING_ADDENDUM_KO.txt','FINAL_REPORTING_ADDENDUM_KO.txt'))
  appended.append(copy_text(root,out,execution['summary']['path'],'EXECUTION_HISTORY_KO.txt'))
  appended.append(copy_text(root,out,history_base+'execution_provenance/PROGRESS_REPORT_PREPARED_SNAPSHOT_KO.md','PROGRESS_REPORT_HISTORICAL_SNAPSHOT_KO.txt'))
  if not a.partial:
   helper=inside(root,extension['helper_canonical_path']);binding=extension['helper']
   if helper.stat().st_size!=binding['bytes']or hashlib.sha256(helper.read_bytes()).hexdigest()!=binding['sha256']:
    raise RuntimeError('Final gap reporting helper binding differs')
   from report_final_true_area_gaps import create_report as final_true_area_gaps
   final_gap_report=final_true_area_gaps(root,out/'appendices')
   appended.append(final_gap_report['appendix'])
   report.append('새 final 모델과 과거 참영역 IME의 보고용 비교는 고정old5+B old77 중 동일 모집단을 입증한 '+str(final_gap_report['comparable_populations'])+'/82세트만 계산했다. 전체·5픽셀·7허용오차와1/3/10% 참영역 기준 차이는 FINAL_VELOCITY_TRUE_AREA_GAPS_KO.txt/JSON에 있다. 입증하지 못한 세트는 비교불가로 명시했으며 새 subset·재평가·선택은 없다.')
  else:report.append('새 final 모델과 과거 참영역 기준의old5/B old77 비교는 full 보고까지 보류했다. partial 보고에서는 새 저장결과를 읽지 않는다.')
 else:report.append('새 final 모델과 과거 참영역 기준의old5/B old77 후속 비교·실행이력 부록은 아직 연결되지 않았다. 역사82세트의 당시 속도 조합과 구분한다.')
 ceiling=facts.get('stage6d_true_velocity_ceiling',{})
 if ceiling.get('complete'):
  report.extend(['','Stage6d의 선택된 동결 mass_v1 경로에 정확한 중간 프레임 속도장을 준 보충 진단을 새 val2/tval2 6세트와 새 촬영 간격 77세트, 총83개 validation 세트에서 완료했다. 모델·질량 설정·간격을 선택하거나 다시 보정하지 않았다. 이 보충 진단은 사전 등록31방법·17시험 세트에 추가하지 않았고 시험·보호 자료를 읽지 않았다.',
   '관측 세 지도·실제 촬영시각·픽셀 크기·source 위치와 저장된 픽셀별 속도장만 질량 패키지에 넣었다. 참 질량·참영역·clean·참 잡음·참 배출량은 질량 추론에 주지 않았고, 참 배출량은 7허용치 집계에만 사용했다. 무효 픽셀의 정답 속도는0인 기존 진실값 정의를 유지했다. 관측 질량·배경·잡음 영향이 남으므로 수학적 절대 상한으로 해석하지 않는다.'])
  for name,value in sorted(ceiling['sets'].items()):report.append(name+' 동결 mass_v1 + 정답 중간 속도장: 전체 '+successes(value['all'])+'; 25m '+successes(value['gsd_25m'])+'.')
  appended.append(copy_text(root,out,ceiling['report'],'STAGE6D_TRUE_VELOCITY_MASS_CEILING_KO.txt'))
 else:report.append('Stage6d 동결 mass_v1 + 정답 속도장의 새 validation83세트 보충 진단은 아직 전체 검증 완료되지 않았다. 기존 true_field 세 질량 경로만으로 새 mass package의 ceiling 요구를 충족했다고 해석하지 않는다.')
 if stages['stage4']:
  for src,dst in(('stage4/report/REPORT_KO.txt','STAGE4_REPORT_KO.txt'),('stage4/report/APPENDIX_VELOCITY_GROUPS_KO.txt','STAGE4_VELOCITY_GROUPS_KO.txt')):
   appended.append(copy_text(root,out,src,dst))
 report.extend(['','Stage7은 시험 자료 생성 전에31개 방법과17개 시험 세트를 사전 composite seal에 등록했다. test2와test2_i20, 잡음별ttest2와ttest2_i20·ttest2_i30은 같은 장면과 잡음 추출을 공유하고 뒤 두 프레임만 바꾼다. 시간 범위가 부족한 장면은 모든 짝에서 함께 제외하며 다시 뽑지 않는다.'])
 paired=inside(root,'stage7/report/COMPLETE.json')
 if paired.is_file() and read(paired).get('status')=='complete':
  report.append('고정20/30초와 무작위 간격의11개 짝에 대해31방법·7허용오차·25m 별도 차이를 보고했다. 원래 무작위 세트도 같은 공통 장면을 사용했으며 시험 결과로 방법이나 계수를 바꾸지 않았다.')
  appended.append(copy_text(root,out,'stage7/report/PAIRED_REPORT_KO.md','STAGE7_PAIRED_REPORT_KO.md'))
 else:report.append('Stage7의 실제 paired 시험 채점·차이 보고는 아직 완료되지 않았다. 소프트웨어 점검이나 사전 등록을 시험 성능으로 제시하지 않는다.')
 for phase,stage,folder in(('A','stage5A','interval/report_A'),('B','stage5B','interval/partB/report')):
  report.append('')
  if not stages[stage]:report.append('촬영 간격 '+phase+'부는 아직 전체 요건을 검증 완료하지 않았다.');continue
  marker=facts[stage]['complete_marker'];report.append('촬영 간격 '+phase+'부 완료: '+str(marker.get('method_set_pairs',marker.get('datasets',0)))+('개 방법·세트.'if phase=='A'else'개 세트.'))
  report.extend(['같은 장면을 모든 간격에서 공통 유지하고 뒤 두 장의 시각만 바꾸었다. 두 구간을 2/4/6/8/12/16/20/24/30/40/50초로 맞췄다. 진실값은 새 시각으로 다시 계산했고 48px 이동 상한을 적용하지 않았다.',
   'Arm A는 잡음을 고정했다. Arm B의 sigma=기준잡음×sqrt(20/간격)은 노출 시간에 관한 가정이며 센서 측정값이 아니다.',
   '간격 30초까지의 총 시각 범위는 71.4초와 88.7초 창 모두에 들어간다. 40초 간격은 총 80초로 최대 창에만 들어가고 50초 간격은 총 100초로 두 창 모두에 들어가지 않는다.'])
  if phase=='A':report.append('기존 모델의 학습 간격은 8~60초이므로 2·4·6초는 외삽이다. 정답 속도 진단도 간격에 따라 질량·탐지 면적 영향이 남는지를 부록에 보였다.')
  else:report.append('새 모델의 간격 학습 범위는 2~40초이므로 50초는 외삽이다. 기준 200 ppm·m인 Arm B의 2·4초 잡음도 약 632·447 ppm·m로 절대 잡음 학습 범위 400 ppm·m를 넘는다. 정답 중간 속도장 진단과 일반 추정은 구분했다.')
  report.append('방법·잡음별 모든 간격의 7허용치, 25m, 미출력, 변위 구간, 최고 간격과 인접값은 해당 보고서·전체 수치 부록에 모두 보관했다. 최고 간격은 민감도 곡선의 설명이며 모델 선택 기준이 아니다.')
  for src,dst in((folder+'/REPORT_KO.txt','STAGE5'+phase+'_REPORT_KO.txt'),(folder+'/APPENDIX_ALL7_KO.txt','STAGE5'+phase+'_ALL7_KO.txt')):appended.append(copy_text(root,out,src,dst))
  best=facts[stage].get('best_intervals',[])
  for row in best:
   if str(row.get('gsd_m'))!='25':continue
   if phase=='A'and row['method']not in('sealed_target','sealed_general'):continue
   if phase=='B'and not row['method'].startswith('seed7_'):continue
   report.append('25m 최고 간격: '+', '.join(k+'='+str(row[k])for k in('method','arm','noise_level','interval_s','within_20_pct','n','neighbours')if k in row)+'.')
  if phase=='A':report.extend(['동일한 배치 신경망 출력을 사용한 300사례 CPU/GPU 수치 경로는 6방법 모두 통과했다. 배출량 상대차 최대 9.3e-16, 속도 차이 0, 7허용치 집계가 같았다.',
   '신경망 배치 자체의 별도 비교에서는 일부 개별 배출량 차이가 1e-4를 넘었지만 그 300사례의 7허용치 집계는 같았다. 이를 전체 신경망의 수치 동등성으로 주장하지 않는다.',
   '초기 float64 분위수로 인해 기존 float32 입력 정규화 값이 달라진 문제를 최종 처리 전에 고쳤다. 저장 체크포인트의 생략된 arch/width 필드도 원래 schema의 UNet32 정의로 처리했다. 실패 기록은 보존했다.'])
 resource=facts.get('resources',{});util=facts.get('GPU_utilization',{})
 report.extend(['',f"물리 카드별 동시 작업 시간을 합집합으로 계산한 전체 사용량은 {number(resource.get('total_card_hours'),6)} /80 card-hours, LES는 {number(resource.get('LES_card_hours'),6)} /{resource.get('authorized_LES_card_hours',les_ceiling)} card-hours다.",
  '단계별 카드 시간은 서로 겹치므로 합계로 전체 시간을 계산하면 안 된다. 계측 단계별 합집합: '+json.dumps(resource.get('logical_stage_card_hours',{}),ensure_ascii=False)+'.'])
 authority=resource.get('budget_authorization',{})
 if authority.get('schema')=='v4_budget_authorization_v1':
  report.append('사용자가 승인한 LES 예산은 55 card-hours, 전체 예산은 80 card-hours이며 필수 시험 흐름은 6개다. 09시 승인 기록 당시 기존 제어기의 보호 기준은 '+str(authority.get('effective_live_LES_stop_card_hours','미확인'))+' card-hours, 새 프로세스 정책은 '+str(authority.get('new_process_policy_card_hours','미확인'))+' card-hours였다. 이 역사적 인계 수치만으로 이후에도 같은 제어기가 실행 중이라고 해석하지 않는다. 근거는 control/BUDGET_AUTHORIZATION_20261117.json이다.')
 continuation=resource.get('effective_budget55_continuation',{})
 if continuation.get('phase')=='external55_active'and resource.get('effective_budget55_continuation_valid'):
  report.append('기존 campaign의 자연 종료와 LES 미실행 경계, 필수 시험6개 합격을 확인한 뒤 새 validation 실행 '+str(continuation.get('new_case_id'))+'에 별도 external55 launcher와 External55Guard를 적용한 기록이 있다. 시작 당시 LES '+number(continuation.get('admission_LES_card_hours'),6)+'·전체 '+number(continuation.get('admission_total_card_hours'),6)+' card-hours에서 두 물리 카드가 동시에 사용된다는 보수적 속도 상한2/2로 허용 시간을 계산하고, '+number(continuation.get('max_hours'),6)+'시간으로 내림해 실행했다. 이 계약의 LES 상한은 '+number(continuation.get('guarded_LES_upper_bound_card_hours'),6)+'/55, 전체 상한은 '+number(continuation.get('guarded_total_upper_bound_card_hours'),6)+'/80 card-hours다. 0.2초 주기의 monotonic 경과 시간과 원래 STOP·동결 실패·전체80시간 보호를 유지했고, 이번 실행에서는 옛 STOP 예외를 쓰거나 표식을 변경하지 않았다. 원래 실행 프로그램과 보존한 미완료 campaign 기록은 그대로 두었다. source·case plan·root 승인·기본 STOP 점검과 추가 native 경계 점검을 메타데이터로 연결했다. 근거는 control/BUDGET55_EFFECTIVE_CONTINUATION_20261117.json이다.')
 elif continuation.get('phase')=='active'and resource.get('effective_budget55_continuation_valid'):
  report.append('기존 campaign의 자연 종료와 다른 LES 작업 부재를 확인한 뒤 새 소유 실행 '+str(continuation.get('new_case_id'))+'에 기존 run_case --max-hours='+number(continuation.get('max_hours'),6)+'를 적용한 기록이 있다. 이때 실사용 LES '+number(continuation.get('admission_LES_card_hours'),6)+'·전체 '+number(continuation.get('admission_total_card_hours'),6)+'에서, LES55와 전체80에 각각0.2 card-hour 여유를 남기는 보수적 실행 상한을 계산했다. 예전 프로그램을 재시작하지 않았으며 근거는 control/BUDGET55_EFFECTIVE_CONTINUATION_20261117.json이다.')
 joins=resource.get('no_CUDA_join_exclusions',{});raw=resource.get('conservative_raw_ledger_budget',{})
 if joins.get('validated_joins'):
  report.append('기존 제어기가 나중에 같은 최종 seed를 요청한 경우 canonical 완료를 기다린 뒤 CUDA 없이 합류한 기록 '+str(len(joins['validated_joins']))+'건을 확인했다. 동일 PID·seed·완료 설정·동결 원천·닫힌 ledger 구간으로 확인된 합류만 실제 GPU 사용량에서 제외했다. 원래 ledger는 보존했고, 보수적 원장 합집합은 전체 '+number(raw.get('total_card_hours'),6)+'·LES '+number(raw.get('LES_card_hours'),6)+' card-hours다. 증명되지 않은 작업 시간은 전부 포함한다.')
 if util.get('available'):
  for device,values in util['physical_cards'].items():
   report.append(f"카드 {device}: 관측 시간 가중 평균 사용률 {values['time_weighted_mean_utilization_pct']:.2f}%, 80% 이상인 관측 시간 비율 {100*values['fraction_observed_seconds_at_least80pct']:.2f}%, 프로젝트 경과 시간의 계측 범위 {100*values['coverage_of_project_elapsed']:.2f}%. 장시간 계측 누락을 높은 사용률로 채우지 않았다.")
 else:report.append('연속 GPU 사용률 계측이 아직 없어 전체 평균 사용률을 제시하지 않았다.')
 report.extend(['동시 작업 1/2/3개를 실제 비교해 촬영 간격 A부는 3개 배치 작업을 선택했다. 계산 처리량은 63.19/72.62/76.14 방법·사례/초였고 처리 중 GPU1 사용률 96~99%를 관측했다.',
  '최종 가중치 해시는 훈련 COMPLETE의 한 번 계산한 값을 사용했고 감사에서 가중치나 영상 배열을 다시 읽지 않았다. CSV는 전체 재계산 증거의 범위를 확인하고 세트당 한 파일만 독립 점검했다.',
  '감사는 목표 상태를 바꾸지 않는다. 전체 과학 실험과 PC archive·모든 멤버·세 가중치·25m 소형 예제의 반환 검증이 모두 확인되어야 전체 목표 완료다.'])
 if audit['scientific_complete']:report.append('이 보고서는 과학 실험의 고정 기록이다. PC 반환의 최종 판정은 이후 생성하는 control/FINAL_RETURN_VERIFIED.json과 report/DELIVERY_AUDIT_V4.json을 참조하며, 포장한 이 과학 기록은 다시 쓰지 않는다.')
 else:report.append('PC 반환 증거가 아직 없어 반환 완료나 전체 목표 완료를 주장하지 않는다.')
 (out/'REPORT_KO.txt').write_text('\n'.join(report)+'\n',encoding='utf-8')
 with (out/'SEED_SPREAD.csv').open('w',encoding='utf-8',newline='')as stream:
  writer=csv.DictWriter(stream,fieldnames=SEED_SPREAD_FIELDS);writer.writeheader();writer.writerows(seed_spread)
 atomic(out/'SUMMARY.json',{'time_utc':datetime.now(timezone.utc).isoformat(),'scientific_complete':audit['scientific_complete'],
  'return_complete':audit['return_complete'],'goal_complete_verified':audit['goal_complete_verified'],'stage_complete':stages,
  'physical_card_hours':resource,'GPU_utilization':util,'report':'report/REPORT_KO.txt','appendices':[x for x in appended if x],
  'velocity_seed_spread':str((out/'SEED_SPREAD.csv').relative_to(root)),'velocity_seed_spread_records':len(seed_spread),
  'pending_components':audit['pending_components'],'partial':a.partial,'simulation_only':True})
 print(json.dumps({'report':str((out/'REPORT_KO.txt').relative_to(root)),'scientific_complete':audit['scientific_complete'],'return_complete':audit['return_complete'],'partial':a.partial}))
if __name__=='__main__':main()
