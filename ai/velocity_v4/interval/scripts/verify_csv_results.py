"""Re-count stored CSVs with the unchanged original scorer; no inference."""
import argparse,csv,json,sys
from pathlib import Path
import numpy as np

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--root',type=Path,required=True);ap.add_argument('--tag',default='initial_gpu_v1');a=ap.parse_args()
 b=a.root/'interval';sys.path.insert(0,str(b/'project/src'))
 from plume_wind import v3
 checked=[]
 for path in sorted((b/'results').glob('*/*/results.json')):
  payload=json.loads(path.read_text())
  if payload.get('device')!='cuda':continue
  record=payload['records'][0]
  with(path.parent/record['prediction_csv']).open(newline='')as f:rows=list(csv.DictReader(f))
  meta=[json.loads(x)for x in(b/'sets'/payload['split']/'metadata.jsonl').read_text().splitlines()if x.strip()]
  n=len(meta);assert len(rows)==n and[int(x['index'])for x in rows]==list(range(n))
  truth=np.asarray([float(x['emission_true_kgph'])for x in rows]);pred=np.asarray([float(x['emission_estimate_kgph'])for x in rows])
  original=v3.success_record(pred,truth,v3.subset_masks(meta))
  for name,values in original.items():
   assert all(values[k]==record['subsets'][name][k]for k in('n','reported','success')),(path,name)
  for size,stored in record['per_pixel_size'].items():
   mask=np.asarray([float(x['gsd_m'])==float(size)for x in rows]);original=v3.success_record(pred[mask],truth[mask],{'all':np.ones(mask.sum(),bool)})['all']
   assert all(original[k]==stored[k]for k in('n','reported','success')),(path,size)
  checked.append({'method':payload['method'],'set':payload['split'],'N':n})
 output={'scope':'StoredGPUCSVrecountonly; unchangedCPUv3success_record; no model inference','passed':True,'records':checked,'count':len(checked)}
 with(b/'probes'/('CSV_RECOUNT_'+a.tag+'.json')).open('x')as f:json.dump(output,f,indent=2)
 print(json.dumps({'passed':True,'count':len(checked)}))
if __name__=='__main__':main()
