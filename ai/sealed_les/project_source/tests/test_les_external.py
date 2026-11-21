"""Server-only artificial fixtures; these are never scientific evaluation data."""
import json
from pathlib import Path
import sys

import h5py
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import les_external as external
from verify_les_inputs import ProtocolError, verify_inputs


def raw_sources(tmp_path):
    folder = tmp_path / 'mock_raw'
    folder.mkdir()
    paths = [folder / f'Simulated_Methane_Plume_Num{i}.nc' for i in range(1, 11)]
    for i, path in enumerate(paths):
        path.write_bytes(f'artificial-control-fixture-{i}'.encode())
    return folder, {path.name: external.sha256_file(path) for path in paths}


def fixture_construct(files, cfg):
    n = 60
    clean = np.broadcast_to(np.arange(1, n + 1, dtype=np.float32)[:, None, None, None],
                            (n, 3, 128, 128)).copy()
    flow = np.zeros((n, 2, 2, 128, 128), dtype=np.float16)
    meta = [{'index': i, 'source_kind': 'external_simulation', 'external_file': files[i // 6].name,
             'external_frames': [40 + i % 6, 42 + i % 6, 44 + i % 6],
             'emission_mean_kgph': 100.0, 'gsd_m': 30.0, 'snr': 5.0} for i in range(n)]
    return {'clean': clean, 'noisy': clean.copy(), 'flow': flow, 'flow_bw': np.full_like(flow, np.nan)}, meta, {
        path.name: external.sha256_file(path) for path in files}


def test_original_six_window_policy_and_nominal_only_velocity(tmp_path):
    path = tmp_path / 'Simulated_Methane_Plume_Num1.nc'
    a = np.zeros((100, 128, 128), dtype=np.float32)
    for t in range(100):
        a[t, 50, 35] = 10 * (t + 1)
        a[t, 50, 36:75] = np.linspace(5.0, 0.1, 39) * (t + 1)
    with h5py.File(path, 'w') as f:
        dataset = f.create_dataset('Plume', data=a, compression='gzip')
        for name, value in {'Q': '100 kg/h', 'Wind Speed': '5 m/s',
                            'Spatial Resolution': '30 m', 'Temporal Resolution': '5 s'}.items():
            dataset.attrs[name] = value
    payload, meta, sources = external._construct([path], external.load_config(ROOT / 'configs/v2.json'))
    assert payload['clean'].shape == (6, 3, 128, 128)
    assert payload['clean'].dtype == payload['noisy'].dtype == np.float32
    assert np.isnan(payload['flow_bw']).all()
    assert not payload['flow'].any()
    assert [m['index'] for m in meta] == list(range(6))
    assert all(m['velocity_truth'] == 'nominal' for m in meta)
    assert all(m['external_frames'][0] >= 40 and m['external_frames'][-1] < 100 for m in meta)
    assert all(m['emission_mean_kgph'] == 100 and m['gsd_m'] == 30 for m in meta)
    assert sources == {path.name: external.sha256_file(path)}


def test_external_complete_registration_is_once_only_and_artificial_ineligible(tmp_path, monkeypatch):
    source, expected = raw_sources(tmp_path)
    project = tmp_path / 'isolated_project'
    monkeypatch.setattr(external, '_construct', fixture_construct)
    receipt = external.generate_external(source, ROOT / 'configs/v2.json', project=project,
                                        expected_sources=expected, test_only=True)
    assert receipt['samples'] == 60 and receipt['test_only'] is True
    status = json.loads((project / 'outputs/les_generation/gf5.status.json').read_text())
    assert status['status'] == 'complete'
    verified = verify_inputs(project, required_splits=['gf5'], allow_test_fixtures=True)
    assert verified['counts']['gf5'] == 60
    with pytest.raises(ProtocolError, match='fixture registry|artificial|fixture'):
        verify_inputs(project, required_splits=['gf5'])
    original = external.sha256_file(project / 'data/external/gf5_seq.npz')
    with pytest.raises(ValueError, match='never regenerate'):
        external.generate_external(source, ROOT / 'configs/v2.json', project=project,
                                   expected_sources=expected, test_only=True)
    assert external.sha256_file(project / 'data/external/gf5_seq.npz') == original
    meta = project / 'data/external/gf5_seq.meta.jsonl'
    meta.write_bytes(meta.read_bytes() + b'\n')
    with pytest.raises(ProtocolError, match='frozen LES input changed'):
        verify_inputs(project, allow_test_fixtures=True)


def test_failed_external_generation_preserves_claim_and_never_retries(tmp_path, monkeypatch):
    source, expected = raw_sources(tmp_path)
    project = tmp_path / 'failed_project'
    def fail(*args):
        raise ValueError('deliberate fixture construction failure')
    monkeypatch.setattr(external, '_construct', fail)
    with pytest.raises(ValueError, match='deliberate fixture'):
        external.generate_external(source, ROOT / 'configs/v2.json', project=project,
                                   expected_sources=expected, test_only=True)
    claim = project / 'outputs/les_generation/gf5.claim.json'
    assert claim.exists()
    assert not (project / 'data/external/gf5_seq.npz').exists()
    assert json.loads((claim.parent / 'gf5.status.json').read_text())['status'] == 'failed'
    with pytest.raises(FileExistsError):
        external.generate_external(source, ROOT / 'configs/v2.json', project=project,
                                   expected_sources=expected, test_only=True)


def test_uploaded_source_hash_mismatch_stops_before_any_generation(tmp_path):
    source, expected = raw_sources(tmp_path)
    next(source.iterdir()).write_bytes(b'changed artificial input')
    project = tmp_path / 'never_started'
    with pytest.raises(RuntimeError, match='never refresh hashes'):
        external.generate_external(source, ROOT / 'configs/v2.json', project=project,
                                   expected_sources=expected, test_only=True)
    assert not (project / 'outputs').exists()
