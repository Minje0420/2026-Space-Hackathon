from pathlib import Path
import json
import os
import subprocess
import time

root = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
receipt = root / 'model/throughput_launch.json'
if receipt.exists():
    raise FileExistsError('Benchmark launch already exists; inspect rather than duplicate')
python = '/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python'
env = dict(os.environ)
for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
    env[key] = '1'
with (root / 'model/throughput_benchmark.log').open('xb') as log:
    process = subprocess.Popen([python, '-B', str(root / 'model/benchmark_throughput.py'), '--root', str(root), '--device', 'cuda:0'],
                               env=env, cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
data = {'pid': process.pid, 'started_unix': time.time(), 'device': 0, 'synthetic_only': True,
        'benchmark': 'batch4/8/16,updates4/6/12,packing1/2/3; no scientific model choice'}
receipt.write_text(json.dumps(data, indent=2)+'\n')
print(json.dumps(data))
