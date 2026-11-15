"""Required StageD: original weak-forward RAFT training with frozen imperfect G.

Official RAFT, frozen E06/E05 initialization, registered LES TRAIN and full
les_cal300 approximate-forward sequence-L1 proxy. TRAIN uses original detector
cache observations and original imperfect G; CAL uses frozen G without random
perturbations. No backward labels, real-plume training, truth gate or EPE claim.
"""
from __future__ import annotations

import argparse
import copy
import json
import inspect
import os
from pathlib import Path
import random
import shutil
import sys
import time

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_name] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts"), str(ROOT)]
import numpy as np
import torch
import torchvision
from torch.utils.data import DataLoader, Subset

import les_runtime as runtime
from train_les_aux import FixtureInterrupt, atomic_torch, cpu_state, shard_names
from plume_wind.les_nets import ARTIFACTS, bound_path, history_selection, read_json, record, state_sha256
from plume_wind.les_raft import (CHECKPOINT_SCHEMA, PROVENANCE_SCHEMA, PROXY_METRIC, SCHEMA, WeakForwardTrain,
                                 initialize_raft, load_forward_cohort, proxy_report, sequence_loss, weak_pair)
from plume_wind.pipeline_nets import ObservationCache
from plume_wind.input_pipeline import PlumeInputPipeline, imperfect_training_gate, transform_probabilities
from plume_wind.gating import apply_gate
from prepare_les_pipeline_cache_batched import probability_batch
from verify_les_inputs import atomic_json, canonical_sha, verify_inputs
from v3_velocity import file_lock, safe_tag


def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name", required=True)
    ap.add_argument("--init", required=True)
    ap.add_argument("--train-shards", required=True)
    ap.add_argument("--train-cache", required=True)
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--steps", type=int, default=3000)
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--lr", type=float, default=1e-5)
    ap.add_argument("--eval-every", type=int, default=300)
    ap.add_argument("--save-every", type=int, default=300)
    ap.add_argument("--patience-evals", type=int, default=5)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--num-workers", type=int, default=4)
    ap.add_argument("--resume", action="store_true")
    return ap


def source_snapshot(project, out):
    names = ("scripts/train_les_raft.py", "src/plume_wind/les_raft.py", "scripts/train_les_aux.py", "src/plume_wind/les_nets.py",
        "src/plume_wind/raft_model.py", "src/plume_wind/data.py", "src/plume_wind/v2.py", "src/plume_wind/synth.py",
        "src/plume_wind/v3.py", "scripts/verify_les_inputs.py", "scripts/verify_v3_inputs.py", "scripts/les_runtime.py",
        "scripts/v3_velocity.py", "configs/v2.json", "requirements-server.txt",
        "scripts/train_les_raft_gated_stageD_v1.py", "src/plume_wind/pipeline_nets.py",
        "src/plume_wind/input_pipeline.py", "src/plume_wind/gating.py", "src/plume_wind/detector.py",
        "src/plume_wind/nets.py", "scripts/prepare_les_pipeline_cache_batched.py")
    sources = {}
    for rel in names:
        original, target = project / rel, out / "source_snapshot" / rel
        expected = record(original)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as fh:
            fh.write(original.read_bytes())
        if record(original) != expected or record(target) != expected:
            raise RuntimeError("D training source changed while snapshotting")
        target.chmod(0o444); sources[rel] = expected
    return sources


