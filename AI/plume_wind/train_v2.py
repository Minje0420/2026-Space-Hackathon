"""New v3 RAFT training: stored v2 training pairs; full cal300 selection only.

Legacy VAL150/probe/eight-gate experiments belong to the archived trainer.
This source never evaluates VAL150, TEST or real imagery. Every run is new.
--data-dir selects train_*.npz; selection always uses frozen ROOT/data/v2/cal300.

python train_v2.py --name v3_small_s7 --selection-split cal300 --seed 7 --device cuda
python train_v2.py --name v3_reference_s19 --init /absolute/reference.pt --seed 19 --device cuda
"""
from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from verify_v3_inputs import atomic_json, canonical_sha, file_record, file_sha, verify_inputs  # noqa: E402

FROZEN = {"hybrid", "lk", "emission", "gates", "confidence", "truth", "eval_counts", "noise", "sampling", "simulation", "probes", "grid", "base_seed"}
SELECTION_COUNT = 300
SELECTION_METRIC = "median_sequence_mean_forward_relative_epe"
SELECTION_FLOOR_PX = 1.0
RUN_CONTEXT = {}


def apply_overrides(cfg, items):
    applied = {}
    for item in items or []:
        key, raw = item.split("=", 1)
        section, name = key.split(".", 1)
        if section in FROZEN:
            raise SystemExit(f"section '{section}' is frozen and cannot be overridden")
        if section not in cfg or name not in cfg[section]:
            raise SystemExit(f"unknown setting {key}")
        if key in applied:
            raise SystemExit(f"duplicate setting {key}")
        cfg[section][name] = value = json.loads(raw)
        applied[key] = value
    return applied


def cal300_report(flow_fn, split):
    """Median of300 sequence scores, each the mean of two forward pairs.

    Each adjacent forward/backward pair uses mean EPE on finite stored truth
    pixels whose source clean enhancement >= max(stored noise sigma,1e-6).
    Divide by max(mean valid truth-flow magnitude,1px). Empty forward masks and
    nonfinite supported predictions fail instead of dropping a sequence.
    Backward truth has undefined support for some fixed pairs, so it is a
    separate diagnostic with every empty pair explicitly recorded. Backward
    errors never enter checkpoint selection. Only noisy images enter flow_fn.
    """
    import numpy as np

    if getattr(split, "name", None) != "cal300" or len(split) != SELECTION_COUNT:
        raise ValueError("checkpoint selection requires the entire frozen cal300 population of300")
    if any(len(getattr(split, field)) != SELECTION_COUNT for field in ("clean", "noisy", "flow", "flow_bw")):
        raise ValueError("cal300 arrays and metadata counts differ")
    sequence_scores, pairs, backward_pairs, backward_scores, empty_backward = [], [], [], [], []
    for index, meta in enumerate(split.meta):
        frames = np.asarray(split.noisy_frames(index), dtype=np.float32)
        clean = np.asarray(split.clean[index], dtype=np.float32)
        sigma = float(meta["noise_sigma_ppm_m"])
        if (frames.ndim != 3 or frames.shape[0] != 3 or frames.shape != clean.shape
                or not np.isfinite(frames).all() or not math.isfinite(sigma) or sigma < 0):
            raise ValueError("invalid cal300 image triplet or noise sigma")
        scores = []
        for direction in ("forward", "backward"):
            for pair in range(2):
                source, target = (pair, pair + 1) if direction == "forward" else (pair + 1, pair)
                truth = np.asarray((split.flow if direction == "forward" else split.flow_bw)[index, pair], dtype=np.float32)
                if truth.shape != (2, *frames.shape[-2:]):
                    raise ValueError("cal300 truth flow shape differs from its frames")
                valid = np.isfinite(truth).all(axis=0) & np.isfinite(clean[source]) & (clean[source] >= max(sigma, 1e-6))
                count = int(valid.sum())
                if count == 0:
                    if direction == "forward":
                        raise ValueError(f"cal300 sequence{index} forward pair{pair} has no valid plume pixels")
                    empty_backward.append({"sequence": index, "pair": pair})
                    backward_pairs.append({"sequence": index, "direction": direction, "pair": pair,
                                           "valid_pixels": 0, "status": "undefined_truth_support", "relative_epe": None})
                    continue
                estimate, _ = flow_fn(frames[source], frames[target])
                estimate = np.asarray(estimate, dtype=np.float64)
                if estimate.shape != truth.shape or not np.isfinite(estimate[:, valid]).all():
                    raise ValueError("cal300 predicted flow is nonfinite or has an invalid shape")
                truth_valid = truth[:, valid].astype(np.float64)
                epe = float(np.linalg.norm(estimate[:, valid] - truth_valid, axis=0).mean())
                magnitude = float(np.linalg.norm(truth_valid, axis=0).mean())
                score = epe / max(magnitude, SELECTION_FLOOR_PX)
                if not math.isfinite(score):
                    raise ValueError("cal300 selection score is nonfinite")
                row = {"sequence": index, "direction": direction, "pair": pair, "valid_pixels": count,
                       "mean_epe_px": epe, "mean_truth_magnitude_px": magnitude, "relative_epe": score}
                if direction == "forward":
                    scores.append(score)
                    pairs.append(row)
                else:
                    backward_scores.append(score)
                    backward_pairs.append({**row, "status": "covered"})
        sequence_scores.append(float(np.mean(scores)))
    return {"schema": "plume_wind_v3_raft_selection_v1", "status": "complete", "split": "cal300",
            "samples": SELECTION_COUNT, "pairs_evaluated": len(pairs), "metric": SELECTION_METRIC,
            "denominator_floor_px": SELECTION_FLOOR_PX, "selection_score": float(np.median(sequence_scores)),
            "definition": "median300 sequences(mean 2forward(mean valid EPE / max(mean valid truth magnitude,1px))); backward diagnostic only",
            "sequence_scores": sequence_scores, "pairs": pairs,
            "backward_diagnostic": {"total_pairs": 2 * SELECTION_COUNT, "covered_pairs": len(backward_scores),
                                    "empty_pairs": len(empty_backward), "empty_pair_indices": empty_backward,
                                    "median_relative_epe_covered": float(np.median(backward_scores)) if backward_scores else None,
                                    "pairs": backward_pairs}}


