import json,time
from pathlib import Path
R=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def counts(s):return f"{s['success']['20']}/{s['n']}건"+'; 7허용오차 '+','.join(str(s['success'][str(t)]) for t in (10,15,20,25,30,40,50))
def main():
 docs=[read(p) for p in (R/'results').glob('*/results.json')];docs.sort(key=lambda d:(0 if d['name']=='les_val_rb' or d['name'].startswith('les_tval') else 1 if d['name'].endswith('i20') else 2,d['name']))
 lines=['Stage6d 속도 소스별 질량 재보정·경로 선택 결과','','보정·선택은 cal2, tcal_main, tcal, les_cal_rb만 사용했다. 관측에서 추정한 잡음과 픽셀 크기를 사용하며 보고용 자료와 시험 자료로 선택하지 않았다. 기존 질량 경로의 보정은 고정하고 새 패키지 출력에 속도 소스별 잔여 배율을 적합했다. 같은 실제 배경·잡음 모델을 가정한 시뮬레이션이며 시차·정합 오차와 실제 위성 성능을 포함하지 않는다.','','cal 자료 family를 동일 가중치로, 각 target family의 다섯 잡음 수준도 동일 가중치로 취급했다. 새 배율은 추정 잡음의 로그 절점 사이에서 부드럽게 보간한다. 픽셀 크기·추정 잡음 구간별 기존/새 경로 선택은 오차20% 성공을 우선하고 동점이면 기존 경로를 남긴다. main tcal은 보관149개 triplet의 재사용이라는 한계가 있다.','','이미 완료된 mass_v1 보고용 속도·기존/새 질량 출력 CSV를 읽기 전용으로 재사용했다. 잡음은 각 추정 속도의 방향을 사용해 지도에서 다시 추정했다. frozen mass_v1 패키지는 수정하지 않았다.','']
 for d in docs:
  lines+=[d['name']+' — 보고용, 선택 금지','']
  for m in ('stageD','sealed_target','sealed_general'):
   lines+=[m]
   for label in ('old','new_original','new_recalibrated','selected'):
    s=d['methods'][m+'_'+label];lines+=[f"- {label}, 전체: {counts(s['all'])}. 25m: {counts(s['per_pixel_size']['25'])}."]
   lines+=['']
 storage=R/'storage/INITIAL_CLEANUP.json'
 if storage.exists():
  receipt=read(storage);lines+=['저장소 정리 결과',json.dumps({k:receipt[k] for k in ('removed_bytes','removed_files','free_before_bytes','free_after_bytes')},ensure_ascii=False),'기존17개 run의 마지막3D spin-up 상태는 이전 finalizer가 이미 삭제해 복구 불가다. 향후에는 마지막 완전 묶음을 보존하고3GB 미만 신규 LES를 차단한다. 기존80GiB 검사도 유지한다.','']
 lines+=['새 속도 모델의 보정·경로 선택은 해당 모델 checkpoint가 준비된 뒤 동일 cal-only 절차로 별도 동결한다. 세부 source별 설정과 cal 성적은 calibration/ 아래 파일을 읽는다.']
 (R/'REPORT_KO.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
 selected=[d for d in docs if d['name'] in ('les_val_rb','les_tval_rb_n100','les_tval_rb_n200')]
 head=['## Stage6d 재보정 — '+time.strftime('%Y-%m-%d %H:%M:%S KST'),'','보고용 '+str(len(docs))+'세트 완료. cal-only 속도 소스별 재보정과 기존/새 경로 선택을 동결했다. 상세: stage6d/REPORT_KO.md 및 stage6d/calibration/.','']
 for d in selected:
  head+=[d['name']]
  for m in ('stageD','sealed_target','sealed_general'):
   old=d['methods'][m+'_old'];new=d['methods'][m+'_new_recalibrated'];route=d['methods'][m+'_selected']
   head+=[f"- {m}, 20% 이내 전체 기존 {old['all']['success']['20']}/{d['n']} → 새 재보정 {new['all']['success']['20']}/{d['n']} → 선택 {route['all']['success']['20']}/{d['n']}; 25m 기존 {old['per_pixel_size']['25']['success']['20']} → 새 재보정 {new['per_pixel_size']['25']['success']['20']} → 선택 {route['per_pixel_size']['25']['success']['20']}/{route['per_pixel_size']['25']['n']}건."]
  head+=['']
 head+=['모든 숫자는 시뮬레이션이며 시험/보호 자료와 본 과제·mass_v1 폴더를 수정하지 않았다.','','---','']
 own='\n'.join(head);(R/'CURRENT_STATE.md').write_text(own,encoding='utf-8')
 p=R.parent/'CURRENT_STATE.md';p.write_text(own+p.read_text(encoding='utf-8-sig'),encoding='utf-8')
 print(json.dumps({'reported_sets':len(docs),'status':str(R/'CURRENT_STATE.md')},ensure_ascii=False))
if __name__=='__main__':main()