class GatedWeakForwardTrain(torch.utils.data.Dataset):
    """TRAIN-only original cache/gate perturbation, then original weak_pair."""
    def __init__(self, clean, forward, cache, cfg, seed, samples):
        self.clean, self.forward, self.cache, self.cfg, self.seed, self.samples = clean, forward, cache, cfg, seed, samples
        self.eligible = np.flatnonzero(np.array([float(m['emission_mean_kgph']) > 0 for m in cache.meta]) & np.asarray(cache.detected))
        if not len(self.eligible):
            raise ValueError('No original detected positive TRAIN samples; do not manufacture a gate')
    def __len__(self):
        return self.samples
    def __getitem__(self, index):
        rng = np.random.default_rng([self.seed, int(index)])
        case = int(self.eligible[int(rng.integers(len(self.eligible)))])
        pair = int(rng.integers(2)); meta = self.cache.meta[case]
        raw = np.array(self.cache.raw[case], dtype=np.float32, copy=True)
        gate = np.array(self.cache.gate[case], dtype=np.float32, copy=True)
        gate, _ = imperfect_training_gate(gate, (meta['source_row'], meta['source_col']),
                                          np.random.SeedSequence([self.seed, int(index), 814]))
        observed = apply_gate(raw, gate)
        # Original clean-plume weak-label support remains supervision only.
        # No clean image/truth gate enters frozen G or its perturbation.
        return weak_pair(observed, self.clean[case], self.forward[case], pair, self.cfg,
                         spatial_code=int(rng.integers(8)))


def gated_calibration(cal, pipeline, device):
    probability = probability_batch(pipeline.model, cal.noisy, batch_size=32,
                                    context=pipeline.checkpoint['context'], device=device)
    outputs = []
    rejected = 0
    for noisy, p, meta in zip(cal.noisy, probability, cal.meta):
        value = transform_probabilities(noisy, (meta['source_row'], meta['source_col']), p,
                                        mode='gated', gate_parameters=pipeline.parameters)
        rejected += int(not value['detected']); outputs.append(value['frames'])
    pipeline.verify()
    return np.asarray(outputs, dtype=np.float32), rejected


