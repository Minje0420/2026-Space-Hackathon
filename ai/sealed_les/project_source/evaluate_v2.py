"""Version 2 evaluation: gate metrics on fixed pair sets plus the full velocity/emission pipeline.

  python evaluate_v2.py --method lk --split val
  python evaluate_v2.py --method raft --checkpoint outputs/v2/<name>/best.pt --split val --device cuda
  python evaluate_v2.py --method raft --checkpoint outputs/v2/<name>/best.pt --split test --device cuda

Every --split test call is appended to outputs/v2/test_ledger.jsonl. TEST is for promoted candidates only.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.data import load_config, sha256_file  # noqa: E402
from plume_wind.pipeline import lk_flow_fn  # noqa: E402
from plume_wind.scoring import score_split, summarize  # noqa: E402
from plume_wind.v2 import SeqSplit, full_report  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--method", choices=["lk", "raft", "hybrid"], required=True)
    ap.add_argument("--hybrid-mode", choices=["refine", "agree", "refine_agree"], default="refine")
    ap.add_argument("--checkpoint")
    ap.add_argument("--config", default=str(ROOT / "configs" / "v2.json"))
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "v2"))
    ap.add_argument("--split", choices=["val", "test"], default="val")
    ap.add_argument("--output-dir")
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()

    cfg = load_config(args.config)
    info = {"method": args.method, "split": args.split, "limit": args.limit, "source_kind": "synthetic",
            "utc": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    if args.method in ("raft", "hybrid"):
        from plume_wind.raft_model import load_checkpoint
        from plume_wind.v2 import raft_flow_fn_v2
        model, ck_cfg, ck = load_checkpoint(args.checkpoint, args.device)
        cfg["raft"] = ck_cfg["raft"]  # architecture and input handling come from the checkpoint; gates and confidence do not
        flow_fn = raft_flow_fn_v2(model, cfg, args.device)
        if args.method == "hybrid":
            from plume_wind.v2 import hybrid_flow_fn
            flow_fn = hybrid_flow_fn(flow_fn, cfg, args.hybrid_mode)
            info["hybrid_mode"] = args.hybrid_mode
        info.update({"checkpoint": str(args.checkpoint), "checkpoint_sha256": sha256_file(args.checkpoint),
                     "optimizer_steps": ck["optimizer_steps"], "smoke_checkpoint": bool(ck.get("smoke", False)),
                     "variant": cfg["raft"]["variant"], "overrides": ck.get("overrides", {})})
        default_out = Path(args.checkpoint).parent / (f"evaluation_{args.split}" if args.method == "raft" else f"evaluation_{args.split}_hybrid_{args.hybrid_mode}")
    else:
        flow_fn = lk_flow_fn(cfg)
        default_out = ROOT / "outputs" / "v2" / "baseline_lk" / f"evaluation_{args.split}"
    out = Path(args.output_dir) if args.output_dir else default_out
    out.mkdir(parents=True, exist_ok=True)

    report = full_report(flow_fn, args.data_dir, args.split, cfg, limit=args.limit)
    rows = score_split(SeqSplit(args.data_dir, args.split), cfg, flow_fn, limit=args.limit)
    result = {**info, "gate_report": report, "pipeline": summarize(rows)}
    (out / "metrics.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    with open(out / "per_sample.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    if args.split == "test":
        ledger = ROOT / "outputs" / "v2" / "test_ledger.jsonl"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(ledger, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({**info, "all_gates_pass": report["all_gates_pass"], "selection_score": report["selection_score"]}) + "\n")
    p = result["pipeline"]
    print(json.dumps({"gates": report["gates"], "all_gates_pass": report["all_gates_pass"], "selection_score": report["selection_score"],
                      "velocity_reported": f"{p['velocity_reported']}/{p['samples']}", "speed_abs_error_mps": p["speed_abs_error_mps"],
                      "emission_band_relative_abs_error": p["emission_band_kgph"]["relative_abs_error"]}, indent=2))
    print("written:", out)


if __name__ == "__main__":
    main()
