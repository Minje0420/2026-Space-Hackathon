import os,sys,json,time,hashlib,subprocess,shutil
from pathlib import Path
os.environ.update(OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',PYTHONDONTWRITEBYTECODE='1');sys.dont_write_bytecode=True
R=Path(__file__).resolve().parent
V=R.parent
MASS=V.parent/'20261116_plume_wind_mass_v1'
sys.path[:0]=[str(V/'data'),str(V/'interval/scripts'),str(V/'interval/project/src')]
import numpy as np
import torch
torch.set_num_threads(1);torch.set_num_interop_threads(1)
torch.backends.cuda.matmul.allow_tf32=False;torch.backends.cudnn.allow_tf32=False
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def rows(p):return [json.loads(s) for s in Path(p).read_text(encoding='utf-8-sig').splitlines() if s.strip()]
def write(p,d):
 p=Path(p);assert p.resolve().is_relative_to(R);p.parent.mkdir(parents=True,exist_ok=True);q=p.with_suffix(p.suffix+'.pending');q.write_text(json.dumps(d,indent=2,ensure_ascii=False,allow_nan=False)+'\n');q.replace(p)
def gpu(x):return torch.as_tensor(np.array(x,copy=True),device='cuda')
def guard():
 if (V/'control/STOP_GPU').exists():raise RuntimeError('v4 whole GPU budget stop')
 if shutil.disk_usage('/').free<3*10**9:raise RuntimeError('User absolute3GBdisk floor reached')
def start(job):
 guard();s=subprocess.check_output(['nvidia-smi','--query-gpu=index,memory.free','--format=csv,noheader,nounits'],text=True);physical=int(os.environ.get('CUDA_VISIBLE_DEVICES','0').split(',')[0]);free=float(s.splitlines()[physical].split(',')[1])*1024**2
 if free<40*10**9:raise RuntimeError('Less than40GBfree on selected card')
 torch.cuda.set_per_process_memory_fraction(20*10**9/torch.cuda.get_device_properties(0).total_memory)
 from gpu_interval import job_event
 job_event(V,'start',job,stage='stage6d',device='cuda:0');write(R/'logs'/f'{job}_admission.json',{'time':time.time(),'pid':os.getpid(),'free_bytes':free,'visible_card':physical})
def end(job):
 from gpu_interval import job_event
 job_event(V,'end',job,stage='stage6d',device='cuda:0')
def descriptors():
 out=[]
 for folder in ('tcal_main','tcal'):
  d=read(MASS/'data'/folder/'DATASET.json');assert d['role']=='cal'
  for sigma in (25,50,100,200,400):out.append({**d,'name':folder+f'_n{sigma:03d}','sigma':sigma})
 d=read(MASS/'data/les_cal_rb/DATASET.json');assert d['role']=='cal';out.append(d)
 d=read(V/'data/evaluation/cal2/DATASET.json');assert d['role']=='cal';d['arrays']={k:str(V/p) for k,p in d['arrays'].items()};d['metadata']=str(V/d['metadata']);out.append(d)
 return out
def summary(pred,truth,gsd):
 def part(mask):
  rel=(pred[mask].double()-truth[mask].double()).abs()/truth[mask].double();return {'n':int(mask.sum()),'reported':int(torch.isfinite(rel).sum()),'success':{str(k):int((rel<=k/100).sum()) for k in (10,15,20,25,30,40,50)}}
 return {'all':part(torch.ones_like(truth,dtype=torch.bool)),'per_pixel_size':{f'{g:g}':part(gsd==g) for g in (2.5,5.,10.,25.,32.5)}}
