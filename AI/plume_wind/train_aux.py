"""Train one helper model for version 3. One run = one directory under outputs/v3/aux/.

  python train_aux.py --task seg     --arch unet --name seg_unet_w32 --device cuda
  python train_aux.py --task seg     --arch aspp --name seg_aspp_w32 --device cuda
  python train_aux.py --task denoise --name dn_unet_w32 --device cuda
  python train_aux.py --task regress --name rg_w32 --device cuda
  python train_aux.py --task vel     --name vel_w32 --device cuda
  python train_aux.py --task vel --vel-loss relative --name vel_relative_w32 --device cuda
  python train_aux.py --task vel --arch corr --name vel_corr_w32 --device cuda
  python train_aux.py --task seg --arch paper_cnn_aspp --seg-loss tversky --name seg_yang_cnn --device cuda

Training data: data/v2/aux_train_*.npz (+ meta), noise drawn fresh for every sample.
Selection: every --eval-every steps on --val-split (default cal300, so val600 stays untouched by model selection); best.pt is the best VAL step.
  seg     -> mean IoU against the noise-free plume mask          (higher is better)
  denoise -> remaining error / error of the unfiltered input     (lower is better)
  regress -> median |estimate/truth - 1| using the TRUE velocity (lower is better)
  vel     -> median |velocity error| / true speed                (lower is better)
TEST and the real scene are never read here.
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from verify_v3_inputs import atomic_json, canonical_sha, file_record, file_sha, verify_inputs  # noqa: E402

RUN_CONTEXT = {}
PAPER_SEG_ARCHS = ("paper_cnn_aspp", "paper_inception_unet", "paper_segformer")


def validate_segmentation_options(task, arch, kind, width=32):
    if kind not in ("bce", "tversky"):
        raise ValueError("seg-loss must be bce or tversky")
    if task != "seg" and (kind != "bce" or arch in PAPER_SEG_ARCHS):
        raise ValueError("paper architectures and segmentation loss options are only valid for task seg")
    if arch in PAPER_SEG_ARCHS and width != 32:
        raise ValueError("author channels are fixed; paper architectures use width32 only as a compatibility marker")


def segmentation_loss(prediction, target, kind="bce"):
    """Existing logit BCE or the unchanged author's exact flattened Tversky.

    All model adapters provide logits; from_logits=True applies exactly one
    sigmoid inside the author loss, including probability->logit adapters.
    """
    import torch.nn.functional as F
    if kind == "bce":
        return F.binary_cross_entropy_with_logits(prediction, target)
    if kind != "tversky":
        raise ValueError("seg-loss must be bce or tversky")
    from plume_wind.vendor.yang2026.losses.tversky import TverskyLoss
    return TverskyLoss(alpha=0.3, beta=0.7, from_logits=True)(prediction.contiguous(), target.contiguous())


def validate_velocity_options(task, arch, kind, floor_px):
    """Reject unused velocity-specific options before creating a run directory."""
    if kind not in ("absolute", "relative"):
        raise ValueError("vel-loss must be absolute or relative")
    if not math.isfinite(floor_px) or floor_px <= 0:
        raise ValueError("vel-loss-floor-px must be finite and positive")
    if task != "vel" and (arch == "corr" or kind != "absolute" or floor_px != 1.0):
        raise ValueError("corr architecture and velocity loss options are only valid for task vel")


def velocity_loss(prediction, target, kind="absolute", floor_px=1.0):
    """SmoothL1 on normalized displacement or on relative vector error.

    Absolute is the original training call, unchanged. Relative converts both
    tensors from displacement / VEL_UNIT_PX to pixels, then divides the error
    by max(target vector length, floor_px). The 1 px default bounds the weight
    of stationary and very small movements; no true wind or timing enters the
    network. This loss is a project choice, not a paper reproduction.
    """
    import torch
    import torch.nn.functional as F
    from plume_wind.nets import VEL_UNIT_PX

    validate_velocity_options("vel", "unet", kind, floor_px)
    if kind == "absolute":
        return F.smooth_l1_loss(prediction, target)
    if prediction.shape != target.shape or target.ndim != 2 or target.shape[-1] != 2:
        raise ValueError("relative velocity loss expects matching B x 2 displacements")
    denominator = torch.linalg.vector_norm(target.detach() * VEL_UNIT_PX, dim=-1, keepdim=True).clamp_min(floor_px)
    relative_error = (prediction - target) * VEL_UNIT_PX / denominator
    return F.smooth_l1_loss(relative_error, torch.zeros_like(relative_error))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", choices=["seg", "denoise", "regress", "vel"], required=True)
    ap.add_argument("--arch", choices=["unet", "aspp", "corr", *PAPER_SEG_ARCHS], default="unet")
    ap.add_argument("--seg-loss", choices=["bce", "tversky"], default="bce")
    ap.add_argument("--vel-loss", choices=["absolute", "relative"], default="absolute")
    ap.add_argument("--vel-loss-floor-px", type=float, default=1.0,
                    help="positive target-displacement floor in pixels for relative velocity loss (task vel only)")
    ap.add_argument("--width", type=int, default=32)
    ap.add_argument("--name", required=True)
    ap.add_argument("--config", default=str(ROOT / "configs" / "v2.json"))
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "v2"))
    ap.add_argument("--train-shards", help="comma-separated canonical aux_train_NNN.npz basenames; default all; sorted before loading")
    ap.add_argument("--val-split", choices=["cal300"], default="cal300")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--steps", type=int, default=20000)
    ap.add_argument("--batch-size", type=int, default=32)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--eval-every", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--num-workers", type=int, default=8)
    ap.add_argument("--mask-fraction", type=float, default=0.03)
    ap.add_argument("--val-limit", type=int, help="rejected for production; use artificial unit fixtures for smoke checks")
    args = ap.parse_args()
    import re
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.name):
        ap.error("name must be a single safe run-directory name")
    if args.val_limit is not None:
        ap.error("production checkpoint selection must use full cal300; partial/smoke training cannot enter the grid")
    if min(args.steps, args.batch_size, args.eval_every, args.width) < 1 or args.width % 8 or args.num_workers < 0 or args.seed < 0:
        ap.error("invalid positive budget/width, worker count or seed")
    if not math.isfinite(args.lr) or args.lr <= 0 or not 0 < args.mask_fraction < 1:
        ap.error("lr must be finite/positive and mask fraction between0 and1")
    try:
        validate_velocity_options(args.task, args.arch, args.vel_loss, args.vel_loss_floor_px)
        validate_segmentation_options(args.task, args.arch, args.seg_loss, args.width)
    except ValueError as exc:
        ap.error(str(exc))
    verified = verify_inputs(ROOT)
    if file_sha(args.config) != verified["fixed_files"]["configs/v2.json"]["sha256"]:
        ap.error("training configuration must match the frozen canonical v2 configuration")
    root = Path(args.data_dir).resolve()
    if not root.is_relative_to((ROOT / "data").resolve()):
        ap.error("training inputs must be inside the portable project/data tree")
    for name in ("cal300_seq.npz", "cal300_seq.meta.jsonl"):
        if file_record(root / name) != verified["fixed_files"]["data/v2/" + name]:
            ap.error("selected data-dir cal300 differs from the frozen canonical split")

    import numpy as np
    import torch
    import torch.nn.functional as F
    from torch.utils.data import DataLoader, Dataset

    from plume_wind.data import load_config
    from plume_wind.nets import (VEL_UNIT_PX, apply_denoise, apply_regress, apply_seg, apply_vel, build, frame_scale,
                                paper_dependency_paths, regress_inputs, regress_target, save_checkpoint, verify_paper_vendor)
    from plume_wind.v2 import SeqSplit, noise_v2
    from plume_wind.v3 import truth_mask

    cfg = load_config(args.config)
    if args.arch in PAPER_SEG_ARCHS or args.seg_loss == "tversky":
        verify_paper_vendor(args.arch, args.seg_loss)
    out = ROOT / "outputs" / "v3" / "aux" / args.name
    out.mkdir(parents=True, exist_ok=False)  # never silently reuse a failed/partial run
    import fcntl
    lock = (out / ".training.lock").open("a+b")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    RUN_CONTEXT.update(out=out, lock=lock, step=0)
    torch.manual_seed(args.seed)

    files = sorted(root.glob("aux_train_*.npz"))
    if any(not re.fullmatch(r"aux_train_\d+\.npz", p.name) for p in files):
        raise RuntimeError("unexpected noncanonical auxiliary training filename")
    if args.train_shards is not None:
        requested = [s.strip() for s in args.train_shards.split(",")]
        available = {p.name: p for p in files}
        if not requested or len(set(requested)) != len(requested) or any(not re.fullmatch(r"aux_train_\d+\.npz", s) or s not in available for s in requested):
            raise RuntimeError("--train-shards requires unique existing canonical basenames")
        files = [available[name] for name in sorted(requested)]
    if not files:
        raise SystemExit("no aux_train_*.npz; run scripts/prepare_v3.py --train N first")
    training_files = {}
    arrays = []
    meta = []
    for f in files:
        for p in (f, f.with_suffix(".meta.jsonl")):
            training_files[p.relative_to(ROOT).as_posix()] = file_record(p)
        with np.load(f, allow_pickle=False) as z:
            arrays.append(z["clean"])
        with open(str(f).replace(".npz", ".meta.jsonl"), encoding="utf-8") as fh:
            meta += [json.loads(line) for line in fh if line.strip()]
    clean = np.concatenate(arrays)
    del arrays
    assert len(meta) == len(clean)
    for relative, expected in training_files.items():
        if file_record(ROOT / relative) != expected:
            raise RuntimeError(f"training input changed while loading: {relative}")
    paper_model = build(args.task, args.arch, args.width) if args.arch in PAPER_SEG_ARCHS else None
    source_files = {}
    source_paths = ("train_aux.py", "src/plume_wind/nets.py", "src/plume_wind/v3.py", "scripts/verify_v3_inputs.py",
                    "src/plume_wind/data.py", "src/plume_wind/v2.py", "src/plume_wind/synth.py", "configs/v2.json")
    for relative in (*source_paths, *paper_dependency_paths(args.arch, args.seg_loss)):
        expected = file_record(ROOT / relative)
        target = out / "source_snapshot" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
        if file_record(target) != expected or file_record(ROOT / relative) != expected:
            raise RuntimeError(f"source changed while recording training provenance: {relative}")
        source_files[relative] = expected
    calibration_files = {"data/v2/" + name: verified["fixed_files"]["data/v2/" + name]
                         for name in ("cal300_seq.npz", "cal300_seq.meta.jsonl")}
    effective = {"hparams": {k: v for k, v in vars(args).items() if k not in {"name", "seed", "device", "config", "data_dir", "train_shards"}},
                 "training_files": training_files, "source_files": source_files,
                 "eval_fingerprint": verified["eval_fingerprint"], "cal300_fingerprint": verified["split_fingerprints"]["cal300"],
                 "selection_criterion": {"split": "cal300", "count": 300,
                                         "metric": {"seg": "mean_iou", "denoise": "mean_normalized_l1", "vel": "median_pair_mean_relative_velocity_error", "regress": "median_relative_emission_error_with_true_velocity"}[args.task],
                                         "higher_better": args.task == "seg"}}
    if paper_model is not None:
        effective["paper_segmentation"] = {**paper_model.training_spec(), "actual_train_shape": list(clean.shape[1:]),
                                          "target": "synthetic clean frame >= max(mask_fraction * clean frame max, 1e-9)",
                                          "mask_fraction": args.mask_fraction, "seg_loss": args.seg_loss,
                                          "paper_dataset_or_full_training_reproduction": False}
    if args.seg_loss == "tversky":
        effective["segmentation_loss"] = {"name": "unchanged Yang TverskyLoss", "FN_weight": 0.3, "FP_weight": 0.7,
                                          "epsilon": 1e-7, "from_logits": True, "reduction": "flatten whole minibatch and frames"}
    provenance = {"schema": "plume_wind_aux_provenance_v1", "name": args.name, "smoke": False,
                  "started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  "argv": [sys.executable, *sys.argv], "args": vars(args), "training_files": training_files,
                  "calibration_files": calibration_files, "source_files": source_files,
                  "eval_fingerprint": verified["eval_fingerprint"], "effective_protocol": effective,
                  "protocol_fingerprint": canonical_sha(effective), "training_fingerprint": canonical_sha(training_files),
                  "source_fingerprint": canonical_sha(source_files)}
    atomic_json(out / "train.provenance.json", provenance, exclusive=True)
    provenance_sha = file_sha(out / "train.provenance.json")

    class Train(Dataset):
        def __len__(self):
            return args.steps * args.batch_size

        def __getitem__(self, idx):
            rng = np.random.default_rng([args.seed, idx])
            k = int(rng.integers(len(clean)))
            c = clean[k].astype(np.float32)
            m = meta[k]
            en = np.mean(np.array(m["plume_velocity_east_north_mps"]), axis=0)
            east, north = float(en[0]), float(en[1])
            src = [m["source_row"], m["source_col"]]
            flip_lr, flip_ud = rng.random() < 0.5, rng.random() < 0.5
            if flip_lr:  # mirror left-right
                c = c[:, :, ::-1]
                east, src[1] = -east, c.shape[2] - 1 - src[1]
            if flip_ud:  # mirror up-down (rows grow southward)
                c = c[:, ::-1, :]
                north, src[0] = -north, c.shape[1] - 1 - src[0]
            c = np.ascontiguousarray(c)
            noisy, _ = noise_v2(c, cfg, rng)
            s = frame_scale(noisy)
            if args.task == "vel":
                p = int(rng.integers(2))
                e, nn_ = m["plume_velocity_east_north_mps"][p]
                e, nn_ = (-e if flip_lr else e), (-nn_ if flip_ud else nn_)
                dt = (m["dt1_s"], m["dt2_s"])[p]
                tgt = np.array([e * dt / m["gsd_m"], -nn_ * dt / m["gsd_m"]], dtype=np.float32) / VEL_UNIT_PX
                pair = noisy[p:p + 2]
                if rng.random() < 0.3:  # time-reversed pair: the motion must come from the two frames, not from the plume shape
                    pair, tgt = pair[::-1], -tgt
                pair = np.ascontiguousarray(pair)
                return torch.from_numpy(pair / frame_scale(pair)), torch.from_numpy(tgt)
            if args.task == "seg":
                return torch.from_numpy(noisy / s), torch.from_numpy(np.stack([truth_mask(x, args.mask_fraction) for x in c]).astype(np.float32))
            if args.task == "denoise":
                return torch.from_numpy(noisy / s), torch.from_numpy(c / s)
            return (torch.from_numpy(regress_inputs(noisy, src, east, north)),
                    torch.tensor(regress_target(m["emission_mean_kgph"], math.hypot(east, north), m["gsd_m"], s), dtype=torch.float32))

    val = SeqSplit(root, args.val_split)
    n_val = len(val)
    if n_val != 300:
        raise RuntimeError("production aux selection requires all300 cal300 sequences")

    def evaluate(model):
        model.eval()
        scores = []
        for i in range(n_val):
            noisy, c, m = val.noisy_frames(i), val.clean[i].astype(np.float32), val.meta[i]
            if args.task == "seg":
                pred = apply_seg(model, noisy, args.device)
                tgt = np.stack([truth_mask(x, args.mask_fraction) for x in c])
                union = (pred | tgt).sum()
                scores.append((pred & tgt).sum() / union if union else 1.0)
            elif args.task == "denoise":
                den = apply_denoise(model, noisy, args.device)
                scores.append(float(np.abs(den - c).mean() / max(np.abs(noisy - c).mean(), 1e-9)))
            elif args.task == "vel":
                errs = []
                for p in range(2):
                    u, v = apply_vel(model, noisy[p], noisy[p + 1], args.device)
                    dt = (m["dt1_s"], m["dt2_s"])[p]
                    e, nn_ = m["plume_velocity_east_north_mps"][p]
                    errs.append(math.hypot(u * m["gsd_m"] / dt - e, -v * m["gsd_m"] / dt - nn_) / max(math.hypot(e, nn_), 1e-9))
                scores.append(float(np.mean(errs)))
            else:
                en = np.mean(np.array(m["plume_velocity_east_north_mps"]), axis=0)
                q = apply_regress(model, noisy, (m["source_row"], m["source_col"]), float(en[0]), float(en[1]), m["gsd_m"], args.device)
                scores.append(abs(q / m["emission_mean_kgph"] - 1))
        model.train()
        return float(np.mean(scores)) if args.task in ("seg", "denoise") else float(np.median(scores))

    model = (paper_model if paper_model is not None else build(args.task, args.arch, args.width)).to(args.device)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, total_steps=args.steps + 10, pct_start=0.05)
    loader = DataLoader(Train(), batch_size=args.batch_size, shuffle=False, num_workers=args.num_workers, drop_last=True)
    higher_better = args.task == "seg"
    best, history, t0, running, window_count = (-math.inf if higher_better else math.inf), [], time.time(), 0.0, 0
    selected_step = 0

    def status(text, step):
        atomic_json(out / "train.status.json", {"status": text, "name": args.name, "task": args.task, "arch": args.arch, "width": args.width,
                    "optimizer_steps": step, "steps": args.steps, "total_steps_completed": step,
                    "best_val_metric": best if math.isfinite(best) else None, "selected_checkpoint_step": selected_step,
                    "smoke": False, "val_split": "cal300", "val_count": n_val,
                    "protocol_fingerprint": provenance["protocol_fingerprint"], "eval_fingerprint": verified["eval_fingerprint"],
                    "provenance_sha256": provenance_sha})

    status("running", 0)
    for step, (x, y) in enumerate(loader, start=1):
        x, y = x.to(args.device), y.to(args.device)
        pred = model(x)
        if args.task == "seg":
            loss = segmentation_loss(pred, y, args.seg_loss)
        elif args.task == "denoise":
            loss = F.l1_loss(x - pred, y)  # the network predicts the noise
        elif args.task == "vel":
            loss = velocity_loss(pred, y, args.vel_loss, args.vel_loss_floor_px)
        else:
            loss = F.smooth_l1_loss(pred, y)
        if not torch.isfinite(loss):
            status("failed_non_finite_loss", step)
            raise RuntimeError("non-finite loss")
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0, error_if_nonfinite=True)
        opt.step()
        sched.step()
        RUN_CONTEXT["step"] = step
        running += float(loss.detach())
        window_count += 1
        if step % args.eval_every == 0 or step == args.steps:
            metric = evaluate(model)
            if not math.isfinite(metric):
                raise RuntimeError("non-finite cal300 selection metric")
            history.append({"optimizer_steps": step, "train_loss": running / window_count, "val_metric": metric, "seconds": time.time() - t0})
            running, window_count = 0.0, 0
            if (metric > best) if higher_better else (metric < best):
                best, selected_step = metric, step
                save_checkpoint(out / "best.pt", model, args.task, args.arch, args.width, step, metric,
                                {"mask_fraction": args.mask_fraction, "seed": args.seed, "name": args.name, "smoke": False,
                                 "seg_loss": args.seg_loss,
                                 "vel_loss": args.vel_loss, "vel_loss_floor_px": args.vel_loss_floor_px,
                                 "val_split": "cal300", "val_count": n_val, "provenance_sha256": provenance_sha,
                                 "eval_fingerprint": verified["eval_fingerprint"], "protocol_fingerprint": provenance["protocol_fingerprint"]})
            atomic_json(out / "history.json", history)
            status("running", step)
            print(f"step {step}/{args.steps} loss {history[-1]['train_loss']:.4f} val {metric:.4f} best {best:.4f}", flush=True)
        if step >= args.steps:
            break
    if RUN_CONTEXT["step"] != args.steps or selected_step <= 0:
        raise RuntimeError("training ended before its requested optimizer budget")
    final_inputs = verify_inputs(ROOT)
    if final_inputs["eval_fingerprint"] != verified["eval_fingerprint"]:
        raise RuntimeError("fixed evaluation changed during training")
    for relative, expected in {**training_files, **calibration_files}.items():
        if file_record(ROOT / relative) != expected:
            raise RuntimeError(f"listed original training/selection input changed: {relative}")
    for relative, expected in source_files.items():
        if file_record(ROOT / relative) != expected:
            raise RuntimeError(f"actual training source/dependency changed: {relative}")
    status("complete", RUN_CONTEXT["step"])
    atomic_json(out / "completion.json", {"schema": "plume_wind_aux_completion_v1", "status": "complete", "name": args.name,
                "task": args.task, "smoke": False, "val_split": "cal300", "val_count": n_val,
                "total_steps_completed": RUN_CONTEXT["step"], "selected_checkpoint_step": selected_step,
                "checkpoint_sha256": file_sha(out / "best.pt"), "history_sha256": file_sha(out / "history.json"),
                "provenance_sha256": provenance_sha, "train_status_sha256": file_sha(out / "train.status.json"),
                "eval_fingerprint": verified["eval_fingerprint"], "protocol_fingerprint": provenance["protocol_fingerprint"],
                "training_fingerprint": provenance["training_fingerprint"], "source_fingerprint": provenance["source_fingerprint"],
                "completed_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()}, exclusive=True)


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        if "out" in RUN_CONTEXT:
            out = RUN_CONTEXT["out"]
            existing = json.loads((out / "train.status.json").read_text()) if (out / "train.status.json").exists() else {}
            atomic_json(out / "train.status.json", {**existing, "status": "failed", "error": repr(exc),
                        "optimizer_steps": RUN_CONTEXT.get("step", 0), "total_steps_completed": RUN_CONTEXT.get("step", 0)})
        raise
    finally:
        if "lock" in RUN_CONTEXT:
            RUN_CONTEXT["lock"].close()
