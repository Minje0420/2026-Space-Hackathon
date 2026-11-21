"""Synthetic metadata-only integration check: test guards precede all np.load."""
import json,sys
from pathlib import Path
from unittest.mock import patch
import evaluate_stage4 as e

def main():
 root=Path(sys.argv[1]).resolve();fixture=root/'model/smoke_stage4_guards/20261116_plume_wind_velocity_v4'
 folder=fixture/'data/evaluation/test2';folder.mkdir(parents=True,exist_ok=False)
 (folder/'DATASET.json').write_text(json.dumps({'name':'test2','role':'test','samples':600,'source_origin':'v4','frozen':True,'test_only':True,'arrays':{},'metadata':'synthetic_not_present.jsonl'}))
 args=['evaluate_stage4','--root',str(fixture),'--datasets','data/evaluation/test2','--checkpoints','a.pt,b.pt,c.pt','--device','cuda']
 results=[]
 def guarded(test_args):
  with patch.object(e.np,'load',side_effect=AssertionError('ARRAY_OPENED_BEFORE_GUARD')),patch.object(sys,'argv',test_args),patch('gpu_interval.initialize'):
   try:e.main()
   except RuntimeError as exc:return str(exc)
   raise AssertionError('Synthetic new test payload was admitted')
 # Own fixture has no model/interval module dirs; import helper from actual root.
 sys.path.insert(0,str(root/'interval/scripts'));import gpu_interval
 results.append({'case':'missing_seal','blocked':guarded(args)})
 control=fixture/'control';control.mkdir()
 seal=control/'SEALED_FINAL.json';seal.write_text(json.dumps({'sealed':True,'test_once':True,'checkpoints':['a.pt','b.pt','DIFFERENT.pt']}))
 results.append({'case':'foreign_checkpoint_list','blocked':guarded(args+['--sealed-final','control/SEALED_FINAL.json'])})
 seal.write_text(json.dumps({'sealed':True,'test_once':True,'checkpoints':['a.pt','b.pt','c.pt'],'allowed_test_sets':list(e.TEST),'backend':{'FP32':False}}))
 results.append({'case':'unfrozen_backend','blocked':guarded(args+['--sealed-final','control/SEALED_FINAL.json'])})
 output={'passed':True,'tests':results,'scope':'Synthetic metadata only; np.load replaced by failure sentinel; no trainedweights or realtest payload opened'}
 with(root/'model/FAKE_STAGE4_GUARDS.json').open('x')as f:json.dump(output,f,indent=2)
 print(json.dumps(output,indent=2))
if __name__=='__main__':main()
