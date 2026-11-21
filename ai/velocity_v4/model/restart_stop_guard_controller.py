"""One owned idle-controller restart to install the central budget stop guard."""
from pathlib import Path
import json
import os
import signal
import subprocess
import time

root = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
receipt = root / 'model/STAGES2_3_RESTART_STOP_GUARD.json'
if receipt.exists():
    raise FileExistsError('Budget-guard controller restart already recorded')
launch = json.loads((root / 'model/STAGES2_3_LAUNCH.json').read_text())
pid = launch['pid']
command = Path('/proc') / str(pid) / 'cmdline'
argv = command.read_bytes().replace(b'\0', b' ').decode()
expected = str(root / 'model/orchestrate_stages2_3.py')
if expected not in argv or str(root) not in argv:
    raise RuntimeError('PID identity does not name this owned v4 controller')
jobs = json.loads((root / 'model/orchestration/JOBS.json').read_text())
if any(j['status'] == 'running' for j in jobs.values()):
    raise RuntimeError('Controller is not idle; preserve its live children and do not restart')
os.kill(pid, signal.SIGTERM)
for _ in range(50):
    stat = Path('/proc') / str(pid) / 'stat'
    if not stat.exists() or stat.read_text().split(') ', 1)[1].startswith('Z '):
        break
    time.sleep(.1)
else:
    raise RuntimeError('Owned idle controller did not terminate')
python = '/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python'
env = dict(os.environ)
for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
    env[key] = '1'
with (root / 'model/orchestration_controller_stop_guard.log').open('xb') as log:
    new = subprocess.Popen([python, '-B', expected, '--root', str(root)], cwd=root, env=env,
                          stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
record = {'original_own_idle_controller_pid': pid, 'original_argv_verified': argv,
          'original_live_children': 0, 'new_pid': new.pid, 'unix': time.time(),
          'reason': 'Install STOP_GPU entry/admission checks before any Stage2/3 GPU job',
          'main_processes_signalled': False}
receipt.write_text(json.dumps(record, indent=2)+'\n')
print(json.dumps(record))
