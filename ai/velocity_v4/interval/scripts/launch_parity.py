"""One explicit batch smoke and six original numerical CPU references."""
import json, os, subprocess, time
from pathlib import Path
r=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
py='/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les/.venv/bin/python'
script=r/'interval/scripts/gpu_interval.py'
env=dict(os.environ,CUDA_VISIBLE_DEVICES='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',PYTHONDONTWRITEBYTECODE='1',XDG_CACHE_HOME=str(r/'cache'))
(r/'interval/logs').mkdir(exist_ok=True,parents=True)
jobs=[]
commands=[('smoke_v1',['--methods','sealed_target,sealed_general,stageD,e05,lk,truth_velocity','--probe','3','--batch-size','1','--tag','smoke_v1'])]
commands += [('reference300_'+m,['--cpu-reference','--reference-device','cuda','--method',m,'--count','300']) for m in ['sealed_target','sealed_general','stageD','e05','lk','truth_velocity']]
for name,args in commands:
 log=(r/'interval/logs'/(name+'.log')).open('xb')
 p=subprocess.Popen([py,'-B','-u',str(script),'--root',str(r),*args],cwd=r,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
 log.close();jobs.append({'job':name,'pid':p.pid,'started':time.time(),'argv':p.args})
(r/'interval/probes/LAUNCH_PARITY_v1.json').write_text(json.dumps(jobs,indent=2))
print(json.dumps(jobs,indent=2))
