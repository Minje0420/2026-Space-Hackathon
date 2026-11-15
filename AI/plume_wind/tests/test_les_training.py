"""SERVER CPU-only toy training. Every artifact is explicitly ineligible."""
import copy
import json
from pathlib import Path
import sys

import numpy as np
import pytest
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
import train_les_aux as trainer
from plume_wind import les_nets, nets


def args(task="denoise", **changes):
    a = trainer.parser().parse_args(["--task", task, "--recipe", "scratch", "--name", "toy", "--train-shards", "aux_train_000.npz",
        "--device", "cpu", "--steps", "2", "--batch-size", "2", "--width", "8", "--eval-every", "1", "--save-every", "1", "--patience-evals", "0", "--num-workers", "0"])
    for key, value in changes.items():
        setattr(a, key, value)
    return a


def pool(amplitude=100.0, count=2):
    rows, cols = np.mgrid[:32, :32]
    plume = np.exp(-((rows - 16)**2 + (cols - 12)**2) / 40.0).astype(np.float32) * amplitude
    clean = np.stack([np.stack([plume, np.roll(plume, 1, axis=1), np.roll(plume, 2, axis=1)]) for _ in range(count)])
    meta = [{"index": i, "source_kind": "toy_unit_fixture_never_physical_LES", "source_row": 16.0, "source_col": 5.0,
             "plume_velocity_east_north_mps": [[1.0, 0.2], [1.0, 0.2]], "dt1_s": 5.0, "dt2_s": 5.0,
             "frame_times_s": [0, 5, 10], "gsd_m": 5.0, "emission_mean_kgph": 1000.0} for i in range(count)]
    return {"source": "artificial_only", "clean": clean, "meta": meta}


class ToyCalibration:
    def __init__(self, p):
        self.clean, self.meta = p["clean"].copy(), copy.deepcopy(p["meta"])
        rng = np.random.default_rng(5)
        self.noisy = self.clean + rng.normal(0, 2, self.clean.shape).astype(np.float32)
        self.checks = 0
    def __len__(self):
        return 2
    def noisy_frames(self, i):
        return self.noisy[i]
    def verify_held(self):
        self.checks += 1


@pytest.mark.parametrize("task", ["vel", "seg", "denoise", "regress"])
def test_all_four_nets_have_finite_forward_backward_and_ineligible_completion(tmp_path, task):
    p = pool()
    cal = ToyCalibration(p)
    out = tmp_path / task
    result = trainer.run_training(args(task), fixture={"pools": [p], "cal": cal, "out": out})
    assert result["schema"] == "plume_wind_les_aux_fixture_completion_v1" and result["test_only"] and result["smoke"]
    assert result["total_steps_completed"] == 2 and cal.checks >= 2
    initial = torch.load(out / "initial_state.pt", map_location="cpu", weights_only=False)
    last = torch.load(out / "last.pt", map_location="cpu", weights_only=False)
    assert les_nets.state_sha256(initial["model"]) != les_nets.state_sha256(last["model"])
    assert np.isfinite(last["val_metric"])
    with pytest.raises(ValueError, match="fixture"):
        les_nets.load_les_aux(out / "best.pt", project=tmp_path)
    with pytest.raises(ValueError, match="production completion"):
        nets.load_aux(out / "best.pt")


def test_resume_continues_same_optimizer_data_and_scheduler_stream(tmp_path):
    p = pool()
    full, resumed = tmp_path / "full", tmp_path / "resumed"
    a = args(steps=3)
    trainer.run_training(a, fixture={"pools": [p], "cal": ToyCalibration(p), "out": full})
    with pytest.raises(trainer.FixtureInterrupt):
        trainer.run_training(a, fixture={"pools": [p], "cal": ToyCalibration(p), "out": resumed}, interrupt_after=1)
    intermediate = torch.load(resumed / "resume.pt", map_location="cpu", weights_only=False)
    assert intermediate["optimizer_steps"] == 1 and intermediate["next_sample_index"] == 2
    trainer.run_training(args(steps=3, resume=True), fixture={"pools": [p], "cal": ToyCalibration(p), "out": resumed})
    x = torch.load(full / "last.pt", map_location="cpu", weights_only=False)
    y = torch.load(resumed / "last.pt", map_location="cpu", weights_only=False)
    assert les_nets.state_sha256(x["model"]) == les_nets.state_sha256(y["model"])
    assert x["val_metric"] == y["val_metric"]
    r = torch.load(resumed / "resume.pt", map_location="cpu", weights_only=False)
    assert r["scheduler"]["last_epoch"] == 3 and r["next_sample_index"] == 6
    assert (resumed / "resume_recovery").is_dir()
    with pytest.raises(ValueError, match="completed"):
        trainer.run_training(args(steps=3, resume=True), fixture={"pools": [p], "cal": ToyCalibration(p), "out": resumed})


