"""Artificial validator/tamper fixtures; no actual model or protected inference."""
import ast
import copy
import csv
import inspect
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT / 'src'), str(PROJECT / 'scripts')]
import les_pipeline as original
import les_pipeline_validation as optimized
import les_report as report
import les_final as final
from test_les_pipeline import toy_state


def fixture_wave(tmp_path, monkeypatch):
    project, state, facts = toy_state(tmp_path, monkeypatch)
    keys = original.method_keys(state['profile'])[:3]
    out = project / 'outputs/les/results/artificial_validator'
    original.execute(SimpleNamespace(spec=str(state['spec_path']),split='les_val_rb',device='cpu',fit=False,final=False,
                     only=keys[0],output_dir=str(out),operation_id=None,stage='C',mask_stage='M4'))
    doc = original.runtime.read_json(out/'results.json')
    initial = doc['records'][0]
    with (out/initial['prediction_csv']).open() as f:
        predictions = np.array([float(row['emission_estimate_kgph']) for row in csv.DictReader(f)])
    bank = {'schema':original.BANK_SCHEMA,'pipeline_profile_sha256':state['profile_sha256'],
            'fit_split':'les_cal_rb','samples':300,'binding':{'protocol_uid':'artificial_fixture','split_fingerprint':'fakeCAL'},'entries':{}}
    rows=[]
    for i,key in enumerate(keys):
        signature=original.method_signature(key,state['profile_sha256'])
        entry={'key':key,'raw_method_sha256':original.digest_json(signature),'factor':float(i+2),'samples':300,'valid_positive_predictions':2}
        bank['entries'][key]=entry
        for calibrated in (False,True):
            label=key+'_cal' if calibrated else key
            values=predictions*entry['factor'] if calibrated else predictions
            row={**original.runtime.make_record(label,values,facts),'per_pixel_size':original.runtime.per_pixel_size(values,facts)}
            binding=original.calibrated_signature(label,signature,entry) if calibrated else signature
            row.update(method_signature=binding,method_binding_sha256=original.digest_json(binding),diagnostic_only=False,
                       eligible_for_selection=True,calibration_entry_sha256=original.digest_json(entry) if calibrated else None,
                       calibration_applied=calibrated)
            path=out/'predictions'/f'fixture_{i}_{int(calibrated)}.csv'
            original.runtime.write_predictions(path,values,facts)
            row['prediction_csv']=path.relative_to(out).as_posix();rows.append(row)
    doc.update(records=rows,calibration_bank=copy.deepcopy(bank))
    (out/'results.json').write_text(json.dumps(doc))
    manifest=original.runtime.read_json(out/'run_manifest.json');manifest['combinations']=len(rows)
    manifest['files']={p.relative_to(out).as_posix():original.record(p) for p in out.rglob('*') if p.is_file() and p.name!='run_manifest.json'}
    (out/'run_manifest.json').write_text(json.dumps(manifest))
    path=original.bank_path(state['profile_sha256'],project);path.parent.mkdir(parents=True);path.write_text(json.dumps(bank))
    frozen=project/'artificial_frozen_CAL.bin';frozen.write_bytes(b'fixed CAL fixture bytes')
    facts.held={str(frozen):original.record(frozen)}
    calls=[]
    def load_bank(*args):
        calls.append(True)
        original.runtime.assert_held(facts.held)
        return original.runtime.read_json(path)
    monkeypatch.setattr(original,'load_bank',load_bank);monkeypatch.setattr(optimized,'load_bank',load_bank)
    return project,out,facts,path,frozen,doc,calls


def test_immutable_return_values_equal_historical_algorithm_and_only_two_full_bank_calls(tmp_path,monkeypatch):
    project,out,facts,path,frozen,doc,calls=fixture_wave(tmp_path,monkeypatch)
    old=original.validate_wave(out,facts,project)
    assert len(calls)==3
    calls.clear()
    new=optimized.validate_wave(out,facts,project)
    assert len(calls)==2 and len(new)==6
    assert original.digest_json(old)==original.digest_json(new)
    assert all(item['record']['subsets']['all']['n']==2 for item in new)


