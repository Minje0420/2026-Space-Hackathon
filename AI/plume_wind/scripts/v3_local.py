"""Emission estimates that use a speed per transect instead of one plume-wide speed (src/plume_wind/localflux.py).

  python scripts/v3_local.py --tag e06 --checkpoint <raft best.pt> --split les_val --data-dir data/les --device cuda \
      --flow-filter learned:<denoiser best.pt> --frames none,learned:<denoiser best.pt>
  python scripts/v3_local.py --tag none --split les_val --data-dir data/les          # stripe tracking only, no optical flow

--flow-filter  what the optical-flow model sees (as in v3_velocity.py)
--frames       which frames the mass profile and the stripe tracking use: none | gauss1 | gauss2 | median3 | wiener5 |
               bilateral | learned:<denoiser checkpoint>. Comma list; every entry gives its own set of keys.
               (tmean is not allowed: averaging the three frames removes the motion these estimators measure.)
--tag none     no optical flow: only stripe / stripe_cons, plume direction from the plume shape.

Keys: <tag>|sec|<level>|<frames>|thresh|-|<estimator>[_cal]   level = strict | relaxed | signal (which flow pixels are trusted)
Output: outputs/v3/results/<split>/<tag>__sec.json in the format of v3_grid.py, so v3_report.py lists these keys too.
Correction factors: --write-calibration on a calibration split writes outputs/v3/calibration_sec.json; later runs add _cal keys.
A split whose name contains "test" (and gf5) needs --final and is recorded in outputs/v3/test_ledger.jsonl.
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.data import load_config, sha256_file  # noqa: E402
from plume_wind.geometry import flow_to_velocity  # noqa: E402
from plume_wind.localflux import LOCAL_ESTIMATORS, pair_emissions, plume_axis, reliable_mask  # noqa: E402
from plume_wind.v2 import SeqSplit  # noqa: E402
from plume_wind.v3 import apply_filter, calibration_factor, pair_flow_vector, subset_masks, success_record, threshold_mask  # noqa: E402

LEVELS_USED = ("strict", "relaxed", "signal")


def _filter_fn(spec, device):
    if spec == "none":
        return lambda f: f
    if spec.startswith("learned:"):
        from plume_wind.nets import apply_denoise, load_aux
        model, ck = load_aux(spec.split(":", 1)[1], device)
        if ck["task"] != "denoise":
            raise SystemExit(f"{spec}: not a denoise checkpoint")
        return lambda f: np.asarray(apply_denoise(model, f, device), dtype=np.float32)
    return lambda f: np.asarray(apply_filter(spec, f), dtype=np.float32)


def _name(spec):
    return "learned:dn" if spec.startswith("learned:") else spec


def _les_request(argv):
    """Route only explicit new LES/external roles; legacy invocation is unchanged."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--split")
    known, _ = parser.parse_known_args(argv)
    return bool(known.split and (known.split.startswith("les_") or known.split == "gf5"))


