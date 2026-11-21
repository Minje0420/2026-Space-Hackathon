"""Small mocked cal/field and composite-binding check; no model/test data."""
from pathlib import Path
import json,sys,tempfile,hashlib,shutil

R=Path(__file__).resolve().parent
V=R.parent
sys.path.insert(0,str(R))
from common import start,end,write
import runtime

def binding_fixture():
 with tempfile.TemporaryDirectory(prefix='composite_fixture_',dir=R) as temporary:
  root=Path(temporary)/'20261116_plume_wind_velocity_v4';root.mkdir()
  records={}
  for seed in (7,17,27):
   record={'seed':seed,'sha256':hashlib.sha256(str(seed).encode()).hexdigest(),'bytes':17,'optimizer_steps':24000}
   records[f'model/final/seed{seed}/best.pt']=record
   folder=root/'stage6d/new_models'/f'v4_seed{seed}';folder.mkdir(parents=True)
   config=folder/'CONFIG.json';config.write_text(json.dumps({'source_tag':f'v4_seed{seed}','mock':True}))
   (folder/'FROZEN.json').write_text(json.dumps({'checkpoint':record,'selection_roles':['cal'],'mass_package_aggregate_sha256':runtime.PACKAGE_SHA,'files':{'CONFIG.json':{'sha256':hashlib.sha256(config.read_bytes()).hexdigest(),'bytes':config.stat().st_size}}}))
  for relative in ('stage6d/runtime.py','stage6d/calibration.py','model/evaluate_stage4.py','model/evaluate_interval_partB.py'):
   p=root/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('# mock source\n')
  seal={'checkpoint_records':records};parent=root/'control/SEALED_FINAL.json';parent.parent.mkdir();parent.write_text(json.dumps(seal))
  package=root/'stage6d/mass_package';package.mkdir()
  for p in (V/'stage6d/mass_package').iterdir():
   if p.is_file():shutil.copyfile(p,package/p.name)
  composite=runtime.bind_composite_seal(root,parent,seal)
  assert composite['sealed'] and composite['parent_checkpoint_records']==records
  runtime._VERIFIED_COMPOSITES.clear()
  assert runtime.bind_composite_seal(root,parent,seal)==composite
  component=root/'stage6d/runtime.py';original=component.read_bytes();component.write_bytes(original+b'# changed\n');runtime._VERIFIED_COMPOSITES.clear()
  try:runtime.bind_composite_seal(root,parent,seal)
  except RuntimeError:pass
  else:raise AssertionError('Changed sealed source accepted')
  component.write_bytes(original)
  f=root/'stage6d/new_models/v4_seed7/FROZEN.json';bad=json.loads(f.read_text());bad['checkpoint']={**bad['checkpoint'],'sha256':'0'*64};f.write_text(json.dumps(bad))
  try:runtime.bind_composite_seal(root,parent,seal)
  except RuntimeError:pass
  else:raise AssertionError('Changed frozen model binding accepted')
 return {'passed':True,'before_claim_seal_created':True,'unchanged_reuse':True,'changed_model_binding_rejected':True,'changed_sealed_source_rejected':True,'real_test_data_opened':False}

def main():
 job='stage6d_future_hooks_software_smoke';start(job)
 try:
  field=runtime.mock_calibration_smoke(V)
  binding=binding_fixture()
  sys.path[:0]=[str(V/'model'),str(V/'interval/scripts')]
  import evaluate_stage4,report_interval_partB
  assert len(evaluate_stage4.PATHS)==6 and len(evaluate_stage4.ORIGINAL_PATHS)==3
  names={'seed'+str(seed)+'_'+p for seed in (7,17,27) for p in evaluate_stage4.PATHS}|set(evaluate_stage4.COMPARISONS)|{'true_field_'+p for p in evaluate_stage4.ORIGINAL_PATHS}
  assert len(names)==25 and len(report_interval_partB.METHODS)==9
  record={'passed':True,'cal_field_smoke':field,'composite_binding_fixture':binding,'stage4_method_count':25,'intervalB_method_count':9,'actual_velocity_checkpoints_loaded':False,'reporting_data_opened':False,'test_data_opened':False}
  write(R/'FUTURE_HOOKS_SOFTWARE_QUALIFICATION.json',record);print(json.dumps(record))
 finally:end(job)
if __name__=='__main__':main()