def state_fingerprint(state):
    """Initial tensor content hash, independent of torch.save container names."""
    digest = hashlib.sha256()
    for name, tensor in sorted(state.items()):
        value = tensor.detach().cpu().contiguous()
        digest.update(json.dumps([name, str(value.dtype), list(value.shape)], separators=(",", ":")).encode())
        digest.update(value.numpy().tobytes())
    return digest.hexdigest()


def save_torch(path, value):
    import torch

    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".pending_", dir=path.parent)
    os.close(fd)
    try:
        torch.save(value, temporary)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_completion(folder):
    """Validate portable completion counts, selected-step evidence and hashes."""
    folder = Path(folder)
    def read(name):
        return json.loads((folder / name).read_text(encoding="utf-8"))
    completion, status, history = read("completion.json"), read("train.status.json"), read("history.json")
    report, provenance = read("best_val_report.json"), read("train.provenance.json")
    if (completion.get("schema") != "plume_wind_v3_raft_completion_v1" or completion.get("status") != "complete"
            or completion.get("smoke") is not False or completion.get("selection_split") != "cal300"
            or completion.get("selection_count") != SELECTION_COUNT or completion.get("selection_metric") != SELECTION_METRIC
            or status.get("status") != "complete" or status.get("smoke") is not False
            or status.get("selection_split") != "cal300" or status.get("selection_count") != SELECTION_COUNT):
        raise ValueError("RAFT completion is not a full cal300-selected run")
    total, selected = completion.get("total_steps_completed", 0), completion.get("selected_checkpoint_step", 0)
    if (not isinstance(total, int) or not isinstance(selected, int) or not 0 < selected <= total
            or status.get("steps") != total or status.get("optimizer_steps") != total
            or status.get("selected_checkpoint_step") != selected or not history or history[-1].get("optimizer_steps") != total):
        raise ValueError("RAFT completion optimizer/selected step counts differ")
    matches = [row for row in history if row.get("optimizer_steps") == selected]
    if (len(matches) != 1 or report.get("samples") != SELECTION_COUNT or report.get("split") != "cal300"
            or report.get("metric") != SELECTION_METRIC or report.get("pairs_evaluated") != 2 * SELECTION_COUNT
            or report.get("optimizer_steps") != selected or not math.isfinite(float(report.get("selection_score", math.nan)))
            or matches[0].get("selection_score") != report["selection_score"]):
        raise ValueError("RAFT selected report/history binding differs")
    backward = report.get("backward_diagnostic", {})
    if (backward.get("total_pairs") != 2 * SELECTION_COUNT
            or not isinstance(backward.get("covered_pairs"), int) or not isinstance(backward.get("empty_pairs"), int)
            or backward["covered_pairs"] + backward["empty_pairs"] != 2 * SELECTION_COUNT
            or len(backward.get("empty_pair_indices", [])) != backward["empty_pairs"]):
        raise ValueError("RAFT backward diagnostic denominator differs")
    artifacts = {"checkpoint_sha256": "best.pt", "last_checkpoint_sha256": "last.pt", "history_sha256": "history.json",
                 "selection_report_sha256": "best_val_report.json", "provenance_sha256": "train.provenance.json",
                 "train_status_sha256": "train.status.json", "initial_state_artifact_sha256": "initial_state.pt",
                 "effective_config_sha256": "effective_config.json"}
    if any(completion.get(key) != file_sha(folder / name) for key, name in artifacts.items()):
        raise ValueError("RAFT completion artifact hash differs")
    for key in ("eval_fingerprint", "protocol_fingerprint", "training_fingerprint", "source_fingerprint"):
        if not completion.get(key) or completion[key] != provenance.get(key):
            raise ValueError("RAFT completion provenance fingerprints differ")
    if (canonical_sha(provenance["effective_protocol"]) != provenance["protocol_fingerprint"]
            or canonical_sha(provenance["training_files"]) != provenance["training_fingerprint"]
            or canonical_sha(provenance["source_files"]) != provenance["source_fingerprint"]):
        raise ValueError("RAFT provenance content fingerprint differs")
    return completion


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--config", default=str(ROOT / "configs" / "v2.json"))
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "v2"))
    ap.add_argument("--selection-split", choices=["cal300"], default="cal300")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--variant", choices=["raft_small", "raft_large"])
    ap.add_argument("--steps", type=int)
    ap.add_argument("--batch-size", type=int)
    ap.add_argument("--seed", type=int)
    ap.add_argument("--init", help="absolute immutable checkpoint path; weights only")
    ap.add_argument("--no-pretrained", action="store_true")
    ap.add_argument("--resume", action="store_true", help="rejected: use a new named run")
    ap.add_argument("--set", action="append", dest="overrides")
    ap.add_argument("--val-limit", type=int, help="rejected: full cal300 only")
    args = ap.parse_args()
    import re
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.name):
        ap.error("name must be one safe run-directory name")
    if args.resume or args.val_limit is not None:
        ap.error("new v3 RAFT requires a new run and full cal300; resume/partial evaluation is forbidden")
    if args.init and not Path(args.init).is_absolute():
        ap.error("--init must name an absolute immutable checkpoint")
    verified = verify_inputs(ROOT)
    if file_record(args.config) != verified["fixed_files"]["configs/v2.json"]:
        ap.error("base config must match frozen v2; use recorded allowed --set overrides")
    training_root = Path(args.data_dir).resolve()
    if not training_root.is_relative_to((ROOT / "data").resolve()):
        ap.error("training cohort must be in the portable project/data tree")
    paths = sorted(training_root.glob("train_*.npz"))
    if not paths or any(not re.fullmatch(r"train_\d+\.npz", path.name) for path in paths):
        ap.error("training cohort requires canonical train_NNN.npz shards")
    training_files = {path.relative_to(ROOT).as_posix(): file_record(path) for path in paths}
    selection_files = {"data/v2/" + name: verified["fixed_files"]["data/v2/" + name]
                       for name in ("cal300_seq.npz", "cal300_seq.meta.jsonl")}

    import numpy as np
    import torch
    from torch.utils.data import DataLoader
    from plume_wind.data import load_config
    from plume_wind.raft_model import build_raft, sequence_loss
    from plume_wind.v2 import SeqSplit, TrainDatasetV2, raft_flow_fn_v2

    cfg = load_config(args.config)
    overrides = apply_overrides(cfg, args.overrides)
    if args.variant:
        cfg["raft"]["variant"] = args.variant
    if args.no_pretrained or args.init:
        cfg["raft"]["pretrained"] = False
    tr = cfg["train"]
    for option, key in ((args.steps, "steps"), (args.batch_size, "batch_size"), (args.seed, "seed")):
        if option is not None:
            if "train." + key in overrides and option != overrides["train." + key]:
                ap.error(f"conflicting CLI and --set value for train.{key}")
            tr[key] = option
    for key in ("steps", "batch_size", "grad_accumulation", "eval_every"):
        if isinstance(tr[key], bool) or not isinstance(tr[key], int) or tr[key] < 1:
            ap.error(f"train.{key} must be a positive integer")
    if not isinstance(tr["seed"], int) or tr["seed"] < 0 or not isinstance(tr["num_workers"], int) or tr["num_workers"] < 0:
        ap.error("seed and worker count must be nonnegative integers")
    for key in ("lr", "max_flow_px"):
        if not math.isfinite(tr[key]) or tr[key] <= 0:
            ap.error(f"train.{key} must be finite and positive")
    if not math.isfinite(tr["weight_decay"]) or tr["weight_decay"] < 0 or not 0 < tr["gamma"] <= 1:
        ap.error("weight decay must be nonnegative and gamma in(0,1]")
    mix = list(cfg["train_mix"].values())
    if not mix or any(not math.isfinite(v) or v < 0 for v in mix) or sum(mix) <= 0:
        ap.error("training mixture needs finite nonnegative weights with positive sum")
    steps, batch, accum = tr["steps"], tr["batch_size"], tr["grad_accumulation"]
    out = ROOT / "outputs" / "v2" / args.name
    out.mkdir(parents=True, exist_ok=False)
    import fcntl
    lock = (out / ".training.lock").open("a+b")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    RUN_CONTEXT.update(out=out, lock=lock, step=0)
    torch.manual_seed(tr["seed"])
    np.random.seed(tr["seed"])
    device = args.device
    initializer = {"kind": "checkpoint" if args.init else ("torchvision_default_pretrained" if cfg["raft"]["pretrained"] else "random"),
                   "variant": cfg["raft"]["variant"]}
    if args.init:
        initializer.update(path=str(Path(args.init).resolve()), sha256=file_sha(args.init))
    model = build_raft(cfg["raft"]["variant"], cfg["raft"]["pretrained"]).to(device)
    if args.init:
        ck = torch.load(args.init, map_location=device, weights_only=False)
        if ck.get("config", {}).get("raft", {}).get("variant", cfg["raft"]["variant"]) != cfg["raft"]["variant"]:
            raise ValueError("initializer variant differs from effective RAFT variant")
        model.load_state_dict(ck["model"])
        if file_sha(args.init) != initializer["sha256"]:
            raise RuntimeError("initializer changed while loading")
        del ck
    initializer["state_sha256"] = state_fingerprint(model.state_dict())
    save_torch(out / "initial_state.pt", {"model": model.state_dict(), "variant": cfg["raft"]["variant"],
                                        "state_sha256": initializer["state_sha256"]})
    atomic_json(out / "effective_config.json", cfg, exclusive=True)
    source_files = {}
    for relative in ("train_v2.py", "src/plume_wind/data.py", "src/plume_wind/v2.py", "src/plume_wind/synth.py",
                     "src/plume_wind/raft_model.py", "scripts/verify_v3_inputs.py", "configs/v2.json"):
        expected = file_record(ROOT / relative)
        target = out / "source_snapshot" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
        if file_record(target) != expected or file_record(ROOT / relative) != expected:
            raise RuntimeError("source changed while recording RAFT provenance")
        source_files[relative] = expected
    protocol_cfg = copy.deepcopy(cfg)
    del protocol_cfg["train"]["seed"]
    effective = {"config": protocol_cfg, "training_files": training_files, "source_files": source_files,
                 "initializer": {k: v for k, v in initializer.items() if k in {"kind", "variant", "sha256"}},
                 "selection": {"split": "cal300", "count": SELECTION_COUNT, "metric": SELECTION_METRIC,
                               "denominator_floor_px": SELECTION_FLOOR_PX,
                               "cal300_fingerprint": verified["split_fingerprints"]["cal300"]}}
    versions = {name: importlib.metadata.version(name) for name in ("torch", "torchvision", "numpy", "scipy")}
    provenance = {"schema": "plume_wind_v3_raft_provenance_v1", "name": args.name, "smoke": False,
                  "started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "argv": [sys.executable, *sys.argv],
                  "args": vars(args), "seed": tr["seed"], "effective_config": cfg, "initializer": initializer,
                  "initial_state_artifact_sha256": file_sha(out / "initial_state.pt"), "versions": versions,
                  "training_files": training_files, "selection_files": selection_files, "source_files": source_files,
                  "eval_fingerprint": verified["eval_fingerprint"], "effective_protocol": effective,
                  "protocol_fingerprint": canonical_sha(effective), "training_fingerprint": canonical_sha(training_files),
                  "source_fingerprint": canonical_sha(source_files)}
    atomic_json(out / "train.provenance.json", provenance, exclusive=True)
    provenance_sha = file_sha(out / "train.provenance.json")
    calibration = SeqSplit(ROOT / "data" / "v2", "cal300")
    if len(calibration) != SELECTION_COUNT:
        raise ValueError("frozen cal300 count differs")
    opt = torch.optim.AdamW(model.parameters(), lr=tr["lr"], weight_decay=tr["weight_decay"])
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=tr["lr"], total_steps=steps + 10, pct_start=0.05, anneal_strategy="linear")
    state = {"optimizer_steps": 0, "best_score": float("inf"), "selected_checkpoint_step": 0, "history": []}

    def save(path):
        save_torch(path, {"model": model.state_dict(), "optimizer": opt.state_dict(), "scheduler": sched.state_dict(), "config": cfg,
                         "overrides": overrides, "init": args.init, "smoke": False, "data_version": 2,
                         "selection_split": "cal300", "selection_count": SELECTION_COUNT, "selection_metric": SELECTION_METRIC,
                         "eval_fingerprint": verified["eval_fingerprint"], "protocol_fingerprint": provenance["protocol_fingerprint"],
                         "provenance_sha256": provenance_sha, **state})

    def status(text):
        atomic_json(out / "train.status.json", {"status": text, "name": args.name, "optimizer_steps": state["optimizer_steps"],
                    "total_steps_completed": state["optimizer_steps"], "steps": steps,
                    "best_score": state["best_score"] if math.isfinite(state["best_score"]) else None,
                    "selected_checkpoint_step": state["selected_checkpoint_step"], "variant": cfg["raft"]["variant"],
                    "pretrained": cfg["raft"]["pretrained"], "init": initializer, "overrides": overrides, "seed": tr["seed"],
                    "batch_size": batch, "smoke": False, "selection_split": "cal300", "selection_count": SELECTION_COUNT,
                    "selection_metric": SELECTION_METRIC, "val_split": "cal300", "val_count": SELECTION_COUNT,
                    "eval_fingerprint": verified["eval_fingerprint"], "protocol_fingerprint": provenance["protocol_fingerprint"],
                    "provenance_sha256": provenance_sha, "torch": torch.__version__})

    iters = int(cfg["raft"]["iterations"])
    scaler = torch.amp.GradScaler(enabled=bool(tr["amp"]) and device.startswith("cuda"))
    status("running")
    t0, running, count, draw_window = time.time(), 0.0, 0, 0
    next_evaluation = min(steps, tr["eval_every"])
    while state["optimizer_steps"] < steps:
        if sorted(path.relative_to(ROOT).as_posix() for path in training_root.glob("train_*.npz")) != sorted(training_files):
            raise RuntimeError("training cohort membership changed")
        remaining = next_evaluation - state["optimizer_steps"]
        ds = TrainDatasetV2(training_root, cfg, length=remaining * batch * accum, seed=tr["seed"] + 1000 * (draw_window + 1))
        draw_window += 1
        for relative, expected in training_files.items():
            if file_record(ROOT / relative) != expected:
                raise RuntimeError("training cohort changed while loading")
        loader = DataLoader(ds, batch_size=batch, shuffle=False, num_workers=tr["num_workers"], drop_last=True)
        model.train()
        opt.zero_grad(set_to_none=True)
        pending_loss = 0.0
        for k, (a, b, flow, valid) in enumerate(loader):
            a, b, flow, valid = a.to(device), b.to(device), flow.to(device), valid.to(device)
            with torch.autocast(device_type="cuda", enabled=scaler.is_enabled()):
                loss = sequence_loss(model(a, b, num_flow_updates=iters), flow, valid, tr["gamma"]) / accum
            if not torch.isfinite(loss):
                raise RuntimeError("non-finite training loss")
            pending_loss += float(loss.detach())
            scaler.scale(loss).backward()
            if (k + 1) % accum == 0:
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0, error_if_nonfinite=not scaler.is_enabled())
                previous_scale = scaler.get_scale()
                scaler.step(opt)
                scaler.update()
                updated = not scaler.is_enabled() or scaler.get_scale() >= previous_scale
                opt.zero_grad(set_to_none=True)
                if updated:
                    sched.step()
                    state["optimizer_steps"] += 1
                    RUN_CONTEXT["step"] = state["optimizer_steps"]
                    running += pending_loss
                    count += 1
                pending_loss = 0.0
                if state["optimizer_steps"] >= next_evaluation:
                    break
        if state["optimizer_steps"] < next_evaluation:
            continue  # AMP-skipped optimizer updates do not count as training steps.
        report = cal300_report(raft_flow_fn_v2(model, cfg, device), calibration)
        report.update(optimizer_steps=state["optimizer_steps"], eval_fingerprint=verified["eval_fingerprint"],
                      protocol_fingerprint=provenance["protocol_fingerprint"])
        entry = {"optimizer_steps": state["optimizer_steps"], "train_loss": running / max(count, 1), "seconds": time.time() - t0,
                 "selection_score": report["selection_score"], "selection_split": "cal300", "selection_count": SELECTION_COUNT,
                 "selection_metric": SELECTION_METRIC, "draw_windows": draw_window,
                 "backward_covered_pairs": report["backward_diagnostic"]["covered_pairs"],
                 "backward_empty_pairs": report["backward_diagnostic"]["empty_pairs"]}
        state["history"].append(entry)
        running, count = 0.0, 0
        if report["selection_score"] < state["best_score"]:
            state["best_score"] = report["selection_score"]
            state["selected_checkpoint_step"] = state["optimizer_steps"]
            save(out / "best.pt")
            atomic_json(out / "best_val_report.json", report)
        save(out / "last.pt")
        atomic_json(out / "history.json", state["history"])
        status("running")
        print(f"step {state['optimizer_steps']}/{steps} loss {entry['train_loss']:.4f} cal300 {SELECTION_METRIC} "
              f"{report['selection_score']:.6f} best {state['best_score']:.6f} "
              f"backward diagnostic {entry['backward_covered_pairs']}/600 covered, {entry['backward_empty_pairs']} empty", flush=True)
        next_evaluation = min(steps, next_evaluation + tr["eval_every"])
    if state["optimizer_steps"] != steps or not 0 < state["selected_checkpoint_step"] <= steps:
        raise RuntimeError("training did not complete its requested optimizer budget or select a checkpoint")
    final = verify_inputs(ROOT)
    if final["eval_fingerprint"] != verified["eval_fingerprint"]:
        raise RuntimeError("frozen evaluation changed during RAFT training")
    if sorted(path.relative_to(ROOT).as_posix() for path in training_root.glob("train_*.npz")) != sorted(training_files):
        raise RuntimeError("training cohort membership changed during training")
    for relative, expected in {**training_files, **selection_files, **source_files}.items():
        if file_record(ROOT / relative) != expected:
            raise RuntimeError(f"bound RAFT input/source changed: {relative}")
    if args.init and file_sha(args.init) != initializer["sha256"]:
        raise RuntimeError("initializer changed during training")
    status("complete")
    completion = {"schema": "plume_wind_v3_raft_completion_v1", "status": "complete", "name": args.name, "smoke": False,
                  "selection_split": "cal300", "selection_count": SELECTION_COUNT, "selection_metric": SELECTION_METRIC,
                  "total_steps_completed": steps, "selected_checkpoint_step": state["selected_checkpoint_step"],
                  "checkpoint_sha256": file_sha(out / "best.pt"), "last_checkpoint_sha256": file_sha(out / "last.pt"),
                  "history_sha256": file_sha(out / "history.json"), "selection_report_sha256": file_sha(out / "best_val_report.json"),
                  "provenance_sha256": provenance_sha, "train_status_sha256": file_sha(out / "train.status.json"),
                  "initial_state_artifact_sha256": file_sha(out / "initial_state.pt"), "effective_config_sha256": file_sha(out / "effective_config.json"),
                  "initial_state_sha256": initializer["state_sha256"], "eval_fingerprint": verified["eval_fingerprint"],
                  "protocol_fingerprint": provenance["protocol_fingerprint"], "training_fingerprint": provenance["training_fingerprint"],
                  "source_fingerprint": provenance["source_fingerprint"], "completed_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    atomic_json(out / "completion.json", completion, exclusive=True)
    validate_completion(out)


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        if "out" in RUN_CONTEXT:
            out = RUN_CONTEXT["out"]
            previous = json.loads((out / "train.status.json").read_text()) if (out / "train.status.json").exists() else {}
            atomic_json(out / "train.status.json", {**previous, "status": "failed", "error": repr(exc),
                        "optimizer_steps": RUN_CONTEXT.get("step", 0), "total_steps_completed": RUN_CONTEXT.get("step", 0)})
        raise
    finally:
        if "lock" in RUN_CONTEXT:
            RUN_CONTEXT["lock"].close()
