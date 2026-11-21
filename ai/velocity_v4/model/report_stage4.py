"""Stage4 reports and complete markers from stored CSV/JSON only; no images."""
import argparse,csv,json,math,sys
from pathlib import Path
import numpy as np
from evaluate_stage4 import VALIDATION,TEST,TOLERANCES,PATHS

def read(p):return json.loads(Path(p).read_text(encoding='utf-8'))
def write(p,v):
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
 with p.open('x',encoding='utf-8')as f:json.dump(v,f,indent=2,ensure_ascii=False,allow_nan=False);f.write('\n')
def csvwrite(p,rows):
 with p.open('x',encoding='utf-8',newline='')as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def count(pred,truth,mask):
 error=np.abs(pred[mask]-truth[mask])/truth[mask];finite=np.isfinite(error)
 return{'n':int(mask.sum()),'reported':int(finite.sum()),'success':{str(k):int((error[finite]<=k/100).sum())for k in TOLERANCES}}
def text(rec):
 return '/'.join(str(rec['success'][str(k)])for k in TOLERANCES)+f"건 / {rec['n']}건, 미출력 {rec['n']-rec['reported']}건"

def main():
 p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--input',default='stage4/results')
 p.add_argument('--output',default='stage4/report');p.add_argument('--allow-partial',action='store_true');a=p.parse_args()
 root=a.root.resolve();source=root/a.input;out=root/a.output
 if not source.resolve().is_relative_to(root)or not out.resolve().is_relative_to(root):raise RuntimeError('Own paths required')
 files={path.parent.name:path for path in source.glob('*/RESULTS.json')}
 required=set(VALIDATION)|set(TEST);missing=sorted(required-set(files))
 if missing and not a.allow_partial:raise RuntimeError('Required Stage4 sets missing: '+','.join(missing))
 out.mkdir(parents=True,exist_ok=False);summary=[];vsummary=[];recounts=[];seed_sources=None
 report=['새 속도장 모델의 FP32 평가 보고서','',
 '모든 수치는 시뮬레이션 결과이며 위성 성능이 아니다. 시차와 영상 정합 오차는 모형에 없다.',
 '모델과 체크포인트는 새 cal2의 속도 지표로만 선택했다. 아래 검증 결과와 배출량 성공 수는 훈련·보정·모델 선택에 사용하지 않았다.',
 '주 결과는 시드 7이며 시드 17·27은 같은 최종 설정을 반복 훈련한 결과다. 검증 배출량 결과로 시드를 고르지 않았다.',
 '새 모델은 원시 농도 3장과 두 촬영 간격·픽셀 크기만 입력받는다. 배출량 계산에 넣는 대표 속도는 탐지·가림 후 양의 관측 중간 프레임 column으로 예측 속도장을 가중 평균한 벡터다.',
 '새 모델의 속도 평가에서 전역 벡터는 깨끗한 참 중간 프레임 column으로 예측 픽셀 속도장을 질량 가중 평균한 값이다. 전역 속도 ±10/20/30% 성공 수와 방향 오차는 이 평가 벡터와 저장된 참 전역 속도를 비교한다. 참 column을 쓰는 이 가중은 평가용이며 일반 배출량 계산에는 참 column을 넣지 않는다.',
 '원래 목표 blend·일반 IME_p95 질량 경로의 동결 보정 계수를 그대로 유지했다. 직접 플럭스에는 새 보정 계수를 맞추지 않았다.',
 '추가 mass_v1·mass_v1_recalibrated·mass_hybrid는 동결 질량 패키지, 속도 소스별 잔차 보정, 추정 잡음·픽셀 크기에 따른 기존/새 경로 선택이다. 추가 보정과 경로 선택은 cal2·tcal·les_cal_rb에서만 정했고 검증·시험 결과로 변경하지 않았다. 새 질량 경로는 예측 속도장과 관측 지도만 사용한다.',
 '정답 중간 프레임 질량과 속도는 평가 및 true_field 진단에만 썼다. 일반 모델 추론과 관측 질량 경로에 정답을 입력하지 않았다.',
 '기존 Stage A 정답 속도 진단은 두 구간의 평균 수송 속도와 임계값 탐지 면적·IME를 사용한다. 새 중간 프레임 정답 속도장 진단과 구분했다.',
 '기존 4방법의 픽셀 속도 지표는 실제 대표 속도 벡터를 유효 플룸에 균일하게 확장해 계산했다. 원래 조밀한 속도장을 출력한 것으로 해석하지 않는다. 원래 질량 추정과 예측값은 바꾸지 않았다.',
 '정답 속도장의 유효 영역 밖 픽셀은 저장된 진실값 정의대로 0이다. true_field 경로도 같은 관측 질량·탐지 면적을 사용한다.',
 '7개 성공 수는 ±10/15/20/25/30/40/50% 순서다. 모든 미출력은 실패로 분모에 포함한다.',
 f'완료 세트 {len(required&set(files))}/{len(required)}개.'+(' 미완료 중간 보고서다.'if missing else' 필수 검증 11세트와 무작위·고정 간격 새 시험 17세트가 모두 있다.'),
 'Stage7 비교 목록은 test2 생성 전에 composite pre-registration seal에 고정했다. 기존 Stage D·봉인 target/general의 원래 질량 경로와 cal-only 재보정·hybrid 경로를 같은 장면에 비교한다.','']
 appendix=['속도 지표 전체 부분집합. 각 모델의 픽셀·수송 속도·잡음·안정도별 요약은 저장된 FP32 사례 CSV에서 나온다.',
 '새 모델의 전역 속도 평가는 참 중간 프레임 column으로 예측장을 질량 가중한 벡터를 사용한다. 일반 배출량 계산의 대표 속도는 탐지·가림 후 양의 관측 column으로 가중하며 참 column은 넣지 않는다. 기존 4방법은 원래 대표 벡터를 평가하고 픽셀 지표에만 그 벡터의 균일 확장을 사용한다.','']
 for name in sorted(required&set(files)):
  result=read(files[name]);n=result['N'];role=result['source_role']
  if role=='test':
   claim=read(root/'control/stage4_test_once'/f'{name}.json');done=read(files[name].parent/'TEST_ONCE_COMPLETE.json')
   assert claim['dataset']==name and set(claim['methods'])==set(result['records']) and done['status']=='complete'and done['N']==n
  assert result['FP32']is True and result['selection_eligible']is False and result['calibration_refit']is False
  assert len(result['records'])==31 and set(result['velocity_metrics'])=={'seed7','seed17','seed27','sealed_target','sealed_general','stageD','truth_velocity'}
  seed_sources=seed_sources or result['checkpoint_sources'];assert result['checkpoint_sources']==seed_sources
  report.extend([name+' 세트, '+role+' 역할, '+str(n)+'사례.'])
  for method,record in sorted(result['records'].items()):
   with(files[name].parent/record['prediction_csv']).open(newline='')as f:rows=list(csv.DictReader(f))
   assert len(rows)==n and[int(r['index'])for r in rows]==list(range(n))
   pred=np.asarray([float(r['emission_estimate_kgph'])for r in rows]);truth=np.asarray([float(r['emission_true_kgph'])for r in rows])
   gsd=np.asarray([float(r['gsd_m'])for r in rows]);snr=np.asarray([float(r['snr'])for r in rows])
   masks={'all':np.ones(n,bool),'gsd_ge10':gsd>=10,'snr_ge4':snr>=4,'gsd_ge10_snr_ge4':(gsd>=10)&(snr>=4)}
   for subset,mask in masks.items():
    got=count(pred,truth,mask);stored=record['subsets'][subset];assert all(got[k]==stored[k]for k in('n','reported','success')),(name,method,subset)
   for size,stored in record['per_pixel_size'].items():
    got=count(pred,truth,gsd==float(size));assert all(got[k]==stored[k]for k in('n','reported','success')),(name,method,size)
   for group,stored in [('all',record['subsets']['all']),*record['per_pixel_size'].items()]:
    summary.append({'set':name,'role':role,'method':method,'diagnostic_only':record['diagnostic_only'],'gsd_m':group,
     'n':stored['n'],'reported':stored['reported'],'no_output':stored['n']-stored['reported'],
     **{'within_'+str(k)+'_pct':stored['success'][str(k)]for k in TOLERANCES}})
   label='진단 전용 'if record['diagnostic_only']else''
   report.append(label+method+': 전체 '+text(record['subsets']['all'])+'; 25m '+text(record['per_pixel_size']['25'])+'.')
   recounts.append({'set':name,'method':method,'N':n,'all7_subsets_GSD_match':True})
  for model,groups in sorted(result['velocity_metrics'].items()):
   for group,rec in sorted(groups.items()):
    vsummary.append({'set':name,'role':role,'model':model,'group':group,**rec})
    appendix.append(name+', '+model+', '+group+': '+json.dumps(rec,ensure_ascii=False)+'.')
   for group in('all','gsd_25m'):
    rec=groups[group];pixel=' 전체'if group=='all'else' 25m'
    velocity_label='전역 평가 속도'if model.startswith('seed')else'원래 대표 속도'
    prefix=f"{model}{pixel}: {velocity_label} ±10/20/30% {rec['global_speed_within_10_pct']}/{rec['global_speed_within_20_pct']}/{rec['global_speed_within_30_pct']}건 / {rec['n']}건, 미출력 {rec['no_output']}건."
    prefix+=f" 질량 가중 픽셀 벡터 EPE 평균 {rec['mass_weighted_vector_epe_mps_mean']}, 속력 MAE 평균 {rec['mass_weighted_speed_error_mps_mean']} m/s."
    if not model.startswith('seed'):prefix+=' 기존 대표 속도 벡터의 균일 확장 지표다.'
    report.append(prefix+f" {velocity_label} 벡터 EPE 평균 {rec['global_vector_epe_mps_mean']} m/s, 방향 오차 평균 {rec['direction_error_deg_mean']}도.")
  for path in PATHS:
   values=[result['records']['seed'+str(seed)+'_'+path]['subsets']['all']['success']['20']for seed in(7,17,27)]
   report.append(f"{path}의 세 시드 ±20% 성공 수 범위는 {min(values)}~{max(values)}건 / {n}건이다.")
  report.append('')
 report.extend(['동일한 배치 신경망 출력을 사용한 300사례의 원래 CPU 수치 경로와 GPU 수치 경로는 속도가 같았고 배출량 상대차가 9.3e-16 이하였으며 7허용치 집계가 같았다.',
 '별도의 신경망 전체 배치 비교에서는 일부 개별 배출량 차이가 1e-4를 넘었다. 그 300사례의 7허용치 집계는 6개 기존 비교 방법 모두 같았다. 이를 신경망 전체의 수치 동등성으로 주장하지 않는다.',
 '전체 부분집합은 SUMMARY.csv와 VELOCITY_SUMMARY.csv, 속도 수치 부록에 있다. 사례별 추정값과 속도 지표 CSV는 각 결과 세트 폴더에 있다.'])
 if summary:csvwrite(out/'SUMMARY.csv',summary)
 if vsummary:csvwrite(out/'VELOCITY_SUMMARY.csv',vsummary)
 (out/'REPORT_KO.txt').write_text('\n'.join(report)+'\n',encoding='utf-8')
 (out/'APPENDIX_VELOCITY_GROUPS_KO.txt').write_text('\n'.join(appendix)+'\n',encoding='utf-8')
 write(out/'CSV_RECOUNT_VERIFIED.json',{'passed':True,'records':recounts,'missing_sets':missing,'checkpoint_sources':seed_sources})
 for marker,names in [('VALIDATION_COMPLETE.json',VALIDATION),('TEST_COMPLETE.json',TEST)]:
  if set(names)<=set(files):
   target=root/'stage4'/marker
   if not target.exists():write(target,{'sets':list(names),'N_sets':len(names),'FP32':True,'CSV_recount_verified':True,
    'checkpoint_sources':seed_sources,'test_once_claims_required':marker.startswith('TEST'),'source':str(out.relative_to(root))+'/CSV_RECOUNT_VERIFIED.json'})
 if not missing:
  sys.path.insert(0,str(root/'stage7'))
  from paired_report import create_paired_report
  paired=create_paired_report(root,source)
  assert paired['status']=='complete'and paired['pair_count']==11 and paired['methods']==31
  target=root/'stage4/COMPLETE.json'
  if not target.exists():write(target,{'datasets':28,'emission_methods_per_set':31,'velocity_methods_per_set':7,'all_csv_counts_verified':True,'test2_and_ttest2_once':True,'stage7_fixed_spacing_once':True,'stage7_paired_report_complete':True})
 print(json.dumps({'complete':not missing,'sets':len(required&set(files)),'missing':missing}))
if __name__=='__main__':main()
