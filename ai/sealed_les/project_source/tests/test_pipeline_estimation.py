"""CPU numerical data-flow fixtures; none of these are accuracy estimates."""
from pathlib import Path
import sys
import numpy as np
import pytest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from plume_wind import pipeline_estimation as core,v3 as physics
from plume_wind.input_pipeline import transform_probabilities

def fixture():
    frames=np.zeros((3,32,32),dtype=np.float32);frames[:,13:19,5:27]=100
    probability=(frames>0).astype(np.float32)
    observed=transform_probabilities(frames,(16,5),probability,mode='ungated')
    known={'source_rc':(16,5),'gsd_m':5.,'frame_times_s':[0.,10.,20.]}
    config={'near_source_px':6.,'band_start_px':3.,'fallback_half_width_px':8.}
    providers={'device':'cpu','flow_denoiser':None,'mass_denoisers':{'none':None},'regressors':{},
        'sectional':False,'velocity':lambda *a:({'median|strict':[2.,0.]},None)}
    return observed,known,providers,config

def test_positive_adapter_reuses_unchanged_global_physics_with_final_area():
    observed,known,providers,config=fixture()
    result=core.estimate_case(observed,known,providers,config)
    frames=core.emission_frames(observed['frames'],observed)
    expected=physics.sequence_emissions_both(frames,observed['area'],known['source_rc'],2.,0.,5.,config)
    for fb in (0,1):
        for name,value in expected[fb].items():
            actual=result['estimates'][f'median|strict|none|detected|fb{fb}|{name}']
            assert actual==value or (np.isnan(actual) and np.isnan(value))

def test_rejection_never_calls_flow_denoiser_or_regressor():
    observed,known,providers,config=fixture();observed['later_models_must_skip']=True
    def forbidden(*args):raise AssertionError('Downstream model called after rejection')
    providers.update(velocity=forbidden,flow_denoiser=object(),regressors={'rg':object()})
    result=core.estimate_case(observed,known,providers,config)
    assert not result['downstream_called'] and result['fields'] is None and result['estimates']=={}

def test_true_wind_or_emission_metadata_is_refused_at_inference_boundary():
    observed,known,providers,config=fixture();known['true_wind']=[2.,0.]
    with pytest.raises(ValueError,match='Only known'):
        core.estimate_case(observed,known,providers,config)

def test_unavailable_velocity_cannot_reach_learned_emission(monkeypatch):
    observed,known,providers,config=fixture()
    providers.update(velocity=lambda *a:({'median|strict':None},None),regressors={'rg':object()})
    monkeypatch.setattr(core.nets,'apply_regress',lambda *args:pytest.fail('Rejected wind reached learned Q'))
    result=core.estimate_case(observed,known,providers,config)
    assert result['estimates']=={}

def test_final_exact_method_never_calls_other_regressor(monkeypatch):
    observed,known,providers,config=fixture();providers['regressors']={'unselected':object()}
    monkeypatch.setattr(core.nets,'apply_regress',lambda *args:pytest.fail('Unselected model ran'))
    only='median|strict|none|detected|fb0|ime'
    result=core.estimate_case(observed,known,providers,config,only=only)
    assert list(result['estimates'])==[only]
