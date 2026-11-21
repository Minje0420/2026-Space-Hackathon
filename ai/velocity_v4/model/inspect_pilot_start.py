"""Read metadata and own process handles; do not open model/array payloads."""
from pathlib import Path
import json, os
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
pool=json.loads((R/'model/PILOT_SOURCE_POOL.json').read_text())
print('POOL',{key:pool[key] for key in ['schema','role','origin','flow_run_ids','source_run_ids','created_unix','selection_outcomes_observed']})
configs=[]
for design,pid in [('middle_anchor',2110468),('forward_pairs',2110471)]:
    p=R/'model/pilots'/design/'CONFIG.json'
    c=json.loads(p.read_text())
    print('CONFIG',design,{'arguments':c['arguments'],'train_source_run_ids':c['train_source_run_ids'],
          'new_train_flow_runs':c['new_train_flow_runs'],'calibration_set':c['calibration_set'],
          'training_images_cached_npz':c['training_images_cached_npz'],'loss_validity':c['loss_validity']})
    assert c['train_source_run_ids']==pool['source_run_ids']
    configs.append(c)
    proc=Path('/proc')/str(pid)
    if proc.exists():
        status={line.split(':',1)[0]:line.split(':',1)[1].strip() for line in (proc/'status').read_text().splitlines() if ':' in line}
        print('PROCESS',{'design':design,'pid':pid,'ppid':status['PPid'],'sid':os.getsid(pid),'stdin':os.readlink(proc/'fd/0'),
              'command':(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode()})
    else: print('PROCESS',pid,'EXITED; inspect terminal receipt')
assert configs[0]['train_source_run_ids']==configs[1]['train_source_run_ids']
print('COMMON_POOL_EXACT_ORDER_CONFIRMED')
