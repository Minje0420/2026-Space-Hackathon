"""Evaluate a flow method on a synthetic split with the shared pipeline.

  python evaluate.py --method lk --split test
  python evaluate.py --method raft --checkpoint outputs/raft_small_synthetic_v1/best.pt --split test

For stress_parallax three corrections are scored: none, the nominal assumed height, and the true
height (an upper bound that a real mission would not have).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.data import SPLIT_ORDER, Split, load_config, sha256_file  # noqa: E402
from plume_wind.pipeline import lk_flow_fn, phase_flow_fn  # noqa: E402
from plume_wind.scoring import score_split, stratified, summarize  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--method", choices=["lk", "phase", "raft"], required=True)
    ap.add_argument("--checkpoint")
    ap.add_argument("--config", default=str(ROOT / "configs" / "default.json"))
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "synthetic"))
    ap.add_argument("--split", choices=SPLIT_ORDER[1:], default="test")
    ap.add_argument("--output-dir")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()

    cfg = load_config(args.config)
    info = {"method": args.method, "split": args.split, "source_kind": "synthetic", "limit": args.limit,
            "config_sha256": sha256_file(args.config)}
    if args.method == "raft":
        if not args.checkpoint:
            raise SystemExit("--checkpoint is required for --method raft")
        from plume_wind.raft_model import load_checkpoint, raft_flow_fn
        model, ck_cfg, ck = load_checkpoint(args.checkpoint, args.device)
        cfg["raft"] = ck_cfg["raft"]
        flow_fn = raft_flow_fn(model, cfg, args.device)
        info.update({"checkpoint_sha256": sha256_file(args.checkpoint), "optimizer_steps": ck["optimizer_steps"],
                     "smoke_checkpoint": bool(ck.get("smoke", False))})
    elif args.method == "lk":
        flow_fn = lk_flow_fn(cfg)
    else:
        flow_fn = phase_flow_fn(cfg)

    out = Path(args.output_dir or ROOT / "outputs" / "evaluation" / args.method / args.split)
    out.mkdir(parents=True, exist_ok=True)
    split = Split(args.data_dir, args.split)
    modes = ["none", "nominal_height", "true_height"] if args.split == "stress_parallax" else ["none"]
    metrics = dict(info)
    for mode in modes:
        rows = score_split(split, cfg, flow_fn, parallax_mode=mode, limit=args.limit, progress=50)
        key = "overall" if mode == "none" and len(modes) == 1 else f"parallax_correction_{mode}"
        metrics[key] = summarize(rows)
        if len(modes) == 1:
            metrics["strata"] = stratified(rows)
        name = "per_sample.csv" if len(modes) == 1 else f"per_sample_{mode}.csv"
        with open(out / name, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in metrics.items() if k != "strata"}, indent=2))
    print("written:", out)


if __name__ == "__main__":
    main()
