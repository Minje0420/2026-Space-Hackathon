"""Artificial RB selection/calibration domains; no evaluation population is opened."""
import copy
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import numpy as np
import pytest
import les_grid as grid
import les_local as local
import les_report as report
import les_runtime as runtime
from test_les_grid import Split, signature
from test_les_report import item


def test_mask_rule_uses_only_rb_general_and_four_rb_target_levels():
    policy = report.selection_policy()
    assert policy['general_split'] == 'les_val_rb' and policy['targets'] == report.RB_TARGETS
    rows = [item('les_val', 600), item('les_test_rb', 250), item('les_val_rb_native', 600), item('les_val_rb', 400)]
    assert report.choose_general(rows, policy['general_split'])['split'] == 'les_val_rb'
    targets = [item(split, n) for split, n in zip(report.RB_TARGETS, (300, 240, 180, 120))]
    plain = [item(split, 300) for split in report.TARGETS]
    best, incomplete = report.choose_target(targets + plain, policy['targets'])
    assert best['macro_within20'] == pytest.approx(.7) and not incomplete
    assert set(best['noise_results']) == set(report.RB_TARGETS)
    assert report.choose_target(targets[:-1], policy['targets'])[0] is None
    with pytest.raises(ValueError): report.choose_general(rows, 'les_val_empty')


def test_addendum_rule_preserves_original_plain_frozen_rule(tmp_path):
    old = report.freeze_rule(tmp_path)
    before = (tmp_path / old['path']).read_bytes()
    policy = report.selection_policy()
    new = report.freeze_rule(tmp_path, rule=policy['rule'], filename=policy['rule_filename'])
    assert old['path'] != new['path'] and (tmp_path / old['path']).read_bytes() == before
    assert report.freeze_rule(tmp_path, rule=policy['rule'], filename=policy['rule_filename']) == new
    changed = copy.deepcopy(policy['rule']); changed['general']['split'] = 'les_test_rb'
    with pytest.raises(ValueError): report.freeze_rule(tmp_path, rule=changed, filename=policy['rule_filename'])


def fallback_fixture(root):
    data = root/'data/les/les_fixed_manifest.json'; data.parent.mkdir(parents=True)
    data.write_text(json.dumps({'protocol_uid':'artificial-only'}))
    source = root/'verification/failed_download.log'; source.parent.mkdir(); source.write_text('artificial completed download failure')
    proof = {'schema':'plume_wind_les_rb_fallback_v1', 'status':'build_failed_explained',
             'protocol_uid':'artificial-only', 'addendum_sha256':runtime.ADDENDUM_SHA256, 'attempts_complete':True,
             'reason':'All predetermined background acquisition attempts completed with verified unavailable source responses; see the retained exact error evidence.',
             'evidence':[{'path':source.relative_to(root).as_posix(), **runtime.file_record(source)}]}
    path = root/'verification/fallback.json'; path.write_text(json.dumps(proof)); return path, proof, source


def test_plain_fallback_is_explicit_completed_build_failure_not_pending(tmp_path):
    path, proof, source = fallback_fixture(tmp_path)
    policy = report.selection_policy(path.relative_to(tmp_path).as_posix(), project=tmp_path)
    assert policy['general_split'] == 'les_val' and policy['rb_fallback']['status'] == 'build_failed_explained'
    source.write_text('changed retained error')
    with pytest.raises(ValueError): report.selection_policy(path.relative_to(tmp_path).as_posix(), project=tmp_path)
    proof['reason'] = 'RB preparation is pending and will build after model results are reviewed. ' * 2
    path.write_text(json.dumps(proof))
    with pytest.raises(ValueError): report.selection_policy(path.relative_to(tmp_path).as_posix(), project=tmp_path)


@pytest.mark.parametrize('schema', [grid.CAL_SCHEMA, local.CAL_SCHEMA])
def test_rb_scalar_bank_is_separate_and_preserves_default_plain_coefficient(tmp_path, schema):
    plain, rb, sig = Split(), Split('les_cal_rb'), signature()
    plain_path = grid.calibration_path(tmp_path, schema)
    plain_entry = grid.fit_entry(np.full(300, 50.), plain, sig)
    before = grid.merge_bank(plain_path, {sig['key']:plain_entry}, plain, tmp_path, schema=schema)
    plain_bytes = plain_path.read_bytes(); old_snapshot = grid.history_path(tmp_path,before).read_bytes()
    rb_entry = grid.fit_entry(np.full(300,25.), rb, sig, calibration_split='les_cal_rb')
    rb_path = grid.calibration_path(tmp_path,schema,'les_cal_rb')
    bank = grid.merge_bank(rb_path,{sig['key']:rb_entry},rb,tmp_path,schema=schema,calibration_split='les_cal_rb')
    assert plain_entry['factor'] == pytest.approx(2) and rb_entry['factor'] == pytest.approx(4)
    assert bank['calibration_split']=='les_cal_rb' and grid.history_path(tmp_path,bank)!=grid.history_path(tmp_path,before)
    assert plain_path.read_bytes()==plain_bytes and grid.history_path(tmp_path,before).read_bytes()==old_snapshot
    assert grid.load_bank(rb_path,'artificial-only',schema)['entries'][sig['key']]==rb_entry
    with pytest.raises(ValueError):grid.load_bank(rb_path,'artificial-only',schema,'les_cal')
    with pytest.raises(ValueError):grid.fit_entry(np.ones(300),rb,sig)
    with pytest.raises(ValueError):grid.merge_bank(plain_path,{sig['key']:rb_entry},rb,tmp_path,schema=schema,calibration_split='les_cal_rb')


def test_empty_and_validation_are_never_positive_q_scalar_domains():
    for name in ('les_cal_empty','les_val_rb','les_val_empty','les_tval_rb_n025','les_test_rb'):
        with pytest.raises(ValueError):grid.fit_entry(np.ones(300),Split(name),signature(),calibration_split=name)
        with pytest.raises(ValueError):grid.empty_bank('artificial-only',calibration_split=name)


def test_same_key_different_bound_calibration_domains_are_distinct_methods():
    first = item('les_val_rb', 400)
    second = copy.deepcopy(first)
    second['record']['method_signature']={'raw':'same method','calibration_split':'les_cal_rb'}
    second['record']['method_binding_sha256']=runtime.digest_json(second['record']['method_signature'])
    rows, duplicates = report.deduplicate([first,second])
    assert len(rows)==2 and duplicates==0
    altered = copy.deepcopy(first);altered['record']['subsets']['all']['success']['20']-=1
    with pytest.raises(ValueError):report.deduplicate([first,altered])
