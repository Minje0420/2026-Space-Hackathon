"""Artificial CPU cal300/proof fixtures; no simulator or production images."""
import copy
import json
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import train_v2 as training


class ArtificialCal300:
    def __init__(self, count=300, name="cal300", motion=1.0):
        self.name = name
        self.meta = [{"noise_sigma_ppm_m": 0.1} for _ in range(count)]
        self.clean = np.full((count, 3, 2, 2), 2.0, dtype=np.float32)
        frames = np.broadcast_to(np.arange(3, dtype=np.float32)[:, None, None], (3, 2, 2))
        self.noisy = np.repeat(frames[None], count, axis=0).copy()
        self.flow = np.zeros((count, 2, 2, 2, 2), dtype=np.float32)
        self.flow[:, :, 0] = motion
        self.flow_bw = -self.flow

    def __len__(self):
        return len(self.meta)

    def noisy_frames(self, index):
        return self.noisy[index].copy()


def shifted_flow(a, b, factor=1.0):
    value = float(b[0, 0] - a[0, 0]) * factor
    return np.stack((np.full(a.shape, value), np.zeros(a.shape))), None


def test_full_forward_metric_counts_every_sequence_and_reports_backward_separately():
    calls = []
    def flow(a, b):
        calls.append((float(a[0, 0]), float(b[0, 0])))
        return shifted_flow(a, b, factor=1.25)
    report = training.cal300_report(flow, ArtificialCal300())
    assert report["samples"] == 300 and report["pairs_evaluated"] == 600
    assert len(report["sequence_scores"]) == 300 and len(report["pairs"]) == 600
    assert report["selection_score"] == pytest.approx(0.25)
    assert set(calls) == {(0.0, 1.0), (1.0, 2.0), (1.0, 0.0), (2.0, 1.0)}
    assert all(row["valid_pixels"] == 4 for row in report["pairs"])
    assert report["backward_diagnostic"]["total_pairs"] == report["backward_diagnostic"]["covered_pairs"] == 600
    assert report["backward_diagnostic"]["empty_pairs"] == 0
    assert "gates" not in report and "all_gates_pass" not in report


def test_selection_has_defined_one_pixel_floor_for_zero_and_small_motion():
    zero = ArtificialCal300(motion=0.0)
    report = training.cal300_report(lambda a, b: (np.zeros((2, 2, 2)), None), zero)
    assert report["selection_score"] == 0.0
    small = ArtificialCal300(motion=0.25)
    report = training.cal300_report(lambda a, b: shifted_flow(a, b, factor=0.5), small)
    assert report["selection_score"] == pytest.approx(0.25)  # not1.0: denominator is floored at1px


@pytest.mark.parametrize("name,count", [("val", 150), ("test", 300), ("real", 300), ("val600", 600), ("cal300", 299)])
def test_selection_refuses_other_splits_or_partial_populations(name, count):
    with pytest.raises(ValueError, match="entire frozen cal300"):
        training.cal300_report(lambda a, b: pytest.fail("inference must not start"), ArtificialCal300(count, name))


def test_empty_pair_is_failure_instead_of_dropping_its_sequence():
    split = ArtificialCal300()
    split.clean[7, 1] = 0
    with pytest.raises(ValueError, match="no valid plume pixels"):
        training.cal300_report(shifted_flow, split)


def test_undefined_backward_support_is_counted_and_never_drops_forward_sequences():
    split = ArtificialCal300()
    split.flow_bw[:10, 0] = np.nan
    calls = []
    def flow(a, b):
        calls.append(1)
        return shifted_flow(a, b)
    report = training.cal300_report(flow, split)
    assert report["selection_score"] == 0 and len(report["sequence_scores"]) == 300
    assert report["pairs_evaluated"] == 600 and len(calls) == 1190
    diagnostic = report["backward_diagnostic"]
    assert (diagnostic["total_pairs"], diagnostic["covered_pairs"], diagnostic["empty_pairs"]) == (600, 590, 10)
    assert diagnostic["empty_pair_indices"] == [{"sequence": i, "pair": 0} for i in range(10)]


def test_backward_errors_are_diagnostic_only_but_nonfinite_supported_prediction_fails():
    def bad_backward(a, b):
        return shifted_flow(a, b, factor=100.0 if b[0, 0] < a[0, 0] else 1.0)
    report = training.cal300_report(bad_backward, ArtificialCal300())
    assert report["selection_score"] == 0
    assert report["backward_diagnostic"]["median_relative_epe_covered"] == 99
    def nonfinite_backward(a, b):
        return shifted_flow(a, b, factor=float("nan") if b[0, 0] < a[0, 0] else 1.0)
    with pytest.raises(ValueError, match="nonfinite"):
        training.cal300_report(nonfinite_backward, ArtificialCal300())


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_prediction_is_failure(value):
    def invalid(a, b):
        estimate, _ = shifted_flow(a, b)
        estimate[0, 0, 0] = value
        return estimate, None
    with pytest.raises(ValueError, match="nonfinite"):
        training.cal300_report(invalid, ArtificialCal300())


