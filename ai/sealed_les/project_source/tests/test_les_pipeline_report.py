"""Artificial delegated-producer fixtures; no actual pipeline/model inference."""
import copy,json,sys,types
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import les_report as report
import les_runtime as runtime
import les_grid as grid
from test_les_report import Split,record


def fixture_wave(tmp_path,monkeypatch,*,empty=False):
    name='les_val_empty' if empty else 'les_val_rb'
    split=Split(name,300 if empty else 600)
    if empty:
        split.truth[:]=0.;split.subsets={}
        row=runtime.make_empty_record('pipe|median|strict|none|detected|fb0|ime',np.zeros(300,bool),split,np.full(300,np.nan))
        row.update(method_signature={'profile':'artificial'},method_binding_sha256=runtime.digest_json({'profile':'artificial'}),
                   diagnostic_only=False,calibration_entry_sha256=None)
    else:row=record(split)
    facts=report.Facts(split);monkeypatch.setattr(report,'split_facts',lambda _:facts)
    directory=tmp_path/'outputs/les/results'/name/'artificial';directory.mkdir(parents=True)
    result=directory/'results.json';result.write_text(json.dumps({'records':[row],'family':'les_pipeline_emission'}))
    manifest={'schema':grid.MANIFEST_SCHEMA,'status':'complete','family':'les_pipeline_emission','stage':'C','mask_stage':'M4',
              'split':name,'samples':len(split),'protocol_uid':split.binding['protocol_uid'],'input_binding':split.binding,'combinations':1}
    path=directory/'run_manifest.json';path.write_text(json.dumps(manifest))
    descriptor={'family':'les_pipeline_emission','key':row['key'],'profile':{'fixture':True},'spec':{'fixture':True},
                'method_signature':row['method_signature'],'method_binding_sha256':row['method_binding_sha256'],
                'calibration_entry_sha256':row.get('calibration_entry_sha256')}
    item={'split':name,'stage':'C','mask_stage':'M4','eligible':not empty,'record':row,
          'reference':{'wave':directory.relative_to(tmp_path).as_posix(),'file':'results.json','key':row['key']},
          'input_binding':split.binding,'family':'les_pipeline_emission','method':descriptor}
    calls=[]
    def validate(folder,actualfacts,project):
        assert folder==directory and actualfacts is facts and project==tmp_path
        calls.append(True);return [copy.deepcopy(item)]
    module=types.SimpleNamespace(validate_wave=validate)
    monkeypatch.setitem(sys.modules,'les_pipeline_validation',module)
    return directory,item,module,calls


def test_pipeline_hook_delegates_full_producer_checks_and_preserves_actual_method(tmp_path,monkeypatch):
    folder,item,module,calls=fixture_wave(tmp_path,monkeypatch)
    items,ref=report.load_wave(folder,{},tmp_path)
    assert calls==[True] and ref['path'].endswith('run_manifest.json')
    assert items[0]['reference']['path'].endswith('results.json') and items[0]['reference']['sha256']==runtime.file_record(folder/'results.json')['sha256']
    assert items[0]['pipeline_reference']==item['reference'] and items[0]['method']==item['method']
    public=report.public_item(items[0])
    assert public['family']=='les_pipeline_emission' and public['mask_stage']=='M4' and public['method']==item['method']


def test_empty_pipeline_is_false_alarm_only_and_never_q_or_method_selection(tmp_path,monkeypatch):
    folder,item,module,calls=fixture_wave(tmp_path,monkeypatch,empty=True)
    values,_=report.load_wave(folder,{},tmp_path)
    assert values[0]['eligible'] is False and 'subsets' not in values[0]['record']
    assert report.choose_general(values,'les_val_rb') is None
    public=report.public_item(values[0])
    assert public['positive_q_success_applicable'] is False and public['false_alarm_metrics']['n']==300
    assert 'subsets' not in public


@pytest.mark.parametrize('change',['input_binding','eligible','descriptor','reference','count','method_hash'])
def test_pipeline_callback_cannot_relabel_or_truncate_items(tmp_path,monkeypatch,change):
    folder,item,module,_=fixture_wave(tmp_path,monkeypatch)
    if change=='input_binding':item['input_binding']={}
    elif change=='eligible':item['eligible']=False
    elif change=='descriptor':item['method']['method_binding_sha256']='a'*64
    elif change=='reference':item['reference']['wave']='outputs/les/results/other'
    elif change=='method_hash':item['record']['method_binding_sha256']='b'*64
    module.validate_wave=lambda *_:[] if change=='count' else [item]
    with pytest.raises(ValueError):report.load_wave(folder,{},tmp_path)


def test_pipeline_manifest_mutation_during_validator_is_detected(tmp_path,monkeypatch):
    folder,item,module,_=fixture_wave(tmp_path,monkeypatch)
    def bad(*_):
        with (folder/'run_manifest.json').open('a') as f:f.write(' ')
        return [item]
    module.validate_wave=bad
    with pytest.raises(ValueError,match='changed during'):report.load_wave(folder,{},tmp_path)


def test_oracle_empty_output_is_not_an_empty_detection_result(tmp_path,monkeypatch):
    folder,item,module,_=fixture_wave(tmp_path,monkeypatch,empty=True)
    item['record']['diagnostic_only']=True;module.validate_wave=lambda *_:[item]
    with pytest.raises(ValueError):report.load_wave(folder,{},tmp_path)


def test_available_background_bank_cannot_be_hidden_by_plain_fallback(tmp_path):
    from test_les_mask_selection import fallback_fixture
    path,_,_=fallback_fixture(tmp_path)
    catalog=tmp_path/'data/backgrounds/background_catalog.json';catalog.parent.mkdir();catalog.write_text(json.dumps({'status':'complete'}))
    with pytest.raises(ValueError,match='available'):
        report.selection_policy(path.relative_to(tmp_path).as_posix(),project=tmp_path)
