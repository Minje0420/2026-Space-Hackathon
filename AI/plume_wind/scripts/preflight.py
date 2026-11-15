"""Checks to run before training: environment, data integrity, split sizes, and a model dry run.

  python scripts/preflight.py                 # data + classical path
  python scripts/preflight.py --require-torch # also builds RAFT and runs one forward/backward pass

No training on the prepared cohort happens here. Writes verification/preflight.json.
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.data import EVAL_SPLITS, SPLIT_ORDER, Split, generation_hash, load_config, noisy_hash, sha256_file  # noqa: E402
from plume_wind.pipeline import estimate_sequence, lk_flow_fn  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "default.json"))
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "synthetic"))
    ap.add_argument("--require-torch", action="store_true")
    ap.add_argument("--device", default="cpu")
    args = ap.parse_args()

    cfg = load_config(args.config)
    data = Path(args.data_dir)
    report = {"python": platform.python_version(), "numpy": np.__version__, "platform": platform.platform(), "checks": {}}
    failures = []

    def check(name, ok, detail=""):
        report["checks"][name] = {"ok": bool(ok), "detail": detail}
        if not ok:
            failures.append(name)
        print(("PASS " if ok else "FAIL ") + name + (f" - {detail}" if detail else ""), flush=True)

    manifest = json.loads((data / "manifest.json").read_text(encoding="utf-8"))
    check("generation_config_matches_data", manifest["generation_sha256"] == generation_hash(cfg))
    for name in SPLIT_ORDER:
        entry = manifest["splits"][name]
        check(f"{name}_file_hash", sha256_file(data / f"{name}.npz") == entry["npz_sha256"]
              and sha256_file(data / f"{name}.meta.jsonl") == entry["meta_sha256"], f"{entry['count']} samples")
    drift = 0
    for name in EVAL_SPLITS:
        split = Split(data, name)
        hashes = json.loads((data / f"{name}.noise_sha256.json").read_text(encoding="utf-8"))
        drift += sum(noisy_hash(split, i) != hashes[i] for i in range(len(split)))
    check("fixed_evaluation_noise_reproduces_on_this_machine", drift == 0,
          "all evaluation samples identical" if drift == 0 else f"{drift} samples differ; regenerate hashes is NOT allowed, report it")

    val = Split(data, "val")
    est = estimate_sequence(val.noisy_frames(0), val.meta[0]["frame_times_s"], val.meta[0]["gsd_m"], cfg, lk_flow_fn(cfg),
                            source_rc=(val.meta[0]["source_row"], val.meta[0]["source_col"]))
    check("classical_pipeline_runs", est["status"] in ("ok", "no_valid_motion"), est["status"])

    if args.require_torch:
        import torch
        import torchvision
        from plume_wind.raft_model import PairDataset, build_raft, sequence_loss

        report["torch"], report["torchvision"] = torch.__version__, torchvision.__version__
        report["cuda_available"] = bool(torch.cuda.is_available())
        if args.device.startswith("cuda"):
            check("cuda_available", torch.cuda.is_available())
        try:
            model = build_raft(cfg["raft"]["variant"], cfg["raft"]["pretrained"])
            check("pretrained_weights_available", True, "official torchvision weights loaded")
        except Exception as exc:  # no network and no cache
            check("pretrained_weights_available", False, f"{type(exc).__name__}: use --no-pretrained or provide the cache")
            model = build_raft(cfg["raft"]["variant"], False)
        model = model.to(args.device).train()
        ds = PairDataset(Split(data, "train"), cfg, train=True, limit=2, seed=0)
        a, b, flow, valid = (torch.stack(x).to(args.device) for x in zip(ds[0], ds[1]))
        loss = sequence_loss(model(a, b, num_flow_updates=int(cfg["raft"]["iterations"])), flow, valid, cfg["train"]["gamma"])
        loss.backward()
        grads = [p.grad for p in model.parameters() if p.grad is not None]
        check("raft_forward_backward", bool(torch.isfinite(loss)) and len(grads) > 0, f"loss {float(loss.detach()):.3f}; weights discarded")

    report["status"] = "passed" if not failures else "failed"
    report["prepared_cohort_training_started"] = False
    out = ROOT / "verification"
    out.mkdir(exist_ok=True)
    (out / "preflight.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("preflight", report["status"])
    sys.exit(0 if not failures else 1)


if __name__ == "__main__":
    main()
