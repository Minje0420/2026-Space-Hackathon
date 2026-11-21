"""Artificial LES protocol fixtures; no actual LES/model experiment."""
import copy
import json
from pathlib import Path
import sys
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import les_grid as grid
import les_runtime as runtime
import v3_grid as core
from plume_wind import nets

class Split:
    def __init__(self, name='les_cal', n=300):
        self.name = name
        self.truth = np.full(n, 100.0)
        self.meta = [{'index': i, 'gsd_m': 10.0, 'snr': 5.0} for i in range(n)]
        self.binding = {'protocol_uid': 'artificial-only', 'split': name, 'samples': n,
                        'sample_order_sha256': 'a' * 64, 'split_fingerprint': 'b' * 64}
    def __len__(self):
        return len(self.truth)

def signature():
    return {'key': 'test|median|strict|none|thresh|fb0|ime', 'runtime': {'scalar': 'artificial-code'},
            'diagnostic_only': False, 'velocity_profile_sha256': 'c' * 64}

def test_scalar_known_ratio_keeps_all300_and_missing_cases():
    split = Split()
    values = np.full(300, 50.0)
    values[:20] = np.nan
    value = grid.fit_entry(values, split, signature())
    assert value['fit_split'] == 'les_cal' and value['fit_count'] == 300 and value['fit_valid_count'] == 280
    assert value['factor'] == pytest.approx(2.0)
    actual = runtime.success_record(values * value['factor'], split.truth, runtime.subset_masks(split.meta))
    assert actual['all']['n'] == 300 and actual['all']['reported'] == actual['all']['success']['20'] == 280

@pytest.mark.parametrize('name', ['les_val', 'les_tval_n025', 'les_tval_n200', 'les_test', 'les_ttest_n100', 'gf5', 'val600', 'test'])
def test_scalar_never_fits_selection_final_external_or_old_data(name):
    with pytest.raises(ValueError):
        grid.fit_entry(np.ones(300), Split(name), signature())

def test_scalar_rejects_truncation_even_if_called_calibration():
    with pytest.raises(ValueError):
        grid.fit_entry(np.full(299, 50.0), Split(n=299), signature())
    with pytest.raises(ValueError):
        grid.fit_entry(np.full(299, 50.0), Split(), signature())

def test_scalar_uses_original_under20_fallback_instead_of_new_policy():
    values = np.full(300, np.nan)
    values[:19] = 50.0
    entry = grid.fit_entry(values, Split(), signature())
    assert entry['factor'] == 1.0 and entry['fit_valid_count'] == 19

def test_append_only_les_bank_preserves_old_v3_bank_and_original_entry(tmp_path):
    split = Split()
    path = tmp_path / 'outputs/les/calibration.json'
    old = tmp_path / 'outputs/v3/calibration.json'
    old.parent.mkdir(parents=True)
    old.write_bytes(b'old-v3-exact-bytes')
    first = grid.fit_entry(np.full(300, 50.0), split, signature())
    bank = grid.merge_bank(path, {signature()['key']: first}, split, tmp_path)
    immutable = grid.history_path(tmp_path, bank)
    original = immutable.read_bytes()
    second_key = 'new|median|strict|none|thresh|fb0|ime'
    second_sig = {**signature(), 'key': second_key}
    second = grid.fit_entry(np.full(300, 100.0), split, second_sig)
    bank2 = grid.merge_bank(path, {second_key: second}, split, tmp_path)
    assert bank2['version'] == 2 and bank2['entries'][signature()['key']] == first
    assert immutable.read_bytes() == original and old.read_bytes() == b'old-v3-exact-bytes'
    with pytest.raises(ValueError, match='immutable'):
        grid.merge_bank(path, {signature()['key']: {**first, 'factor': 3.0}}, split, tmp_path)
    assert grid.load_bank(path, split.binding['protocol_uid']) == bank2

def test_coefficient_cannot_follow_a_different_method_or_weights():
    split, sig = Split(), signature()
    entry = grid.fit_entry(np.full(300, 50.0), split, sig)
    bank = {**grid.empty_bank(split.binding['protocol_uid']), 'entries': {sig['key']: entry}}
    assert grid.entry_for(bank, sig['key'], sig) == entry
    with pytest.raises(ValueError, match='different weights'):
        grid.entry_for(bank, sig['key'], {**sig, 'velocity_profile_sha256': 'd' * 64})

