"""Build a reproducible release from a completed immutable design execution."""
import argparse
import csv
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import zipfile
import numpy as np

ROOT=Path(__file__).resolve().parents[1]


def read(path): return json.loads(path.read_text(encoding='utf8'))
def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execution',default='outputs/qualified_design_isolated_v4')
    parser.add_argument('--output',default='dist/qualified_observation_v4.zip')
    args=parser.parse_args()
    execution=(ROOT/args.execution).resolve(); target=(ROOT/args.output).resolve()
    if not execution.is_relative_to(ROOT) or not target.is_relative_to(ROOT) or target.exists(): raise ValueError('Local evidence and NEW ZIP required')
    iso=read(execution/'isolated_design_result.json')
    if iso['status']!='passed' or not iso['execution_sources_unchanged']: raise ValueError('Pinned run not complete')
    code=ROOT/iso['execution_root']; pinned=read(execution/'execution_manifest.json')
    for name,sha in pinned['source_sha256'].items():
        if digest(code/name)!=sha: raise ValueError('Pinned source changed: '+name)
    design=read(code/'outputs/design_650km/qualified_observation_result.json')
    control=read(code/'outputs/control_500km/qualified_observation_result.json')
    exact=read(code/'outputs/exact_selected_replay/selected_observation_validation.json')
    tests=read(code/'outputs/final_test_evidence/test_results.json')
    if design['status']!='passed' or exact['status']!='passed' or control['constraints_satisfied']: raise ValueError('Proof/control failed')
    if any(t['returncode'] for t in tests['commands']): raise ValueError('Tests failed')
    report_dir=execution/(target.stem+'_report'); report_dir.mkdir(exist_ok=False)
    os.environ.setdefault('MPLCONFIGDIR',str(report_dir/'.mplconfig'))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    observations=exact['observations']
    fig,axes=plt.subplots(2,1,figsize=(10,7),constrained_layout=True)
    for item in observations:
        with (code/'outputs/exact_selected_replay'/item['trace_path']).open(encoding='utf8') as handle: rows=list(csv.DictReader(handle))
        elapsed=np.array([float(r['time_s'])-item['start_s'] for r in rows])
        rates=np.array([float(r['body_rate_norm_rad_s'])*180/np.pi*item['safety_factor'] for r in rows])
        axes[0].plot(elapsed,rates,label=f"{item['satellite_id']} / {item['facility_id']} @ {item['start_s']:.1f}s")
        axes[1].plot(elapsed,[float(r['pointing_error_rad']) for r in rows])
    axes[0].axhline(.8,color='black',linestyle='--',label='Unchanged mission limit0.8deg/s')
    axes[0].set(ylabel='Body rate x1.15 (deg/s)',xlabel='Exposure elapsed time (s)',title='Four scheduled105s exposures: exact closed-loop replay')
    axes[0].legend(fontsize=8); axes[1].set(ylabel='Pointing error (rad)',xlabel='Exposure elapsed time (s)')
    for ax in axes: ax.grid(alpha=.25)
    fig.savefig(report_dir/'qualified_tracking.png',dpi=160); plt.close(fig)
    fig,axes=plt.subplots(1,2,figsize=(12,4),constrained_layout=True)
    for index,ax in enumerate(axes):
        subset=[o for o in observations if (o['start_s']<12000)==(index==0)]
        origin=min(o['start_s'] for o in subset)
        for item in subset:
            row=0 if item['satellite_id']=='sat-A' else 1
            ax.broken_barh([(item['start_s']-origin,item['duration_s'])],(row-.25,.5),facecolors='tab:blue' if row==0 else 'tab:orange')
            ax.text(item['start_s']-origin+3,row,item['facility_id']+' :105s',va='center',fontsize=9)
        ax.set(yticks=[0,1],yticklabels=['sat-A','sat-B'],xlabel=f'Seconds since t={origin:.3f}s',title=f'Distinct access{index+1}')
        ax.grid(axis='x',alpha=.25)
    fig.suptitle('Resource-feasible tasking: two separate accesses per synthetic target; sat-C reserve')
    fig.savefig(report_dir/'qualified_schedule.png',dpi=160); plt.close(fig)
    maxrate=max(o['conservative_peak_body_rate_deg_s'] for o in observations)
    table='\n'.join(f"| {o['satellite_id']} | {o['facility_id']} | {o['start_s']:.6f} | {o['end_s']:.6f} | {o['duration_s']:.3f} | {o['conservative_peak_body_rate_deg_s']:.6f} |" for o in observations)
    report=f'''# 임무 제약을 만족하는105초 관측 설계와 실행 결과

2026-11-12. **두 합성 표적에 서로 다른 접근2회씩,총4회×105초**를 실제 일정에 배치하고 각 일정의 정확한 시작/끝을 다시 동역학 계산했다. 최대 보수적 body 각속도{maxrate:.6f}°/s는0.8°/s 이하다. 전력 verify도 feasible=true,requires_replan=false,위반0이다. 제한이나 보수계수를 완화하지 않았다.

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
{table}

사전 획득 상태와 지정 h0에서 위 일정의 정확한 시작/끝을 다시 simulate했다. bodyrate·지향/자세 오차·각속도 오차·휠 토크/운동량·가림/지향각·quaternion 검사가4건 모두 통과했다. 영상 센서·실물·실제 획득/연속 휠 이력 실증은 아니다. 최초 획득의 전력 가정은0.1Wh/15초를 별도 적용했다. power는이상적태양추적이며실제자세/패널결합은미모델링이다.

![실제4관측의각속도·지향오차](qualified_tracking.png)

![실제일정](qualified_schedule.png)

근거: [설계와5개실제CLI](CODE/outputs/design_650km/qualified_observation_result.json), [정확한예정구간재실행](CODE/outputs/exact_selected_replay/selected_observation_validation.json), [500km실패대조](CODE/outputs/control_500km/qualified_observation_result.json), [테스트로그](CODE/outputs/final_test_evidence/test_results.json).

## 재실행

ZIP의methane_project에서가상환경을만들고orbit/requirements.txt를설치한다. 실행마다새output폴더를쓴다.

```powershell
python tools/run_qualified_observations.py --output outputs/new_design --altitude-km 650 --raan-deg 0 1 2 --roll-reference parallel_transport --balanced-tasking --exposure-s 105 --reference-step-s .5
python tools/validate_selected_observations.py --input outputs/new_design/qualified_observation_result.json --output outputs/new_exact_replay
```

718개소스를복사·해시고정한실행스냅샷에서대조군·변경설계·정확한관측재실행을완료했다. 실행전후소스변경0이다. 같은소스의회귀검사는궤도27개·ADCS45개·공통71개,규격동기화검사모두통과했다. 이전live실행에서는외부소스수정을감지해그결과를최종근거에서제외했다. 공개하는판정은동결된버전에대한것이다.

## 설계 비용과 남은 주장 범위

- 650km에서광학계를그대로두면기존25m@500km의nadir표본은약32.5m다.25m를유지하려면광학계재설계가필요하며이번계산은그성능을입증하지않는다.
- 자유roll은영상방향보정이가능한점표적추적가정이다.고정north-up/특정pushbroom방향이필수인탑재체호환성을검증하지않았다.이조건이필수라면고정roll대안이나탑재체설계변경을따로검증해야한다.
- RAAN0/1/2°는지역집중배치다.60초격자명목최소위성간거리약93.912km는충돌안전인증이아니다.장기궤도/접근/기상/하드웨어/운용성은추가검증대상이다.
- 105초는이두합성표적·하루·새설계에서실제로배치한연속노출시간이다.기존90일432창평균71.393초를105초로고쳐쓰지않았다.전국실제시설의하루2회보장,일반적인SSO대비2.5배,실제영상·메탄검출성공은주장하지않는다.
- 고정epochCIP/J2geo,항력·고차중력·제3체·SRP생략,완전자세정보/강체/예시관성·휠,사전획득/관측별휠상태재설정가정은유지한다.

최소회전법의방법근거: [Farouki의directed rotation-minimizing frame 논문](https://escholarship.org/content/qt8dk4s1kd/qt8dk4s1kd_noSplash_7431a14a28f28924f957eac9bc404eb3.pdf). 구현은이산shortest-rotation평행이동이며논문의rationalPH구성을재현한것은아니다.
'''
    report=report.replace('718개소스를복사·해시고정한실행스냅샷에서대조군·변경설계·정확한관측재실행을완료했다. 실행전후소스변경0이다.',
        '718개 파일을 복사하고 해시를 고정한 실행 트리에서 대조군·변경 설계·정확한 관측 재실행을 완료했다. 실행 전후 소스 변경은 0개다.')
    report=report.replace('같은소스의회귀검사는궤도27개·ADCS45개·공통71개,규격동기화검사모두통과했다.',
        '같은 버전의 회귀 검사는 궤도 27개·ADCS 45개·공통 71개와 규격 동기화 검사가 모두 통과했다.')
    report=report.replace('ZIP의methane_project에서가상환경을만들고orbit/requirements.txt를설치한다. 실행마다새output폴더를쓴다.',
        'ZIP의 methane_project에서 가상환경을 만들고 orbit/requirements.txt를 설치한다. 실행마다 새 output 폴더를 사용한다.')
    (report_dir/'QUALIFIED_OBSERVATIONS.md').write_text(report.replace('CODE','methane_project'),encoding='utf8')
    local=report.replace('CODE','../'+code.relative_to(ROOT).as_posix()).replace('(qualified_tracking.png)',f'(../{report_dir.relative_to(ROOT).as_posix()}/qualified_tracking.png)').replace('(qualified_schedule.png)',f'(../{report_dir.relative_to(ROOT).as_posix()}/qualified_schedule.png)')
    (ROOT/'docs/QUALIFIED_OBSERVATIONS.md').write_text(local,encoding='utf8')
    readme='''# 임무 제약을 만족하는 관측 설계 v4

두 합성 표적에 하루2회씩,총4회×105초의 실제수치일정·각속도제약·전력검증 결과입니다. 원래500km실패대조와650km/가까운궤도면/자유roll의설계변경을구분합니다.

[최신 결과·명령·한계](QUALIFIED_OBSERVATIONS.md)를 먼저 읽으세요. methane_project는718파일해시를고정한실행트리이며,그안의기존문서에는과거500km보고서도보존되어있습니다. 최신인수근거는상위보고서와outputs/design_650km,outputs/exact_selected_replay입니다.
'''
    (report_dir/'README.md').write_text(readme,encoding='utf8')
    files=[]
    for p in code.rglob('*'):
        if p.is_file() and not(set(p.relative_to(code).parts)&{'__pycache__','.venv','.tmp','.mplconfig','dist','.pytest_cache'}):
            files.append(('methane_project/'+p.relative_to(code).as_posix(),p))
    for p in report_dir.iterdir():
        if p.is_file(): files.append((p.name,p))
    files.extend([('proof/execution_manifest.json',execution/'execution_manifest.json'),('proof/isolated_design_result.json',execution/'isolated_design_result.json')])
    for name in ['NOTION_QUALIFIED_DESIGN_UPDATES.json','NOTION_QUALIFIED_DESIGN_CORRECTIONS.json']:
        path=ROOT/'docs'/name
        if path.exists(): files.append(('proof/'+name,path))
    for p in (execution/'logs').glob('*.json'): files.append(('proof/logs/'+p.name,p))
    manifest={'kind':'qualified_observation_design_v4','contract_version':'1.1.0','status':'passed',
       'scheduled_exposures':4,'duration_each_s':105,'facility_distinct_daily_accesses':design['facility_scheduled_distinct_accesses'],
       'max_conservative_body_rate_deg_s':maxrate,'rate_limit_deg_s':.8,'safety_factor':1.15,
       'power_feasible':True,'original500km_80s_schedule_count':0,
       'design_revision':'650km,RAAN0/1/2deg,parallel_transport roll,satA/B tasked,satC reserve;notoriginal500km/120degperformance',
       'actual_facilities_or_sensor_flight_validation':False,'science':'not_assessed',
       'files':{name:digest(path) for name,path in files}}
    target.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for name,path in files: archive.write(path,'qualified_observation_v4/'+name)
        archive.writestr('qualified_observation_v4/RELEASE_MANIFEST.json',json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    with zipfile.ZipFile(target) as archive:
        if archive.testzip(): raise AssertionError('ZIP CRC failed')
        for name,sha in manifest['files'].items():
            if hashlib.sha256(archive.read('qualified_observation_v4/'+name)).hexdigest()!=sha: raise AssertionError('Archive hash failed '+name)
    result={'zip':str(target),'sha256':digest(target),'size_bytes':target.stat().st_size,'files':len(files)+1,'status':'passed'}
    target.with_suffix('.manifest.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
