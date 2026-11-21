from pathlib import Path
import json,os,subprocess,time,sys
import torch
torch.set_num_threads(1)
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
sys.path.insert(0,str(R/'model'))
from emission_paths import direct_flux,observed_bulk_velocity
started=time.time();device='cuda'
physical=subprocess.check_output(['nvidia-smi','--query-gpu=uuid','--format=csv,noheader'],text=True).splitlines()[1]
def event(name):
 with (R/'control/gpu_jobs.jsonl').open('a') as f:f.write(json.dumps({'event':name,'time_unix':time.time(),'pid':os.getpid(),'stage':'eval','device':physical,'job_id':'direct_flux_unit_qualification'})+'\n')
event('start')
try:
 field=torch.zeros(3,2,128,128,device=device,dtype=torch.float64)
 column=torch.zeros(3,128,128,device=device,dtype=torch.float64)
 area=torch.zeros_like(column,dtype=torch.bool)
 # Inference maps are ppm*m, while the analytic fixture specifies kg/m2.
 field[0,0]=2.;column[0,60:65,10:100]=.01/6.784e-7;area[0,60:65,10:100]=True
 field[1,1]=2.;column[1,28:119,60:65]=.01/6.784e-7;area[1,28:119,60:65]=True
 source=torch.tensor([[62.,10.],[118.,62.],[64.,64.]],device=device)
 result=direct_flux(field,column,area,source,torch.full((3,),25.,device=device))
 assert torch.allclose(result[:2],torch.tensor([9000.,9000.],device=device,dtype=torch.float64),atol=1e-8,rtol=1e-12)
 assert torch.isnan(result[2])
 bulk=observed_bulk_velocity(field,column,area)
 assert torch.allclose(bulk[:2],torch.tensor([[2.,0.],[0.,2.]],device=device,dtype=torch.float64))
 (R/'model/qualification').mkdir(exist_ok=True)
 (R/'model/qualification/EMISSION_PATHS.json').write_text(json.dumps({'pass':True,'uniform_east_kgph':float(result[0]),'uniform_north_kgph':float(result[1]),'zero_area_returns_nan':bool(torch.isnan(result[2])),'elapsed_s':time.time()-started,'source':'analytic column=.01kg/m2, width5pixels,gsd25m,velocity2m/s; expected9000kg/h'},indent=2)+'\n')
 print('DIRECT_FLUX_QUALIFICATION_PASS',result.cpu().tolist())
finally:event('end')
