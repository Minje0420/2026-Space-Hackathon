"""Generate the synthetic splits and their manifest. Deterministic from configs/default.json."""
from __future__ import annotations

import argparse
import json
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.data import EVAL_SPLITS, SPLIT_ORDER, Split, generate_one, generation_hash, load_config, noisy_hash, sha256_file  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "default.json"))
    ap.add_argument("--output-dir", default=str(ROOT / "data" / "synthetic"))
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--splits", nargs="*", default=SPLIT_ORDER)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    cfg = load_config(args.config)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    if manifest_path.exists() and not args.force:
        raise SystemExit(f"{manifest_path} exists; pass --force to regenerate")

    manifest = {"schema_version": 1, "source_kind": "synthetic", "generation_sha256": generation_hash(cfg),
                "numpy_version": np.__version__, "splits": {}}
    with Pool(args.workers) as pool:
        for split in args.splits:
            n = int(cfg["splits"][split])
            start = time.time()
            rows = sorted(pool.imap_unordered(generate_one, [(cfg, split, i) for i in range(n)], chunksize=8),
                          key=lambda r: r[0])
            clean = np.stack([r[1] for r in rows])
            flow = np.stack([r[2] for r in rows])
            np.savez_compressed(out / f"{split}.npz", clean=clean, flow=flow)
            with open(out / f"{split}.meta.jsonl", "w", encoding="utf-8", newline="\n") as fh:
                for r in rows:
                    fh.write(json.dumps(r[3], sort_keys=True) + "\n")
            entry = {"count": n, "npz_sha256": sha256_file(out / f"{split}.npz"),
                     "meta_sha256": sha256_file(out / f"{split}.meta.jsonl")}
            if split in EVAL_SPLITS:
                loaded = Split(out, split)
                hashes = [noisy_hash(loaded, i) for i in range(n)]
                (out / f"{split}.noise_sha256.json").write_text(json.dumps(hashes), encoding="utf-8")
                entry["noise_hashes_sha256"] = sha256_file(out / f"{split}.noise_sha256.json")
            manifest["splits"][split] = entry
            print(f"{split}: {n} samples in {time.time() - start:.1f}s", flush=True)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("manifest written:", manifest_path)


if __name__ == "__main__":
    main()
