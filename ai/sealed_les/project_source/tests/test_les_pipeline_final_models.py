"""Artificial strict-loader contracts only; no real model or data is inferred."""
import copy,json,sys,types
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import les_final as final
import les_runtime as runtime

SCHEMA='plume_wind_les_pipeline_aux_completion_v1'


def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value))


def model_fixture(root,seed=7,*,oracle=False):
    directory=root/'outputs/les/pipeline_aux'/('artificial_s'+str(seed))
    directory.mkdir(parents=True)
    path=directory/'best.pt';path.write_bytes(b'not-torch-model-artificial-'+str(seed).encode())
    completion={'schema':SCHEMA,'status':'complete','test_only':False,'task':'denoise',
                'protocol_uid':'artificial','pipeline_profile_sha256':'observed-profile',
                'diagnostic_only':oracle,'branch':'oracle' if oracle else 'gated'}
    save(directory/'completion.json',completion)
    save(directory/'effective_config.json',{'recipe':'finetune','seed':seed})
    save(directory/'train.provenance.json',{'effective_protocol':{'recipe':'finetune','seed':seed},
                                          'training_files':{},'calibration_files':{}})
    ck={'_protocol_verified':True,'_checkpoint_sha256':runtime.file_record(path)['sha256'],
        '_completion':completion,'task':'denoise','branch':completion['branch']}
    info={'path':path.relative_to(root).as_posix(),'sha256':runtime.file_record(path)['sha256'],
          'completion_sha256':runtime.file_record(directory/'completion.json')['sha256'],
          'training_domain':'les_pipeline_training','diagnostic_only':oracle,'held_files':{}}
    return path,ck,info


def test_final_dispatches_new_completed_pipeline_model_to_its_actual_three_value_loader(tmp_path,monkeypatch):
    path,ck,info=model_fixture(tmp_path);calls=[]
    def load(p,*,device,project):
        assert p==path and device=='cpu' and project==tmp_path
        calls.append(True);return object(),copy.deepcopy(ck),copy.deepcopy(info)
    monkeypatch.setitem(sys.modules,'plume_wind.pipeline_nets',types.SimpleNamespace(load_pipeline_aux=load))
    monkeypatch.setattr(runtime,'load_any_aux',lambda *_a:pytest.fail('New-family model reached legacy loader'))
    result=final.trained_model_evidence([final.reference(path,tmp_path)],'artificial',{},tmp_path)
    assert calls==[True] and ('denoise','finetune') in result
    assert 'protocol_uid' not in ck and final.model_protocol_uid(ck)=='artificial'


def test_original_auxiliary_dispatch_remains_the_original_runtime_contract(tmp_path,monkeypatch):
    path,_,_=model_fixture(tmp_path)
    save(path.parent/'completion.json',{'schema':'plume_wind_les_aux_completion_v1'})
    expected=(object(),{'task':'vel'},{'training_domain':'les_training'})
    monkeypatch.setattr(runtime,'load_any_aux',lambda p,device:expected)
    assert final.load_completed_auxiliary(path,tmp_path) is expected


def test_oracle_m2_model_does_not_satisfy_ordinary_training_coverage(tmp_path,monkeypatch):
    path,ck,info=model_fixture(tmp_path,oracle=True)
    monkeypatch.setitem(sys.modules,'plume_wind.pipeline_nets',types.SimpleNamespace(
        load_pipeline_aux=lambda *_a,**_kw:(object(),ck,info)))
    with pytest.raises(ValueError,match='coverage requires'):
        final.trained_model_evidence([final.reference(path,tmp_path)],'artificial',{},tmp_path)


def scored_item(root,info,slot='flow_denoiser'):
    profile={'protocol_uid':'artificial','input_pipeline_profile_sha256':'observed-profile','models':{slot:info}}
    sha=runtime.digest_json(profile)
    profilepath=root/'outputs/les/pipeline/profiles/artificial.json'
    save(profilepath,{'profile':profile,'profile_sha256':sha})
    row={'key':'artificial|median|strict|none|detected|fb0|ime','method_signature':{'pipeline_profile_sha256':sha}}
    result=root/'outputs/les/results/artificial/results.json'
    save(result,{'family':'les_pipeline_emission','profile':final.reference(profilepath,root),
                 'pipeline_profile_sha256':sha,'records':[row]})
    return {'record':row,'reference':final.reference(result,root)}


def test_retrained_recognizes_actual_new_profile_model_lineage_without_a_forward(tmp_path):
    path,ck,info=model_fixture(tmp_path)
    assert final.retrained(scored_item(tmp_path,info),tmp_path) is True
    path.write_bytes(b'changed-artificial-checkpoint')
    with pytest.raises(ValueError,match='lineage'):
        final.retrained(scored_item(tmp_path,info),tmp_path)


def test_pipeline_with_only_old_frozen_helpers_is_still_transfer_not_retraining(tmp_path):
    _,_,info=model_fixture(tmp_path);info['training_domain']='frozen_v3_transfer'
    assert final.retrained(scored_item(tmp_path,info),tmp_path) is False


def test_unused_new_regressor_in_same_profile_does_not_make_physics_row_retrained(tmp_path):
    _,_,info=model_fixture(tmp_path)
    assert final.retrained(scored_item(tmp_path,info,slot='regress:rg'),tmp_path) is False


def test_three_completed_seed_helpers_do_not_replace_the_full_detector_chain(tmp_path,monkeypatch):
    entries={};refs=[]
    for seed in (7,17,27):
        path,ck,info=model_fixture(tmp_path,seed);entries[str(path)]=(object(),ck,info)
        refs.append(final.reference(path,tmp_path))
    monkeypatch.setitem(sys.modules,'plume_wind.pipeline_nets',types.SimpleNamespace(
        load_pipeline_aux=lambda p,**_kw:entries[str(p)]))
    evidence=tmp_path/'verification/artificial_checks.json';save(evidence,{'checks_complete':True})
    sha='a'*64
    proof={'schema':'plume_wind_les_reproducibility_v1','status':'complete','protocol_uid':'artificial',
           'selection_fixed_before_reproduction':True,'protocols':[{'method_binding_sha256':sha,'checks_complete':True,
           'checked_seeds':[7,17,27],'evidence':[final.reference(evidence,tmp_path)],'existing_weight_files':refs}]}
    report=tmp_path/'verification/reproduction.json';save(report,proof)
    with pytest.raises(ValueError,match='full-chain'):
        final.checked_reproduction({'reproducibility':final.reference(report,tmp_path)},
             [{'record':{'method_binding_sha256':sha}}],'artificial',{},tmp_path)
    # Strict loader interoperability is checked above; complete per-seed detector,
    # own G-cache, C dependency and CAL/result chains are mandatory separately.
