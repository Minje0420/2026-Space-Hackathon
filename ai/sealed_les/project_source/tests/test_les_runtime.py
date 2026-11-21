"""Artificial protocol/scorer fixtures, not physical LES runs or model results."""
import importlib.util
import json
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import les_runtime as runtime


@pytest.mark.parametrize('split', ['les_test', 'gf5', 'test', 'les_ttest_n025', 'les_ttest_n050', 'les_ttest_n100', 'les_ttest_n200'])
def test_final_roles_cannot_fit_or_run_as_unprotected_validation(split):
    with pytest.raises(ValueError):
        runtime.require_split_policy(split)
    runtime.require_split_policy(split, final=True)
    with pytest.raises(ValueError):
        runtime.require_split_policy(split, final=True, fit=True)


@pytest.mark.parametrize('split', ['les_val', 'les_tval_n025', 'les_tval_n050', 'les_tval_n100', 'les_tval_n200', 'val600'])
def test_method_selection_sets_never_fit_calibration_or_train(split):
    runtime.require_split_policy(split)
    with pytest.raises(ValueError):
        runtime.require_split_policy(split, fit=True)
    with pytest.raises(ValueError):
        runtime.require_split_policy(split, training=True)
    with pytest.raises(ValueError):
        runtime.require_split_policy(split, final=True)


def test_only_les_cal_can_fit_and_original_scoring_source_is_unchanged():
    runtime.require_split_policy('les_cal', fit=True)
    runtime.assert_scoring_unchanged(ROOT)


class SplitFixture:
    def __init__(self, gsds):
        self.meta = [{'gsd_m': gsd, 'snr': 5.0} for gsd in gsds]
        self.truth = np.full(len(gsds), 100.0)
        self.subsets = runtime.subset_masks(self.meta)
    def __len__(self):
        return len(self.meta)


def test_no_output_stays_failure_in_all600_denominator_and_csv(tmp_path):
    split = SplitFixture([10.0] * 600)
    estimates = np.full(600, 100.0)
    estimates[-1] = np.nan
    record = runtime.make_record('flow|median|strict|none|thresh|fb0|ime', estimates, split)
    assert record['subsets']['all']['n'] == 600
    assert record['subsets']['all']['reported'] == 599
    assert list(record['subsets']['all']['success'].values()) == [599] * 7
    runtime.write_predictions(tmp_path / 'all.csv', estimates, split)
    assert len((tmp_path / 'all.csv').read_text().splitlines()) == 601
    with pytest.raises(ValueError, match='every ordered'):
        runtime.make_record(record['key'], estimates[:-1], split)


def test_each_target_pixel_size_uses_its_own_full_group_denominator():
    split = SplitFixture([2.5, 2.5, 5.0, 10.0, 25.0, 32.5])
    groups = runtime.per_pixel_size([100.0, np.nan, 120.0, 121.0, 100.0, 100.0], split)
    assert groups['2.5']['n'] == 2 and groups['2.5']['no_output'] == 1
    assert groups['2.5']['success']['20'] == 1
    assert groups['5']['success']['20'] == 1
    assert groups['10']['success']['20'] == 0


def test_external30m_is_not_lost_from_pixel_size_reporting():
    split = SplitFixture([30.0, 30.0])
    groups = runtime.per_pixel_size([100.0, np.nan], split)
    assert set(groups) == {'30'}
    assert groups['30']['n'] == 2 and groups['30']['no_output'] == 1
    assert groups['30']['success']['20'] == 1


def test_final_attempt_is_sealed_before_inference_and_cannot_repeat(tmp_path):
    seal = tmp_path / 'outputs/les/selection_seal.json'
    seal.parent.mkdir(parents=True)
    signature = {'protocol_uid': 'artificial-fixture-only', 'checkpoint_sha256': 'a' * 64}
    value = {'status': 'sealed', 'basis': 'les_val_only', 'protocol_uid': signature['protocol_uid'],
             'allowed_final_operations': {'test_one': {'split': 'les_test', 'signature_sha256': runtime.digest_json(signature)}}}
    seal.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='sealed dependency'):
        runtime.begin_final('not_selected', 'les_test', signature, project=tmp_path)
    marker = runtime.begin_final('test_one', 'les_test', signature, project=tmp_path)
    assert json.loads(marker.read_text())['status'] == 'started'
    assert len((tmp_path / 'outputs/les/test_ledger.jsonl').read_text().splitlines()) == 1
    with pytest.raises(ValueError, match='already has an attempt'):
        runtime.begin_final('test_one', 'les_test', signature, project=tmp_path)
    output = tmp_path / 'result.json'
    output.write_text('{"fixture":true}')
    outside = tmp_path.parent / (tmp_path.name + '_outside.json')
    outside.write_text('{"outside_fixture":true}')
    with pytest.raises(ValueError, match='inside the returned project'):
        runtime.end_final(marker, [outside])
    assert json.loads(marker.read_text())['status'] == 'started'
    runtime.end_final(marker, [output])
    completed = json.loads(marker.read_text())
    assert completed['status'] == 'complete'
    assert completed['evidence'] == {'result.json': runtime.file_record(output)}
    with pytest.raises(ValueError):
        runtime.begin_final('test_one', 'les_test', signature, project=tmp_path)
