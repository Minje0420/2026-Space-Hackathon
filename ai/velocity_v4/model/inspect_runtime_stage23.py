"""Read-only diagnostic for own v4 Stage 2/3 orchestration."""
from pathlib import Path
import json, os, subprocess

R = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
for rel in ['control/PROGRESS.json', 'les/PROGRESS.json', 'model/orchestration/STAGE3_GUARDS_DEPLOYED.json', 'model/orchestration/PROGRESS.json', 'model/CAL2_SELECTION_RULE.json']:
    p = R / rel
    print('\nFILE', rel)
    if p.exists():
        s = p.read_text()
        print(s[:16000])
    else:
        print('MISSING')
print('\nOWN JOBS')
for p in Path('/proc').iterdir():
    if not p.name.isdigit():
        continue
    try:
        args = (p/'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
        if str(R) not in args:
            continue
        status = (p/'status').read_text()
        fields = {x.split(':',1)[0]: x.split(':',1)[1].strip() for x in status.splitlines() if ':' in x}
        print(json.dumps({'pid':p.name,'ppid':fields.get('PPid'),'state':fields.get('State'),'sid':os.getsid(int(p.name)),'stdin':os.readlink(p/'fd/0'),'args':args}))
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        pass
print('\nGPU')
print(subprocess.check_output(['nvidia-smi','--query-gpu=index,utilization.gpu,memory.used,memory.total','--format=csv,noheader'],text=True))
print('\nSTAGE23 ARTIFACTS')
for sub in ['model/orchestration','model/logs','data/eval_new','data/frozen']:
    d = R/sub
    if d.exists():
        for p in sorted(d.iterdir(), key=lambda p:p.stat().st_mtime, reverse=True)[:20]:
            st=p.stat()
            print(sub, p.name, st.st_size, st.st_mtime)
