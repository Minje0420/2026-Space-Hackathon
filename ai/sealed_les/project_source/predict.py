"""Plume velocity and emission rate for one observation (2 or 3 co-registered enhancement maps).

  python predict.py --method lk --frames f0.npy f1.npy f2.npy --meta meta.json --output-dir out

Frames: .npy [H,W] float arrays in ppm*m, or contract 1.1.0 enhancement_grid CSV files
(row,column,enhancement_ppm_m). All frames must already be on the same north-up grid.
meta.json: {"gsd_m", "times_s": [...], optional "source_row", "source_col",
            optional "parallax": {"height_m", "view_angles_deg": [...], "track_bearing_deg"}}
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.data import load_config  # noqa: E402
from plume_wind.pipeline import estimate_sequence, lk_flow_fn, phase_flow_fn  # noqa: E402


def read_frame(path: Path) -> np.ndarray:
    if path.suffix == ".npy":
        frame = np.load(path)
    elif path.suffix == ".csv":
        with open(path, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        h = max(int(r["row"]) for r in rows) + 1
        w = max(int(r["column"]) for r in rows) + 1
        frame = np.full((h, w), np.nan)
        for r in rows:
            if r["enhancement_ppm_m"] not in ("", "null", "None"):
                frame[int(r["row"]), int(r["column"])] = float(r["enhancement_ppm_m"])
    else:
        raise SystemExit(f"unsupported frame file {path}")
    if frame.ndim != 2:
        raise SystemExit(f"{path}: expected a 2-D map")
    if not np.isfinite(frame).all():
        raise SystemExit(f"{path}: contains missing values; motion tracking needs gap-free co-registered maps")
    return frame.astype(np.float32)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--method", choices=["lk", "phase", "raft"], default="lk")
    ap.add_argument("--checkpoint")
    ap.add_argument("--frames", nargs="+", required=True)
    ap.add_argument("--meta", required=True)
    ap.add_argument("--config", default=str(ROOT / "configs" / "default.json"))
    ap.add_argument("--output-dir", required=True)
    ap.add_argument("--device", default="cpu")
    args = ap.parse_args()

    cfg = load_config(args.config)
    meta = json.loads(Path(args.meta).read_text(encoding="utf-8"))
    frames = np.stack([read_frame(Path(p)) for p in args.frames])
    if args.method == "raft":
        if not args.checkpoint:
            raise SystemExit("--checkpoint is required for --method raft")
        from plume_wind.raft_model import load_checkpoint, raft_flow_fn
        model, ck_cfg, _ = load_checkpoint(args.checkpoint, args.device)
        cfg["raft"] = ck_cfg["raft"]
        flow_fn = raft_flow_fn(model, cfg, args.device)
    else:
        flow_fn = lk_flow_fn(cfg) if args.method == "lk" else phase_flow_fn(cfg)

    source = (meta["source_row"], meta["source_col"]) if "source_row" in meta else None
    est = estimate_sequence(frames, meta["times_s"], meta["gsd_m"], cfg, flow_fn, source_rc=source, parallax=meta.get("parallax"))

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    np.save(out / "flow.npy", np.stack([p["flow"] for p in est["pairs"]]))
    np.save(out / "confidence.npy", np.stack([p["confidence"] for p in est["pairs"]]))
    for p in est["pairs"]:
        for key in ("flow", "flow_apparent", "confidence"):
            p.pop(key)
    est.update({"method": args.method, "quantity": "plume transport velocity (not a wind measurement)",
                "inputs": [str(p) for p in args.frames]})
    (out / "result.json").write_text(json.dumps(est, indent=2), encoding="utf-8")
    try:
        from plume_wind.plotting import plot_estimate
        plot_estimate(frames, np.load(out / "flow.npy"), np.load(out / "confidence.npy"), est, out / "result.png")
    except ImportError:
        pass
    print(json.dumps(est, indent=2))


if __name__ == "__main__":
    main()
