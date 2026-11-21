from common import *
import csv,importlib.util
from calibration import apply_rule
METHODS=('stageD','sealed_target','sealed_general')

@torch.no_grad()
def main():
 job=f'stage6d_reporting_{os.getpid()}';start(job)
 try:
  spec=importlib.util.spec_from_file_location('readonly_mass_package',MASS/'package/mass.py');mass=importlib.util.module_from_spec(spec);spec.loader.exec_module(mass)
  configs={m:read(R/'calibration'/(m+'.json')) for m in METHODS};started=time.time()
  sets=sorted((MASS/'combination').glob('*/results.json'));sets.sort(key=lambda p:(0 if p.parent.name in ('les_val_rb','les_tval_rb_n100','les_tval_rb_n200') else 1 if p.parent.name.endswith('i20') else 2,p.parent.name))
  for f in sets:
   d=read(f);assert d['role']=='val';name=d['name'];dest=R/'results'/name
   if (dest/'results.json').exists():continue
   if name.startswith('les_dt'):
    folder=V/'interval/sets'/name;metadata=rows(folder/'metadata.jsonl');array=folder/'noisy.npy'
   else:
    ds=read(V/'data/evaluation'/name/'DATASET.json');assert ds['role']=='val';metadata=rows(V/ds['metadata']);array=V/ds['arrays']['noisy']
   with f.with_name('predictions.csv').open() as stream:cached=list(csv.DictReader(stream))
   assert len(metadata)==len(cached)==d['n'];noisy=np.load(array,mmap_mode='r');out={};noise_by_source={};routes={}
   for begin in range(0,len(metadata),32):
    guard();rs=metadata[begin:begin+32];cc=cached[begin:begin+len(rs)];x=gpu(noisy[begin:begin+len(rs)]);t=torch.tensor([r['frame_times_s'] for r in rs],device='cuda');g=torch.tensor([r['gsd_m'] for r in rs],device='cuda');src=torch.tensor([[r['source_row'],r['source_col']] for r in rs],device='cuda')
    for m in METHODS:
     vel=torch.tensor([[float(c[m+'_east']),float(c[m+'_north'])] for c in cc],device='cuda',dtype=torch.float64)
     _,diag=mass.candidates(x,t,g,src,vel,only_names=[]);new=torch.tensor([float(c['mass_'+m]) for c in cc],device='cuda',dtype=torch.float64);old=torch.tensor([float(c['baseline_'+m]) for c in cc],device='cuda',dtype=torch.float64)
     result=apply_rule(new,old,diag['noise_hat_ppm_m'],g,configs[m],return_diagnostics=True)
     for label,value in [('old',old),('new_original',new),('new_recalibrated',result['new_recalibrated']),('selected',result['predictions'])]:out.setdefault(m+'_'+label,[]).append(value)
     routes.setdefault(m,[]).append(result['selected_new']);noise_by_source.setdefault(m,[]).append(diag['noise_hat_ppm_m'])
   pred={k:torch.cat(v) for k,v in out.items()};truth=torch.tensor([r['emission_mean_kgph'] for r in metadata],device='cuda');g=torch.tensor([r['gsd_m'] for r in metadata],device='cuda')
   dest.mkdir(parents=True,exist_ok=True);values={k:v.cpu().tolist() for k,v in pred.items()};chosen={m:torch.cat(v).cpu().tolist() for m,v in routes.items()};nh={m:torch.cat(v).cpu().tolist() for m,v in noise_by_source.items()}
   with (dest/'predictions.csv').open('w',newline='') as stream:
    writer=csv.writer(stream);writer.writerow(['index','gsd_m','emission_true_kgph',*values,*[m+'_select_new' for m in METHODS],*[m+'_noise_hat' for m in METHODS]])
    for i,r in enumerate(metadata):writer.writerow([i,r['gsd_m'],r['emission_mean_kgph'],*[values[k][i] for k in values],*[int(chosen[m][i]) for m in METHODS],*[nh[m][i] for m in METHODS]])
   write(dest/'results.json',{'name':name,'role':'val','n':len(metadata),'methods':{k:summary(p,truth,g) for k,p in pred.items()},'selected_new_counts':{m:sum(chosen[m]) for m in METHODS},'calibration_refit_on_reporting':False,'legacy_velocity_cache_reused_readonly':str(f.parent),'noise_estimate':'recomputed separately per predicted velocity source from observations only'})
   print(json.dumps({'reporting_done':name,'sets_done':len(list((R/'results').glob('*/results.json'))),'sets_total':len(sets),'elapsed_s':time.time()-started}),flush=True)
  write(R/'REPORTING_COMPLETE.json',{'sets':len(sets),'elapsed_s':time.time()-started,'no_test_reads':True})
 finally:end(job)
if __name__=='__main__':main()
