"""Version 3 data, generated once on the server from the unchanged version 2 simulator.

  python scripts/prepare_v3.py --split val600 --workers 24   # 600 sequences, selection of methods
  python scripts/prepare_v3.py --split cal300 --workers 24   # 300 sequences, only for bias-correction factors
  python scripts/prepare_v3.py --train 6000 --shard 0 --workers 24   # training data WITH metadata (aux models)

Each split uses its own random stream, so none overlaps VAL(0) / TEST(1) / probes(2,3) / v2 train(100+k).
A split that exists is never regenerated. Hashes are written to data/v2/v3_manifest.json.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from plume_wind.data import load_config, sha256_file  # noqa: E402
from prepare_v2 import _eval_one, _sim  # noqa: E402
from verify_v3_inputs import (ProtocolError, atomic_json, file_record, file_sha, input_lock,
                              verify_inputs, verify_legacy_inputs)  # noqa: E402

STREAM = {"val600": 4, "cal300": 5}
COUNT = {"val600": 600, "cal300": 300}
TRAIN_STREAM_BASE = 200


def _train_one(args):
    index, out, _ = _sim(args)
    meta = out["meta"]
    meta["index"] = int(index)
    return index, out["clean"].astype(np.float32), meta


def _manifest(out: Path, name: str, generation: dict):
    path = out / "v3_manifest.json"
    m = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema": "plume_wind_v3_data", "source_kind": "synthetic", "files": {}}
    # Existing entries are expectations, never silently refresh them after a mismatch.
    for filename, digest in m["files"].items():
        if sha256_file(out / filename) != digest:
            raise ProtocolError(f"previous generated input hash mismatch: {filename}")
    for f in sorted(out.glob(f"{name}*")):
        if f.name in m["files"]:
            raise ProtocolError(f"generation already registered: {f.name}")
        m["files"][f.name] = sha256_file(f)
    m.setdefault("generation", {})[name] = generation
    atomic_json(path, m)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "v2.json"))
    ap.add_argument("--output-dir", default=str(ROOT / "data" / "v2"))
    ap.add_argument("--split", choices=list(STREAM))
    ap.add_argument("--count", type=int, help="smoke runs only")
    ap.add_argument("--train", type=int, default=0)
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    if bool(args.split) == bool(args.train):
        ap.error("choose exactly one --split or positive --train; preparation is sequential")
    if args.workers < 1 or args.train < 0 or args.shard < 0:
        ap.error("workers must be positive; train/shard must be nonnegative")
    if args.count is not None and (not args.split or args.count != COUNT[args.split]):
        ap.error("partial/smoke evaluation splits may not be written to production data")
    if Path(args.output_dir).resolve() != (ROOT / "data/v2").resolve():
        ap.error("prepare production data only in this project's canonical data/v2")
    if file_sha(args.config) != file_sha(ROOT / "configs/v2.json"):
        ap.error("generation must use the pinned canonical v2 configuration")
    cfg = load_config(args.config)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    with input_lock(ROOT):
        verify_legacy_inputs(ROOT)
        frozen = out / "v3_fixed_eval_manifest.json"
        if frozen.exists():
            verify_inputs(ROOT, lock_held=True)
            if args.split:
                raise ProtocolError("evaluation is already frozen; no split may be regenerated")
        name = f"{args.split}_seq" if args.split else f"aux_train_{args.shard:03d}"
        n = COUNT[args.split] if args.split else args.train
        stream = STREAM[args.split] if args.split else TRAIN_STREAM_BASE + args.shard
        if not args.split:
            legacy_streams = {100 + int(p.stem.split("_")[-1]) for p in (ROOT / "data").rglob("train_*.npz")}
            if stream in legacy_streams:
                raise ProtocolError(f"aux stream{stream} collides with an existing v2 train shard")
        targets = [out / f"{name}.npz", out / f"{name}.meta.jsonl"]
        claim_path = out / f".v3_generation_{name}.json"
        if claim_path.exists() or any(p.exists() for p in targets):
            raise ProtocolError(f"{name} was already claimed/generated; never regenerate evaluation, use a new training shard")
        stage = Path(tempfile.mkdtemp(prefix=f".pending_{name}_", dir=out))
        generation = {"name": name, "stream": stream, "count": n, "config_sha256": file_sha(args.config),
                      "generator_sha256": file_sha(__file__), "stage": str(stage), "status": "started"}
        atomic_json(claim_path, generation, exclusive=True)
        t0 = time.time()
        try:
            with Pool(args.workers) as pool:
                fn = _eval_one if args.split else _train_one
                rows = sorted(pool.imap_unordered(fn, [(cfg, stream, i) for i in range(n)], chunksize=4 if args.split else 8), key=lambda r: r[0])
            if args.split:
                np.savez_compressed(stage / targets[0].name, clean=np.stack([r[1] for r in rows]), noisy=np.stack([r[2] for r in rows]),
                                    flow=np.stack([r[3] for r in rows]), flow_bw=np.stack([r[4] for r in rows]))
                metas = [r[5] for r in rows]
            else:
                np.savez_compressed(stage / targets[0].name, clean=np.stack([r[1] for r in rows]))
                metas = [r[2] for r in rows]
            with (stage / targets[1].name).open("w", encoding="utf-8", newline="\n") as fh:
                for meta in metas:
                    fh.write(json.dumps(meta, sort_keys=True) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            generation.update(status="prepared", files={p.name: file_record(stage / p.name) for p in targets})
            atomic_json(claim_path, generation)
            for target in targets:
                os.link(stage / target.name, target)  # publish without overwriting anything
            if frozen.exists():
                verify_inputs(ROOT, lock_held=True)
            generation.update(status="complete", seconds=time.time() - t0)
            _manifest(out, name, generation)
            atomic_json(claim_path, generation)
            for target in targets:
                (stage / target.name).unlink()
            stage.rmdir()
        except BaseException as exc:
            generation.update(status="failed", error=repr(exc), seconds=time.time() - t0)
            atomic_json(claim_path, generation)
            raise  # keep staged bytes/claim for recovery; do not silently re-simulate
        print(f"{name}: {n} sequences in {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
