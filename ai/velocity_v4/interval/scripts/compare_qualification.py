"""One 300-case parity decision, seven inclusive counts and NaN pattern exact."""
import argparse,json
from pathlib import Path
import numpy as np

def read(p):return json.loads(Path(p).read_text())
def main():
 p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--tag',default='qualify300_v1');a=p.parse_args()
 base=a.root/'interval';gpu=read(base/'qualification300'/('GPU_'+a.tag+'.json'));name=gpu['set']
 rows=[json.loads(x)for x in(base/'sets'/name/'metadata.jsonl').read_text().splitlines()if x.strip()][:300]
 assert gpu['count']==len(rows)==300
 truth=np.asarray([r['emission_mean_kgph']for r in rows]);results={}
 for method,values in gpu['predictions'].items():
  ref=read(base/'qualification300'/('CPU_'+method+'.json'));assert ref['set']==name and ref['count']==300
  expected=np.asarray([np.nan if x is None else x for x in ref['predictions']],np.float64)
  actual=np.asarray([np.nan if x is None else x for x in values],np.float64)
  finite=np.isfinite(actual)&np.isfinite(expected);pattern=bool(np.array_equal(np.isfinite(actual),np.isfinite(expected)))
  differences=np.abs(actual[finite]-expected[finite])/np.maximum(np.abs(expected[finite]),1e-12)
  cpu_rel=np.abs(expected-truth)/truth;gpu_rel=np.abs(actual-truth)/truth
  counts_cpu={str(k):int((cpu_rel<=k/100).sum())for k in(10,15,20,25,30,40,50)}
  counts_gpu={str(k):int((gpu_rel<=k/100).sum())for k in(10,15,20,25,30,40,50)}
  relative_ok=bool((differences<=1e-4).all());counts_ok=counts_cpu==counts_gpu
  bad=np.flatnonzero(finite)[differences>1e-4].tolist()
  results[method]={'n':300,'finite_pattern_equal':pattern,'within_relative_1e4':relative_ok,
   'max_relative_difference':float(differences.max(initial=0)),'identical_all7_counts':counts_ok,
   'reference_counts':counts_cpu,'gpu_counts':counts_gpu,'indices_over_relative_1e4':bad,
   'passed':pattern and relative_ok and counts_ok}
 payload={'schema':'plume_wind_v4_interval_300case_parity_v1','set':name,'N':300,
  'reference':'unmodified CPU numerical confidence/mass/scorer with frozen FP32 networks on CUDA',
  'candidate':'batched FP32 neural inference and float64 GPU numerical paths','methods':results,
  'passed':all(r['passed']for r in results.values()),'scope':'qualification only, no training/calibration/selection'}
 out=base/'qualification300'/('COMPARISON_'+a.tag+'.json')
 with out.open('x')as f:json.dump(payload,f,indent=2,allow_nan=False)
 print(json.dumps(payload,indent=2))
if __name__=='__main__':main()
