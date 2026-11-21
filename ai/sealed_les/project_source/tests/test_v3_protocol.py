"""Protocol fixtures only: no simulator, production training, TEST scoring or observed input."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import verify_v3_inputs as protocol


def _write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")


def _train(project, name, value, count=2, *, sample=None):
    data = project / "data/v2"
    clean = np.stack([np.full((3, 2, 2), value + i, dtype=np.float32) for i in range(count)]) if sample is None else sample[None].copy()
    np.savez_compressed(data / f"{name}.npz", clean=clean)
    if name.startswith("aux_"):
        (data / f"{name}.meta.jsonl").write_text("".join(json.dumps({"index": i}) + "\n" for i in range(len(clean))), encoding="utf-8")


@pytest.fixture
def project(tmp_path):
    project = tmp_path / "project"
    data = project / "data/v2"
    data.mkdir(parents=True)
    for rel in protocol.CORE_FILES:
        target = project / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{}\n" if target.suffix == ".json" else f"# fixture {rel}\n", encoding="utf-8")
    for k, (split, count) in enumerate(protocol.EVAL_COUNTS.items()):
        clean = np.stack([np.full((3, 2, 2), 10000 * (k + 1) + i, dtype=np.float32) for i in range(count)])
        flow = np.zeros((count, 2, 2, 2, 2), dtype=np.float16)
        np.savez_compressed(data / f"{split}_seq.npz", clean=clean, noisy=clean + 0.125, flow=flow, flow_bw=flow)
        (data / f"{split}_seq.meta.jsonl").write_text("".join(json.dumps({"index": i}) + "\n" for i in range(count)), encoding="utf-8")
    for name in protocol.LEGACY_NAMES:
        target = data / name
        if not target.exists():
            target.write_bytes(("fixture " + name).encode())
    _write_json(project / protocol.LEGACY_MANIFEST, {name: protocol.file_sha(data / name) for name in protocol.LEGACY_NAMES})
    _train(project, "train_000", 80000)
    alias = project / "data/v2_cohort8000/train_000.npz"
    alias.parent.mkdir()
    shutil.copyfile(data / "train_000.npz", alias)
    _train(project, "aux_train_000", 90000)
    return project


def test_freeze_deduplicates_legacy_copy_and_training_extension_preserves_eval(project):
    first = protocol.verify_inputs(project, freeze=True)
    assert first["status"] == "verified"
    assert first["counts"] == {"val": 150, "test": 250, "val600": 600, "cal300": 300}
    assert first["training_audit"]["unique_sequences"] == 4
    assert len(first["training_audit"]["deduplicated_legacy_files"]) == 1
    _train(project, "aux_train_001", 95000)
    second = protocol.verify_inputs(project)
    assert second["eval_fingerprint"] == first["eval_fingerprint"]
    assert second["split_fingerprints"] == first["split_fingerprints"]
    assert second["training_fingerprint"] != first["training_fingerprint"]
    assert second["training_audit"]["unique_sequences"] == 6


@pytest.mark.parametrize("relative", ["data/v2/val600_seq.npz", "src/plume_wind/data.py"])
def test_mismatch_cannot_be_rebased_by_freeze(project, relative):
    protocol.verify_inputs(project, freeze=True)
    path = project / "data/v2/v3_fixed_eval_manifest.json"
    before = path.read_bytes()
    with (project / relative).open("ab") as f:
        f.write(b"mutation")
    for freeze in (False, True):
        with pytest.raises(protocol.ProtocolError, match="mismatch"):
            protocol.verify_inputs(project, freeze=freeze)
    assert path.read_bytes() == before


def test_train_eval_overlap_rejected_after_freeze(project):
    protocol.verify_inputs(project, freeze=True)
    with np.load(project / "data/v2/val600_seq.npz") as z:
        sample = z["clean"][0]
    _train(project, "aux_train_001", 0, sample=sample)
    with pytest.raises(protocol.ProtocolError, match="TRAIN/evaluation overlap"):
        protocol.verify_inputs(project)


def test_duplicate_aux_shard_not_silently_deduplicated(project):
    protocol.verify_inputs(project, freeze=True)
    data = project / "data/v2"
    for suffix in (".npz", ".meta.jsonl"):
        shutil.copyfile(data / ("aux_train_000" + suffix), data / ("aux_train_001" + suffix))
    with pytest.raises(protocol.ProtocolError, match="duplicate TRAIN"):
        protocol.verify_inputs(project)


def test_wrong_new_split_count_and_order_are_rejected(project):
    data = project / "data/v2"
    rows = [json.loads(s) for s in (data / "cal300_seq.meta.jsonl").read_text().splitlines()]
    rows[0]["index"] = 1
    (data / "cal300_seq.meta.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(protocol.ProtocolError, match="metadata count/order"):
        protocol.verify_inputs(project, freeze=True)


def test_partial_new_evaluation_array_is_rejected(project):
    path = project / "data/v2/cal300_seq.npz"
    with np.load(path) as z:
        arrays = {k: z[k][:-1] for k in z.files}
    np.savez_compressed(path, **arrays)
    with pytest.raises(protocol.ProtocolError, match="wrong sequence count"):
        protocol.verify_inputs(project, freeze=True)


def test_mutable_generator_manifest_does_not_rebase_fixed_expectations(project):
    first = protocol.verify_inputs(project, freeze=True)
    _write_json(project / "data/v2/v3_manifest.json", {"new_training_bookkeeping": "irrelevant to immutable evaluation"})
    assert protocol.verify_inputs(project)["eval_fingerprint"] == first["eval_fingerprint"]


def test_missing_frozen_manifest_requires_explicit_freeze(project):
    with pytest.raises(protocol.ProtocolError, match="manifest missing"):
        protocol.verify_inputs(project)


def _completed_aux(project, monkeypatch):
    torch = pytest.importorskip("torch")
    from plume_wind import nets
    monkeypatch.setattr(nets, "PROJECT", project)
    verified = protocol.verify_inputs(project, freeze=True)
    out = project / "outputs/v3/aux/fixture"
    out.mkdir(parents=True)
    source = project / "train_aux.py"
    source.write_text("# artificial checkpoint provenance fixture\n")
    snapshot = out / "source_snapshot/train_aux.py"
    snapshot.parent.mkdir()
    shutil.copyfile(source, snapshot)
    training = {"data/v2/" + n: protocol.file_record(project / "data/v2" / n)
                for n in ("aux_train_000.npz", "aux_train_000.meta.jsonl")}
    sources = {"train_aux.py": protocol.file_record(source)}
    args = {"task": "vel", "arch": "unet", "width": 8, "steps": 4, "seed": 7, "val_split": "cal300", "val_limit": None}
    effective = {"hparams": {k: v for k, v in args.items() if k != "seed"}, "training_files": training,
                 "source_files": sources, "eval_fingerprint": verified["eval_fingerprint"]}
    provenance = {"schema": "plume_wind_aux_provenance_v1", "args": args, "smoke": False,
                  "effective_protocol": effective, "protocol_fingerprint": protocol.canonical_sha(effective),
                  "training_files": training, "source_files": sources, "eval_fingerprint": verified["eval_fingerprint"],
                  "calibration_files": {r: v for r, v in verified["fixed_files"].items() if "/cal300_seq." in r}}
    _write_json(out / "train.provenance.json", provenance)
    model = nets.build("vel", width=8)
    nets.save_checkpoint(out / "best.pt", model, "vel", "unet", 8, 2, 0.5,
                         {"smoke": False, "val_split": "cal300", "val_count": 300,
                          "provenance_sha256": protocol.file_sha(out / "train.provenance.json"),
                          "eval_fingerprint": verified["eval_fingerprint"], "protocol_fingerprint": provenance["protocol_fingerprint"]})
    history = [{"optimizer_steps": 2, "val_metric": 0.5}, {"optimizer_steps": 4, "val_metric": 0.8}]
    (out / "history.json").write_text(json.dumps(history))
    status = {"status": "complete", "smoke": False, "val_split": "cal300", "val_count": 300,
              "optimizer_steps": 4, "total_steps_completed": 4}
    _write_json(out / "train.status.json", status)
    completion = {"schema": "plume_wind_aux_completion_v1", "status": "complete", "smoke": False,
                  "val_split": "cal300", "val_count": 300, "total_steps_completed": 4, "selected_checkpoint_step": 2,
                  "checkpoint_sha256": protocol.file_sha(out / "best.pt"), "history_sha256": protocol.file_sha(out / "history.json"),
                  "provenance_sha256": protocol.file_sha(out / "train.provenance.json"), "train_status_sha256": protocol.file_sha(out / "train.status.json"),
                  "eval_fingerprint": verified["eval_fingerprint"], "protocol_fingerprint": provenance["protocol_fingerprint"],
                  "training_fingerprint": protocol.canonical_sha(training), "source_fingerprint": protocol.canonical_sha(sources)}
    _write_json(out / "completion.json", completion)
    return nets, out, completion


def test_production_accepts_earlier_best_after_complete_budget(project, monkeypatch):
    nets, out, _ = _completed_aux(project, monkeypatch)
    _, ck = nets.load_aux(out / "best.pt")
    assert ck["optimizer_steps"] == 2 and ck["_completion"]["total_steps_completed"] == 4
    assert ck["_protocol_verified"] is True


def test_old_completed_model_survives_new_training_and_unrelated_code(project, monkeypatch):
    nets, out, _ = _completed_aux(project, monkeypatch)
    _train(project, "aux_train_001", 95000)
    unrelated = project / "scripts/gpu_queue.py"
    unrelated.parent.mkdir(exist_ok=True)
    unrelated.write_text("# unrelated operational change\n")
    _, ck = nets.load_aux(out / "best.pt")
    assert ck["_protocol_verified"]


def test_incomplete_and_smoke_models_are_rejected_even_with_matching_hashes(project, monkeypatch):
    nets, out, completion = _completed_aux(project, monkeypatch)
    (out / "completion.json").unlink()
    with pytest.raises(ValueError, match="completion evidence"):
        nets.load_aux(out / "best.pt")
    status = json.loads((out / "train.status.json").read_text())
    status["smoke"] = True
    _write_json(out / "train.status.json", status)
    completion["train_status_sha256"] = protocol.file_sha(out / "train.status.json")
    _write_json(out / "completion.json", completion)
    with pytest.raises(ValueError, match="non-smoke"):
        nets.load_aux(out / "best.pt")


def test_checkpoint_mutation_is_rejected_before_unpickling(project, monkeypatch):
    nets, out, _ = _completed_aux(project, monkeypatch)
    with (out / "best.pt").open("ab") as f:
        f.write(b"changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        nets.load_aux(out / "best.pt")


def test_partial_training_budget_rejected_despite_complete_label(project, monkeypatch):
    nets, out, completion = _completed_aux(project, monkeypatch)
    status = json.loads((out / "train.status.json").read_text())
    status.update(optimizer_steps=3, total_steps_completed=3)
    _write_json(out / "train.status.json", status)
    completion.update(total_steps_completed=3, train_status_sha256=protocol.file_sha(out / "train.status.json"))
    _write_json(out / "completion.json", completion)
    with pytest.raises(ValueError, match="requested optimizer budget"):
        nets.load_aux(out / "best.pt")


@pytest.mark.parametrize("field,value", [("val_count", 2), ("val_split", "val600")])
def test_partial_or_selection_split_model_rejected(project, monkeypatch, field, value):
    nets, out, completion = _completed_aux(project, monkeypatch)
    status = json.loads((out / "train.status.json").read_text())
    status[field] = value
    _write_json(out / "train.status.json", status)
    completion["train_status_sha256"] = protocol.file_sha(out / "train.status.json")
    _write_json(out / "completion.json", completion)
    with pytest.raises(ValueError, match="full cal300"):
        nets.load_aux(out / "best.pt")


@pytest.mark.parametrize("options", [["--val-split", "val600"], ["--val-limit", "2"]])
def test_aux_cli_rejects_selection_leakage_before_any_model_or_input_read(options):
    result = subprocess.run([sys.executable, str(ROOT / "train_aux.py"), "--task", "vel", "--name", "protocol_reject_fixture", *options],
                            cwd=ROOT, capture_output=True, text=True, check=False)
    assert result.returncode != 0
    assert "invalid choice" in result.stderr or "full cal300" in result.stderr


def test_zero_step_rejected_even_for_artificial_fixture_escape(tmp_path):
    pytest.importorskip("torch")
    from plume_wind.nets import build, load_aux, save_checkpoint
    path = tmp_path / "zero.pt"
    save_checkpoint(path, build("vel", width=8), "vel", "unet", 8, 0, 0.5)
    with pytest.raises(ValueError, match="zero optimizer steps"):
        load_aux(path, require_complete=False)
