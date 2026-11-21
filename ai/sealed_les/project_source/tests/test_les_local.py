"""Artificial cached-field/sectional protocol fixtures; no real LES/model runs."""
import copy
import json
from pathlib import Path
import shutil
import sys
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import les_local as local
import les_grid as grid
import les_report as report
import les_runtime as runtime
import v3_local as legacy

def cached_fixture(k=2):
    native = np.zeros((3,128,128),dtype=np.float32)
    meta = {'source_row': 7, 'source_col': 5, 'gsd_m': 5.0, 'frame_times_s': [0.0,10.0,20.0]}
    arrays = {'frames':np.zeros((3,128//k,128//k),dtype=np.float32)}
    for a in range(2):
        arrays[f'forward_{a}']=np.zeros((2,128//k,128//k),dtype=np.float32)
        arrays[f'backward_{a}']=np.zeros((2,128//k,128//k),dtype=np.float32)
    row={'bin_factor':k,'native_gsd_m':5.0,'effective_gsd_m':5.0*k,'frame_times_s':[0.0,10.0,20.0],
         'native_crop_shape':[128//k*k]*2,'source_rc_transform':'(native_source_rc + 0.5)/bin_factor - 0.5'}
    return native,meta,arrays,row

def test_mass_grid_uses_actual_cache_effective_gsd_and_pixel_center_source_transform():
    native,meta,arrays,row=cached_fixture()
    frames,source,gsd,times=local.aligned_inputs(native,meta,arrays,row)
    assert frames.shape==(3,64,64) and source==(3.25,2.25) and gsd==10.0 and times==[0.,10.,20.]
    np.testing.assert_array_equal(frames,local.physics.bin_frames(native,2))

@pytest.mark.parametrize('mutation',['gsd','times','crop','transform','flow_shape','texture_shape','source_outside'])
def test_actual_cache_geometry_mismatch_is_rejected(mutation):
    native,meta,arrays,row=cached_fixture()
    if mutation=='gsd':row['effective_gsd_m']=5.0
    if mutation=='times':row['frame_times_s']=[0.,9.,20.]
    if mutation=='crop':row['native_crop_shape']=[126,128]
    if mutation=='transform':row['source_rc_transform']='source/k'
    if mutation=='flow_shape':arrays['forward_0']=np.zeros((2,32,32),dtype=np.float32)
    if mutation=='texture_shape':arrays['texture_forward_0']=np.ones((32,32))
    if mutation=='source_outside':meta['source_col']=200
    with pytest.raises(ValueError):local.aligned_inputs(native,meta,arrays,row)

def test_nonfinite_predicted_pixels_are_retained_for_existing_reliability_rules_not_truth_replaced():
    native,meta,arrays,row=cached_fixture()
    arrays['forward_0'][:,0,0]=np.nan
    _,_,_,_=local.aligned_inputs(native,meta,arrays,row)
    assert np.isnan(arrays['forward_0'][:,0,0]).all()

def test_original_six_methods_and_two_pair_positive_mean_use_the_actual_arrays(monkeypatch):
    native,meta,arrays,row=cached_fixture(1)
    seen=[]
    monkeypatch.setattr(local.physics,'pair_flow_vector',lambda *_:(1.,0.,12))
    monkeypatch.setattr(local.localflux,'reliable_mask',lambda *_:np.ones((128,128),dtype=bool))
    monkeypatch.setattr(local.physics,'threshold_mask',lambda *_:np.ones((128,128),dtype=bool))
    def pair(*args,**kwargs):
        seen.append(kwargs)
        return {name:100.0 if len(seen)%2 else 300.0 for name in local.localflux.LOCAL_ESTIMATORS}
    monkeypatch.setattr(local.localflux,'pair_emissions',pair)
    index,values=local.case_estimates((0,'flow',{'none':native},(7,5),5.,[0.,10.,20.],{},arrays))
    assert index==0 and len(values)==len(local.LEVELS)*6 and set(values.values())=={200.0}
    assert seen[0]['flow_px'] is arrays['forward_0'] and seen[1]['flow_px'] is arrays['forward_1']
    assert all(item['fallback_speed']==.5 for item in seen)

def test_tag_none_only_stripe_pair_calls_and_never_asks_for_flow(monkeypatch):
    monkeypatch.setattr(local.physics,'pair_flow_vector',lambda *_:pytest.fail('stripe-only requested optical flow'))
    monkeypatch.setattr(local.physics,'threshold_mask',lambda *_:np.ones((8,8),dtype=bool))
    monkeypatch.setattr(local.localflux,'plume_axis',lambda *_:(1.,0.))
    calls=[]
    def pair(*args,**kwargs):
        calls.append(kwargs)
        return {name:100. for name in local.localflux.LOCAL_ESTIMATORS}
    monkeypatch.setattr(local.localflux,'pair_emissions',pair)
    _,values=local.case_estimates((0,'none',{'none':np.zeros((3,8,8))},(2,2),10.,[0.,10.,20.],{},None))
    assert set(values)=={'none|sec|shape|none|thresh|-|stripe','none|sec|shape|none|thresh|-|stripe_cons'}
    assert len(calls)==2 and all(row['flow_px'] is None and row['fallback_speed'] is None for row in calls)

def test_temporal_mean_duplicate_alias_and_fabricated_sectional_keys_are_forbidden():
    for value in ('tmean','none,none','oracle'):
        with pytest.raises(ValueError):local.frame_definitions(value)
    assert local.parse_only('none|sec|shape|none|thresh|-|stripe_cons_cal')
    for key in ('none|sec|shape|none|thresh|-|sec_slab','none|sec|strict|none|thresh|-|stripe',
                'flow|sec|strict|none|oracle|-|sec_smooth','flow|sec|strict|none|thresh|fb0|sec_slab'):
        with pytest.raises(ValueError):local.parse_only(key)

def test_legacy_dispatch_only_routes_explicit_les_or_external_names():
    for name in ('les_cal','les_val','les_tval_n025','les_ttest_n200','gf5'):
        assert legacy._les_request(['--tag','none','--split='+name])
    for name in ('val','cal300','val600','test'):
        assert not legacy._les_request(['--tag','none','--split',name])

def test_no_limit_guard_runs_before_loading_or_predicting_a_case(monkeypatch):
    monkeypatch.setattr(local.runtime,'FrozenSplit',lambda *_:pytest.fail('limit reached scientific data'))
    with pytest.raises(ValueError,match='full N'):
        local.main(['--tag','none','--split','les_val','--limit','1','--output-dir','outputs/les/results/test/fixture'])

class Split:
    def __init__(self,name='les_val',n=600):
        self.name=name
        self.meta=[{'index':i,'gsd_m':10.,'snr':5.} for i in range(n)]
        self.truth=np.full(n,100.);self.subsets=runtime.subset_masks(self.meta);self.held={}
        self.binding={'protocol_uid':'artificial','split':name,'samples':n,'role':runtime.ROLES[name],'source_kind':'les_synthetic'}
    def __len__(self):return len(self.meta)

def test_sectional_scalar_bank_is_separate_full_cal_only_and_immutable(tmp_path):
    split=Split('les_cal',300)
    key='none|sec|shape|none|thresh|-|stripe'
    sig=local.method_signature(key,'a'*64,'artificial',{},local.runtime_binding(),{})
    entry=grid.fit_entry(np.full(300,50.),split,sig)
    path=tmp_path/'outputs/les/calibration_sec.json'
    bank=grid.merge_bank(path,{key:entry},split,tmp_path,schema=local.CAL_SCHEMA)
    assert bank['schema']==local.CAL_SCHEMA and grid.history_path(tmp_path,bank).parent.name=='calibration_sec_history'
    assert not (tmp_path/'outputs/les/calibration.json').exists() and not (tmp_path/'outputs/v3/calibration_sec.json').exists()
    with pytest.raises(ValueError):grid.load_bank(path,'artificial')
    with pytest.raises(ValueError):grid.fit_entry(np.full(300,50.),Split('les_tval_n025',300),sig)
    with pytest.raises(ValueError):grid.merge_bank(path,{key:{**entry,'factor':3.}},split,tmp_path,schema=local.CAL_SCHEMA)

def test_sectional_final_signature_has_distinct_operation_family_and_exact_input():
    binding={'protocol_uid':'fixture','split':'les_test','samples':250}
    key='none|sec|shape|none|thresh|-|stripe'
    sig=local.final_signature(key,binding,'a'*64)
    assert sig['stage']=='sectional' and sig!=grid.final_signature(key,binding,'a'*64)
    assert sig!=local.final_signature(key,{**binding,'samples':249},'a'*64)

@pytest.fixture
def stripe_wave(tmp_path,monkeypatch):
    split=Split();facts=report.Facts(split)
    monkeypatch.setattr(report,'split_facts',lambda _:facts)
    out=tmp_path/'outputs/les/results/les_val/stripe';out.mkdir(parents=True)
    sources=local.source_files({})
    for relative in sources:
        path=out/'source_snapshot'/relative;path.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/relative,path)
    code=local.runtime_binding();profile=local.stripe_profile('artificial',{},code);profile_sha=runtime.digest_json(profile)
    key='none|sec|shape|none|thresh|-|stripe'
    method=local.method_signature(key,profile_sha,'artificial',{},code,{})
    values=np.full(600,100.);values[-1]=np.nan
    row=runtime.make_record(key,values,split)
    row.update(per_pixel_size=runtime.per_pixel_size(values,split),method_signature=method,method_binding_sha256=runtime.digest_json(method),
               calibration_applied=False,calibration_entry_sha256=None,diagnostic_only=False,eligible_for_selection=True)
    info={'schema':runtime.RESULT_SCHEMA,'family':local.FAMILY,'status':'complete','stage':'S','split':'les_val','samples':600,
        'protocol_uid':'artificial','input_binding':split.binding,'source_kind':'les_synthetic','hypothesis':False,'noise_scale':1.,
        'source_files':sources,'runtime':code,'aux':{},'calibration_snapshot':None,'calibration_version':0,'final':False,'only':None,
        'final_operation':None,'tag':'none','emission_config':{},'frame_inputs':['none']}
    grid.new_json(out/'attempt.json',{'status':'started'})
    grid.new_json(out/'none__sec.json',{**info,'velocity':{'kind':'stripe_only','profile':profile,'profile_sha256':profile_sha},'records':[row]})
    files={path.relative_to(out).as_posix():runtime.file_record(path) for path in out.rglob('*') if path.is_file()}
    grid.new_json(out/'run_manifest.json',{**info,'schema':grid.MANIFEST_SCHEMA,'files':files,'records_files':['none__sec.json'],'combinations':1})
    return tmp_path,out

def test_stripe_family_enters_same_general_and_target_compatible_ranking(stripe_wave):
    project,out=stripe_wave
    values,_=report.load_wave(out,{},project)
    assert len(values)==1 and values[0]['family']=='les_sectional' and values[0]['eligible'] is True
    assert report.choose_general(values)['record']['subsets']['all']['success']['20']==599

def test_sectional_report_rejects_global_velocity_as_fake_pixels(tmp_path,monkeypatch):
    facts=report.Facts(Split())
    table={'profile':{'method':'velnet'},'has_pixel_fields':False}
    path=tmp_path/'global.json';path.write_text(json.dumps(table))
    monkeypatch.setattr(local.velocity,'validate_table',lambda *_args,**_kwargs:table)
    doc={'tag':'global','frame_inputs':['none'],'aux':{},'velocity':{'kind':'pixel_cache','path':'global.json',**runtime.file_record(path)}}
    with pytest.raises(ValueError,match='constant per-pixel'):
        local.validate_document(doc,facts,tmp_path)
