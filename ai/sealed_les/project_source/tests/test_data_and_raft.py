import json

import numpy as np
import pytest

from plume_wind.data import EVAL_SPLITS, SPLIT_ORDER, Split, generation_hash, noisy_hash, sha256_file
from plume_wind.raft_model import normalize_pair


# ---------- prepared data ----------

def test_manifest_matches_files_and_config(cfg, data_dir):
    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["source_kind"] == "synthetic"
    assert manifest["generation_sha256"] == generation_hash(cfg)
    for name in SPLIT_ORDER:
        entry = manifest["splits"][name]
        assert entry["count"] == cfg["splits"][name]
        assert sha256_file(data_dir / f"{name}.npz") == entry["npz_sha256"]
        assert sha256_file(data_dir / f"{name}.meta.jsonl") == entry["meta_sha256"]


@pytest.mark.parametrize("name", EVAL_SPLITS)
def test_fixed_evaluation_noise_reproduces(data_dir, name):
    split = Split(data_dir, name)
    hashes = json.loads((data_dir / f"{name}.noise_sha256.json").read_text(encoding="utf-8"))
    assert len(hashes) == len(split)
    for i in range(0, len(split), max(len(split) // 12, 1)):
        assert noisy_hash(split, i) == hashes[i]


def test_splits_are_disjoint_draws(data_dir):
    seen = {}
    for name in SPLIT_ORDER:
        for m in Split(data_dir, name).meta:
            key = (round(m["wind_speed_mps"], 9), round(m["wind_toward_deg"], 9), round(m["emission_kgph"], 6))
            assert key not in seen, f"{name}[{m['index']}] duplicates {seen[key]}"
            seen[key] = (name, m["index"])


def test_split_shapes_and_truth(cfg, data_dir):
    split = Split(data_dir, "val")
    size = cfg["grid"]["size"]
    assert split.clean.shape == (len(split), 3, size, size) and split.flow.shape == (len(split), 2, 2, size, size)
    assert np.isfinite(split.clean).all() and np.isfinite(split.flow).all()
    assert all(m["source_kind"] == "synthetic" for m in split.meta)
    par = Split(data_dir, "stress_parallax")
    diff = par.truth_flow(0, 0) - par.physical_truth_flow(0, 0)
    assert np.ptp(diff[0]) < 1e-5 and abs(diff[0].mean()) + abs(diff[1].mean()) > 0.1


def test_normalize_pair_range():
    rng = np.random.default_rng(0)
    a, b = rng.standard_normal((2, 32, 32)).astype(np.float32) * 500
    na, nb = normalize_pair(a, b, 99.5)
    assert na.dtype == np.float32 and np.abs(na).max() <= 1.0 and np.abs(nb).max() <= 1.0


# ---------- torch path (runs on the server; skipped where torch is absent) ----------

def test_sequence_loss_and_epe():
    torch = pytest.importorskip("torch")
    from plume_wind.raft_model import endpoint_error, sequence_loss

    target = torch.zeros(1, 2, 8, 8)
    valid = torch.zeros(1, 8, 8)
    valid[0, :4] = 1.0
    preds = [torch.full((1, 2, 8, 8), 2.0), torch.full((1, 2, 8, 8), 1.0)]
    # per valid pixel L1: 4 then 2, weights 0.8 and 1.0
    assert float(sequence_loss(preds, target, valid, 0.8)) == pytest.approx(0.8 * 4 + 2)
    total, count = endpoint_error(preds[-1], target, valid)
    assert count == 32 and total / count == pytest.approx(2 ** 0.5)
    assert float(sequence_loss(preds, target, torch.zeros(1, 8, 8), 0.8)) == 0.0


def test_pair_dataset_and_raft_forward(cfg, data_dir):
    torch = pytest.importorskip("torch")
    pytest.importorskip("torchvision")
    from plume_wind.raft_model import PairDataset, build_raft, raft_flow_fn

    split = Split(data_dir, "val")
    ds = PairDataset(split, cfg, train=True, limit=4, seed=1)
    a, b, flow, valid = ds[3]
    s = cfg["raft"]["input_upsample"] * cfg["grid"]["size"]
    assert a.shape == (3, s, s) and b.shape == (3, s, s) and flow.shape == (2, s, s) and valid.shape == (s, s)
    assert float(a.abs().max()) <= 1.0 and set(torch.unique(valid).tolist()) <= {0.0, 1.0}
    fixed = PairDataset(split, cfg, train=False, limit=4)
    assert torch.equal(fixed[2][0], fixed[2][0])
    # the evaluation target is the stored truth scaled to the upsampled grid
    up = cfg["raft"]["input_upsample"]
    truth = split.truth_flow(1, 0)
    assert float(fixed[2][2].abs().max()) == pytest.approx(up * float(np.abs(truth).max()), rel=0.05)

    model = build_raft("raft_small", pretrained=False)
    out = raft_flow_fn(model, cfg)(split.noisy_frames(0)[0], split.noisy_frames(0)[1])
    assert out[0].shape == (2, cfg["grid"]["size"], cfg["grid"]["size"]) and out[1] is None
    assert np.isfinite(out[0]).all()


def test_checkpoint_without_updates_is_rejected(cfg, tmp_path):
    torch = pytest.importorskip("torch")
    pytest.importorskip("torchvision")
    from plume_wind.raft_model import build_raft, load_checkpoint

    model = build_raft("raft_small", pretrained=False)
    path = tmp_path / "untrained.pt"
    torch.save({"model": model.state_dict(), "config": cfg, "optimizer_steps": 0}, path)
    with pytest.raises(ValueError):
        load_checkpoint(path)
