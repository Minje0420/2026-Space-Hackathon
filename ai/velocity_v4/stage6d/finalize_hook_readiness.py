"""Publish deployment evidence only; do not discover or open model/test data."""
from pathlib import Path
import json,time,hashlib
V=Path(__file__).resolve().parents[1]
def read(p):return json.loads(p.read_text())
def main():
 receipt=read(V/'stage6d/FUTURE_HOOKS_DEPLOYED.json')
 qualified=read(V/'stage6d/FUTURE_HOOKS_SOFTWARE_QUALIFICATION.json');assert qualified['passed']
 copy=read(V/'stage6d/MASS_PACKAGE_COPY_VERIFIED.json');assert copy['all_files_identical']
 compiled=[]
 for relative in receipt['source_after_sha256']:
  p=V/relative
  if p.suffix=='.py':compile(p.read_bytes(),str(p),'exec');compiled.append(relative)
  elif p.suffix=='.json':read(p)
 compile((V/'stage6d/calibration.py').read_bytes(),str(V/'stage6d/calibration.py'),'exec')
 owner=read(V/'control/final_continuation/OWNER.json');expected=receipt['parent_controller_identity'];assert owner['pid']==expected['pid']
 stat=(Path('/proc')/str(owner['pid'])/'stat').read_text();ticks=stat[stat.rfind(')')+2:].split()[19];assert ticks==expected['start_ticks']
 value={'ready':True,'recorded_unix':time.time(),'status':'Future Stage4 child hooks installed; new-model adaptation not yet executed by this deployment',
   'new_model_calibration_execution':'pending final velocity checkpoint pipeline, not run now',
   'calibration_sets':['cal2','tcal_main_n025..400','tcal_n025..400','les_cal_rb'],'selection_roles':['cal'],
   'velocity_checkpoint_selection_unchanged':True,'new_seed_emission_paths':['mass_v1','mass_v1_recalibrated','mass_hybrid'],
   'old_seed_emission_paths_preserved':['blend_cal','ime_p95_cal','direct_flux'],'stage4_records_per_set':25,'intervalB_records_per_set':9,'intervalB_expected_method_sets':1386,
   'composite_seal_before_first_test_claim':'stage6d/NEW_MODEL_COMPOSITE_SEAL.json','frozen_route_config_per_source':'stage6d/new_models/v4_seed{7,17,27}/FROZEN.json',
   'portable_mass_copy':'stage6d/mass_package','mass_package_aggregate_sha256':copy['aggregate_sha256'],'mass_v1_original_modified':False,
   'before_test_verification':'parent seal + code/source closure + portable package + per-seed frozen config once per process',
   'compiled_modules':compiled,'software_qualification':qualified,'parent_controller_identity_unchanged':expected,'parent_controller_restarted':False,
   'active_LES_or_training_signalled':False,'real_checkpoint_arrays_or_test_arrays_opened_by_deployment':False,
   'stage6d_sources_returned_by_final_packager':True,'deployment_receipt':'stage6d/FUTURE_HOOKS_DEPLOYED.json'}
 (V/'stage6d/HOOK_READINESS.json').write_text(json.dumps(value,indent=2)+'\n');print(json.dumps(value))
if __name__=='__main__':main()
