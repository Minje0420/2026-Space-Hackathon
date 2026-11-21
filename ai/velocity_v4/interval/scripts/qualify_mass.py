"""One 300-case CPU/GPU numerical check for the small mass paths used in v4."""
from pathlib import Path
import os,sys,time,json,subprocess
os.environ['OMP_NUM_THREADS']='1';os.environ['OPENBLAS_NUM_THREADS']='1'
import numpy as np
import torch
torch.set_num_threads(1)
torch.backends.cuda.matmul.allow_tf32=False
torch.backends.cudnn.allow_tf32=False
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
sys.path[:0]=[str(R/'interval/project/src'),str(R/'interval/scripts')]
import gpu_mass
from plume_wind import v3,gating
cfg=json.loads((R/'interval/project/configs/v2.json').read_text())['emission']
rows=[json.loads(s) for s in (R/'interval/project/data/les/les_val_rb_seq.meta.jsonl').read_text().splitlines()][:300]
with np.load(R/'interval/project/data/les/les_val_rb_seq.npz') as z:frames=z['noisy'][:300]
device='cuda:0';physical=subprocess.check_output(['nvidia-smi','--query-gpu=uuid','--format=csv,noheader'],text=True).splitlines()[1]
jobid='mass_parity300'
def event(name):
 with (R/'control/gpu_jobs.jsonl').open('a') as f:f.write(json.dumps({'event':name,'time_unix':time.time(),'pid':os.getpid(),'stage':'interval','device':physical,'job_id':jobid})+'\n')
event('start');started=time.time()
allout=[]
for offset in range(0,300,12):
 rr=rows[offset:offset+12];ff=frames[offset:offset+12]
 source=np.array([[r['source_row'],r['source_col']] for r in rr]);vel=np.array([np.mean(r['plume_velocity_east_north_mps'],axis=0) for r in rr]);gsd=np.array([r['gsd_m'] for r in rr])
 x=torch.tensor(ff,device=device);src=torch.tensor(source,device=device);vv=torch.tensor(vel,device=device);gg=torch.tensor(gsd,device=device)
 masks=gpu_mass.threshold_masks(x,src,cfg)
 cmasks=np.stack([[v3.threshold_mask(frame,source[i],cfg) for frame in f] for i,f in enumerate(ff)])
 assert np.array_equal(masks.cpu().numpy(),cmasks),'threshold-mask parity'
 # Real-scene probability-shaped maps exercise nontrivial source connectivity.
 prob=torch.sigmoid(gpu_mass.smoothed_signal(x).float()-2)
 params={'threshold':.5,'source_radius_px':6.0,'min_source_connected_pixels':4,'widen_px':4,'feather_sigma_px':3.0}
 gate,det=gpu_mass.build_gate(prob,src,params)
 cg=[gating.build_gate(p,s,params) for p,s in zip(prob.cpu().numpy(),source)]
 assert np.array_equal(det.cpu().numpy(),np.array([g['detected'] for g in cg]))
 gate_delta=np.max(np.abs(gate.cpu().numpy()-np.stack([g['gate'] for g in cg])))
 assert gate_delta<=2e-7,gate_delta
 cpu=[v3.sequence_emissions_both(f,m,s,v[0],v[1],g,cfg)[0] for f,m,s,v,g in zip(ff,cmasks,source,vel,gsd)]
 for est in ['ime','ime_p95','blend']:
  got=gpu_mass.emissions(x,masks,src,vv,gg,cfg,est).cpu().numpy();ref=np.array([d[est] for d in cpu])
  assert np.array_equal(np.isfinite(got),np.isfinite(ref)),est
  valid=np.isfinite(ref)
  maxrel=float(np.max(np.abs(got[valid]-ref[valid])/np.maximum(np.abs(ref[valid]),1e-12))) if valid.any() else 0
  assert maxrel<=1e-4,(est,maxrel)
  truth=np.array([r['emission_mean_kgph'] for r in rr]);a=v3.success_record(got,truth,{'all':np.ones(len(rr),bool)})['all'];b=v3.success_record(ref,truth,{'all':np.ones(len(rr),bool)})['all']
  assert a['success']==b['success'],(est,a,b)
  allout.append({'offset':offset,'n':len(rr),'estimator':est,'relative_max':maxrel,'counts_identical':True,'gate_max_abs':float(gate_delta)})
 torch.cuda.synchronize()
print(json.dumps({'pass':True,'cases':300,'checks':len(allout),'elapsed_s':time.time()-started,'max_relative':max(x['relative_max'] for x in allout)}),flush=True)
(R/'interval/probes/MASS_CPU_GPU_300.json').write_text(json.dumps({'pass':True,'cases':300,'checks':allout,'elapsed_s':time.time()-started},indent=2)+'\n')
event('end')
