"""Stage5A: partition all77 frozen sets among the measured best three workers."""
import json,os,subprocess,time
from pathlib import Path
r=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4');b=r/'interval'
py='/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python'
assert json.loads((b/'qualification300/SHARED_FIELDS_shared_fields_v1.json').read_text())['passed']
benchmark=json.loads((b/'probes/THROUGHPUT_1_2_3.json').read_text())
assert benchmark['chosen_concurrency_by_compute']==3
names=sorted(p.name for p in(b/'sets').glob('les_dt*')if(p/'FROZEN_HASHES.json').exists())
assert len(names)==77
groups=[[],[],[]];counts=[0,0,0]
for name in sorted(names,key=lambda n:('val_rb_base'in n),reverse=True):
 selected=min(range(3),key=lambda i:counts[i]);groups[selected].append(name);counts[selected]+=587 if'val_rb_base'in name else 291
env=dict(os.environ,CUDA_VISIBLE_DEVICES='1',PYTHONDONTWRITEBYTECODE='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',XDG_CACHE_HOME=str(r/'cache'))
jobs=[]
for index,names in enumerate(groups):
 resource=subprocess.check_output(['nvidia-smi','--query-gpu=index,uuid,utilization.gpu,memory.used','--format=csv,noheader'],text=True)
 main_state=Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/CURRENT_STATE.md').read_text().splitlines()[:5]
 log=(b/'logs'/f'production_gpu1_worker{index}_v1.log').open('xb')
 argv=[py,'-B','-u',str(b/'scripts/gpu_interval.py'),'--root',str(r),'--sets',','.join(names),'--batch-size','8']
 p=subprocess.Popen(argv,env=env,cwd=r,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 log.close();jobs.append({'worker':index,'pid':p.pid,'sets':names,'expected_scene_count':counts[index],
  'started':time.time(),'physical_card':1,'nvidia_before':resource,'main_state_top_before':main_state,'argv':argv})
with(b/'logs/PRODUCTION_LAUNCH_v1.json').open('x')as f:json.dump({'jobs':jobs,'all_sets':77,'method_set_pairs':462,'skip_inherited7':True,'resources':'3processes each1CPUthread; ~3.06GB GPU per process; packing measured1/2/3'},f,indent=2)
print(json.dumps([{'worker':x['worker'],'pid':x['pid'],'sets':len(x['sets']),'scene_count':x['expected_scene_count']}for x in jobs],indent=2))
