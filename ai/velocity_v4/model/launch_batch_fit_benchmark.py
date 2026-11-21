from pathlib import Path
import json
import os
import subprocess
import time
root = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
receipt = root/'model/BATCH_FIT_BENCHMARK_LAUNCH.json'
if receipt.exists(): raise FileExistsError('Batch fitting benchmark already launched')
used = float(subprocess.check_output(['nvidia-smi','--id=1','--query-gpu=memory.used','--format=csv,noheader,nounits'],text=True).strip())/1024
if used > 15: raise RuntimeError('GPU1 no longer matches the admitted initial capacity; inspect before launching')
env = dict(os.environ)
for key in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS'): env[key] = '1'
python = '/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python'
with (root/'model/batch_fit_benchmark.log').open('xb') as log:
    child = subprocess.Popen([python,'-B',str(root/'model/benchmark_batch_fit.py'),'--root',str(root),'--device','cuda:1'],
        env=env,cwd=root,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
record = {'pid':child.pid,'unix':time.time(),'device':1,'initial_other_used_gib':used,
          'owned_cap_gib':75,'total_admission_cap_gib':90,'full_resident_field_padding_gib':4,
          'no_model_or_eval_choice':True,'discarded_training_only_weights':True}
receipt.write_text(json.dumps(record,indent=2)+'\n')
print(json.dumps(record))
