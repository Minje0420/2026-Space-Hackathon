"""Version 2 data.

  python scripts/prepare_v2.py --eval                 # fixed VAL/TEST sequences + probes (done once, shipped)
  python scripts/prepare_v2.py --train 4000           # training simulations (run on the server, any size)
  python scripts/prepare_v2.py --train 4000 --shard 1 # more training data later: a new shard, new seeds

Evaluation inputs are stored as arrays and must never be regenerated on another machine.
Training shards only need to be different from the evaluation draws, which the seed layout guarantees.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.data import load_config, sha256_file  # noqa: E402
from plume_wind.v2 import PROBES, make_probe, noise_v2, simulate_v2  # noqa: E402

STREAM = {"val": 0, "test": 1, "probe_val": 2, "probe_test": 3}
TRAIN_STREAM_BASE = 100  # train shard k uses stream 100 + k


def _sim(args):
    cfg, stream, index = args
    seq = np.random.SeedSequence([int(cfg["base_seed"]), int(stream), int(index)])
    sim_seq, noise_seq = seq.spawn(2)
    out = simulate_v2(cfg, sim_seq)
    return index, out, noise_seq


def _eval_one(args):
    index, out, noise_seq = _sim(args)
    cfg = args[0]
    rng = np.random.default_rng(noise_seq)
    noisy, sigma = noise_v2(out["clean"], cfg, rng)
    meta = out["meta"]
    snr = float(np.percentile(out["clean"], 99.9)) / sigma
    meta.update({"index": int(index), "noise_sigma_ppm_m": sigma, "clutter_sigma_ppm_m": 0.0, "snr": snr, "plume_height_m": 0.0})
    return index, out["clean"].astype(np.float32), noisy.astype(np.float32), out["flow"].astype(np.float16), out["flow_bw"].astype(np.float16), meta


def _train_one(args):
    index, out, _ = _sim(args)
    return index, out["clean"].astype(np.float32), out["flow"].astype(np.float16), out["flow_bw"].astype(np.float16)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "v2.json"))
    ap.add_argument("--output-dir", default=str(ROOT / "data" / "v2"))
    ap.add_argument("--eval", action="store_true")
    ap.add_argument("--train", type=int, default=0)
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    cfg = load_config(args.config)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    with Pool(args.workers) as pool:
        if args.eval:
            if (out / "eval_manifest.json").exists():
                raise SystemExit("evaluation data already exists; it is fixed and must not be regenerated")
            manifest = {"schema": "plume_wind_v2_eval", "source_kind": "synthetic", "numpy": np.__version__, "files": {}}
            for split in ("val", "test"):
                n = cfg["eval_counts"][f"{split}_seq"]
                t0 = time.time()
                rows = sorted(pool.imap_unordered(_eval_one, [(cfg, STREAM[split], i) for i in range(n)], chunksize=4), key=lambda r: r[0])
                np.savez_compressed(out / f"{split}_seq.npz", clean=np.stack([r[1] for r in rows]), noisy=np.stack([r[2] for r in rows]),
                                    flow=np.stack([r[3] for r in rows]), flow_bw=np.stack([r[4] for r in rows]))
                with open(out / f"{split}_seq.meta.jsonl", "w", encoding="utf-8", newline="\n") as fh:
                    for r in rows:
                        fh.write(json.dumps(r[5], sort_keys=True) + "\n")
                print(f"{split}: {n} sequences in {time.time() - t0:.0f}s", flush=True)
                clean = np.stack([r[1] for r in rows]).astype(np.float32)
                for kind in PROBES:
                    count = cfg["eval_counts"]["probe_each"]
                    i1, i2, fl, va = [], [], [], []
                    for k in range(count):
                        rng = np.random.default_rng([int(cfg["base_seed"]), STREAM[f"probe_{split}"], PROBES.index(kind), k])
                        a, b, f, v = make_probe(kind, clean[k % len(clean), k % 3], cfg, rng)
                        i1.append(a.astype(np.float32)); i2.append(b.astype(np.float32)); fl.append(f.astype(np.float16)); va.append(v)
                    np.savez_compressed(out / f"{split}_probe_{kind}.npz", i1=np.stack(i1), i2=np.stack(i2), flow=np.stack(fl), valid=np.stack(va))
            for f in sorted(out.glob("*_seq.*")) + sorted(out.glob("*_probe_*.npz")):
                manifest["files"][f.name] = sha256_file(f)
            manifest["config_generation_sha256"] = hashlib.sha256(json.dumps(
                {k: cfg[k] for k in ("base_seed", "grid", "simulation", "sampling", "noise", "probes", "eval_counts")}, sort_keys=True).encode()).hexdigest()
            (out / "eval_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            print("evaluation data written")
        if args.train:
            target = out / f"train_{args.shard:03d}.npz"
            if target.exists():
                raise SystemExit(f"{target} exists; use a new --shard number")
            t0 = time.time()
            rows = sorted(pool.imap_unordered(_train_one, [(cfg, TRAIN_STREAM_BASE + args.shard, i) for i in range(args.train)], chunksize=8), key=lambda r: r[0])
            np.savez_compressed(target, clean=np.stack([r[1] for r in rows]), flow=np.stack([r[2] for r in rows]), flow_bw=np.stack([r[3] for r in rows]))
            print(f"{target.name}: {args.train} simulations in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
