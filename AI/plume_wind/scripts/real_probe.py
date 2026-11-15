"""Fixed diagnostic for a real multi-frame scene. No thresholds or model settings can be changed here.

  python scripts/real_probe.py --frames frames.npy --meta meta.json --method raft --checkpoint best.pt --output out.json

frames.npy: [T,H,W] co-registered enhancement maps (finite values). meta.json: {"gsd_m", "times_s"}.
Scales: the scene is also area-averaged by 2, 3, 4 and 8. Every scale is reported; none is hidden.
The reported 'selected' scale is chosen by a fixed rule: the largest confident area (in native pixels).
Each call is appended to outputs/v2/real_ledger.jsonl.
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.confidence import forward_backward_error  # noqa: E402
from plume_wind.data import load_config, sha256_file  # noqa: E402
from plume_wind.geometry import speed_bearing  # noqa: E402
from plume_wind.pipeline import estimate_sequence, lk_flow_fn  # noqa: E402

SCALES = (1, 2, 3, 4, 8)


def area_average(frames: np.ndarray, k: int) -> np.ndarray:
    if k == 1:
        return frames
    t, h, w = frames.shape
    h2, w2 = h // k * k, w // k * k
    return frames[:, :h2, :w2].reshape(t, h2 // k, k, w2 // k, k).mean(axis=(2, 4))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", required=True)
    ap.add_argument("--meta", required=True)
    ap.add_argument("--method", choices=["lk", "raft", "hybrid"], required=True)
    ap.add_argument("--hybrid-mode", choices=["refine", "agree", "refine_agree"], default="refine")
    ap.add_argument("--checkpoint")
    ap.add_argument("--config", default=str(ROOT / "configs" / "v2.json"))
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    cfg = load_config(args.config)
    meta = json.loads(Path(args.meta).read_text(encoding="utf-8"))
    frames = np.load(args.frames).astype(np.float32)
    if frames.ndim != 3 or not np.isfinite(frames).all():
        raise SystemExit("frames must be a finite [T,H,W] array")
    info = {"utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "frames": str(args.frames),
            "frames_sha256": sha256_file(args.frames), "method": args.method, "source_kind": "observed"}
    if args.method in ("raft", "hybrid"):
        from plume_wind.raft_model import load_checkpoint
        from plume_wind.v2 import raft_flow_fn_v2
        model, ck_cfg, ck = load_checkpoint(args.checkpoint, args.device)
        cfg["raft"] = ck_cfg["raft"]
        flow_fn = raft_flow_fn_v2(model, cfg, args.device)
        if args.method == "hybrid":
            from plume_wind.v2 import hybrid_flow_fn
            flow_fn = hybrid_flow_fn(flow_fn, cfg, args.hybrid_mode)
            info["hybrid_mode"] = args.hybrid_mode
        info.update({"checkpoint_sha256": sha256_file(args.checkpoint), "optimizer_steps": ck["optimizer_steps"]})
    else:
        flow_fn = lk_flow_fn(cfg)

    scales = []
    for k in SCALES:
        f = area_average(frames, k)
        if min(f.shape[1:]) < 24:
            continue
        gsd = meta["gsd_m"] * k
        est = estimate_sequence(f, meta["times_s"], gsd, cfg, flow_fn)
        entry = {"scale": k, "gsd_m": gsd, "shape": list(f.shape[1:]), "status": est["status"], "pairs": []}
        for p in est["pairs"]:
            a, b = p["pair"]
            fw = p["flow_apparent"]
            bw, _ = flow_fn(f[b], f[a])
            same, _ = flow_fn(f[a], f[a])
            fb = forward_backward_error(fw, bw)
            sig = f[a] > np.median(f[a]) + 3 * 1.4826 * np.median(np.abs(f[a] - np.median(f[a])))
            e, n = float(np.median(fw[0][sig])) * gsd / p["dt_s"], -float(np.median(fw[1][sig])) * gsd / p["dt_s"]
            sp, br = speed_bearing(e, n)
            entry["pairs"].append({
                "pair": p["pair"], "dt_s": p["dt_s"], "signal_pixels": int(sig.sum()), "confident_pixels": p["confident_pixels"],
                "forward_median_px_uv": [float(np.median(fw[0][sig])), float(np.median(fw[1][sig]))],
                "backward_median_px_uv": [float(np.median(bw[0][sig])), float(np.median(bw[1][sig]))],
                "fb_residual_median_px": float(np.median(fb[sig])),
                "identity_median_px": float(np.median(np.hypot(same[0], same[1])[sig])),
                "unfiltered_signal_region_speed_mps": sp, "unfiltered_signal_region_bearing_deg": br,
            })
        if est["status"] == "ok":
            entry.update({"speed_mps": est["speed_mps"], "toward_bearing_deg": est["toward_bearing_deg"]})
        entry["confident_native_pixels"] = int(sum(p["confident_pixels"] for p in est["pairs"]) * k * k)
        scales.append(entry)
    ok = [s for s in scales if s["status"] == "ok"]
    selected = max(ok, key=lambda s: s["confident_native_pixels"])["scale"] if ok else None
    result = {**info, "note": "apparent motion; parallax not removed. unfiltered_* values are diagnostics, not accepted results.",
              "selected_scale": selected, "scales": scales}
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    ledger = ROOT / "outputs" / "v2" / "real_ledger.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with open(ledger, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({**info, "selected_scale": selected, "statuses": {s["scale"]: s["status"] for s in scales}}) + "\n")
    for s in scales:
        print(s["scale"], s["status"], s.get("speed_mps"), [(p["confident_pixels"], round(p["fb_residual_median_px"], 2), round(p["identity_median_px"], 2)) for p in s["pairs"]])
    print("selected scale:", selected)


if __name__ == "__main__":
    main()