def test_oracle_columns_have_one_canonical_truth_variant_and_cannot_hide():
    column = [[1.0, 2.0], None]
    table = {'profile': {'method': 'oracle', 'diagnostic_only': True, 'variant_rules': {'median|strict': {'rule': 'truth'}}},
             'diagnostic_only': True, 'variants': {'median|strict': column, 'wmedian|strict': copy.deepcopy(column)}}
    assert grid.variant_columns(table) == {'truth|truth': column}
    assert grid.variant_binding(table, 'truth|truth')['source_variant'] == 'median|strict'
    assert grid.diagnostic('renamed|truth|truth|none|thresh|fb0|ime', table)
    table['variants']['wmedian|strict'][0][0] = 9.0
    with pytest.raises(ValueError, match='disagree'):
        grid.variant_columns(table)

def test_exact_keys_reject_gsd_correction_and_noncanonical_regressor_mask():
    assert grid.parse_only(grid.FROZEN_KEY)
    with pytest.raises(ValueError):
        grid.parse_only(grid.FROZEN_KEY + '_gcal')
    with pytest.raises(ValueError):
        grid.parse_only(grid.FROZEN_KEY.replace('none|-|fb0', 'none|thresh|fb0'))

def test_initial_transfer_and_scalar_stages_keep_exact_ordinary_keys():
    table = {'profile': {'method': 'lk', 'diagnostic_only': False}, 'diagnostic_only': False}
    alternate = grid.E05_KEY.replace('|median|', '|wmedian|')
    for stage in ('A', 'B'):
        assert grid.transfer_method_allowed(stage, grid.FROZEN_KEY, table)
        assert grid.transfer_method_allowed(stage, grid.E05_KEY, table)
        assert not grid.transfer_method_allowed(stage, alternate, table)
        assert grid.transfer_method_allowed(stage, alternate.replace('|thresh|', '|oracle|'), table)
    assert grid.transfer_method_allowed('C', alternate, table)

def test_default_provider_keeps_old_worker_call_and_results_exactly(tmp_path, monkeypatch):
    noisy = tmp_path / 'noisy.npy'
    np.save(noisy, np.zeros((2, 3, 2, 2), dtype=np.float32))
    meta = [{'source_row': 0, 'source_col': 0, 'gsd_m': 10.0}] * 2
    digest = 'a' * 64
    calls = []
    model = object()
    def old_loader(path, device):
        calls.append(('old', path, device))
        return model, {'task': 'regress', '_checkpoint_sha256': digest}
    monkeypatch.setattr(nets, 'load_aux', old_loader)
    monkeypatch.setattr(nets, 'apply_regress', lambda *args: 100.0)
    args = (str(tmp_path), meta, {}, [], [], [('learned:rg', 'artificial.pt', digest)], str(noisy))
    task = ('fixture', 'median|strict', [[1.0, 0.0], None])
    core._init(*args)
    implicit = core._work(task)
    core._init(*args, loader_provider=None)
    explicit = core._work(task)
    assert implicit[:2] == explicit[:2]
    np.testing.assert_equal(implicit[2]['none|-|fb0|learned:rg'], explicit[2]['none|-|fb0|learned:rg'])
    assert calls == [('old', 'artificial.pt', 'cpu')] * 2
    def provider(path, device):
        calls.append(('les', path, device))
        return model, {'task': 'regress', '_checkpoint_sha256': digest, '_protocol_verified': True}, {'domain': 'fixture'}
    core._init(*args, loader_provider=provider)
    supplied = core._work(task)
    np.testing.assert_equal(supplied[2]['none|-|fb0|learned:rg'], implicit[2]['none|-|fb0|learned:rg'])
    assert calls[-1][0] == 'les'
    core._init(*args, loader_provider=lambda *_: (model, {'task': 'regress', '_checkpoint_sha256': digest}, {}))
    with pytest.raises(ValueError, match='unverified'):
        core._work(task)

def test_final_signature_binds_entire_input_method_and_factor():
    binding = {'protocol_uid': 'fixture', 'split': 'les_test', 'samples': 250, 'split_fingerprint': 'a' * 64}
    a = grid.final_signature(grid.FROZEN_KEY, binding, 'b' * 64)
    b = grid.final_signature(grid.FROZEN_KEY, {**binding, 'split_fingerprint': 'c' * 64}, 'b' * 64)
    assert a != b and a['stage'] == 'emission'
    assert a != grid.final_signature(grid.FROZEN_KEY + '_cal', binding, 'b' * 64, 'd' * 64)
