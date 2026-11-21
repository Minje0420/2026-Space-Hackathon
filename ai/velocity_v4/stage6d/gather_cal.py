from common import *
import argparse,importlib.util
from gpu_interval import BatchEngine
METHODS=('stageD','sealed_target','sealed_general')

@torch.no_grad()
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--shard',type=int,default=0);ap.add_argument('--shards',type=int,default=1);a=ap.parse_args();job=f'stage6d_cal_shard{a.shard}_{os.getpid()}';start(job)
 try:
  spec=importlib.util.spec_from_file_location('readonly_mass_package',MASS/'package/mass.py');mass=importlib.util.module_from_spec(spec);spec.loader.exec_module(mass)
  assert read(MASS/'package/FROZEN_HASHES.json')['aggregate_sha256']=='2abd86fe1000cfaaad9f909a8e6c300bcef98d7ed4e2c8a4141b06b60ac005ab'
  engine=BatchEngine(V,methods=METHODS);began=time.time();expected=[]
  ds=descriptors()
  for j,d in enumerate(ds):
   if j%a.shards!=a.shard:continue
   dest=R/'cache'/d['name'];expected.append(d['name'])
   if (dest/'COMPLETE.json').exists():continue
   rr=rows(d['metadata']);assert all(r.get('les_role',r.get('role'))=='cal' for r in rr)
   arrays={k:np.load(p,mmap_mode='r') for k,p in d['arrays'].items() if k in ('clean','noisy','noise_unit')};out={m:{k:[] for k in ('new','old','noise_hat','gsd','truth')} for m in METHODS}
   for begin in range(0,len(rr),4):
    guard();rs=rr[begin:begin+4];sl=slice(begin,begin+len(rs));x=gpu(arrays['clean'][sl])+d['sigma']*gpu(arrays['noise_unit'][sl]) if 'sigma' in d else gpu(arrays['noisy'][sl])
    t=torch.tensor([r['frame_times_s'] for r in rs],device='cuda');g=torch.tensor([r['gsd_m'] for r in rs],device='cuda');src=torch.tensor([[r['source_row'],r['source_col']] for r in rs],device='cuda');truth=torch.tensor([r['emission_mean_kgph'] for r in rs],device='cuda')
    pred=engine.predict(x,rs)
    for m,v in pred.items():
     result=mass.estimate_emission(x,t,g,src,v['velocity'],return_diagnostics=True)
     data={'new':result['emission_kgph'],'old':v['predictions'],'noise_hat':result['noise_hat_ppm_m'],'gsd':g,'truth':truth}
     for k,xv in data.items():out[m][k].append(xv)
    print(json.dumps({'phase':'cal_predictions','shard':a.shard,'set':d['name'],'done':begin+len(rs),'n':len(rr),'elapsed_s':time.time()-began}),flush=True)
   dest.mkdir(parents=True,exist_ok=True)
   for m,values in out.items():np.savez(dest/(m+'.npz'),**{k:torch.cat(v).cpu().numpy() for k,v in values.items()})
   write(dest/'COMPLETE.json',{'name':d['name'],'role':'cal','n':len(rr),'methods':METHODS,'estimated_noise_only_in_path':True,'raw_package_unchanged':True,'elapsed_s':time.time()-began})
  write(R/'logs'/f'CAL_SHARD{a.shard}_COMPLETE.json',{'sets':expected,'elapsed_s':time.time()-began})
 finally:end(job)
if __name__=='__main__':main()
