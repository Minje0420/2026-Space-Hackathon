"""Artificial complete-wave/ranking fixtures; no real LES or model inference."""
import copy
import json
from pathlib import Path
import shutil
import sys
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import les_report as report
import les_grid as grid
import les_runtime as runtime

class Split:
    def __init__(self, name='les_val', n=600, gsds=None):
        self.name = name
        self.meta = [{'index': i, 'gsd_m': (gsds[i] if gsds else (2.5 if i < n//2 else 10.0)), 'snr': 2.0 if i % 3 == 0 else 5.0} for i in range(n)]
        self.truth = np.full(n, 100.0)
        self.subsets = runtime.subset_masks(self.meta)
        self.binding = {'schema': 'plume_wind_les_input_binding_v1', 'protocol_uid': 'artificial', 'split': name,
                        'samples': n, 'role': runtime.ROLES[name], 'source_kind': 'les_synthetic', 'split_fingerprint': 'a'*64}
        self.held = {}
    def __len__(self):
        return len(self.meta)

def record(split, key='flow|median|strict|none|thresh|fb0|ime', values=None):
    values = np.full(len(split), 100.0) if values is None else values
    row = runtime.make_record(key, values, split)
    row['per_pixel_size'] = runtime.per_pixel_size(values, split)
    row.update(method_signature={'key': key}, method_binding_sha256=runtime.digest_json({'key': key}),
               calibration_applied=False, calibration_entry_sha256=None, diagnostic_only=False, eligible_for_selection=True)
    return row

def item(split, successes, *, key='flow|median|strict|none|thresh|fb0|ime', gross=0, eligible=True):
    source = Split(split, runtime.COUNTS[split])
    values = np.full(len(source), np.nan)
    values[:successes] = 100.0
    values[successes:successes+gross] = 300.0
    row = record(source, key, values)
    return {'split': split, 'stage': 'C', 'eligible': eligible, 'record': row, 'reference': {'path': 'fixture'}, 'input_binding': source.binding}

def test_missing_outputs_remain_failures_in_all_group_denominators():
    split = Split()
    values = np.full(600, 100.0);values[0] = np.nan
    row = record(split, values=values)
    report.validate_record(row, report.Facts(split))
    assert row['subsets']['all']['n'] == 600 and row['subsets']['all']['success']['20'] == 599
    assert row['per_pixel_size']['2.5']['no_output'] == 1
    bad = copy.deepcopy(row);bad['subsets']['all']['n'] = 599
    with pytest.raises(ValueError, match='denominator'):
        report.validate_record(bad, report.Facts(split))

def test_30m_external_pixel_group_is_retained():
    split = Split('gf5', 60, [30.0]*60)
    row = record(split)
    report.validate_record(row, report.Facts(split))
    assert set(row['per_pixel_size']) == {'30'}

@pytest.mark.parametrize('mutation', ['tolerance', 'gross', 'extra_gsd', 'drop_subset', 'group_denominator', 'hidden_no_output'])
def test_corrupt_or_filtered_metric_vectors_are_rejected(mutation):
    split = Split();row = record(split)
    if mutation == 'tolerance':row['subsets']['all']['success'].pop('15')
    if mutation == 'gross':row['subsets']['all']['wrong_over_50pct'] = 1
    if mutation == 'extra_gsd':row['per_pixel_size']['30'] = copy.deepcopy(row['per_pixel_size']['10'])
    if mutation == 'drop_subset':row['subsets'].pop('snr_ge4')
    if mutation == 'group_denominator':row['per_pixel_size']['10']['n'] -= 1
    if mutation == 'hidden_no_output':row['per_pixel_size']['10']['no_output'] = 1
    with pytest.raises(ValueError):report.validate_record(row, report.Facts(split))

def test_general_selection_uses_only_les_val_then_fewer_gross_errors():
    values = [item('les_val', 400, gross=20), item('les_val', 400, gross=10, key='better|median|strict|none|thresh|fb0|ime'),
              item('les_test', 250), item('val600', 600), item('les_tval_n025', 300), item('les_val', 600, eligible=False)]
    assert report.choose_general(values)['record']['key'].startswith('better|')

def test_target_requires_all_four_noise_levels_and_uses_frozen_equal_macro():
    partial = [item(split, 299, key='partial|median|strict|none|thresh|fb0|ime') for split in report.TARGETS[:3]]
    complete = [item(split, count) for split, count in zip(report.TARGETS, (300, 240, 180, 120))]
    best, incomplete = report.choose_target(partial + complete)
    assert best['key'].startswith('flow|') and best['macro_within20'] == pytest.approx(.7)
    assert len(incomplete) == 1 and incomplete[0]['missing_splits'] == [report.TARGETS[-1]]
    assert report.choose_target(partial)[0] is None

def test_complete_target_all_abstentions_still_reports_finite_json_and_zero_success():
    best, incomplete = report.choose_target([item(split, 0) for split in report.TARGETS])
    assert best['macro_within20'] == 0 and best['mean_median_absolute_relative_error'] is None and not incomplete
    json.dumps(best, allow_nan=False)

def test_dedup_preserves_stage_membership_and_rejects_key_reuse_with_different_result():
    a = item('les_val', 400);a['stage'] = 'A'
    c = copy.deepcopy(a);c['stage'] = 'C'
    values, count = report.deduplicate([a, c])
    assert count == 1 and values[0]['stages'] == ['A', 'C']
    changed = copy.deepcopy(c);changed['record']['subsets']['all']['success']['20'] -= 1
    with pytest.raises(ValueError, match='reused method key'):
        report.deduplicate([a, changed])

def test_oracle_velocity_cannot_become_eligible_by_alias_or_flag():
    split = report.Facts(Split())
    row = record(Split());row['method_signature']['diagnostic_only'] = False
    table = {'profile': {'method': 'oracle', 'diagnostic_only': True}, 'diagnostic_only': True}
    with pytest.raises(ValueError, match='Oracle lineage'):
        report.eligible(row, table, split)

def test_selection_rule_is_written_once_and_cannot_change_after_results(tmp_path):
    first = report.freeze_rule(tmp_path)
    assert report.freeze_rule(tmp_path) == first
    path = tmp_path / first['path']
    altered = json.loads(path.read_text());altered['target']['objective'] = 'cherry-picked-noise'
    path.write_text(json.dumps(altered))
    with pytest.raises(ValueError, match='cannot change'):
        report.freeze_rule(tmp_path)

@pytest.fixture
def wave(tmp_path, monkeypatch):
    split = Split();facts = report.Facts(split)
    monkeypatch.setattr(report, 'split_facts', lambda _: facts)
    profile = {'protocol_uid': 'artificial', 'method': 'lk', 'diagnostic_only': False,
               'variant_rules': {'median|strict': {'rule': 'fixture'}}}
    table = {'tag': 'flow', 'profile': profile, 'profile_sha256': runtime.digest_json(profile), 'diagnostic_only': False}
    monkeypatch.setattr(report.velocity, 'validate_table', lambda data, *_args, **_kwargs: data)
    table_path = tmp_path / 'outputs/les/velocity/les_val/flow.json';table_path.parent.mkdir(parents=True);table_path.write_text(json.dumps(table))
    out = tmp_path / 'outputs/les/results/les_val/artificial';out.mkdir(parents=True)
    sources = grid.source_files({})
    for relative in sources:
        dest = out / 'source_snapshot' / relative;dest.parent.mkdir(parents=True, exist_ok=True);shutil.copyfile(ROOT / relative, dest)
    code = grid.runtime_binding()
    sig = grid.method_signature('flow|median|strict|none|thresh|fb0|ime', table, {}, code, {})
    row = record(split);row.update(method_signature=sig, method_binding_sha256=runtime.digest_json(sig))
    info = {'schema': runtime.RESULT_SCHEMA, 'family': 'les_emission_grid', 'status': 'complete', 'stage': 'C', 'split': 'les_val',
            'samples': 600, 'input_binding': split.binding, 'protocol_uid': 'artificial', 'source_kind': 'les_synthetic', 'hypothesis': False,
            'noise_scale': 1.0, 'source_files': sources, 'runtime': code, 'aux': {}, 'calibration_snapshot': None, 'calibration_version': 0,
            'final': False, 'only': None, 'final_operation': None}
    grid.new_json(out / 'attempt.json', {'status': 'started'})
    grid.new_json(out / 'flow.json', {**info, 'velocity': {'path': table_path.relative_to(tmp_path).as_posix(), **runtime.file_record(table_path),
                  'profile_sha256': table['profile_sha256']}, 'records': [row]})
    files = {p.relative_to(out).as_posix(): runtime.file_record(p) for p in out.rglob('*') if p.is_file()}
    grid.new_json(out / 'run_manifest.json', {**info, 'schema': grid.MANIFEST_SCHEMA, 'records_files': ['flow.json'], 'files': files, 'combinations': 1})
    return tmp_path, out

def test_complete_wave_verifies_actual_member_and_source_hashes(wave):
    project, out = wave
    items, reference = report.load_wave(out, {}, project)
    assert len(items) == 1 and items[0]['eligible'] is True and reference['path'].endswith('run_manifest.json')
    with (out / 'flow.json').open('a') as stream:stream.write(' ')
    with pytest.raises(ValueError, match='member SHA'):
        report.load_wave(out, {}, project)

def test_extra_uninventoried_wave_file_is_rejected(wave):
    project, out = wave
    (out / 'untracked.json').write_text('{}')
    with pytest.raises(ValueError, match='omitted/extra'):
        report.load_wave(out, {}, project)
