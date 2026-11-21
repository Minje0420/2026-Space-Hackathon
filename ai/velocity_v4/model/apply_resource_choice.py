"""Record measured batch/packing choice; restart only the idle owned controller."""
from pathlib import Path
import json
import os
import signal
import subprocess
import time

root = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
receipt = root/'model/STAGES2_3_RESTART_RESOURCE_CHOICE.json'
if receipt.exists(): raise FileExistsError('Measured resource choice already installed')
benchmark = json.loads((root/'model/batch_fit_benchmark/COMPLETE.json').read_text())
passing = [r for r in benchmark['records'] if r['status'] == 'PASS']
best = max(passing, key=lambda r: r['aggregate_sequences_per_second'])
if (best['batch_size'],best['packing']) != (16,3):
    raise RuntimeError('Measured recommendation changed; do not silently apply stale settings')
by = {(r['batch_size'],r['packing']):r for r in passing}
forecast8 = {f'b{b}_p{p}':r['owned_reserved_peak_sum_gib']+4.8*p for (b,p),r in by.items()}
decision = {'batch_size':16,'packing_per_card_max':3,'resident_field_limit_gib':8,
    'per_job_reservation_gib':24,'owned_cap_gib':75,'total_admission_cap_gib':90,
    'measured_best_sequences_per_second':best['aggregate_sequences_per_second'],
    'b24p3_sequences_per_second':by[(24,3)]['aggregate_sequences_per_second'],
    'b32p2_sequences_per_second':by[(32,2)]['aggregate_sequences_per_second'],
    'full8GiB_bank_plus_context_forecasts_gib':forecast8,
    'reason':'B16 is the largest tested batch fitting three25GiB slots with full8GiB field banks. B24x3 exceeds75GiB in that worst case; B32x2 fits but is22.6percent slower aggregate. B32x3 rejected by forecast, never OOM-probed.',
    'cal2_model_choice_used':False,'benchmark_weights_discarded':True,'final_seeds':[7,17,27],'final_steps_each':20000}
choice_path = root/'model/TRAINING_RESOURCE_CHOICE.json'
with choice_path.open('x') as f: json.dump(decision,f,indent=2);f.write('\n')
old_record = json.loads((root/'model/STAGES2_3_RESTART_STOP_GUARD.json').read_text())
pid = old_record['new_pid']
argv = (Path('/proc')/str(pid)/'cmdline').read_bytes().replace(b'\0',b' ').decode()
expected = str(root/'model/orchestrate_stages2_3.py')
if expected not in argv or str(root) not in argv: raise RuntimeError('PID is not the owned v4 controller')
jobs = json.loads((root/'model/orchestration/JOBS.json').read_text())
if any(j['status'] == 'running' for j in jobs.values()): raise RuntimeError('Owned GPU children live; preserve them, do not restart')
os.kill(pid,signal.SIGTERM)
for _ in range(50):
    stat = Path('/proc')/str(pid)/'stat'
    if not stat.exists() or stat.read_text().split(') ',1)[1].startswith('Z '): break
    time.sleep(.1)
else: raise RuntimeError('Owned idle controller did not terminate')
env = dict(os.environ)
for key in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS'): env[key]='1'
python='/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python'
args=[python,'-B',expected,'--root',str(root),'--batch-size','16','--training-field-gib','8',
      '--train-reserve-gib','24','--max-train-jobs-per-card','3']
with (root/'model/orchestration_controller_resource_choice.log').open('xb') as log:
    new=subprocess.Popen(args,cwd=root,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
record={'old_own_idle_pid':pid,'old_argv_verified':argv,'old_live_children':0,'new_pid':new.pid,'unix':time.time(),
        'resource_choice':'model/TRAINING_RESOURCE_CHOICE.json','scientific_model_choice':False,
        'LES_or_main_processes_signalled':False}
receipt.write_text(json.dumps(record,indent=2)+'\n')
print(json.dumps(record))