def main():
    if _les_request(sys.argv[1:]):
        from les_local import main as les_main
        return les_main()
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--checkpoint")
    ap.add_argument("--flow-filter", default="none")
    ap.add_argument("--frames", default="none")
    ap.add_argument("--split", required=True)
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "v2"))
    ap.add_argument("--config", default=str(ROOT / "configs" / "v2.json"))
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--write-calibration", action="store_true")
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()
    protected = "test" in args.split or args.split == "gf5"
    if protected and not args.final:
        raise SystemExit(f"{args.split} is a final-check split: pass --final")
    if protected and args.write_calibration:
        raise SystemExit("correction factors never come from a final-check split")

    cfg = load_config(args.config)
    ecfg = cfg["emission"]
    info = {"split": args.split, "tag": args.tag, "flow_filter": _name(args.flow_filter), "samples": None,
            "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "aux": {}}
    flow_fn = None
    if args.tag != "none":
        from plume_wind.raft_model import load_checkpoint
        from plume_wind.v2 import raft_flow_fn_v2
        model, ck_cfg, ck = load_checkpoint(args.checkpoint, args.device)
        cfg["raft"] = ck_cfg["raft"]
        flow_fn = raft_flow_fn_v2(model, cfg, args.device)
        info.update({"checkpoint_sha256": sha256_file(args.checkpoint), "optimizer_steps": ck["optimizer_steps"]})
    flow_filter = _filter_fn(args.flow_filter, args.device)
    frame_specs = args.frames.split(",")
    if "tmean" in frame_specs:
        raise SystemExit("--frames tmean is not allowed: it averages the frames whose difference is measured")
    frame_fns = [(_name(s), _filter_fn(s, args.device)) for s in frame_specs]
    for s in [args.flow_filter] + frame_specs:
        if s.startswith("learned:"):
            info["aux"][s.split(":", 1)[1]] = sha256_file(s.split(":", 1)[1])

    split = SeqSplit(args.data_dir, args.split)
    n = len(split) if args.limit is None else min(args.limit, len(split))
    info["samples"] = n
    info["source_kind"] = split.meta[0].get("source_kind", "synthetic")
    levels = LEVELS_USED if flow_fn else ("shape",)
    est = {}
    for i in range(n):
        m = split.meta[i]
        noisy = split.noisy_frames(i)
        t, gsd, src = m["frame_times_s"], m["gsd_m"], (m["source_row"], m["source_col"])
        pairs = []
        if flow_fn:
            ff = np.asarray(flow_filter(noisy), dtype=np.float32)
            for a in range(2):
                fw, tex = flow_fn(ff[a], ff[a + 1])
                bw, _ = flow_fn(ff[a + 1], ff[a])
                pairs.append((ff[a], fw, bw, tex))
        for fname, fn in frame_fns:
            frames = np.asarray(fn(noisy), dtype=np.float32)
            masks = [threshold_mask(frames[a], src, ecfg) for a in range(2)]
            for level in levels:
                bulk, rel = None, [None, None]
                if flow_fn:  # plume-wide velocity exactly as v3 "median|<level>", used for direction and as a fallback
                    en, w = [], []
                    for a, (fa, fw, bw, tex) in enumerate(pairs):
                        r = pair_flow_vector(fa, fw, bw, tex, level, "median")
                        rel[a] = reliable_mask(fa, fw, bw, tex, level)
                        if r is not None:
                            en.append(flow_to_velocity(r[0], r[1], gsd, t[a + 1] - t[a]))
                            w.append(r[2])
                    if en:
                        w = np.asarray(w, dtype=np.float64)
                        bulk = (float(np.sum(w * [x[0] for x in en]) / w.sum()), float(np.sum(w * [x[1] for x in en]) / w.sum()))
                rows = {k: [] for k in LOCAL_ESTIMATORS}
                for a in range(2):
                    if bulk is not None and math.hypot(*bulk) > 0:
                        speed = math.hypot(*bulk)
                        axis = (bulk[0] / speed, bulk[1] / speed)
                    else:
                        speed, axis = None, plume_axis(frames[a], masks[a], src)
                    r = pair_emissions(frames[a], frames[a + 1], masks[a], src, axis, gsd, t[a + 1] - t[a], ecfg,
                                       flow_px=pairs[a][1] if flow_fn else None, reliable=rel[a], fallback_speed=speed)
                    for k in LOCAL_ESTIMATORS:
                        rows[k].append(r[k])
                for k in LOCAL_ESTIMATORS:
                    if not flow_fn and not k.startswith("stripe"):
                        continue
                    v = [x for x in rows[k] if np.isfinite(x) and x > 0]
                    est.setdefault(f"{args.tag}|sec|{level}|{fname}|thresh|-|{k}", []).append(float(np.mean(v)) if v else math.nan)
        if (i + 1) % 50 == 0:
            print(f"  {args.tag}: {i + 1}/{n}", flush=True)

    meta = split.meta[:n]
    truth = np.array([m["emission_mean_kgph"] for m in meta])
    subsets = subset_masks(meta)
    cal_path = ROOT / "outputs" / "v3" / "calibration_sec.json"
    cal = json.loads(cal_path.read_text(encoding="utf-8")) if cal_path.exists() else {}
    records, new_cal = [], {}
    for key, values in est.items():
        e = np.asarray(values, dtype=np.float64)
        records.append({"key": key, "subsets": success_record(e, truth, subsets)})
        if args.write_calibration:
            new_cal[key] = calibration_factor(e, truth)
        elif key in cal:
            records.append({"key": key + "_cal", "subsets": success_record(e * cal[key], truth, subsets)})
    out = ROOT / "outputs" / "v3" / "results" / args.split
    out.mkdir(parents=True, exist_ok=True)
    name = f"{args.tag}__sec" + ("__final" if protected else "")
    (out / f"{name}.json").write_text(json.dumps({**info, "records": records, "estimates": est, "truth_kgph": truth.tolist()}), encoding="utf-8")
    if args.write_calibration:
        cal.update(new_cal)
        cal_path.write_text(json.dumps(cal, indent=1), encoding="utf-8")
    if protected:
        with open(ROOT / "outputs" / "v3" / "test_ledger.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({**info, "stage": "sectional"}) + "\n")
    best = sorted(records, key=lambda r: -r["subsets"]["all"]["success"]["20"])[:8]
    for r in best:
        a = r["subsets"]["all"]
        print(f"  {r['key']}: within 20 % {a['success']['20']}/{a['n']}, reported {a['reported']}")
    print("written:", out / f"{name}.json")


if __name__ == "__main__":
    main()