@pytest.mark.parametrize('when',['first_cal','last_cal'])
def test_bank_mutation_midrow_or_before_terminal_checksum_rejected(tmp_path,monkeypatch,when):
    project,out,facts,path,frozen,doc,calls=fixture_wave(tmp_path,monkeypatch)
    real=original.runtime.make_record;seen=[]
    def make(key,*a,**kw):
        value=real(key,*a,**kw)
        if key.endswith('_cal'):
            seen.append(key)
            if len(seen)==(1 if when=='first_cal' else 3):path.write_text(path.read_text()+' ')
        return value
    monkeypatch.setattr(original.runtime,'make_record',make)
    with pytest.raises(ValueError,match='bank changed'):
        optimized.validate_wave(out,facts,project)


def test_bank_changes_during_initial_full_verification_rejected(tmp_path,monkeypatch):
    project,out,facts,path,frozen,doc,calls=fixture_wave(tmp_path,monkeypatch)
    def changed(*args):
        value=original.runtime.read_json(path);path.write_text(path.read_text()+' ');return value
    monkeypatch.setattr(optimized,'load_bank',changed)
    with pytest.raises(ValueError,match='during full verification'):
        optimized.validate_wave(out,facts,project)


def test_CAL_mutation_during_validation_rejected_by_terminal_full_check(tmp_path,monkeypatch):
    project,out,facts,path,frozen,doc,calls=fixture_wave(tmp_path,monkeypatch)
    real=original.runtime.make_record
    def changed(*args,**kwargs):
        value=real(*args,**kwargs);frozen.write_bytes(b'CAL changed');return value
    monkeypatch.setattr(original.runtime,'make_record',changed)
    with pytest.raises(RuntimeError,match='changed'):
        optimized.validate_wave(out,facts,project)


def test_CAL_mutation_after_terminal_load_rejected_by_final_held_check(tmp_path,monkeypatch):
    project,out,facts,path,frozen,doc,calls=fixture_wave(tmp_path,monkeypatch)
    def changed(*args):
        calls.append(True);original.runtime.assert_held(facts.held)
        if len(calls)==2:frozen.write_bytes(b'changed after terminal verification')
        return original.runtime.read_json(path)
    monkeypatch.setattr(optimized,'load_bank',changed)
    with pytest.raises(RuntimeError,match='changed'):
        optimized.validate_wave(out,facts,project)


@pytest.mark.parametrize('change',['different_scalar','different_profile'])
def test_current_bank_cannot_supply_another_entry_or_profile(tmp_path,monkeypatch,change):
    project,out,facts,path,frozen,doc,calls=fixture_wave(tmp_path,monkeypatch)
    bank=original.runtime.read_json(path);key=next(iter(bank['entries']))
    if change=='different_scalar':bank['entries'][key]['factor']*=2
    else:bank['entries'][key]['raw_method_sha256']='a'*64
    path.write_text(json.dumps(bank))
    with pytest.raises(ValueError,match='entry changed'):
        optimized.validate_wave(out,facts,project)


def test_concurrent_CSV_whitespace_change_after_read_rejected_by_member_hold(tmp_path,monkeypatch):
    project,out,facts,path,frozen,doc,calls=fixture_wave(tmp_path,monkeypatch)
    target=out/doc['records'][0]['prediction_csv'];real=original.runtime.make_record
    def changed(*args,**kwargs):
        value=real(*args,**kwargs)
        with target.open('a') as f:f.write('\n')
        return value
    monkeypatch.setattr(original.runtime,'make_record',changed)
    with pytest.raises(RuntimeError,match='changed'):
        optimized.validate_wave(out,facts,project)


