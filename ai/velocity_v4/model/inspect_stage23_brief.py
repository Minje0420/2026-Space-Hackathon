"""Read small own-v4 state JSON and log tails only."""
from pathlib import Path
import json, os, subprocess, time
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
jobs={}
print('UNIX',time.time())
for rel in ['model/STAGES2_3_STATE.json','model/orchestration/JOBS.json']:
    p=R/rel
    if not p.is_file():
        print(rel,'MISSING')
    elif rel.endswith('/JOBS.json'):
        jobs=json.loads(p.read_text())
        print(rel,{name:{key:value.get(key) for key in ['pid','stage','device','status','returncode','started_unix','ended_unix','log']}
                   for name,value in jobs.items()})
    else:
        print(rel,p.read_text())
p=R/'les/PROGRESS.json'
if p.is_file():
    v=json.loads(p.read_text())
    print('LES',{k:v.get(k) for k in ['accepted_counts','accepted_tracers','les_card_hours','total_card_hours','failed_runs']})
for p in (R/'model/orchestration').glob('*.log'):
    if jobs.get(p.stem,{}).get('status')=='complete':
        continue
    if p.stat().st_size:
        with p.open('rb') as f:
            f.seek(max(0,p.stat().st_size-3500))
            tail=f.read().decode(errors='replace')
            print('LOG',p.name,tail if 'Traceback' in tail else '\n'.join(tail.splitlines()[-2:]))
for name in ['cal2','val2','tval2_truth']:
    p=R/'data/evaluation'/name
    if p.exists():
        print('EVAL',name,[(x.name,x.stat().st_size) for x in p.iterdir() if x.suffix=='.json'])
active=R/'model/orchestration/CONTROLLER_ACTIVE.json'
pid=json.loads(active.read_text())['pid'] if active.is_file() else 891112
p=Path('/proc')/str(pid)
print('CONTROLLER_ALIVE',pid,p.exists())
if p.exists():
    status={line.split(':',1)[0]:line.split(':',1)[1].strip() for line in (p/'status').read_text().splitlines() if ':' in line}
    print('CONTROLLER_IDENTITY',{'ppid':status['PPid'],'sid':os.getsid(pid),'stdin':os.readlink(p/'fd/0'),
          'command':(p/'cmdline').read_bytes().replace(b'\0',b' ').decode()})
print('GPU',subprocess.check_output(['nvidia-smi','--query-gpu=index,utilization.gpu,memory.used','--format=csv,noheader'],text=True).strip())
choice=R/'model/DESIGN_CHOICE.json'
if choice.is_file():
    value=json.loads(choice.read_text())
    print('DESIGN_CHOICE',{key:value[key] for key in ['chosen_design','choice_set','choice_uses_emission']})
