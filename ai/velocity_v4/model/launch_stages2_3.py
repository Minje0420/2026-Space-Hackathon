from pathlib import Path
import json
import os
import subprocess
import time

root = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
receipt = root / 'model/STAGES2_3_LAUNCH.json'
if receipt.exists():
    raise FileExistsError('Stages2/3 already launched; inspect live state rather than duplicate')
env = dict(os.environ)
for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
    env[key] = '1'
python = '/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python'
with (root / 'model/orchestration_controller.log').open('xb') as log:
    process = subprocess.Popen([python, '-B', str(root / 'model/orchestrate_stages2_3.py'), '--root', str(root)],
        env=env, cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
data = {'pid': process.pid, 'started_unix': time.time(), 'purpose': 'sole rollingStage2/3controller',
        'model_choice': 'newcal2velocityonly', 'final_seeds': [7, 17, 27], 'final_steps_each': 20000,
        'test_neural_inference_allowed': False}
with receipt.open('x') as f:
    json.dump(data, f, indent=2)
    f.write('\n')
print(json.dumps(data))
