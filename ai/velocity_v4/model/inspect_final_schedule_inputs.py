from pathlib import Path
import json, os
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
for rel in ['control/FINAL_PLAN.json','model/orchestration/JOBS.json','model/STAGES2_3_STATE.json','model/FINAL_TRAINING_SCHEDULE.json','model/orchestration/CONTROLLER_ACTIVE.json']:
    p=R/rel
    print('FILE',rel,p.read_text() if p.is_file() else 'MISSING')
p=Path('/proc/891112')
print('TARGET',p.exists())
if p.exists():
    print('CMD', (p/'cmdline').read_bytes().replace(b'\0',b' ').decode())
    print('SID',os.getsid(891112),'STDIN',os.readlink(p/'fd/0'))
    for x in Path('/proc').iterdir():
        if not x.name.isdigit(): continue
        try:
            status=(x/'status').read_text()
            vals={s.split(':',1)[0]:s.split(':',1)[1].strip() for s in status.splitlines() if ':' in s}
            if vals.get('PPid')=='891112':
                print('CHILD',x.name,(x/'cmdline').read_bytes().replace(b'\0',b' ').decode())
        except (FileNotFoundError,PermissionError): pass
