"""Actual producer-to-report path on tiny artificial SERVER CPU observations.

No protected population, learned model or model forward is used. The existing
toy fixture's bypass provider and unchanged physical calculator are retained.
"""
import copy
import json
from types import SimpleNamespace
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import les_pipeline as pipeline
import les_report as report
import les_final as final
from test_les_pipeline import toy_state


@pytest.mark.parametrize('kind', ['raw', 'corrected', 'all', 'empty', 'canonical_fixed', 'canonical_e05', 'canonical_lk'])
def test_actual_wave_producer_is_consumable_by_actual_full_report(tmp_path, monkeypatch, kind):
    project, state, split = toy_state(tmp_path, monkeypatch)
    key = 'toy_fixture|median|strict|none|thresh|fb0|ime'
    if kind.startswith('canonical_'):
        # Real config naming and method/report/final contracts, with explicitly
        # artificial image-derived providers; this is not a frozen-weight test.
        name, key = {'canonical_fixed': ('fixed_v3_bypass', pipeline.grid.FROZEN_KEY),
                     'canonical_e05': ('e05_bypass', pipeline.grid.E05_KEY),
                     'canonical_lk': ('lk_bypass', pipeline.grid.LK_KEY)}[kind]
        config = Path(__file__).resolve().parents[1] / 'configs/les_pipeline' / (name + '.json')
        spec = pipeline.runtime.read_json(config)
        state['profile'].update(tag=spec['tag'], specification=spec)
        state['spec_path'].write_text(json.dumps({**spec, 'test_only': True}))
        state['profile']['spec'] = pipeline.reference(state['spec_path'], project)
        if kind == 'canonical_fixed':
            state['providers']['regressors'] = {'rg': object()}
            monkeypatch.setattr(pipeline.nets, 'apply_regress', lambda *_a, **_kw: 100.)
            state['providers']['velocity'] = lambda *_a: ({'wmedian|strict': [2., 0.]}, None)
    # Expose the actual producer and unchanged scorer source as final resolver
    # dependencies, exactly as a production builder does, without model loads.
    source = project / 'scripts/les_pipeline.py'
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(Path(pipeline.__file__).read_bytes())
    state['profile']['source_files']['scripts/les_pipeline.py'] = pipeline.record(source)
    state['profile']['dependency_files'] = copy.deepcopy(state['profile']['source_files'])
    state['profile_sha256'] = pipeline.digest_json(state['profile'])
    bank = None
    if kind == 'empty':
        original = type(split)
        class Empty(original):
            def __init__(self, *_args):
                super().__init__()
                self.name = 'les_val_empty'
                self.truth = np.zeros(len(self), np.float64)
                self.clean = np.zeros_like(self.clean)
                self.binding = {**self.binding, 'split': self.name}
                self.subsets = {}
        split = Empty()
        monkeypatch.setattr(pipeline.runtime, 'EmptySplit', Empty)
    if kind in ('corrected', 'all'):
        raw_signature = pipeline.method_signature(key, state['profile_sha256'])
        bank = {'schema': pipeline.BANK_SCHEMA, 'pipeline_profile_sha256': state['profile_sha256'],
                'fit_split': 'les_cal_rb', 'samples': 300,
                'binding': {'protocol_uid': 'artificial_fixture', 'split': 'les_cal_rb'},
                'entries': {key: {'key': key, 'raw_method_sha256': pipeline.digest_json(raw_signature),
                                  'factor': 1.25, 'samples': 300, 'valid_positive_predictions': 300}}}
    # Only the fixed scalar bank lookup is artificial. CSV writing, actual
    # physics, result/manifest production and both validators are real calls.
    if bank is not None:
        pipeline.new_json(pipeline.bank_path(state['profile_sha256'], project), bank)
    monkeypatch.setattr(pipeline, 'load_bank', lambda *_a, **_kw: copy.deepcopy(bank))
    output = project / 'outputs/les/results' / ('end_to_end_' + kind)
    only = key + '_cal' if kind == 'corrected' else None if kind == 'all' else key
    args = SimpleNamespace(spec=str(state['spec_path']), split=split.name, device='cpu', fit=False,
                           final=False, only=only, output_dir=str(output), operation_id=None,
                           stage='C', mask_stage='M4')
    pipeline.execute(args)
    facts = report.Facts(split)
    values, ref = report.load_wave(output, {split.name: facts}, project)
    manifest = pipeline.runtime.read_json(output / 'run_manifest.json')
    assert manifest['combinations'] == len(values) > 0
    assert ref['path'].endswith('/run_manifest.json')
    assert all(item['input_binding'] == split.binding and item['method']['family'] == pipeline.FAMILY for item in values)
    assert all(item['record']['method_binding_sha256'] == pipeline.digest_json(item['record']['method_signature']) for item in values)
    assert all(item['reference']['path'].endswith('/results.json') for item in values)
    if kind == 'empty':
        assert len(values) == 1 and values[0]['eligible'] is False
        assert values[0]['record']['all']['n'] == len(split)
        assert values[0]['record']['positive_q_success_applicable'] is False
        assert 'subsets' not in values[0]['record']
    else:
        assert all(item['record']['subsets']['all']['n'] == len(split) and item['eligible'] is True for item in values)
    if kind == 'corrected':
        assert len(values) == 1 and values[0]['record']['calibration_applied'] is True
        assert values[0]['method']['calibration_entry_sha256'] == pipeline.digest_json(bank['entries'][key])
    if kind == 'all':
        assert len(values) == len(pipeline.method_keys(state['profile'])) + 1
        assert any(item['record']['key'] == key + '_cal' for item in values)
        assert any(item['record']['key'] == key for item in values)
    if kind != 'empty':
        selected = next(item for item in values if item['record']['key'] == (key + '_cal' if kind == 'corrected' else key))
        method = final.resolve_method(selected, {}, project)
        assert method['velocity'] is None and method['preflight_no_prediction'] is True
        assert method['key'] == selected['record']['key']
        argv = final.method_arguments(method, 'les_test_rb', 'artificial_once', 'outputs/les/results/final_artificial', project)
        assert '--final' in argv and argv[argv.index('--only') + 1] == method['key']
    # Changing the producer's actual combination inventory is rejected by the
    # real report entrypoint, not merely by a mocked callback.
    manifest['combinations'] += 1
    (output / 'run_manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='combination wave'):
        report.load_wave(output, {split.name: facts}, project)