def test_mixed_recipe_is_exact_half_each_even_batch(tmp_path, monkeypatch):
    a = args(recipe="mixed", old_train_shards="aux_train_000.npz,aux_train_001.npz", steps=3)
    trainer.validate_args(a)
    les, old = pool(), pool()
    les["clean"][:] = 10; old["clean"][:] = 20
    observed = []
    def capture(c, cfg, rng, snr=None):
        observed.append(float(c.mean()))
        return c.copy(), 1.0
    monkeypatch.setattr(trainer, "noise_v2", capture)
    dataset = trainer.TrainSamples([les, old], a, {})
    for i in range(6):
        dataset[i]
    assert observed == [10, 20, 10, 20, 10, 20]
    with pytest.raises(ValueError, match="even batches"):
        trainer.validate_args(args(recipe="mixed", old_train_shards="aux_train_000.npz", batch_size=3))


def test_target_augmentation_is_train_only_passive_scaling_and_absolute_noise(monkeypatch):
    p = pool()
    p["clean"][:] = 100
    before_c, before_m = p["clean"].copy(), copy.deepcopy(p["meta"])
    observed = []
    def capture(c, cfg, rng, snr=None):
        sigma = float(np.percentile(c, 99.9)) / snr
        observed.append((float(c.mean()), sigma))
        return c.copy(), sigma
    monkeypatch.setattr(trainer, "noise_v2", capture)
    d = trainer.TrainSamples([p], args(augmentation="target100_200"), {})
    for i in range(12):
        d[i]
    assert all(10 <= amplitude <= 20 and any(np.isclose(noise, x) for x in (25, 50, 100, 200)) for amplitude, noise in observed)
    assert np.array_equal(before_c, p["clean"]) and before_m == p["meta"]


def test_only_calibration_selection_and_canonical_train_names():
    with pytest.raises(SystemExit):
        trainer.parser().parse_args(["--task", "seg", "--recipe", "scratch", "--name", "bad", "--train-shards", "aux_train_000.npz", "--val-split", "les_val"])
    with pytest.raises(ValueError):
        trainer.validate_args(args(train_shards="les_val_seq.npz"))
    with pytest.raises(ValueError):
        trainer.validate_args(args(recipe="mixed", old_train_shards="aux_train_002.npz"))
    with pytest.raises(ValueError, match="exact completed"):
        trainer.validate_args(args(recipe="finetune"))


def test_finetune_copies_exact_old_state_before_training(tmp_path):
    a = args(recipe="finetune", init_checkpoint=str(tmp_path / "old/best.pt"))
    torch.manual_seed(1)
    old_model = nets.build(a.task, a.arch, a.width)
    ck = {"task": a.task, "arch": a.arch, "width": a.width, "model": old_model.state_dict(), "_protocol_verified": True}
    path = Path(a.init_checkpoint)
    path.parent.mkdir()
    torch.save(ck, path)
    (path.parent / "completion.json").write_text('{"artificial_fixture":true}')
    ck["_checkpoint_sha256"] = trainer.record(path)["sha256"]
    def artificial_old_loader(path, device):
        return old_model, ck
    model, init = trainer.initialize_model(a, tmp_path, old_loader=artificial_old_loader)
    assert les_nets.state_sha256(model.state_dict()) == les_nets.state_sha256(old_model.state_dict()) == init["state_sha256"]
    assert init["kind"] == "verified_old_aux_checkpoint"
    # This helper-only mock has no eligible LES calibration/production receipt.
    with pytest.raises(ValueError):
        les_nets.load_les_aux(path, project=tmp_path)


def test_resume_cannot_change_budget_or_hyperparameters(tmp_path):
    p, out = pool(), tmp_path / "interrupted"
    with pytest.raises(trainer.FixtureInterrupt):
        trainer.run_training(args(steps=3), fixture={"pools": [p], "cal": ToyCalibration(p), "out": out}, interrupt_after=1)
    with pytest.raises(ValueError, match="cannot change"):
        trainer.run_training(args(steps=4, resume=True), fixture={"pools": [p], "cal": ToyCalibration(p), "out": out})
