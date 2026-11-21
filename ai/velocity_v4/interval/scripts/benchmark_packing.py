"""Measure 1/2/3 concurrent frozen interval jobs on physical card1."""
import json,os,subprocess,time
from pathlib import Path
r=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4');b=r/'interval'
py='/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python'
proof=b/'qualification300/SHARED_FIELDS_shared_fields_v1.json'
deadline=time.monotonic()+300
while not proof.exists():
 if time.monotonic()>deadline:raise RuntimeError('Shared-fields parity not ready; preserve benchmark unlaunched')
 time.sleep(2)
assert json.loads(proof.read_text())['passed'],'Numerical port must pass before packing benchmark'
env=dict(os.environ,CUDA_VISIBLE_DEVICES='1',PYTHONDONTWRITEBYTECODE='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
results=[]
for concurrency in(1,2,3):
 jobs=[];started=time.monotonic()
 for index in range(concurrency):
  tag=f'packing{concurrency}_job{index}_v1';log=(b/'logs'/(tag+'.log')).open('xb')
  p=subprocess.Popen([py,'-B','-u',str(b/'scripts/gpu_interval.py'),'--root',str(r),'--probe','128','--batch-size','8','--tag',tag],env=env,cwd=r,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
  log.close();jobs.append((p,tag))
 while any(p.poll()is None for p,_ in jobs):time.sleep(.5)
 wall=time.monotonic()-started
 assert all(p.returncode==0 for p,_ in jobs),'Preserve failed packing jobs'
 probes=[json.loads((b/'probes'/('GPU_'+tag+'.json')).read_text())for _,tag in jobs]
 row={'concurrent_jobs':concurrency,'sequences_per_job':128,'batch_size':8,'method_count':6,
  'wall_seconds_including_model_load':wall,'max_compute_seconds':max(x['elapsed_seconds']for x in probes),
  'sequences_per_second_wall':128*concurrency/wall,
  'method_cases_per_second_wall':128*concurrency*6/wall,
  'method_cases_per_second_compute':128*concurrency*6/max(x['elapsed_seconds']for x in probes),
  'max_process_peak_memory_bytes':max(x['peak_memory_allocated_bytes']for x in probes),
  'pids':[p.pid for p,_ in jobs]}
 results.append(row)
 print(json.dumps(row),flush=True)
output={'card':1,'measurements':results,'chosen_concurrency_by_compute':max(results,key=lambda x:x['method_cases_per_second_compute'])['concurrent_jobs'],
 'scope':'Runtime throughput only; all methods/scientific weights/scalars fixed; physical-card lifetime events in unified ledger'}
with(b/'probes/THROUGHPUT_1_2_3.json').open('x')as f:json.dump(output,f,indent=2)