def test_nonfinite_truth_pixels_are_masked_without_masking_valid_prediction_errors():
    split = ArtificialCal300()
    split.flow[0, 0, :, 0, 0] = np.nan
    report = training.cal300_report(shifted_flow, split)
    assert report["pairs"][0]["valid_pixels"] == 3
    assert report["selection_score"] == 0


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")


def _completion_fixture(folder):
    source, cohort, protocol = {"source.py": {"sha256": "a" * 64}}, {"data/train_000.npz": {"sha256": "b" * 64}}, {"selection": "cal300"}
    provenance = {"effective_protocol": protocol, "source_files": source, "training_files": cohort,
                  "eval_fingerprint": "e" * 64, "protocol_fingerprint": training.canonical_sha(protocol),
                  "source_fingerprint": training.canonical_sha(source), "training_fingerprint": training.canonical_sha(cohort)}
    _write(folder / "train.provenance.json", provenance)
    _write(folder / "train.status.json", {"status": "complete", "smoke": False, "selection_split": "cal300",
           "selection_count": 300, "steps": 32, "optimizer_steps": 32, "selected_checkpoint_step": 16})
    _write(folder / "history.json", [{"optimizer_steps": 16, "selection_score": 0.2}, {"optimizer_steps": 32, "selection_score": 0.3}])
    _write(folder / "best_val_report.json", {"split": "cal300", "samples": 300, "pairs_evaluated": 600,
           "metric": training.SELECTION_METRIC, "optimizer_steps": 16, "selection_score": 0.2,
           "backward_diagnostic": {"total_pairs": 600, "covered_pairs": 590, "empty_pairs": 10,
                                   "empty_pair_indices": [{"sequence": i, "pair": 0} for i in range(10)]}})
    for name in ("best.pt", "last.pt", "initial_state.pt", "effective_config.json"):
        (folder / name).write_bytes(("artificial " + name).encode())
    completion = {"schema": "plume_wind_v3_raft_completion_v1", "status": "complete", "smoke": False,
                  "selection_split": "cal300", "selection_count": 300, "selection_metric": training.SELECTION_METRIC,
                  "total_steps_completed": 32, "selected_checkpoint_step": 16,
                  **{key: provenance[key] for key in ("eval_fingerprint", "protocol_fingerprint", "source_fingerprint", "training_fingerprint")}}
    artifacts = {"checkpoint_sha256": "best.pt", "last_checkpoint_sha256": "last.pt", "history_sha256": "history.json",
                 "selection_report_sha256": "best_val_report.json", "provenance_sha256": "train.provenance.json",
                 "train_status_sha256": "train.status.json", "initial_state_artifact_sha256": "initial_state.pt",
                 "effective_config_sha256": "effective_config.json"}
    completion.update({key: training.file_sha(folder / name) for key, name in artifacts.items()})
    _write(folder / "completion.json", completion)
    return completion


def test_earlier_best_checkpoint_is_valid_after_full_budget(tmp_path):
    _completion_fixture(tmp_path)
    assert training.validate_completion(tmp_path)["selected_checkpoint_step"] == 16


@pytest.mark.parametrize("key,value", [("total_steps_completed", 0), ("selected_checkpoint_step", 33),
                                     ("selection_split", "val"), ("selection_count", 299), ("smoke", True)])
def test_incomplete_or_wrong_selection_proof_is_rejected(tmp_path, key, value):
    completion = _completion_fixture(tmp_path)
    completion[key] = value
    _write(tmp_path / "completion.json", completion)
    with pytest.raises(ValueError):
        training.validate_completion(tmp_path)