def test_row_from_another_calibrated_method_is_rejected(tmp_path,monkeypatch):
    project,out,facts,path,frozen,doc,calls=fixture_wave(tmp_path,monkeypatch)
    doc['records'][1]['calibration_entry_sha256']=doc['records'][3]['calibration_entry_sha256']
    (out/'results.json').write_text(json.dumps(doc))
    manifest=original.runtime.read_json(out/'run_manifest.json');manifest['files']['results.json']=original.record(out/'results.json')
    (out/'run_manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match='lineage'):
        optimized.validate_wave(out,facts,project)


def test_AST_is_original_body_plus_only_explicit_bank_and_held_changes():
    source=inspect.getsource(original.validate_wave)
    anchor=" if bank is not None:need(bank['schema']==BANK_SCHEMA and bank['fit_split']=='les_cal_rb' and bank['samples']==300 and bank['pipeline_profile_sha256']==profile_sha,'Invalid calibration lineage')\n"
    hoist=""" verified_bank=None;held_bank_path=None;held_bank_record=None
 if any(grid.corrected(row['key']) for row in rows):
  held_bank_path=bank_path(profile_sha,project)
  held_bank_record=record(held_bank_path)
  verified_bank=load_bank(profile_sha,project)
  need(verified_bank is not None and record(held_bank_path)==held_bank_record,'Current scalar bank changed during full verification')
"""
    terminal=""" if held_bank_path is not None:
  need(record(held_bank_path)==held_bank_record,'Current scalar bank changed before terminal verification')
  terminal_bank=load_bank(profile_sha,project)
  need(record(held_bank_path)==held_bank_record and terminal_bank==verified_bank,'Current scalar bank or frozen CAL changed during terminal verification')
 runtime.assert_held(facts.held)
 runtime.assert_held({str(inside(directory,name)):expected for name,expected in manifest['files'].items()})
"""
    assert source.count(anchor)==1
    expected=source.replace(anchor,anchor+hoist).replace('   current=load_bank(profile_sha,project)\n',"   need(record(held_bank_path)==held_bank_record,'Current scalar bank changed during row validation')\n   current=verified_bank\n")
    anchor=" need(record(manifest_path)==before,'Pipeline wave changed during verification')\n"
    assert expected.count(anchor)==1
    expected=expected.replace(anchor,terminal+anchor)
    assert ast.dump(ast.parse(expected),include_attributes=False)==ast.dump(ast.parse(inspect.getsource(optimized.validate_wave)),include_attributes=False)
    assert optimized.method_signature is original.method_signature
    assert optimized.runtime is original.runtime and optimized.grid is original.grid


def test_report_inventory_names_actual_auditor_and_preserves_producer_source():
    values=optimized.validation_source_files(PROJECT)
    assert values['scripts/les_pipeline_validation.py']==original.record(PROJECT/'scripts/les_pipeline_validation.py')
    assert values['scripts/les_pipeline.py']==original.record(PROJECT/'scripts/les_pipeline.py')
    assert 'validation_source_files' in inspect.getsource(report.main)


def test_actual_unmodified_final_source_loop_auto_holds_new_script(tmp_path):
    tree=ast.parse(inspect.getsource(final.prepare));loop=None
    for node in ast.walk(tree):
        if isinstance(node,ast.For) and isinstance(node.target,ast.Name) and node.target.id=='folder' and isinstance(node.iter,ast.Tuple):
            if [x.value for x in node.iter.elts if isinstance(x,ast.Constant)]==['src','scripts']:loop=node;break
    assert loop is not None
    project=tmp_path/'project';(project/'scripts').mkdir(parents=True);(project/'src').mkdir()
    newfile=project/'scripts/les_pipeline_validation.py';newfile.write_text('# artificial source')
    collected={}
    def add(held,path,root):held[path.relative_to(root).as_posix()]=original.record(path)
    # Execute this exact existing inventory statement, not a copied substitute.
    exec(compile(ast.fix_missing_locations(ast.Module(body=[loop],type_ignores=[])),'actual_final_inventory_fixture','exec'),
         {'Path':Path,'project':project,'held':collected,'add_file':add})
    assert collected['scripts/les_pipeline_validation.py']==original.record(newfile)
