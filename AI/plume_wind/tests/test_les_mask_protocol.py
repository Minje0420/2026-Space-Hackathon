"""Small artificial append-only/background fixtures; never eligible LES evidence."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import numpy as np
import pytest
import les_runtime as runtime
import verify_les_inputs as verify
from plume_wind.les import canonical_sha, file_sha
from test_les_foundation import _dataset, _register


def bank_fixture(project, monkeypatch):
    folder = project / 'data/backgrounds'; folder.mkdir(parents=True)
    for name in ('background_catalog.json', 'background_split.json', 'crops.npz'):
        (folder / name).write_bytes(('artificial_' + name).encode())
    assets, crops = [], []
    for role in ('train', 'cal', 'val', 'test'):
        for i in range(2):
            hashes = {}
            for product in ('mag1c', 'labelbinary'):
                p = folder / f'{role}_{i}_{product}.fixture'; p.write_bytes(p.name.encode())
                h = file_sha(p); hashes[product] = h
                assets.append({'project_path': p.relative_to(project).as_posix(), 'sha256': h,
                               'role': role, 'flightline': 'flight_' + role})
            crops.append({'id': f'{role}_{i}', 'index': len(crops), 'sha256': canonical_sha([role, i]),
                          'tile': role, 'flightline': 'flight_' + role, 'role': role, 'asset_sha256s': hashes})
    catalog = {'catalog_sha256': file_sha(folder / 'background_catalog.json'),
               'split_sha256': file_sha(folder / 'background_split.json'), 'assets': assets, 'crops': crops,
               'flightlines': {role: ['flight_' + role] for role in ('train', 'cal', 'val', 'test')}}
    monkeypatch.setattr('plume_wind.backgrounds.verify_catalog', lambda project: catalog)
    return catalog


def cohort(project, name, catalog, base=None):
    role = verify._role(name); empty = verify.is_empty(name); n = 2
    folder = project / 'data/les'; folder.mkdir(parents=True, exist_ok=True)
    stem = name if role == 'train' else name + '_seq'
    if base:
        pz, pm, pr = verify._paths(project, base)
        with np.load(pz) as z: payload = {k: z[k].copy() for k in z.files}
        rows = [json.loads(line) for line in pm.read_text().splitlines()]
        receipt = json.loads(pr.read_text())
        entry = json.loads((folder / 'les_fixed_manifest.json').read_text())['entries'][base]
        pair = {'name': base, 'fingerprint': entry['fingerprint'], 'npz_sha256': file_sha(pz), 'meta_sha256': file_sha(pm)}
    else:
        payload = {'clean': np.zeros((n, 3, 128, 128), np.float32),
                   'flow': np.full((n, 2, 2, 128, 128), np.nan, np.float16)}
        if role != 'train': payload['flow_bw'] = np.full_like(payload['flow'], np.nan)
        rows = [{'index': i, 'emission_mean_kgph': 0., 'emission_kgph': 0., 'no_plume': True,
                 'motion_truth': 'absent_no_plume', 'source_kind': 'real_background_only', 'les_role': role,
                 'gsd_m': 10., 'source_row': 64., 'source_col': 10.} for i in range(n)]
        receipt = {'schema': 'plume_wind_les_generation_v1', 'status': 'complete', 'protocol_uid': verify.PROTOCOL_UID,
                   'samples': n, 'test_only': True, 'runs': {}, 'source_files': {}, 'config_sha256': None}
        pair = None
    proof = {'schema': 'plume_wind_real_noise_decomposition_v1', 'status': 'measured', 'fixed_variance_fraction': .1,
             'source_files': {'fixture': 'a'*64}, 'analysis_source_sha256': 'b'*64, 'test_only': True}
    used = set()
    mode = 'native' if name.endswith('_native') else 'scaled'
    for i, row in enumerate(rows):
        c = next(c for c in catalog['crops'] if c['id'] == f'{role}_{i}')
        row['background'] = {'crop_id': c['id'], 'crop_index': c['index'], 'crop_sha256': c['sha256'],
            'flightline': c['flightline'], 'tile': c['tile'], 'role': role, 'asset_sha256s': c['asset_sha256s'],
            'seed_entropy': [100, i], 'amplitude': mode, 'same_background_all_frames': True,
            'noise_proof_sha256': canonical_sha(proof)}
        if empty and role != 'train': row['background']['empty_selection'] = 'random' if i == 0 else 'strongest_artifact'
        used.update(c['asset_sha256s'].values())
    payload['noisy'] = payload['clean'] + np.float32(1)
    npz = folder / (stem + '.npz'); np.savez_compressed(npz, **payload)
    mp = folder / (stem + '.meta.jsonl'); mp.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    receipt.update(name=name, role=role, addendum_sha256=verify.ADDENDUM_SHA256, paired_plain=pair,
        background={'role': role, 'catalog_sha256': catalog['catalog_sha256'], 'split_sha256': catalog['split_sha256'],
                    'amplitude': mode, 'asset_sha256s': sorted(used), 'noise_decomposition': proof},
        files={npz.name: file_sha(npz), mp.name: file_sha(mp)})
    rp = folder / 'generation' / (name + '.json'); rp.parent.mkdir(exist_ok=True); rp.write_text(json.dumps(receipt))
    return npz, mp, rp


def rewrite_receipt(path, receipt): path.write_text(json.dumps(receipt))


def test_append_rb_preserves_plain_entry_fingerprint_and_protocol(tmp_path, monkeypatch):
    catalog = bank_fixture(tmp_path, monkeypatch)
    _dataset(tmp_path, 'les_cal'); before = _register(tmp_path, 'les_cal')
    cohort(tmp_path, 'les_cal_rb', catalog, base='les_cal')
    after = _register(tmp_path, 'les_cal_rb')
    assert after['protocol_uid'] == before['protocol_uid'] == verify.PROTOCOL_UID
    assert after['split_fingerprints']['les_cal'] == before['split_fingerprints']['les_cal']
    assert 'data/backgrounds/background_catalog.json' in after['fixed_files']


def test_empty_zero_clean_across_roles_is_not_fabricated_motion_or_scene_leak(tmp_path, monkeypatch):
    catalog = bank_fixture(tmp_path, monkeypatch)
    for name in ('les_cal_empty', 'les_val_empty', 'les_test_empty', 'aux_train_empty_000'):
        cohort(tmp_path, name, catalog); _register(tmp_path, name)
    result = verify.verify_inputs(tmp_path, allow_test_fixtures=True)
    assert result['counts']['aux_train_empty_000'] == 2
    assert result['run_audit']['cross_role_clean_scene_overlap'] == 0


def test_rb_training_allows_only_declared_noisy_extension(tmp_path, monkeypatch):
    catalog = bank_fixture(tmp_path, monkeypatch)
    _dataset(tmp_path, 'aux_train_000'); _register(tmp_path, 'aux_train_000')
    cohort(tmp_path, 'aux_train_rb_000', catalog, base='aux_train_000')
    assert _register(tmp_path, 'aux_train_rb_000')['counts']['aux_train_rb_000'] == 2


@pytest.mark.parametrize('mutation', ['authority', 'pair', 'crop_role', 'truth'])
def test_rb_generation_rejects_authority_pair_scene_and_truth_changes(tmp_path, monkeypatch, mutation):
    catalog = bank_fixture(tmp_path, monkeypatch)
    _dataset(tmp_path, 'les_cal'); _register(tmp_path, 'les_cal')
    npz, mp, rp = cohort(tmp_path, 'les_cal_rb', catalog, base='les_cal')
    receipt = json.loads(rp.read_text())
    if mutation == 'authority': receipt['addendum_sha256'] = '0'*64
    elif mutation == 'pair': receipt['paired_plain']['fingerprint'] = '0'*64
    elif mutation == 'crop_role':
        rows = [json.loads(x) for x in mp.read_text().splitlines()]; rows[0]['background']['role'] = 'test'
        mp.write_text(''.join(json.dumps(r)+'\n' for r in rows)); receipt['files'][mp.name] = file_sha(mp)
    else:
        with np.load(npz) as z: data = {k: z[k].copy() for k in z.files}
        data['flow'][0, 0, 0, 0, 0] = 1; np.savez_compressed(npz, **data); receipt['files'][npz.name] = file_sha(npz)
    rewrite_receipt(rp, receipt)
    with pytest.raises(ValueError): _register(tmp_path, 'les_cal_rb')


@pytest.mark.parametrize('split', ['les_cal_rb', 'les_cal_empty'])
def test_gate_tuning_only_actual_positive_and_empty_calibration(split): runtime.require_gate_tuning_split(split)


@pytest.mark.parametrize('split', ['les_val_rb', 'les_val_empty', 'les_test_empty', 'les_tval_rb_n025', 'les_cal'])
def test_gate_tuning_rejects_validation_final_and_implicit_fallback(split):
    with pytest.raises(ValueError): runtime.require_gate_tuning_split(split)
    if split == 'les_cal': runtime.require_gate_tuning_split(split, allow_plain_fallback=True)


def test_empty_scoring_uses_full_false_alarm_denominator_and_no_relative_q(tmp_path):
    split = object.__new__(runtime.EmptySplit)
    split.name = 'les_val_empty'; split.meta = [{'gsd_m': 5.} for _ in range(300)]; split.truth = np.zeros(300)
    detected = np.zeros(300, bool); detected[:15] = True
    q = np.full(300, np.nan); q[:12] = 0.
    r = runtime.make_empty_record('detector', detected, split, q)
    assert r['all']['n'] == 300 and r['all']['detector_false_alarms_per100'] == 5
    assert r['all']['pipeline_false_alarms_per100'] == 4 and 'success' not in r
    with pytest.raises(ValueError): runtime.make_record('a|b|c|d|e|f|g', q, split)
    with pytest.raises(ValueError): runtime.per_pixel_size(q, split)
    with pytest.raises(ValueError): runtime.write_predictions(tmp_path/'bad.csv', q, split)
    runtime.write_empty_predictions(tmp_path/'empty.csv', detected, split, q)
    assert len((tmp_path/'empty.csv').read_text().splitlines()) == 301
    with pytest.raises(ValueError): runtime.make_empty_record('truncated', detected[:-1], split)


@pytest.mark.parametrize('split', ['les_test_rb', 'les_test_rb_native', 'les_test_empty', 'les_ttest_rb_n200', 'les_ttest_rb_native'])
def test_new_protected_roles_require_journal_and_cannot_calibrate(split):
    assert runtime.protected(split)
    with pytest.raises(ValueError): runtime.require_split_policy(split)
    with pytest.raises(ValueError): runtime.require_split_policy(split, final=True, fit=True)
    runtime.require_split_policy(split, final=True)