def test_changed_best_weights_are_rejected(tmp_path):
    _completion_fixture(tmp_path)
    (tmp_path / "best.pt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="artifact hash"):
        training.validate_completion(tmp_path)


def test_main_loop_completes32_actual_updates_with_cal300_only(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    from plume_wind import raft_model, v2

    project = tmp_path / "project"
    data = project / "data/v2"
    data.mkdir(parents=True)
    (data / "train_000.npz").write_bytes(b"artificial train marker; dataset is stubbed")
    for name in ("cal300_seq.npz", "cal300_seq.meta.jsonl"):
        (data / name).write_bytes(("artificial " + name).encode())
    cfg = {"raft": {"variant": "raft_small", "pretrained": False, "iterations": 1}, "train_mix": {"plume": 1.0},
           "train": {"steps": 32, "batch_size": 1, "seed": 7, "grad_accumulation": 1, "eval_every": 16,
                     "num_workers": 0, "lr": 0.01, "weight_decay": 0.0, "gamma": 0.8,
                     "max_flow_px": 80.0, "amp": False}}
    _write(project / "configs/v2.json", cfg)
    source_names = ("train_v2.py", "src/plume_wind/data.py", "src/plume_wind/v2.py", "src/plume_wind/synth.py",
                    "src/plume_wind/raft_model.py", "scripts/verify_v3_inputs.py")
    for name in source_names:
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# artificial source snapshot fixture\n", encoding="utf-8")
    fixed = {"configs/v2.json": training.file_record(project / "configs/v2.json"),
             **{"data/v2/" + name: training.file_record(data / name) for name in ("cal300_seq.npz", "cal300_seq.meta.jsonl")}}
    verified = {"status": "verified", "eval_fingerprint": "e" * 64, "fixed_files": fixed,
                "split_fingerprints": {"cal300": "c" * 64}}
    monkeypatch.setattr(training, "ROOT", project)
    monkeypatch.setattr(training, "verify_inputs", lambda root: copy.deepcopy(verified))

    class TinyRAFT(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.displacement = torch.nn.Parameter(torch.zeros(2))
        def forward(self, a, b, num_flow_updates=1):
            return [self.displacement[None, :, None, None].expand(a.shape[0], 2, *a.shape[-2:])]

    class TinyTrain:
        def __init__(self, root, cfg, length, seed):
            assert root == data
            self.length = length
        def __len__(self):
            return self.length
        def __getitem__(self, index):
            flow = torch.zeros(2, 2, 2)
            flow[0] = 1
            return torch.zeros(3, 2, 2), torch.ones(3, 2, 2), flow, torch.ones(2, 2)

    selections = []
    def split_factory(root, name):
        selections.append((root, name))
        assert root == data and name == "cal300"
        return ArtificialCal300()
    def flow_wrapper(model, cfg, device):
        model.eval()
        def predict(a, b):
            value = model.displacement.detach().cpu().numpy()
            return np.broadcast_to(value[:, None, None], (2, *a.shape)).copy(), None
        return predict
    monkeypatch.setattr(raft_model, "build_raft", lambda variant, pretrained: TinyRAFT())
    monkeypatch.setattr(v2, "TrainDatasetV2", TinyTrain)
    monkeypatch.setattr(v2, "SeqSplit", split_factory)
    monkeypatch.setattr(v2, "raft_flow_fn_v2", flow_wrapper)
    monkeypatch.setattr(sys, "argv", ["train_v2.py", "--name", "artificial32", "--config", str(project / "configs/v2.json"),
                                   "--data-dir", str(data), "--selection-split", "cal300", "--seed", "7", "--device", "cpu"])
    training.RUN_CONTEXT.clear()
    try:
        training.main()
    finally:
        if "lock" in training.RUN_CONTEXT:
            training.RUN_CONTEXT["lock"].close()
        training.RUN_CONTEXT.clear()
    folder = project / "outputs/v2/artificial32"
    completion = training.validate_completion(folder)
    assert completion["total_steps_completed"] == 32
    assert 0 < completion["selected_checkpoint_step"] <= 32
    best = torch.load(folder / "best.pt", map_location="cpu", weights_only=False)
    last = torch.load(folder / "last.pt", map_location="cpu", weights_only=False)
    assert best["optimizer_steps"] == completion["selected_checkpoint_step"]
    assert last["optimizer_steps"] == 32
    assert all(int(value["step"]) == 32 for value in last["optimizer"]["state"].values())
    assert best["config"]["train"]["steps"] == 32 and best["config"]["train"]["seed"] == 7
    assert best["selection_split"] == "cal300" and best["selection_count"] == 300
    initial = torch.load(folder / "initial_state.pt", map_location="cpu", weights_only=False)
    assert initial["state_sha256"] == completion["initial_state_sha256"] == training.state_fingerprint(initial["model"])
    provenance = json.loads((folder / "train.provenance.json").read_text())
    assert provenance["seed"] == provenance["args"]["seed"] == provenance["effective_config"]["train"]["seed"] == 7
    assert "seed" not in provenance["effective_protocol"]["config"]["train"]
    assert selections == [(data, "cal300")]
    assert set(path.name for path in folder.glob("source_snapshot/*")) >= {"train_v2.py", "src", "scripts", "configs"}