def run_training(args, project=ROOT, *, fixture=None, interrupt_after=None):
    safe_tag(args.name)
    names = shard_names(args.train_shards)
    if min(args.steps, args.batch_size, args.eval_every, args.save_every) < 1 or min(args.seed, args.num_workers, args.patience_evals) < 0 or not np.isfinite(args.lr) or args.lr <= 0:
        raise ValueError("invalid D budget/optimizer settings")
    project, toy = Path(project).resolve(), fixture is not None
    if toy and (args.device != "cpu" or Path(fixture["out"]).resolve().is_relative_to(project)):
        raise ValueError("D toys must remain CPU-only outside production output trees")
    random.seed(args.seed); np.random.seed(args.seed); torch.manual_seed(args.seed)
    if not toy:
        verified = verify_inputs(project, required_splits=("les_cal",))
        clean, forward, train_files = load_forward_cohort(project, names, verified)
        cal = runtime.FrozenSplit("les_cal", project)
        if any(m.get("flow_truth") != "instantaneous_flux_over_column" or m.get("backward_flow_truth") != "none" for m in cal.meta):
            raise ValueError("D calibration must declare approximate forward and absent backward labels")
        with np.load(project / "data/les/les_cal_seq.npz", allow_pickle=False) as z:
            cal_forward = z["flow"]  # deliberately never access flow_bw
        uid, cal_fp, cal_files = verified["protocol_uid"], verified["split_fingerprints"]["les_cal"], cal.binding["files"]
        model, cfg, initializer = initialize_raft(args.init, project)
        if names != ['aux_train_001.npz']:
            raise ValueError('StageD v1 uses exact registered stat001 LES TRAIN only; no hidden RB/old/eval data')
        cache = ObservationCache(args.train_cache, project, required_role='train')
        if cache.manifest['input']['name'] != 'aux_train_001' or cache.manifest['input']['source'] != 'les' or len(cache) != len(clean):
            raise ValueError('StageD cache must match complete original aux_train_001 order')
        gate_profile = cache.profile('gated')
        pipeline = PlumeInputPipeline(mode='gated', project=project,
            detector_seal=project / gate_profile['detector']['seal']['path'], device=args.device)
        if pipeline.profile != gate_profile:
            raise ValueError('Original cache and actual sealed G differ')
        cal_gated, cal_rejected = gated_calibration(cal, pipeline, args.device)
        positive = np.array([float(m['emission_mean_kgph']) > 0 for m in cache.meta])
        gate_protocol = {'schema': 'plume_wind_StageD_frozen_imperfect_G_v1', 'branch': 'gated',
            'cache_reference': cache.reference(), 'cache_held_files': cache.held, 'pipeline_profile': pipeline.profile,
            'pipeline_held_files': pipeline.held, 'TRAIN_samples_all': len(cache),
            'TRAIN_detected_positive_eligible': int((positive & np.asarray(cache.detected)).sum()),
            'TRAIN_rejected_positive_not_sampled': int((positive & ~np.asarray(cache.detected)).sum()),
            'TRAIN_nonpositive_not_sampled': int((~positive).sum()), 'CAL_samples_all': len(cal),
            'CAL_detector_rejected_still_scored_in_proxy': cal_rejected,
            'CAL_gate_augmentation': False, 'TRAIN_gate_augmentation': 'original imperfect_training_gate; seed[seed,index,814]',
            'weak_label_support': 'original clean-plume support; approximate instantaneous_flux_over_column; forward only',
            'ordinary_inference_rejection_policy': 'unchanged original gate; no output remains a scoring failure',
            'real_plume_training': False, 'TRAIN_RB_used': False}
        out = project / "outputs/les/raft" / args.name
    else:
        clean, forward, model, cfg, initializer, cal, cal_forward, out = (fixture[k] for k in
            ("clean", "forward", "model", "config", "initializer", "cal", "cal_forward", "out"))
        cfg = copy.deepcopy(cfg); out = Path(out)
        uid, cal_fp, train_files, cal_files = "D_ineligible_artificial_fixture", "no_physical_calibration", {}, {}
        raise ValueError('This actual StageD entry does not use fixture mode')
    if args.resume:
        if not out.is_dir() or (out / "completion.json").exists():
            raise ValueError("resume only a known incomplete D experiment")
    else:
        out.mkdir(parents=True, exist_ok=False)
    with file_lock(out / ".training.lock", nonblocking=True):
        flags = {"selection_split": "les_cal", "selection_count": len(cal), "selection_metric": PROXY_METRIC,
                 "forward_truth": "approximate", "backward_truth": "none", "pixel_epe_claim": False,
                 "protocol_uid": uid, "les_cal_fingerprint": cal_fp, "test_only": toy, "smoke": toy}
        if args.resume:
            provenance = read_json(out / "train.provenance.json")
            if provenance["args"] != {k: v for k, v in vars(args).items() if k != "resume"} or provenance["training_files"] != train_files or provenance["les_cal_fingerprint"] != cal_fp:
                raise ValueError("D resume cannot change its actual data/initializer/optimizer protocol")
            sources, effective = provenance["source_files"], provenance["effective_protocol"]
            for rel, row in sources.items():
                if record(project / rel) != row or record(out / "source_snapshot" / rel) != row:
                    raise ValueError("D resume requires exact archived sources")
            if cfg != effective["config"]:
                raise ValueError("D resume initialization/configuration differs")
            if gate_protocol != effective.get('gated_input_protocol') or gate_protocol != provenance.get('gated_input_protocol'):
                raise ValueError('StageD resume requires unchanged actual cache/M1 G dependencies')
        else:
            sources = source_snapshot(project, out)
            effective = {"schema": "plume_wind_les_raft_protocol_v1", "config": cfg, "train_shards": names,
                "steps": args.steps, "batch_size": args.batch_size, "lr": args.lr, "eval_every": args.eval_every,
                "save_every": args.save_every, "patience_evals": args.patience_evals, "seed": args.seed,
                "optimizer": "AdamW", "weight_decay": 1e-4, "clip_norm": 1.0, "amp": False,
                "scheduler": {"name": "OneCycleLR", "total_steps": args.steps + 10, "pct_start": max(0.05, 2 / (args.steps + 10))},
                "training_files": train_files, "calibration_files": cal_files, "source_files": sources,
                "protocol_uid": uid, "les_cal_fingerprint": cal_fp, "initialization": initializer,
                "augmentation": "original cached observed noise; frozen imperfect common G; spatial dihedral; no time reversal",
                "gated_input_protocol": gate_protocol, **flags}
            provenance = {"schema": PROVENANCE_SCHEMA if not toy else "plume_wind_les_raft_fixture_provenance_v1",
                "name": args.name, "args": {k: v for k, v in vars(args).items() if k != "resume"}, "initialization": initializer,
                "training_files": train_files, "calibration_files": cal_files, "source_files": sources,
                "training_fingerprint": canonical_sha(train_files), "source_fingerprint": canonical_sha(sources),
                "effective_protocol": effective, "protocol_fingerprint": canonical_sha(effective),
                "gated_input_protocol": gate_protocol, **flags,
                "environment": {"torch": torch.__version__, "torchvision": torchvision.__version__,
                    "raft_definition": record(inspect.getfile(type(model))), "python": sys.version}}
            atomic_json(out / "effective_config.json", effective); atomic_json(out / "train.provenance.json", provenance)
            atomic_torch(out / "initial_state.pt", {"model": cpu_state(model), "initializer": initializer, "test_only": toy}, exclusive=True)
        psha = record(out / "train.provenance.json")["sha256"]
        model = model.to(args.device).float()
        opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, total_steps=effective["scheduler"]["total_steps"], pct_start=effective["scheduler"]["pct_start"])
        step, history, waiting, best, selected, best_payload, best_report, running, count = 0, [], 0, None, 0, None, None, 0.0, 0
        if args.resume:
            r = torch.load(out / "resume.pt", map_location="cpu", weights_only=False)
            if r["protocol_fingerprint"] != provenance["protocol_fingerprint"] or r["provenance_sha256"] != psha:
                raise ValueError("D optimizer resume provenance differs")
            model.load_state_dict(r["model"], strict=True); opt.load_state_dict(r["optimizer"]); sched.load_state_dict(r["scheduler"])
            step, history, waiting, best, selected, best_payload, best_report, running, count = (r[k] for k in
                ("optimizer_steps", "history", "waiting", "best", "selected", "best_payload", "best_report", "running", "count"))
            if r["next_sample_index"] != step * args.batch_size:
                raise ValueError("D resume sample position differs")
            recovery = out / "resume_recovery" / str(time.time_ns()); recovery.mkdir(parents=True)
            for name in ("best.pt", "last.pt", "history.json", "best_val_report.json"):
                if (out / name).exists():
                    shutil.copyfile(out / name, recovery / name)
            if best_payload is not None:
                atomic_torch(out / "best.pt", best_payload); atomic_json(out / "best_val_report.json", best_report)
            atomic_json(out / "history.json", history)
            torch.set_rng_state(r["torch_rng"])
            if args.device.startswith("cuda"):
                torch.cuda.set_rng_state_all(r["cuda_rng"])
        def ck(metric):
            return {"schema": CHECKPOINT_SCHEMA, "model": cpu_state(model), "config": cfg, "optimizer_steps": step,
                    "val_metric": metric, "protocol_fingerprint": provenance["protocol_fingerprint"], "provenance_sha256": psha, **flags}
        def status(text, reason=None):
            atomic_json(out / "train.status.json", {"status": text, "optimizer_steps": step, "selected_checkpoint_step": selected,
                "stop_reason": reason, "protocol_fingerprint": provenance["protocol_fingerprint"], **flags})
        def save_resume():
            atomic_torch(out / "resume.pt", {"model": cpu_state(model), "optimizer": opt.state_dict(), "scheduler": sched.state_dict(),
                "optimizer_steps": step, "next_sample_index": step * args.batch_size, "history": history, "waiting": waiting,
                "best": best, "selected": selected, "best_payload": best_payload, "best_report": best_report, "running": running, "count": count,
                "torch_rng": torch.get_rng_state(), "cuda_rng": torch.cuda.get_rng_state_all() if args.device.startswith("cuda") else [],
                "protocol_fingerprint": provenance["protocol_fingerprint"], "provenance_sha256": psha, "test_only": toy})
        status("running")
        if not args.resume:
            save_resume()
        dataset = GatedWeakForwardTrain(clean, forward, cache, cfg, args.seed, args.steps * args.batch_size)
        loader = DataLoader(Subset(dataset, range(step * args.batch_size, len(dataset))), batch_size=args.batch_size, shuffle=False,
            num_workers=args.num_workers, drop_last=True, generator=torch.Generator().manual_seed(args.seed + 482))
        try:
            model.train()
            for a, b, target, valid in (() if args.patience_evals and waiting >= args.patience_evals else loader):
                a, b, target, valid = (x.to(args.device) for x in (a, b, target, valid))
                predictions = model(a, b, num_flow_updates=int(cfg["raft"]["iterations"]))
                loss = sequence_loss(predictions, target, valid, cfg["train"]["gamma"])
                if not bool(torch.isfinite(loss)):
                    raise ValueError("nonfinite D forward proxy training loss")
                opt.zero_grad(set_to_none=True); loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0, error_if_nonfinite=True)
                opt.step(); sched.step(); step += 1; running += float(loss.detach()); count += 1
                measured = step % args.eval_every == 0 or step == args.steps
                if measured:
                    report = proxy_report(model, cal.clean, cal_gated, cal_forward, cfg, args.device, test_only=toy)
                    metric = report["val_metric"]
                    history.append({"optimizer_steps": step, "val_metric": metric, "train_loss": running / count,
                                    "split": "les_cal", "samples": len(cal), "pairs_evaluated": 2 * len(cal)})
                    if best is None or metric < best:
                        best, selected, waiting = metric, step, 0
                        best_payload = ck(metric); best_report = {**report, "optimizer_steps": step, "les_cal_fingerprint": cal_fp}
                        atomic_torch(out / "best.pt", best_payload); atomic_json(out / "best_val_report.json", best_report)
                    else:
                        waiting += 1
                    running, count = 0.0, 0
                    atomic_json(out / "history.json", history); atomic_torch(out / "last.pt", ck(metric)); cal.verify_held()
                if measured or step % args.save_every == 0:
                    status("running"); save_resume()
                if toy and interrupt_after is not None and step >= interrupt_after:
                    raise FixtureInterrupt("D artificial CPU interruption")
                if measured and args.patience_evals and waiting >= args.patience_evals:
                    break
            chosen, actual, reason = history_selection(history, "vel", args.steps, args.patience_evals)
            if actual != step or chosen["optimizer_steps"] != selected:
                raise RuntimeError("D stopped before its fully evaluated terminal state")
            if not toy:
                final = verify_inputs(project, required_splits=("les_cal",))
                if final["protocol_uid"] != uid or final["split_fingerprints"]["les_cal"] != cal_fp or record(bound_path(project, initializer["path"])) != initializer["checkpoint"]:
                    raise RuntimeError("D original scientific inputs or initializer changed")
            for rel, row in {**train_files, **cal_files, **sources}.items():
                if record(project / rel) != row:
                    raise RuntimeError("D held source/input changed")
            cache.verify(); pipeline.verify(); cal.verify_held(); status("complete", reason)
            completion = {"schema": SCHEMA if not toy else "plume_wind_les_raft_fixture_completion_v1", "status": "complete",
                "total_steps_completed": step, "selected_checkpoint_step": selected, "stop_reason": reason,
                "protocol_fingerprint": provenance["protocol_fingerprint"], "training_fingerprint": provenance["training_fingerprint"],
                "source_fingerprint": provenance["source_fingerprint"], "initial_state_sha256": initializer["state_sha256"], **flags,
                **{key: record(out / filename)["sha256"] for filename, key in ARTIFACTS.items()}}
            pending = out / ".completion.pending.json"
            atomic_json(pending, completion); os.link(pending, out / "completion.json"); pending.unlink()
            return completion
        except BaseException:
            status("failed_or_interrupted"); raise


def main():
    run_training(parser().parse_args())


if __name__ == "__main__":
    main()
