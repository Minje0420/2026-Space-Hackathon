"""Ineligible D-stage toy optimization/resume; never a physical performance test."""
import copy
from pathlib import Path
import sys

import numpy as np
import pytest
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
import train_les_raft as trainer
from plume_wind import les_raft
from plume_wind.les_nets import state_sha256
from test_les_raft import arrays, cfg


class TinyForward(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.head = torch.nn.Conv2d(6, 2, 1)
    def forward(self, a, b, num_flow_updates=2):
        pred = self.head(torch.cat([a, b], 1))
        return [pred * (i + 1) / num_flow_updates for i in range(num_flow_updates)]


class ToyCal:
    def __init__(self, clean):
        self.clean, self.noisy = clean.copy(), clean.copy()
    def __len__(self):
        return len(self.clean)
    def verify_held(self):
        pass


def args(**changes):
    a = trainer.parser().parse_args(["--name", "D_toy", "--init", "not_a_production_initializer", "--train-shards", "aux_train_000.npz",
        "--device", "cpu", "--steps", "2", "--batch-size", "1", "--eval-every", "1", "--save-every", "1",
        "--patience-evals", "0", "--num-workers", "0"])
    for key, value in changes.items():
        setattr(a, key, value)
    return a


def fixture(out):
    images, target = arrays()
    torch.manual_seed(13)
    model = TinyForward()
    clean, forward = np.stack([images, images]), np.stack([target, target])
    return {"clean": clean, "forward": forward, "model": model, "config": cfg(),
            "initializer": {"kind": "clearly_ineligible_toy", "state_sha256": state_sha256(model.state_dict())},
            "cal": ToyCal(clean), "cal_forward": forward, "out": out}


def test_d_toy_optimizes_forward_proxy_and_is_never_production_eligible(tmp_path):
    out = tmp_path / "toy"
    result = trainer.run_training(args(), fixture=fixture(out))
    assert result["schema"] == "plume_wind_les_raft_fixture_completion_v1" and result["test_only"]
    assert result["forward_truth"] == "approximate" and result["backward_truth"] == "none" and not result["pixel_epe_claim"]
    initial = torch.load(out / "initial_state.pt", map_location="cpu", weights_only=False)
    last = torch.load(out / "last.pt", map_location="cpu", weights_only=False)
    assert state_sha256(initial["model"]) != state_sha256(last["model"])
    assert np.isfinite(last["val_metric"])
    with pytest.raises(ValueError, match="toy"):
        les_raft.load_les_raft(out / "best.pt", project=tmp_path)


def test_d_resume_restores_same_forward_stream_optimizer_and_model(tmp_path):
    full, partial = tmp_path / "full", tmp_path / "partial"
    trainer.run_training(args(steps=3), fixture=fixture(full))
    with pytest.raises(trainer.FixtureInterrupt):
        trainer.run_training(args(steps=3), fixture=fixture(partial), interrupt_after=1)
    trainer.run_training(args(steps=3, resume=True), fixture=fixture(partial))
    a, b = (torch.load(p / "last.pt", map_location="cpu", weights_only=False) for p in (full, partial))
    assert state_sha256(a["model"]) == state_sha256(b["model"]) and a["val_metric"] == b["val_metric"]
    with pytest.raises(ValueError, match="incomplete"):
        trainer.run_training(args(steps=3, resume=True), fixture=fixture(partial))


def test_d_resume_rejects_budget_change_and_no_backward_cli(tmp_path):
    out = tmp_path / "partial"
    with pytest.raises(trainer.FixtureInterrupt):
        trainer.run_training(args(steps=3), fixture=fixture(out), interrupt_after=1)
    with pytest.raises(ValueError, match="cannot change"):
        trainer.run_training(args(steps=4, resume=True), fixture=fixture(out))
    with pytest.raises(SystemExit):
        trainer.parser().parse_args(["--name", "bad", "--init", "fake", "--train-shards", "aux_train_000.npz", "--time-reverse"])
