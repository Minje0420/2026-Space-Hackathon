"""Explicitly artificial metadata for the isolated baseline adapter fixtures."""
import copy
import json
from pathlib import Path

import les_real as real
import les_real_baselines as baseline
import les_runtime as runtime


def prepare_baselines(inferred):
    p = inferred['prepared']['root']; monkeypatch = inferred['monkeypatch']
    def save(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, sort_keys=True))
    for name in baseline.PINS:
        if name == 'outputs/v3/selection_seal.json':
            continue
        path = p / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('Artificial baseline dependency only: ' + name)
    (p / 'scripts/les_real_baselines.py').write_text('# Artificial source identity fixture, never actual runtime code\n')
    config = {'emission': {'mask_sigma': 2., 'mask_smooth_px': 1.5, 'near_source_px': 6.,
                          'band_start_px': 3., 'nominal_plume_height_m': 300.}}
    save(p / 'configs/v2.json', config)
    rg = p / 'outputs/v3/aux/rg_w32_s7'
    save(rg / 'completion.json', {'status': 'complete', 'task': 'regress', 'smoke': False,
        'val_split': 'cal300', 'val_count': 300, 'checkpoint_sha256': runtime.file_record(rg / 'best.pt')['sha256']})
    pins = {name: runtime.file_record(p / name)['sha256'] for name in baseline.PINS if name != 'outputs/v3/selection_seal.json'}
    plan_path = p / 'verification/final_once/LES_TRANSITION_PLAN.json'
    save(plan_path, {'key': baseline.KEYS['oldbest'], 'holds': pins})
    save(p / 'outputs/v3/selection_seal.json', {'key': baseline.KEYS['oldbest'],
        'plan_path': plan_path.relative_to(p).as_posix(), 'plan_sha256': runtime.file_record(plan_path)['sha256']})
    pins['outputs/v3/selection_seal.json'] = runtime.file_record(p / 'outputs/v3/selection_seal.json')['sha256']
    monkeypatch.setattr(baseline, 'PINS', pins)
    refs = {}; cache_shas = {}
    for component, vector in [('selected', [3., 1.]), ('e05', [2., 0.]), ('lk', [1.5, .5])]:
        weights = {} if component == 'lk' else {'outputs/v2/e05_large_plume09_30k/best.pt': pins['outputs/v2/e05_large_plume09_30k/best.pt']}
        if component == 'selected':
            weights = {name: pins[name] for name in ['outputs/v2/e06_large_data8000_plume09_30k/best.pt',
                                                    'outputs/v3/aux/dn_w32_s7/best.pt']}
        rows = []
        for scale in [1, 2, 3, 4, 8]:
            rows.append({'scale': scale, 'shape_hw': [max(1, real.SHAPE[1] // scale), max(1, real.SHAPE[2] // scale)],
                'gsd_m': 2.5 * scale, 'variant': 'wmedian|strict' if component == 'selected' else 'median|strict',
                'status': 'ok', 'east_north_mps': list(vector), 'prior_replacements': 0,
                'pairs': [{'pair': [0, 1], 'dt_s': 15.}, {'pair': [1, 2], 'dt_s': 12.}]})
        cache = {'schema': 'plume_wind_les_transition_real_component_v1', 'status': 'complete',
            'component': component, 'frames_sha256': real.FIXED_FILES['data/real/native_2p5m/frames.npy'],
            'metadata_sha256': real.FIXED_FILES['data/real/native_2p5m/metadata.json'],
            'seal_sha256': pins['outputs/v3/selection_seal.json'],
            'control_sha256': pins['verification/final_once/les_real_component_server.py'],
            'full_q_pipeline_validated': False, 'q_estimated_kg_h': None, 'source_rc_used': False,
            'true_q_used': False, 'real_emission_accuracy_claim': False, 'real_flow_accuracy_claim': False,
            'weight_sha256': weights, 'scales': rows}
        path = p / 'outputs/v3/real/les_transition' / (component + '.json'); save(path, cache)
        refs[component] = real.reference(path, p); cache_shas[component] = refs[component]['sha256']
    monkeypatch.setattr(baseline, 'CACHE_SHA', cache_shas)
    request = runtime.read_json(inferred['prepared']['request'])
    request['baseline_references'] = [{'role': role, 'reference': refs[role]} for role in ['e05', 'lk']]
    request['conditional_baselines'] = {'schema': baseline.REQUEST_SCHEMA, 'native_scale': 1,
                                     'keys': copy.deepcopy(baseline.KEYS), 'cached_components': refs}
    save(inferred['prepared']['request'], request)
    return refs
