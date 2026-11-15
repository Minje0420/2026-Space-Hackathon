"""Strict LES helper-model completion proofs; original architectures/apply unchanged."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import sys

import torch

from . import nets

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT / "scripts"))
from verify_les_inputs import canonical_sha, file_sha, verify_inputs  # noqa: E402

SCHEMA = "plume_wind_les_aux_completion_v1"
PROVENANCE_SCHEMA = "plume_wind_les_aux_provenance_v1"
CHECKPOINT_SCHEMA = "plume_wind_les_aux_checkpoint_v1"
ARTIFACTS = {"best.pt": "checkpoint_sha256", "last.pt": "last_checkpoint_sha256",
             "resume.pt": "resume_sha256", "initial_state.pt": "initial_state_artifact_sha256",
             "history.json": "history_sha256", "train.provenance.json": "provenance_sha256",
             "train.status.json": "train_status_sha256", "effective_config.json": "effective_config_sha256",
             "best_val_report.json": "selection_report_sha256"}
METRICS = {"seg": "mean_iou", "denoise": "mean_normalized_l1",
           "vel": "median_pair_mean_relative_velocity_error", "regress": "median_relative_emission_error_with_true_velocity"}

# These are aliases, not reimplementations. Inference remains the pinned code.
build = nets.build
apply_seg, apply_denoise = nets.apply_seg, nets.apply_denoise
apply_vel, apply_regress = nets.apply_vel, nets.apply_regress


def record(path):
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"missing/nonordinary LES model evidence: {path}")
    return {"sha256": file_sha(path), "bytes": path.stat().st_size}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def bound_path(root, relative):
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise ValueError("invalid LES evidence path")
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError("LES evidence path escapes its root")
    path = Path(root) / rel
    if not path.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError("LES evidence symlink escapes its root")
    return path


def state_sha256(state):
    h = hashlib.sha256()
    for key, value in sorted(state.items()):
        if not isinstance(value, torch.Tensor):
            raise ValueError("a model state must contain tensors only")
        array = value.detach().cpu().contiguous()
        h.update(json.dumps([key, str(array.dtype), list(array.shape)], separators=(",", ":")).encode())
        h.update(array.reshape(-1).view(torch.uint8).numpy().tobytes())
    return h.hexdigest()


def history_selection(history, task, requested_steps, patience):
    """Verify first strict optimum and the declared budget/patience terminal step."""
    if task not in METRICS or not history or type(requested_steps) is not int or requested_steps < 1:
        raise ValueError("invalid LES selection history/budget")
    steps = [row.get("optimizer_steps") for row in history]
    if any(type(s) is not int or not 0 < s <= requested_steps for s in steps) or steps != sorted(set(steps)):
        raise ValueError("LES calibration history step order/budget differs")
    if any(not math.isfinite(float(row.get("val_metric", math.nan))) or not math.isfinite(float(row.get("train_loss", math.nan))) for row in history):
        raise ValueError("nonfinite LES loss/selection metric")
    best, waiting, first_stop = None, 0, None
    for row in history:
        improved = best is None or (row["val_metric"] > best["val_metric"] if task == "seg" else row["val_metric"] < best["val_metric"])
        if improved:
            best, waiting = row, 0
        else:
            waiting += 1
        if patience and waiting >= patience and first_stop is None:
            first_stop = row["optimizer_steps"]
    total = steps[-1]
    if first_stop is not None and first_stop != total:
        raise ValueError("training ignored its predeclared first calibration-patience stop")
    reason = "budget" if total == requested_steps else "calibration_patience"
    if reason == "calibration_patience" and first_stop != total:
        raise ValueError("partial training is not a declared calibration early stop")
    return best, total, reason


def _validate_inputs(project, provenance):
    verified = verify_inputs(project, required_splits=("les_cal",))
    if (verified.get("test_only") or verified.get("protocol_uid") != provenance["protocol_uid"]
            or verified["split_fingerprints"].get("les_cal") != provenance["les_cal_fingerprint"]):
        raise ValueError("LES model uses a different physical protocol/calibration population")
    legacy = None
    recipe = provenance["effective_protocol"]["recipe"]
    cohorts = provenance["effective_protocol"]["cohorts"]
    expected_names = set()
    for name in cohorts["les_shards"]:
        if not re.fullmatch(r"aux_train_[0-9]{3,}\.npz", name):
            raise ValueError("noncanonical explicit LES cohort")
        expected_names.update({"data/les/" + name, "data/les/" + name.replace(".npz", ".meta.jsonl"),
                               "data/les/generation/" + name.removesuffix(".npz") + ".json"})
    for name in cohorts["old_shards"]:
        if recipe != "mixed" or name not in ("aux_train_000.npz", "aux_train_001.npz"):
            raise ValueError("mixed input must be old AUX000/001 only")
        expected_names.update({"data/v2/" + name, "data/v2/" + name.replace(".npz", ".meta.jsonl")})
    if not cohorts["les_shards"] or len(set(cohorts["les_shards"])) != len(cohorts["les_shards"]) or set(provenance["training_files"]) != expected_names:
        raise ValueError("explicit cohort list and actual bound files differ")
    has_les = has_old = False
    for relative, expected in provenance["training_files"].items():
        if record(bound_path(project, relative)) != expected:
            raise ValueError("original listed training file changed: " + relative)
        if relative.startswith("data/les/"):
            has_les = True
            if verified["training_files"].get(relative) != expected:
                raise ValueError("unregistered/wrong-role LES training file")
        elif re.fullmatch(r"data/v2/aux_train_00[01]\.(npz|meta\.jsonl)", relative):
            has_old = True
            if recipe != "mixed":
                raise ValueError("old simulator data is only admitted by the explicit mixed recipe")
            if legacy is None:
                from verify_v3_inputs import verify_inputs as verify_old
                legacy = verify_old(project)
            if legacy["training_files"].get(relative) != expected:
                raise ValueError("old mixed-cohort file differs from the original separation audit")
        else:
            raise ValueError("evaluation/foreign data was listed as training")
    if not has_les or has_old != (recipe == "mixed"):
        raise ValueError("LES/mixed source population does not match the recipe")
    for relative, expected in provenance["calibration_files"].items():
        if relative not in ("data/les/les_cal_seq.npz", "data/les/les_cal_seq.meta.jsonl") or record(bound_path(project, relative)) != expected or verified["fixed_files"].get(relative) != expected:
            raise ValueError("calibration must be the exact registered les_cal only")
    if set(provenance["calibration_files"]) != {"data/les/les_cal_seq.npz", "data/les/les_cal_seq.meta.jsonl"}:
        raise ValueError("full calibration input binding is incomplete")


def load_les_aux(path, device="cpu", project=None):
    """Only completed, physically registered full-les_cal models enter inference.

    No fixture/smoke bypass is provided. Later TRAIN/test registrations do not
    alter the model's original explicit cohort or its calibration fingerprint.
    """
    path = Path(path).resolve()
    project = Path(project or PROJECT).resolve()
    if path.name != "best.pt" or not path.is_relative_to(project):
        raise ValueError("LES inference requires the project's proven best.pt")
    folder = path.parent
    before = {name: record(folder / name) for name in (*ARTIFACTS, "completion.json")}
    completion = read_json(folder / "completion.json")
    provenance, status = read_json(folder / "train.provenance.json"), read_json(folder / "train.status.json")
    if (completion.get("schema") != SCHEMA or completion.get("status") != "complete"
            or completion.get("test_only") is not False or completion.get("smoke") is not False
            or provenance.get("schema") != PROVENANCE_SCHEMA or provenance.get("test_only") is not False):
        raise ValueError("fixture/incomplete LES model is ineligible for production")
    for filename, key in ARTIFACTS.items():
        if before[filename]["sha256"] != completion.get(key):
            raise ValueError("LES completion artifact hash differs: " + filename)
    effective = read_json(folder / "effective_config.json")
    if (effective != provenance.get("effective_protocol") or canonical_sha(effective) != provenance.get("protocol_fingerprint")
            or provenance["protocol_fingerprint"] != completion.get("protocol_fingerprint")):
        raise ValueError("LES effective optimizer/training protocol differs")
    for key in ("training_files", "calibration_files", "source_files", "protocol_uid", "les_cal_fingerprint"):
        if effective.get(key) != provenance.get(key):
            raise ValueError("effective protocol and actual scientific dependencies differ")
    task, arch, width = (effective["model"][key] for key in ("task", "arch", "width"))
    if effective["recipe"] not in ("scratch", "finetune", "mixed"):
        raise ValueError("unknown LES training recipe")
    expected_mix = {"les": 0.5, "old": 0.5, "schedule": "alternating_per_even_minibatch"} if effective["recipe"] == "mixed" else {"les": 1.0, "old": 0.0, "schedule": "les_only"}
    if effective.get("sampling") != expected_mix:
        raise ValueError("training source ratio differs from the explicit recipe")
    if effective["recipe"] == "mixed" and effective["optimizer"]["batch_size"] % 2:
        raise ValueError("mixed source batches must be exactly50/50")
    for item in (completion, status, provenance):
        if (item.get("val_split") != "les_cal" or item.get("val_count") != 300 or item.get("protocol_uid") != provenance.get("protocol_uid")
                or item.get("les_cal_fingerprint") != provenance.get("les_cal_fingerprint") or item.get("test_only") is not False
                or item.get("smoke") is not False or item.get("task") != task):
            raise ValueError("LES checkpoint selection must use the exact full les_cal300")
    history = read_json(folder / "history.json")
    best, total, reason = history_selection(history, task, effective["optimizer"]["steps"], effective["optimizer"]["patience_evals"])
    if (status.get("status") != "complete" or status.get("optimizer_steps") != total or completion.get("total_steps_completed") != total
            or completion.get("selected_checkpoint_step") != best["optimizer_steps"] or completion.get("stop_reason") != reason
            or status.get("stop_reason") != reason or completion.get("selection_metric") != METRICS[task]):
        raise ValueError("LES run did not complete its declared budget/early-stop/selection rule")
    if any(row.get("split") != "les_cal" or row.get("samples") != 300 for row in history):
        raise ValueError("LES history used a partial/foreign calibration split")
    interval = effective["optimizer"]["eval_every"]
    expected_steps = list(range(interval, total + 1, interval))
    if total == effective["optimizer"]["steps"] and (not expected_steps or expected_steps[-1] != total):
        expected_steps.append(total)
    if [row["optimizer_steps"] for row in history] != expected_steps:
        raise ValueError("calibration evaluations were skipped or added outside the declared schedule")
    for key in ("training_files", "source_files"):
        fingerprint = canonical_sha(provenance[key])
        if provenance.get(key.removesuffix("_files") + "_fingerprint") != fingerprint or completion.get(key.removesuffix("_files") + "_fingerprint") != fingerprint:
            raise ValueError("LES source/training fingerprint differs")
    for relative, expected in provenance["source_files"].items():
        if record(bound_path(folder / "source_snapshot", relative)) != expected:
            raise ValueError("archived LES training source changed")
    for rel in ("src/plume_wind/nets.py", "src/plume_wind/v3.py", "src/plume_wind/synth.py"):
        if provenance["source_files"].get(rel) != record(project / rel):
            raise ValueError("original neural/physical inference semantics changed")
    _validate_inputs(project, provenance)
    initial = torch.load(folder / "initial_state.pt", map_location="cpu", weights_only=False)
    initial_sha = state_sha256(initial["model"])
    if initial.get("initialization") != provenance["initialization"] or initial_sha != provenance["initialization"]["state_sha256"] or initial_sha != completion.get("initial_state_sha256"):
        raise ValueError("initial model state differs from the initializer proof")
    if effective["recipe"] == "finetune":
        initialization = provenance["initialization"]
        if initialization.get("kind") != "verified_old_aux_checkpoint":
            raise ValueError("finetune did not use the declared exact old model")
        origin = bound_path(project, initialization["path"])
        if record(origin) != initialization["checkpoint"] or record(origin.parent / "completion.json") != initialization["completion"]:
            raise ValueError("original finetune checkpoint/completion changed")
        old = torch.load(origin, map_location="cpu", weights_only=False)
        if state_sha256(old["model"]) != initial_sha:
            raise ValueError("finetune initialization is not bitwise equal to the old weights")
    elif provenance["initialization"].get("kind") != "random_scratch" or provenance["initialization"].get("seed") != effective["seed"]:
        raise ValueError("scratch/mixed initialization differs from the declared recipe")
    report = read_json(folder / "best_val_report.json")
    if (report.get("optimizer_steps") != best["optimizer_steps"] or report.get("val_metric") != best["val_metric"]
            or report.get("metric") != METRICS[task] or report.get("split") != "les_cal" or report.get("samples") != 300 or report.get("les_cal_fingerprint") != provenance["les_cal_fingerprint"]):
        raise ValueError("best LES calibration report differs from recorded selection")
    ck = torch.load(path, map_location="cpu", weights_only=False)
    last = torch.load(folder / "last.pt", map_location="cpu", weights_only=False)
    resume = torch.load(folder / "resume.pt", map_location="cpu", weights_only=False)
    for checkpoint, step in ((ck, best["optimizer_steps"]), (last, total)):
        if (checkpoint.get("schema") != CHECKPOINT_SCHEMA or checkpoint.get("optimizer_steps") != step or checkpoint.get("smoke") is not False
                or checkpoint.get("test_only") is not False or checkpoint.get("val_split") != "les_cal" or checkpoint.get("val_count") != 300
                or checkpoint.get("protocol_uid") != provenance["protocol_uid"] or checkpoint.get("les_cal_fingerprint") != provenance["les_cal_fingerprint"]
                or checkpoint.get("initial_state_sha256") != initial_sha
                or checkpoint.get("protocol_fingerprint") != completion["protocol_fingerprint"] or checkpoint.get("provenance_sha256") != completion["provenance_sha256"]
                or any(checkpoint.get(k) != effective["model"][k] for k in ("task", "arch", "width"))):
            raise ValueError("LES checkpoint model/step/provenance differs")
    if ck.get("val_metric") != best["val_metric"] or resume.get("optimizer_steps") != total or resume.get("next_sample_index") != total * effective["optimizer"]["batch_size"] or state_sha256(resume["model"]) != state_sha256(last["model"]):
        raise ValueError("LES best/last/resume states disagree")
    optimizer_states = resume.get("optimizer", {}).get("state", {})
    if not optimizer_states or any(float(item.get("step", -1)) != total for item in optimizer_states.values()) or resume.get("scheduler", {}).get("last_epoch") != total:
        raise ValueError("actual optimizer/scheduler counters do not prove the completed step budget")
    if any(record(folder / name) != row for name, row in before.items()):
        raise ValueError("LES model evidence changed while loading")
    model = build(task, arch, width)
    model.load_state_dict(ck["model"], strict=True)
    ck.update(_protocol_verified=True, _checkpoint_sha256=before["best.pt"]["sha256"],
              _completion_sha256=before["completion.json"]["sha256"], _completion=completion,
              protocol_uid=provenance["protocol_uid"], les_cal_fingerprint=provenance["les_cal_fingerprint"])
    return model.to(device).eval(), ck
