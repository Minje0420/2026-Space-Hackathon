"""Artificial CPU data-flow/artifact fixtures, never model accuracy results."""
import copy,json
from pathlib import Path
from types import SimpleNamespace
import sys
import numpy as np
import pytest
PROJECT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(PROJECT/'src'),str(PROJECT/'scripts')]
import les_pipeline as runner
from plume_wind.input_pipeline import PlumeInputPipeline

def profile(method='lk'):
 return {'tag':'toy_fixture','specification':{'flow':{'method':method},'mass_denoisers':{'dn':'unused'},
  'regressors':{'rg':'unused'},'sectional':True},'diagnostic_only':False}

def test_full_combination_keys_keep_global_and_all_six_sectional_estimators():
 keys=runner.method_keys(profile())
 assert len(keys)==len(set(keys)) and all(len(key.split('|'))==7 for key in keys)
 for name in ('sec_slab','sec_slab_cons','sec_smooth','sec_smooth_cons','stripe','stripe_cons'):
  assert any(key.endswith('|'+name) for key in keys)
 assert any('|none|' in key for key in keys) and any('|dn|' in key for key in keys)
 assert any(key.endswith('|learned:rg') for key in keys)

def test_stripe_only_profile_never_invents_pixel_flow_methods():
 keys=runner.method_keys(profile('none'))
 assert len(keys)==4
 assert all('|sec|shape|' in key and key.split('|')[-1].startswith('stripe') for key in keys)

def test_bypass_retains_original_threshold_and_unmasked_regression_key_semantics():
 p=profile();p['specification']['mode']='bypass'
 keys=runner.method_keys(p)
 assert 'toy_fixture|median|strict|none|thresh|fb0|ime' in keys
 assert 'toy_fixture|wmedian|strict|none|-|fb0|learned:rg' in keys
 assert all('|detected|' not in key for key in keys)

def test_signature_preserves_oracle_lineage_and_separate_scalar_entry():
 key=runner.method_keys(profile())[0];raw=runner.method_signature(key,'a'*64,True)
 entry={'factor':1.25,'raw_method_sha256':runner.digest_json(raw)}
 corrected=runner.calibrated_signature(key+'_cal',raw,entry)
 assert raw['diagnostic_only'] and corrected['diagnostic_only']
 assert corrected['raw_method']==raw and corrected['calibration_split']=='les_cal_rb'
 assert corrected['calibration_entry_sha256']==runner.digest_json(entry)

def test_final_signature_binds_complete_ordered_input_not_just_split_name():
 binding={'protocol_uid':'toy','split':'les_test_rb','split_fingerprint':'A'}
 first=runner.final_signature('k',binding,'m','c')
 second=runner.final_signature('k',{**binding,'split_fingerprint':'B'},'m','c')
 assert runner.digest_json(first)!=runner.digest_json(second)
 assert first['family']=='les_pipeline_emission'

def toy_state(tmp_path,monkeypatch):
 project=tmp_path/'project';project.mkdir()
 # Ordinary source bytes copied only for hash inventory, never executed.
 v3path=project/'src/plume_wind/v3.py';v3path.parent.mkdir(parents=True);v3path.write_bytes((PROJECT/'src/plume_wind/v3.py').read_bytes())
 specpath=project/'toy_spec.json';specpath.write_text('{"test_only":true}')
 observed=PlumeInputPipeline(mode='bypass',project=PROJECT)
 frames=np.zeros((2,3,32,32),dtype=np.float32);frames[:,:,13:19,5:27]=100
 meta=[{'index':i,'source_row':16.,'source_col':5.,'gsd_m':5.,'frame_times_s':[0.,10.,20.],
  'emission_mean_kgph':100.,'snr':8.} for i in range(2)]
 class Split:
  name='les_val_rb';clean=frames;noisy=frames;truth=np.asarray([100.,100.]);held={}
  binding={'protocol_uid':'artificial_fixture','split':'les_val_rb','role':'val','samples':2,'split_fingerprint':'artificial'}
  def __init__(self,*args):self.meta=meta;self.subsets=runner.physics.subset_masks(meta)
  def __len__(self):return 2
  def noisy_frames(self,index):return self.noisy[index]
  def verify_held(self):pass
 p=profile();p.update(protocol_uid='artificial_fixture',spec=runner.reference(specpath,project),input_pipeline=observed.profile,
  models={},source_files={'src/plume_wind/v3.py':runner.record(v3path)},specification={'mode':'bypass','flow':{'method':'lk'},'sectional':False})
 state={'project':project,'profile':p,'profile_sha256':runner.digest_json(p),'pipeline':observed,'held':{},'spec_path':specpath,
  'providers':{'device':'cpu','flow_denoiser':None,'mass_denoisers':{'none':None},'regressors':{},'sectional':False,
    'velocity':lambda *a:({'median|strict':[2.,0.]},None)},
  'emission_config':{'near_source_px':6.,'band_start_px':3.,'fallback_half_width_px':8.,'mask_sigma':2.,'mask_smooth_px':1.5}}
 monkeypatch.setattr(runner,'ROOT',project);monkeypatch.setattr(runner.runtime,'FrozenSplit',Split)
 monkeypatch.setattr(runner,'construct',lambda *args:state)
 return project,state,Split()

def test_wave_artifacts_reproduce_whole_population_scores_and_refuse_modified_csv(tmp_path,monkeypatch):
 project,state,split=toy_state(tmp_path,monkeypatch)
 key=runner.method_keys(state['profile'])[0]
 out=project/'outputs/les/results/artificial_fixture'
 args=SimpleNamespace(spec=str(state['spec_path']),split='les_val_rb',device='cpu',fit=False,final=False,
  only=key,output_dir=str(out),operation_id=None,stage='C',mask_stage='M4')
 runner.execute(args)
 items=runner.validate_wave(out,split,project)
 assert len(items)==1 and items[0]['record']['subsets']['all']['n']==2
 assert items[0]['method']['pipeline_profile_sha256']==state['profile_sha256']
 manifest=runner.runtime.read_json(out/'run_manifest.json')
 csvpath=out/items[0]['record']['prediction_csv'];csvpath.write_text(csvpath.read_text()+'\n')
 with pytest.raises(ValueError,match='member changed'):runner.validate_wave(out,split,project)

def test_final_preflight_never_accepts_oracle_model_lineage(tmp_path):
 project=tmp_path/'project';project.mkdir()
 value=profile();value['diagnostic_only']=True
 path=project/'profile.json';runner.new_json(path,{'profile':value,'profile_sha256':runner.digest_json(value)})
 descriptor={'family':runner.FAMILY,'key':'unused','profile':runner.reference(path,project),'pipeline_profile_sha256':runner.digest_json(value)}
 with pytest.raises(ValueError,match='oracle training'):
  runner.resolve_final_method(descriptor,project)
