"""Synthetic field-model API check: hidden truth cannot change emissions."""
import json,sys
from pathlib import Path
from types import SimpleNamespace
import torch
root=Path(sys.argv[1]).resolve();sys.path[:0]=[str(root/'model'),str(root/'interval/scripts')]
import gpu_mass
from evaluate_stage4 import evaluate_batch,bulk_comparison_metrics

class FakeModel(torch.nn.Module):
 def forward(self,maps,dt,gsd):
  out=torch.zeros(len(maps),2,128,128,device=maps.device)
  out[:,0]=2.+torch.arange(128,device=maps.device)[None,None,:]/16.
  return out

class FakeEngine:
 mass=gpu_mass
 ecfg={'mask_sigma':2.,'mask_smooth_px':1.5,'near_source_px':6.,'band_start_px':3.}
 gate_params={'threshold':.5,'source_radius_px':6.,'min_source_connected_pixels':4,'widen_px':4,'feather_sigma_px':3.}
 caps={'sealed_target':(None,{'scalar_factor':.7856113166809677}),
       'sealed_general':(None,{'scalar_factor':.8290084705838434})}
 def detector(self,frames):return(frames>0).float()
 def denoise(self,frames,role,support=None):return frames.clone()if support is None else frames.masked_fill(~support[:,None],0)

torch.set_num_threads(1);model=FakeModel();engine=FakeEngine();n=3
frames=torch.zeros(n,3,128,128);frames[:,:,60:68,25:100]=100.
column=frames[:,1].clone();field=model(frames,torch.ones(n,2),torch.full((n,),25.))
bulk=(field*column[:,None]).sum((-2,-1))/column.sum((-2,-1))[:,None]
batch={'noisy':frames,'dt_s':torch.full((n,2),20.),'gsd_m':torch.full((n,),25.),'column':column,
 'valid':column>0,'velocity':field.clone(),'global_velocity':bulk}
rows=[{'source_row':64.,'source_col':24.,'gsd_m':25.}for _ in range(n)]
first=evaluate_batch(model,engine,batch,rows)
changed=dict(batch);changed['column']=column*torch.linspace(.1,4.,128)[None,None,:]
changed['velocity']=-field;changed['global_velocity']=-bulk
second=evaluate_batch(model,engine,changed,rows)
assert set(first['emissions'])=={'blend_cal','ime_p95_cal','direct_flux'}
for key,value in first['emissions'].items():
 assert torch.isfinite(value).all()and torch.equal(value,second['emissions'][key]),key
assert torch.equal(first['field'],second['field'])
assert bool((first['velocity_metrics']['mass_weighted_vector_epe_mps']<1e-6).all())
assert bool((second['velocity_metrics']['mass_weighted_vector_epe_mps']>1).all())
old=bulk_comparison_metrics(bulk,batch)
assert torch.isfinite(old['mass_weighted_vector_epe_mps']).all()
assert bool((old['global_vector_epe_mps']<1e-6).all())
result={'passed':True,'N':n,'paths':list(first['emissions']),'hidden_truth_change_leaves_predictions_exactly_equal':True,
 'truth_metrics_change':True,'uniform_bulk_extension_metrics_finite':True,
 'scope':'Synthetic nonuniform field and geometric observations only; no realarrays/checkpoints/modelselection'}
with(root/'model/FAKE_STAGE4_API_PARITY.json').open('x')as f:json.dump(result,f,indent=2)
print(json.dumps(result,indent=2))
