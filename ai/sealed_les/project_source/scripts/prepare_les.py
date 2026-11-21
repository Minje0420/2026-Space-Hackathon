"""Publish complete, physically accepted LES cohorts exactly once.

Production output is ROOT/data/les. Unit-only --allow-test-fixtures writes to an
explicit --fixture-project and every resulting receipt remains ineligible.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from plume_wind.data import load_config  # noqa: E402
from plume_wind.les import Run, accepted_runs, add_eval_noise, file_sha, make_sequence  # noqa: E402
from verify_les_inputs import COUNTS, PROTOCOL_UID, atomic_json, verify_inputs  # noqa: E402

ROLE = {"les_val": "val", "les_cal": "cal", "les_test": "test"}
TARGET_ROLE = {"tval": "val", "ttest": "test"}
TARGET_STREAM = {"tval": 16, "ttest": 17}
TARGET_NOISE = (25, 50, 100, 200)
STREAM = {"les_val": 14, "les_cal": 15, "les_test": 11}
TRAIN_STREAM_BASE = 300
_RUNS = None
_CFG = None


def _init(paths, cfg):
    global _RUNS, _CFG
    _RUNS, _CFG = [Run(p) for p in paths], cfg


def _one(args):
    stream, index, sigma, target, train = args
    out, noise_seq = make_sequence(_RUNS, _CFG,
        np.random.SeedSequence([int(_CFG["base_seed"]), int(stream), int(index)]),
        emission_kgph_range=(100.0, 200.0) if target else None)
    out["meta"]["index"] = int(index)
    if train:
        return index, out["clean"], out["flow"].astype(np.float16), out["meta"]
    noisy = add_eval_noise(out, _CFG, noise_seq, sigma_ppm_m=sigma)
    return index, out["clean"], noisy, out["flow"].astype(np.float16), out["flow_bw"].astype(np.float16), out["meta"]


def publish_no_replace(source, destination):
    """Hardlink atomically, then remove only this writer's staging alias.

    Staging lives outside canonical data, preventing pending aliases from looking
    like duplicate training examples to downstream full-pool audits.
    """
    source, destination = Path(source), Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"never overwrite or regenerate published LES bytes: {destination}")
    os.link(source, destination)
    if not os.path.samefile(source, destination) or file_sha(source) != file_sha(destination):
        raise RuntimeError("LES publication identity mismatch; preserve both files")
    source.unlink()


def _write_meta(path, values):
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        for value in values:
            fh.write(json.dumps(value, sort_keys=True, allow_nan=False) + "\n")
        fh.flush(); os.fsync(fh.fileno())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs-dir", required=True)
    ap.add_argument("--config", default=str(ROOT / "configs/v2.json"))
    ap.add_argument("--output-dir", default=None)
    ap.add_argument("--split", choices=list(ROLE))
    ap.add_argument("--target", choices=list(TARGET_ROLE))
    ap.add_argument("--noise-ppm-m", type=int, choices=TARGET_NOISE)
    ap.add_argument("--train", type=int, default=0)
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--count", type=int, help="unit fixtures only; never production evaluation")
    ap.add_argument("--allow-test-fixtures", action="store_true")
    ap.add_argument("--fixture-project", help="required isolated destination for artificial unit fixtures")
    args = ap.parse_args()
    if sum(map(bool, (args.split, args.train, args.target))) != 1 or args.train < 0 or args.shard < 0 or args.workers < 1:
        raise SystemExit("give exactly one valid --split, positive --train or --target; positive workers/nonnegative shard")
    if bool(args.target) != (args.noise_ppm_m is not None):
        raise SystemExit("exact target noise is required only with --target")
    if args.count is not None and (not args.allow_test_fixtures or args.count < 1):
        raise SystemExit("--count is allowed only for explicitly artificial unit fixtures")
    if bool(args.fixture_project) != args.allow_test_fixtures:
        raise SystemExit("artificial data requires both --allow-test-fixtures and an isolated --fixture-project")
    project = Path(args.fixture_project).resolve() if args.allow_test_fixtures else ROOT
    if args.allow_test_fixtures and (project == ROOT or project.is_relative_to(ROOT / "data")):
        raise SystemExit("fixture output must be isolated from production data")
    out = project / "data/les"
    if args.output_dir and Path(args.output_dir).resolve() != out.resolve():
        raise SystemExit(f"canonical LES output must be {out}; use a fixture project for unit tests")
    out.mkdir(parents=True, exist_ok=True)
    if args.target:
        name, role, stream = f"les_{args.target}_n{args.noise_ppm_m:03d}", TARGET_ROLE[args.target], TARGET_STREAM[args.target]
    elif args.split:
        name, role, stream = args.split, ROLE[args.split], STREAM[args.split]
    else:
        name, role, stream = f"aux_train_{args.shard:03d}", "train", TRAIN_STREAM_BASE + args.shard
    stem = name if args.train else name + "_seq"
    targets = [out / f"{stem}.npz", out / f"{stem}.meta.jsonl", out / "generation" / f"{name}.json"]
    if any(p.exists() or p.is_symlink() for p in targets):
        raise SystemExit(f"{name} has published/partial bytes; never overwrite or regenerate")
    registry = out / "les_fixed_manifest.json"
    if registry.exists():
        verify_inputs(project, allow_test_fixtures=args.allow_test_fixtures)
    runs, bindings = accepted_runs(args.runs_dir, role, test_only=args.allow_test_fixtures)
    bindings = {k: {a: b for a, b in v.items() if a != "path"} for k, v in bindings.items()}
    paths = [str(r.path.resolve()) for r in runs]
    n = args.train or args.count or COUNTS[name]
    control = project / "outputs/les_generation"
    control.mkdir(parents=True, exist_ok=True)
    claim = control / f"{name}.claim.json"
    fd = os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"name": name, "samples": n, "role": role, "stream": stream,
                   "pid": os.getpid(), "status": "claimed", "test_only": args.allow_test_fixtures}, fh)
        fh.flush(); os.fsync(fh.fileno())
    stage = control / f"{name}.pending"
    stage.mkdir(exist_ok=False)
    status = control / f"{name}.status.json"
    started = time.time()
    source_files = {rel: file_sha(ROOT / rel) for rel in
        ("src/plume_wind/les.py", "scripts/prepare_les.py", "scripts/les_check.py", "scripts/verify_les_inputs.py")}
    config_sha = file_sha(args.config)
    cfg = load_config(args.config)
    try:
        atomic_json(status, {"status": "running", "name": name, "claim_sha256": file_sha(claim)})
        with Pool(args.workers, initializer=_init, initargs=(paths, cfg)) as pool:
            jobs = [(stream, i, args.noise_ppm_m, bool(args.target), bool(args.train)) for i in range(n)]
            rows = sorted(pool.imap_unordered(_one, jobs, chunksize=4), key=lambda r: r[0])
        if len(rows) != n or [r[0] for r in rows] != list(range(n)):
            raise RuntimeError("generation returned an incomplete or reordered population")
        payload = {"clean": np.stack([r[1] for r in rows])}
        if args.train:
            payload["flow"] = np.stack([r[2] for r in rows]); meta = [r[3] for r in rows]
        else:
            payload.update(noisy=np.stack([r[2] for r in rows]), flow=np.stack([r[3] for r in rows]), flow_bw=np.stack([r[4] for r in rows]))
            meta = [r[5] for r in rows]
        np.savez_compressed(stage / targets[0].name, **payload)
        _write_meta(stage / targets[1].name, meta)
        from plume_wind.les import run_binding
        for run in runs:
            now = run_binding(run, test_only=args.allow_test_fixtures)
            expected = {k: v for k, v in bindings[run.info["run_id"]].items() if k != "check_sha256"}
            if now != expected or file_sha(run.path / "les_check.json") != bindings[run.info["run_id"]]["check_sha256"]:
                raise RuntimeError("accepted LES run changed while generating scenes")
        if file_sha(args.config) != config_sha or any(file_sha(ROOT / rel) != sha for rel, sha in source_files.items()):
            raise RuntimeError("generation source/config changed during fixed-dataset construction")
        receipt = {"schema": "plume_wind_les_generation_v1", "status": "complete", "name": name,
            "protocol_uid": PROTOCOL_UID, "samples": n, "role": role, "stream": stream,
            "test_only": args.allow_test_fixtures, "runs": bindings, "source_files": source_files,
            "config_sha256": config_sha, "files": {p.name: file_sha(stage / p.name) for p in targets[:2]}}
        atomic_json(stage / targets[2].name, receipt)
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            publish_no_replace(stage / target.name, target)
        verified = verify_inputs(project, register=[name], allow_test_fixtures=args.allow_test_fixtures)
        atomic_json(status, {"status": "complete", "name": name, "samples": n, "elapsed_s": time.time() - started,
            "protocol_uid": PROTOCOL_UID, "fingerprint": (verified["training_fingerprints"] if args.train else verified["split_fingerprints"])[name],
            "claim_sha256": file_sha(claim)})
        print(json.dumps({"status": "complete", "name": name, "samples": n, "protocol_uid": PROTOCOL_UID}))
    except BaseException as exc:
        atomic_json(status, {"status": "failed", "name": name, "error": str(exc), "claim_sha256": file_sha(claim),
                             "policy": "preserve partial evidence; never regenerate/refresh expected hashes"})
        raise


if __name__ == "__main__":
    main()
