"""Synthetic CPU property: a positive9-pixel plume is retained on one draw."""
from pathlib import Path
from types import SimpleNamespace
import copy
import json
import os
import sys
os.environ['OMP_NUM_THREADS']='1'
os.environ['OPENBLAS_NUM_THREADS']='1'
root=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
sys.path.insert(0,str(root/'data'))
import numpy as np
import torch
import gpu_synthesis as g
torch.set_num_threads(1)
fields=torch.zeros(3,3,32,32)
fields[0,:,16,16]=1e-4
fields[1]=fields[0]
source={'run_id':'synthetic_thin_fixture','role':'val','dx_m':2.5,'dt_out_s':2.,'emission_kgps':.05,
        'source_x_m':41.25,'source_y_m':41.25,'bulk_east_mps':1.,'bulk_north_mps':0.,'frames':3}
row={'run_id':source['run_id'],'role':'val','les_role':'val','gsd_m':2.5,'wind_toward_deg':90.,
     'source_row':64.,'source_col':64.,'les_output_index':[0,1,2],'frame_times_s':[0.,2.,4.],
     'dt1_s':2.,'dt2_s':2.,'emission_kgph':180.,'noise_sigma_ppm_m':25.}
draws=[0]
original=g.sample_descriptors
def one_draw(*args,**kwargs):
    draws[0]+=1
    return[copy.deepcopy(row)]
g.sample_descriptors=one_draw
sampler=g.OnTheFlySampler.__new__(g.OnTheFlySampler)
sampler.root=root;sampler.device=torch.device('cpu');sampler.role='val'
sampler.catalog=SimpleNamespace(rows=[source])
sampler.fields=SimpleNamespace(get=lambda _:(fields,fields.numel()*4))
sampler.backgrounds=SimpleNamespace(tensor=torch.randn(1,128,128),records=[{'role':'val','index':0}])
sampler.rng=np.random.default_rng(71);sampler.generator=torch.Generator().manual_seed(71)
sampler.statistical_fraction=0.;sampler.step=0;sampler.source_order=[0]
try: result=sampler.batch(1,training=False)
finally:g.sample_descriptors=original
pixels=int(result['valid'].sum())
assert 0<pixels<30 and draws[0]==1
assert result['metadata'][0]['weak_thin_plumes_retained'] is True
record={'status':'PASS','synthetic_only':True,'device':'cpu','real_source_or_evaluation_read':False,
        'truth_valid_pixels':pixels,'declared_geometry_draws':draws[0],
        'positive_thin_plume_retained_without_redraw':True,'no_plume_size_or_SNR_eligibility_filter':True}
with(root/'model/qualification/WEAK_THIN_SINGLE_DRAW_PROPERTY.json').open('x')as f:
    json.dump(record,f,indent=2);f.write('\n')
print(json.dumps(record))
