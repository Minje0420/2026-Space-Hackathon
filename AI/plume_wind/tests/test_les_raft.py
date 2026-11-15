"""Weak-LES forward-label contracts. All arrays are artificial CPU fixtures."""
import copy
import json
from pathlib import Path

import numpy as np
import pytest
import torch

from plume_wind import les_raft
from plume_wind import raft_model


ROOT = Path(__file__).resolve().parents[1]


def cfg():
    c = json.loads((ROOT / "configs/v2.json").read_text())
    c["raft"].update(input_upsample=1, iterations=2)
    return c


def arrays(size=32):
    r, c = np.mgrid[:size, :size]
    plume = np.exp(-((r - size/2)**2 + (c - size/2)**2) / 30.0).astype(np.float32) * 20
    frames = np.stack([plume + i for i in range(3)])
    forward = np.zeros((2, 2, size, size), np.float32)
    forward[:, 0], forward[:, 1] = 2.0, 3.0
    return frames, forward


@pytest.mark.parametrize("code,want", [(0, (2, 3)), (1, (-2, 3)), (2, (2, -3)), (4, (3, 2)), (7, (-3, -2))])
def test_spatial_transforms_keep_forward_time_and_transform_vectors(code, want):
    images, forward = arrays()
    a, b, target, valid = les_raft.weak_pair(images, images, forward, 0, cfg(), spatial_code=code)
    assert float(b.mean()) > float(a.mean())  # no time reversal is allowed
    assert float(target[0].mean()) == pytest.approx(want[0])
    assert float(target[1].mean()) == pytest.approx(want[1])
    assert valid.sum() > 0


def test_only_forward_adjacent_pairs_and_nonempty_support_are_accepted():
    images, forward = arrays()
    with pytest.raises(ValueError, match="forward"):
        les_raft.weak_pair(images, images, forward, 2, cfg())
    with pytest.raises(ValueError, match="empty"):
        les_raft.weak_pair(images * 0, images * 0, forward, 0, cfg())
    forward[:] = np.nan
    with pytest.raises(ValueError, match="empty"):
        les_raft.weak_pair(images, images, forward, 0, cfg())


def test_forward_loader_never_accesses_backward_arrays(tmp_path, monkeypatch):
    folder = tmp_path / "data/les"
    (folder / "generation").mkdir(parents=True)
    for filename, payload in (("aux_train_000.npz", "artificial npz stub"), ("generation/aux_train_000.json", "{}")):
        (folder / filename).write_text(payload)
    meta = {"les_role": "train", "flow_truth": "instantaneous_flux_over_column", "backward_flow_truth": "none"}
    (folder / "aux_train_000.meta.jsonl").write_text(json.dumps(meta) + "\n")
    files = {"data/les/" + n: les_raft.record(folder / n) for n in ("aux_train_000.npz", "aux_train_000.meta.jsonl", "generation/aux_train_000.json")}
    touched = []
    class ForwardArchive:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def __getitem__(self, key):
            touched.append(key)
            if key == "clean":
                return np.ones((1, 3, 128, 128), np.float32)
            if key == "flow":
                return np.zeros((1, 2, 2, 128, 128), np.float16)
            raise AssertionError("backward truth must never be read")
    monkeypatch.setattr(les_raft.np, "load", lambda *a, **k: ForwardArchive())
    clean, flow, _ = les_raft.load_forward_cohort(tmp_path, ["aux_train_000.npz"], {"training_files": files})
    assert touched == ["clean", "flow"] and len(clean) == len(flow) == 1


def test_official_random_raft_small_forward_backward_is_finite_cpu_only():
    # Untrained official model, synthetic128px tensors: no old model/event data.
    torch.manual_seed(4)
    model = raft_model.build_raft("raft_small", pretrained=False).cpu().train()
    images, target = arrays(128)
    a, b, flow, mask = les_raft.weak_pair(images, images, target, 0, cfg())
    predicted = model(a[None], b[None], num_flow_updates=2)
    loss = raft_model.sequence_loss(predicted, flow[None], mask[None], 0.8)
    loss.backward()
    assert torch.isfinite(loss) and predicted[-1].shape == (1, 2, 128, 128)
    assert any(p.grad is not None for p in model.parameters())
    assert all(torch.isfinite(p.grad).all() for p in model.parameters() if p.grad is not None)


def test_weak_proxy_is_not_epe_or_a_partial_case_score():
    assert les_raft.PROXY_METRIC.endswith("proxy_not_epe")
    images, forward = arrays()
    class NeverPredict(torch.nn.Module):
        def forward(self, *a, **k):
            raise AssertionError("partial calibration must fail before inference")
    with pytest.raises(ValueError, match="all300"):
        les_raft.proxy_report(NeverPredict(), images[None], images[None], forward[None], cfg(), "cpu")


def test_d_initializer_and_loader_do_not_accept_arbitrary_or_toy_models(tmp_path):
    fake = tmp_path / "random.pt"
    torch.save({"model": {}}, fake)
    with pytest.raises(ValueError, match="exact frozen"):
        les_raft.initialize_raft(fake, tmp_path)
    with pytest.raises(ValueError, match="best.pt"):
        les_raft.load_les_raft(fake, project=tmp_path)
