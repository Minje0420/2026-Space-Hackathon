from pathlib import Path
import json
import os
import subprocess
import time
root = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
receipt = root/'model/PIPELINE_BENCHMARK_LAUNCH.json'
if receipt.exists(): raise FileExistsError('Actual train-pipeline benchmark already launched')
env = dict(os.environ)
for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'): env[key] = '1'
python = '/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python'
with (root/'model/pipeline_benchmark.log').open('xb') as log:
    child = subprocess.Popen([python, '-B', str(root/'model/benchmark_training_pipeline.py'), '--root', str(root), '--device', 'cuda:0'],
        env=env, cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
record = {'pid': child.pid, 'unix': time.time(), 'device': 0, 'waits_for': 'first accepted new train-role source',
          'card_reserved_gib': 65, 'model_choice': False, 'weights_discarded': True}
receipt.write_text(json.dumps(record, indent=2)+'\n')
print(json.dumps(record))
