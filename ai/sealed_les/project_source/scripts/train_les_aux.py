"""Train unchanged helper nets on explicit registered LES TRAIN, select on les_cal.

Recipes: scratch=LES/random init; finetune=LES/exact completed old checkpoint;
mixed=50/50 LES and explicitly named old AUX000/001, random init. Every sample
is indexed deterministically, so a resumed optimizer continues the same stream.
Artificial in-memory fixtures are an internal test API, never a CLI bypass.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import sys
import tempfile
import time

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_name] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts"), str(ROOT)]

import numpy as np
import torch
from torch.utils.data import DataLoader, Dataset, Subset

from plume_wind import nets
from plume_wind.data import load_config
from plume_wind.les_nets import (ARTIFACTS, CHECKPOINT_SCHEMA, METRICS, PROVENANCE_SCHEMA, SCHEMA,
                                bound_path, history_selection, read_json, record, state_sha256)
from plume_wind.v2 import noise_v2
from plume_wind.v3 import truth_mask
from verify_les_inputs import atomic_json, canonical_sha, verify_inputs
import les_runtime as runtime
import train_aux as original
from v3_velocity import file_lock, safe_tag

RUN_CONTEXT = {}


def shard_names(text, *, old=False):
    names = text.split(",") if text else []
    if not names or names != [s.strip() for s in names] or len(set(names)) != len(names):
        raise ValueError("cohorts require explicit unique comma-separated canonical shard basenames")
    if any(not re.fullmatch(r"aux_train_[0-9]{3,}\.npz", n) or old and n not in ("aux_train_000.npz", "aux_train_001.npz") for n in names):
        raise ValueError("only canonical LES shards / old AUX000 and001 are allowed")
    return sorted(names)


def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--task", choices=nets.TASKS, required=True)
    ap.add_argument("--arch", choices=["unet", "aspp", "corr", *nets.PAPER_SEG_ARCHS], default="unet")
    ap.add_argument("--width", type=int, default=32)
    ap.add_argument("--recipe", choices=["scratch", "finetune", "mixed"], required=True)
    ap.add_argument("--init-checkpoint")
    ap.add_argument("--train-shards", required=True)
    ap.add_argument("--old-train-shards")
    ap.add_argument("--name", required=True)
    ap.add_argument("--config", default=str(ROOT / "configs/v2.json"))
    ap.add_argument("--val-split", choices=["les_cal"], default="les_cal")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--steps", type=int, default=20000)
    ap.add_argument("--batch-size", type=int, default=32)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--eval-every", type=int, default=1000)
    ap.add_argument("--save-every", type=int, default=1000)
    ap.add_argument("--patience-evals", type=int, default=6, help="zero disables early stop; only full les_cal is consulted")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--num-workers", type=int, default=4)
    ap.add_argument("--mask-fraction", type=float, default=0.03)
    ap.add_argument("--seg-loss", choices=["bce", "tversky"], default="bce")
    ap.add_argument("--vel-loss", choices=["absolute", "relative"], default="absolute")
    ap.add_argument("--vel-loss-floor-px", type=float, default=1.0)
    ap.add_argument("--augmentation", choices=["general", "target100_200"], default="general")
    ap.add_argument("--resume", action="store_true")
    return ap


def validate_args(a):
    safe_tag(a.name)
    shard_names(a.train_shards)
    if a.recipe == "mixed":
        shard_names(a.old_train_shards, old=True)
        if a.batch_size % 2:
            raise ValueError("mixed requires even batches for exact50/50 sampling")
    elif a.old_train_shards:
        raise ValueError("old TRAIN is admitted only by the explicit mixed recipe")
    if (a.recipe == "finetune") != bool(a.init_checkpoint):
        raise ValueError("only finetune requires an exact completed old checkpoint")
    if min(a.steps, a.batch_size, a.eval_every, a.save_every, a.width) < 1 or a.width % 8 or min(a.seed, a.num_workers, a.patience_evals) < 0:
        raise ValueError("invalid positive budget/width/interval or nonnegative seed/workers/patience")
    if not math.isfinite(a.lr) or a.lr <= 0 or not 0 < a.mask_fraction < 1 or a.val_split != "les_cal":
        raise ValueError("invalid learning rate/mask or non-les_cal selection")
    original.validate_velocity_options(a.task, a.arch, a.vel_loss, a.vel_loss_floor_px)
    original.validate_segmentation_options(a.task, a.arch, a.seg_loss, a.width)


def load_pools(project, args, verification):
    files, pools = {}, []
    specifications = [("les", "data/les", shard_names(args.train_shards), verification["training_files"])]
    if args.recipe == "mixed":
        from verify_v3_inputs import verify_inputs as verify_old
        old = verify_old(project)
        specifications.append(("old", "data/v2", shard_names(args.old_train_shards, old=True), old["training_files"]))
    for source, folder, names, registered in specifications:
        clean, metadata = [], []
        for name in names:
            relative = folder + "/" + name
            paths = [relative, relative.replace(".npz", ".meta.jsonl")]
            if source == "les":
                paths.append(folder + "/generation/" + name.removesuffix(".npz") + ".json")
            for rel in paths:
                actual = record(bound_path(project, rel))
                if registered.get(rel) != actual:
                    raise ValueError("unregistered/changed explicit TRAIN input: " + rel)
                files[rel] = actual
            rows = [json.loads(line) for line in bound_path(project, paths[1]).read_text().splitlines()]
            with np.load(bound_path(project, relative), allow_pickle=False) as z:
                c = z["clean"]
            if c.ndim != 4 or c.shape[1:] != (3, 128, 128) or c.dtype != np.float32 or len(rows) != len(c) or not np.isfinite(c).all():
                raise ValueError("TRAIN arrays/meta shape/count/type differ")
            if [m.get("index") for m in rows] != list(range(len(rows))):
                raise ValueError("TRAIN metadata is not in its immutable shard order")
            if source == "les" and any(m.get("les_role") != "train" or m.get("source_kind") != "les_synthetic" for m in rows):
                raise ValueError("LES training contains a foreign/evaluation role")
            clean.append(c); metadata.extend(rows)
        pools.append({"source": source, "clean": np.concatenate(clean), "meta": metadata})
    return pools, files


class TrainSamples(Dataset):
    def __init__(self, pools, args, cfg):
        self.pools, self.args, self.cfg = pools, args, cfg

    def __len__(self):
        return self.args.steps * self.args.batch_size

    def __getitem__(self, index):
        a = self.args
        rng = np.random.default_rng([a.seed, int(index)])
        pool = self.pools[index % 2] if a.recipe == "mixed" else self.pools[0]
        k = int(rng.integers(len(pool["clean"])))
        c, m = pool["clean"][k].astype(np.float32), pool["meta"][k]
        en = np.asarray(m["plume_velocity_east_north_mps"], dtype=np.float64)
        if en.shape != (2, 2) or not np.isfinite(en).all():
            raise ValueError("training requires two actual global transport intervals")
        east, north = map(float, en.mean(axis=0))
        src = [m["source_row"], m["source_col"]]
        flip_lr, flip_ud = rng.random() < 0.5, rng.random() < 0.5
        if flip_lr:
            c = c[:, :, ::-1]; east, src[1] = -east, c.shape[2] - 1 - src[1]
        if flip_ud:
            c = c[:, ::-1, :]; north, src[0] = -north, c.shape[1] - 1 - src[0]
        c = np.ascontiguousarray(c)
        q = float(m["emission_mean_kgph"])
        if a.augmentation == "target100_200":
            new_q = float(np.exp(rng.uniform(np.log(100.0), np.log(200.0))))
            c *= new_q / q; q = new_q
            sigma = float(rng.choice([25.0, 50.0, 100.0, 200.0]))
            peak = float(np.percentile(c, 99.9))
            if peak <= 0:
                raise ValueError("TRAIN passive scaling requires positive enhancement")
            noisy, _ = noise_v2(c, self.cfg, rng, snr=peak / sigma)
        else:
            noisy, _ = noise_v2(c, self.cfg, rng)
        scale = nets.frame_scale(noisy)
        if a.task == "vel":
            p = int(rng.integers(2))
            e, n = en[p]
            e, n = (-e if flip_lr else e), (-n if flip_ud else n)
            dt = (m["dt1_s"], m["dt2_s"])[p]
            target = np.array([e * dt / m["gsd_m"], -n * dt / m["gsd_m"]], np.float32) / nets.VEL_UNIT_PX
            pair = noisy[p:p + 2]
            if rng.random() < 0.3:
                pair, target = pair[::-1], -target
            pair = np.ascontiguousarray(pair)
            return torch.from_numpy(pair / nets.frame_scale(pair)), torch.from_numpy(target)
        if a.task == "seg":
            return torch.from_numpy(noisy / scale), torch.from_numpy(np.stack([truth_mask(x, a.mask_fraction) for x in c]).astype(np.float32))
        if a.task == "denoise":
            return torch.from_numpy(noisy / scale), torch.from_numpy(c / scale)
        return (torch.from_numpy(nets.regress_inputs(noisy, src, east, north)),
                torch.tensor(nets.regress_target(q, math.hypot(east, north), m["gsd_m"], scale), dtype=torch.float32))


def loss_for(task, prediction, x, y, args):
    if task == "seg":
        return original.segmentation_loss(prediction, y, args.seg_loss)
    if task == "denoise":
        return torch.nn.functional.l1_loss(x - prediction, y)
    if task == "vel":
        return original.velocity_loss(prediction, y, args.vel_loss, args.vel_loss_floor_px)
    return torch.nn.functional.smooth_l1_loss(prediction, y)


def evaluate(model, cal, args):
    model.eval()
    scores = []
    with torch.no_grad():
        for i in range(len(cal)):
            noisy, c, m = cal.noisy_frames(i), cal.clean[i].astype(np.float32), cal.meta[i]
            if args.task == "seg":
                predicted = nets.apply_seg(model, noisy, args.device)
                target = np.stack([truth_mask(x, args.mask_fraction) for x in c])
                union = (predicted | target).sum()
                scores.append(float((predicted & target).sum() / union) if union else 1.0)
            elif args.task == "denoise":
                denoised = nets.apply_denoise(model, noisy, args.device)
                scores.append(float(np.abs(denoised - c).mean() / max(np.abs(noisy - c).mean(), 1e-9)))
            elif args.task == "vel":
                errors = []
                for p in range(2):
                    u, v = nets.apply_vel(model, noisy[p], noisy[p + 1], args.device)
                    dt, (e, n) = (m["dt1_s"], m["dt2_s"])[p], m["plume_velocity_east_north_mps"][p]
                    errors.append(math.hypot(u * m["gsd_m"] / dt - e, -v * m["gsd_m"] / dt - n) / max(math.hypot(e, n), 1e-9))
                scores.append(float(np.mean(errors)))
            else:
                e, n = np.asarray(m["plume_velocity_east_north_mps"]).mean(axis=0)
                q = nets.apply_regress(model, noisy, (m["source_row"], m["source_col"]), float(e), float(n), m["gsd_m"], args.device)
                scores.append(abs(q / m["emission_mean_kgph"] - 1))
    model.train()
    if len(scores) != len(cal) or not np.isfinite(scores).all():
        raise ValueError("full calibration produced nonfinite/incomplete metrics")
    return float(np.mean(scores)) if args.task in ("seg", "denoise") else float(np.median(scores))


def atomic_torch(path, value, *, exclusive=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="les_model_", suffix=".pt", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            torch.save(value, stream)
            stream.flush(); os.fsync(stream.fileno())
        if exclusive:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def cpu_state(model):
    return {key: value.detach().cpu().clone() for key, value in model.state_dict().items()}


def initialize_model(args, project, *, old_loader=None):
    torch.manual_seed(args.seed)
    model = nets.build(args.task, args.arch, args.width)
    origin = {"kind": "random_scratch", "seed": args.seed}
    if args.recipe == "finetune":
        path = Path(args.init_checkpoint).resolve()
        before = record(path)
        old_model, ck = (old_loader or nets.load_aux)(path, "cpu")
        if not ck.get("_protocol_verified") or ck.get("_checkpoint_sha256") != before["sha256"] or record(path) != before:
            raise ValueError("finetune needs an unchanged strictly completed old helper")
        if any(ck.get(k) != getattr(args, k) for k in ("task", "arch", "width")):
            raise ValueError("finetune task/architecture/width must exactly match the old model")
        model.load_state_dict(old_model.state_dict(), strict=True)
        if state_sha256(model.state_dict()) != state_sha256(ck["model"]):
            raise ValueError("old initialization weights changed before the first optimizer step")
        origin.update(kind="verified_old_aux_checkpoint", path=path.relative_to(project).as_posix(),
                      checkpoint=before, completion=record(path.parent / "completion.json"))
    origin["state_sha256"] = state_sha256(model.state_dict())
    return model, origin


def source_snapshot(project, out, args):
    paths = ["scripts/train_les_aux.py", "src/plume_wind/les_nets.py", "src/plume_wind/nets.py", "src/plume_wind/v3.py",
        "src/plume_wind/data.py", "src/plume_wind/v2.py", "src/plume_wind/synth.py", "src/plume_wind/geometry.py",
        "scripts/verify_les_inputs.py", "scripts/verify_v3_inputs.py", "scripts/les_runtime.py", "train_aux.py",
        Path(args.config).resolve().relative_to(project).as_posix(), *nets.paper_dependency_paths(args.arch, args.seg_loss)]
    result = {}
    for rel in sorted(set(paths)):
        source, target = bound_path(project, rel), out / "source_snapshot" / rel
        expected = record(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as fh:
            fh.write(source.read_bytes())
        if record(source) != expected or record(target) != expected:
            raise RuntimeError("training source changed while snapshotting")
        target.chmod(0o444)
        result[rel] = expected
    return result


def effective_protocol(args, training_files, calibration_files, sources, protocol_uid, cal_fp, fixture):
    total = args.steps + 10
    return {"schema": "plume_wind_les_aux_protocol_v1", "test_only": fixture,
        "model": {k: getattr(args, k) for k in ("task", "arch", "width")}, "recipe": args.recipe,
        "sampling": {"les": 0.5, "old": 0.5, "schedule": "alternating_per_even_minibatch"} if args.recipe == "mixed" else {"les": 1.0, "old": 0.0, "schedule": "les_only"},
        "cohorts": {"les_shards": shard_names(args.train_shards), "old_shards": shard_names(args.old_train_shards, old=True) if args.recipe == "mixed" else []},
        "optimizer": {"name": "AdamW", "lr": args.lr, "weight_decay": 1e-4, "steps": args.steps,
            "batch_size": args.batch_size, "eval_every": args.eval_every, "save_every": args.save_every,
            "patience_evals": args.patience_evals, "gradient_clip_norm": 1.0, "amp": False,
            "scheduler": {"name": "OneCycleLR", "total_steps": total, "pct_start": max(0.05, 2.0 / total), "cycle_momentum": True}},
        "training_augmentation": {"name": args.augmentation, "mask_fraction": args.mask_fraction,
            "seg_loss": args.seg_loss, "vel_loss": args.vel_loss, "vel_loss_floor_px": args.vel_loss_floor_px,
            "target_emission_kgph": [100, 200] if args.augmentation == "target100_200" else None,
            "absolute_noise_ppm_m": [25, 50, 100, 200] if args.augmentation == "target100_200" else None,
            "evaluation_augmentation": False, "pixel_backward_truth_used": False},
        "selection": {"split": "les_cal", "count": 300 if not fixture else 2, "metric": METRICS[args.task], "higher_better": args.task == "seg"},
        "protocol_uid": protocol_uid, "les_cal_fingerprint": cal_fp, "training_files": training_files,
        "calibration_files": calibration_files, "source_files": sources, "seed": args.seed,
        "config_sha256": record(args.config)["sha256"]}


class FixtureInterrupt(RuntimeError):
    """Internal CPU fixture interruption, never a production CLI option."""


def run_training(args, project=ROOT, *, fixture=None, interrupt_after=None):
    validate_args(args)
    project = Path(project).resolve()
    toy = fixture is not None
    if toy and (args.device != "cpu" or Path(fixture["out"]).resolve().is_relative_to(project)):
        raise ValueError("artificial fixtures require CPU and the isolated server test temporary tree")
    cfg = load_config(args.config)
    if not toy:
        verified = verify_inputs(project, required_splits=("les_cal",))
        if verified.get("test_only"):
            raise ValueError("artificial TRAIN cannot enter production")
        pools, training_files = load_pools(project, args, verified)
        cal = runtime.FrozenSplit("les_cal", project)
        calibration_files = {str(Path(k).as_posix()): v for k, v in cal.binding["files"].items()}
        uid, cal_fp = verified["protocol_uid"], verified["split_fingerprints"]["les_cal"]
        out = project / "outputs/les/aux" / args.name
    else:
        pools, cal, out = fixture["pools"], fixture["cal"], Path(fixture["out"])
        training_files, calibration_files = {}, {}
        uid, cal_fp = "artificial_ineligible_fixture", "no_physical_calibration"
    if not toy and len(cal) != 300 or toy and len(cal) != 2:
        raise ValueError("production selection needs full les_cal300; toy fixtures are exactly two artificial cases")
    if args.resume:
        if not out.is_dir() or (out / "completion.json").exists():
            raise ValueError("resume requires an incomplete known run, never a completed/new model")
    else:
        out.mkdir(parents=True, exist_ok=False)
    RUN_CONTEXT.update(out=out, step=0)
    with file_lock(out / ".training.lock", nonblocking=True):
        if args.arch in nets.PAPER_SEG_ARCHS or args.seg_loss == "tversky":
            nets.verify_paper_vendor(args.arch, args.seg_loss)
        if args.resume:
            provenance = read_json(out / "train.provenance.json")
            saved_args = provenance["args"]
            current_args = {k: v for k, v in vars(args).items() if k != "resume"}
            if current_args != saved_args or provenance["protocol_uid"] != uid or provenance["les_cal_fingerprint"] != cal_fp or provenance["training_files"] != training_files:
                raise ValueError("resume cannot change inputs/recipe/seed/optimizer/configuration")
            sources = provenance["source_files"]
            for rel, expected in sources.items():
                if record(project / rel) != expected or record(out / "source_snapshot" / rel) != expected:
                    raise ValueError("resume must execute the exact archived training sources")
            effective = effective_protocol(args, training_files, calibration_files, sources, uid, cal_fp, toy)
            if effective != provenance["effective_protocol"]:
                raise ValueError("resume effective protocol changed")
            model = nets.build(args.task, args.arch, args.width)
            initial = torch.load(out / "initial_state.pt", map_location="cpu", weights_only=False)
            initialization = provenance["initialization"]
            if state_sha256(initial["model"]) != initialization["state_sha256"]:
                raise ValueError("resume initializer artifact changed")
        else:
            random.seed(args.seed); np.random.seed(args.seed); torch.manual_seed(args.seed)
            model, initialization = initialize_model(args, project)
            sources = source_snapshot(project, out, args)
            effective = effective_protocol(args, training_files, calibration_files, sources, uid, cal_fp, toy)
            effective["selection"]["count"] = len(cal)
            provenance = {"schema": PROVENANCE_SCHEMA if not toy else "plume_wind_les_aux_fixture_provenance_v1", "test_only": toy, "smoke": toy,
                "name": args.name, "task": args.task, "val_split": "les_cal", "val_count": len(cal), "protocol_uid": uid,
                "les_cal_fingerprint": cal_fp, "args": {k: v for k, v in vars(args).items() if k != "resume"},
                "initialization": initialization, "training_files": training_files, "calibration_files": calibration_files,
                "source_files": sources, "effective_protocol": effective, "protocol_fingerprint": canonical_sha(effective),
                "training_fingerprint": canonical_sha(training_files), "source_fingerprint": canonical_sha(sources),
                "environment": {"torch": torch.__version__, "numpy": np.__version__, "python": sys.version, "cuda_build": torch.version.cuda},
                "started_utc": runtime.now()}
            atomic_json(out / "effective_config.json", effective)
            atomic_json(out / "train.provenance.json", provenance)
            atomic_torch(out / "initial_state.pt", {"model": cpu_state(model), "initialization": initialization, "test_only": toy}, exclusive=True)
        provenance_sha = record(out / "train.provenance.json")["sha256"]
        model = model.to(args.device)
        opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
        scheduler = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, **{k: effective["optimizer"]["scheduler"][k] for k in ("total_steps", "pct_start", "cycle_momentum")})
        step, history, selected, best_value, running, window, waiting, best_payload, best_report = 0, [], 0, None, 0.0, 0, 0, None, None
        if args.resume:
            state = torch.load(out / "resume.pt", map_location="cpu", weights_only=False)
            if state.get("protocol_fingerprint") != provenance["protocol_fingerprint"] or state.get("provenance_sha256") != provenance_sha:
                raise ValueError("resume checkpoint provenance differs")
            model.load_state_dict(state["model"], strict=True); opt.load_state_dict(state["optimizer"]); scheduler.load_state_dict(state["scheduler"])
            step, history, selected, best_value, running, window, waiting, best_payload, best_report = (state[k] for k in
                ("optimizer_steps", "history", "selected_step", "best_value", "running_loss", "window_count", "waiting", "best_payload", "best_report"))
            if state["next_sample_index"] != step * args.batch_size or not 0 <= step <= args.steps:
                raise ValueError("resume sample position/budget differs")
            # Interrupted uncommitted writes are preserved before restoring the
            # last committed optimizer/history/best bundle, never cherry-picked.
            recovery = out / "resume_recovery" / ("attempt_" + str(time.time_ns()))
            recovery.mkdir(parents=True)
            for name in ("best.pt", "best_val_report.json", "history.json", "last.pt"):
                if (out / name).exists():
                    shutil.copyfile(out / name, recovery / name)
            if best_payload is not None:
                atomic_torch(out / "best.pt", best_payload); atomic_json(out / "best_val_report.json", best_report)
            atomic_json(out / "history.json", history)
            torch.set_rng_state(state["torch_rng"])
            if args.device.startswith("cuda"):
                torch.cuda.set_rng_state_all(state["cuda_rng"])
            random.setstate(state["python_rng"]); np.random.set_state(state["numpy_rng"])
        RUN_CONTEXT["step"] = step
        def checkpoint_payload(metric):
            return {"schema": CHECKPOINT_SCHEMA, "model": cpu_state(model), "task": args.task, "arch": args.arch, "width": args.width,
                "optimizer_steps": step, "val_metric": metric, "smoke": toy, "test_only": toy,
                "val_split": "les_cal", "val_count": len(cal), "protocol_uid": uid, "les_cal_fingerprint": cal_fp,
                "protocol_fingerprint": provenance["protocol_fingerprint"], "provenance_sha256": provenance_sha,
                "initial_state_sha256": initialization["state_sha256"], "seed": args.seed}
        def status(text, reason=None):
            atomic_json(out / "train.status.json", {"schema": "plume_wind_les_aux_status_v1", "status": text, "name": args.name,
                "task": args.task, "optimizer_steps": step, "requested_steps": args.steps, "selected_checkpoint_step": selected,
                "val_split": "les_cal", "val_count": len(cal), "protocol_uid": uid, "les_cal_fingerprint": cal_fp,
                "smoke": toy, "test_only": toy, "stop_reason": reason, "protocol_fingerprint": provenance["protocol_fingerprint"]})
        def save_resume():
            atomic_torch(out / "resume.pt", {"schema": "plume_wind_les_aux_resume_v1", "model": cpu_state(model),
                "optimizer": opt.state_dict(), "scheduler": scheduler.state_dict(), "optimizer_steps": step,
                "next_sample_index": step * args.batch_size, "history": history, "selected_step": selected,
                "best_value": best_value, "running_loss": running, "window_count": window, "waiting": waiting,
                "best_payload": best_payload, "best_report": best_report, "torch_rng": torch.get_rng_state(),
                "cuda_rng": torch.cuda.get_rng_state_all() if args.device.startswith("cuda") else [],
                "python_rng": random.getstate(), "numpy_rng": np.random.get_state(),
                "protocol_fingerprint": provenance["protocol_fingerprint"], "provenance_sha256": provenance_sha, "test_only": toy})
        status("running")
        if not args.resume:
            save_resume()
        dataset = TrainSamples(pools, args, cfg)
        indices = range(step * args.batch_size, len(dataset))
        loader = DataLoader(Subset(dataset, indices), batch_size=args.batch_size, shuffle=False, drop_last=True,
            num_workers=args.num_workers, generator=torch.Generator().manual_seed(args.seed + 485))
        started = time.monotonic()
        try:
            model.train()
            already_stopped = args.patience_evals > 0 and waiting >= args.patience_evals
            for x, y in (() if already_stopped else loader):
                x, y = x.to(args.device), y.to(args.device)
                loss = loss_for(args.task, model(x), x, y, args)
                if not bool(torch.isfinite(loss)):
                    raise RuntimeError("nonfinite training loss")
                opt.zero_grad(set_to_none=True); loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0, error_if_nonfinite=True)
                opt.step(); scheduler.step(); step += 1; RUN_CONTEXT["step"] = step
                running += float(loss.detach()); window += 1
                calibrated = step % args.eval_every == 0 or step == args.steps
                if calibrated:
                    metric = evaluate(model, cal, args)
                    history.append({"optimizer_steps": step, "train_loss": running / window, "val_metric": metric,
                        "split": "les_cal", "samples": len(cal), "seconds_this_segment": time.monotonic() - started})
                    improved = best_value is None or (metric > best_value if args.task == "seg" else metric < best_value)
                    if improved:
                        best_value, selected, waiting = metric, step, 0
                        best_payload = checkpoint_payload(metric)
                        best_report = {"split": "les_cal", "samples": len(cal), "optimizer_steps": step, "val_metric": metric,
                            "metric": METRICS[args.task], "les_cal_fingerprint": cal_fp, "test_only": toy}
                        atomic_torch(out / "best.pt", best_payload); atomic_json(out / "best_val_report.json", best_report)
                    else:
                        waiting += 1
                    running, window = 0.0, 0
                    atomic_json(out / "history.json", history)
                    atomic_torch(out / "last.pt", checkpoint_payload(metric))
                    cal.verify_held()
                    print(json.dumps({"step": step, "task": args.task, "cal_metric": metric, "best": best_value}), flush=True)
                if calibrated or step % args.save_every == 0:
                    status("running"); save_resume()
                if interrupt_after is not None and toy and step >= interrupt_after:
                    raise FixtureInterrupt("deliberate ineligible CPU fixture interruption")
                if calibrated and args.patience_evals and waiting >= args.patience_evals:
                    break
            chosen, total, reason = history_selection(history, args.task, args.steps, args.patience_evals)
            if total != step or chosen["optimizer_steps"] != selected:
                raise RuntimeError("training stopped without a fully evaluated terminal state")
            if not toy:
                final_verification = verify_inputs(project, required_splits=("les_cal",))
                if final_verification["protocol_uid"] != uid or final_verification["split_fingerprints"]["les_cal"] != cal_fp:
                    raise RuntimeError("registered calibration identity changed during training")
            for rel, expected in {**training_files, **calibration_files, **sources}.items():
                if record(project / rel) != expected:
                    raise RuntimeError("held scientific input/source changed during training: " + rel)
            if args.recipe == "finetune":
                origin = bound_path(project, initialization["path"])
                if record(origin) != initialization["checkpoint"] or record(origin.parent / "completion.json") != initialization["completion"]:
                    raise RuntimeError("frozen old initializer changed during fine-tuning")
            cal.verify_held()
            status("complete", reason)
            completion = {"schema": SCHEMA if not toy else "plume_wind_les_aux_fixture_completion_v1", "status": "complete",
                "name": args.name, "task": args.task, "test_only": toy, "smoke": toy, "val_split": "les_cal", "val_count": len(cal),
                "protocol_uid": uid, "les_cal_fingerprint": cal_fp, "protocol_fingerprint": provenance["protocol_fingerprint"],
                "training_fingerprint": provenance["training_fingerprint"], "source_fingerprint": provenance["source_fingerprint"],
                "total_steps_completed": step, "selected_checkpoint_step": selected, "stop_reason": reason,
                "selection_metric": METRICS[args.task], "initial_state_sha256": initialization["state_sha256"], "completed_utc": runtime.now(),
                **{key: record(out / name)["sha256"] for name, key in ARTIFACTS.items()}}
            if (out / "completion.json").exists():
                raise FileExistsError("completion already exists; never replace a completed model")
            temporary = out / ".completion.pending.json"
            atomic_json(temporary, completion); os.link(temporary, out / "completion.json"); temporary.unlink()
            return completion
        except BaseException as exc:
            status("interrupted" if isinstance(exc, (KeyboardInterrupt, FixtureInterrupt)) else "failed")
            raise


def main():
    args = parser().parse_args()
    run_training(args)


if __name__ == "__main__":
    main()
