"""Freeze once, then verify v3 evaluation inputs without rebasing expected hashes.

Run on the server: python scripts/verify_v3_inputs.py --project ROOT --freeze
Subsequent calls omit --freeze. Training additions never change eval_fingerprint.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile


EVAL_COUNTS = {"val": 150, "test": 250, "val600": 600, "cal300": 300}
CORE_FILES = ("src/plume_wind/data.py", "src/plume_wind/v2.py", "src/plume_wind/synth.py", "configs/v2.json")
LEGACY_NAMES = {"eval_manifest.json", "val_seq.npz", "val_seq.meta.jsonl", "test_seq.npz", "test_seq.meta.jsonl"} | {
    f"{split}_probe_{kind}.npz" for split in ("val", "test") for kind in ("identity", "texture", "warp")}
LEGACY_MANIFEST = "legacy_v2_evidence/handoff_control/fixed_eval_hashes.json"
MANIFEST_NAME = "v3_fixed_eval_manifest.json"


class ProtocolError(RuntimeError):
    pass


def canonical_sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def file_sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def file_record(path):
    p = Path(path)
    if not p.is_file() or p.is_symlink():
        raise ProtocolError(f"missing/non-regular input: {p}")
    return {"sha256": file_sha(p), "bytes": p.stat().st_size}


def atomic_json(path, value, *, exclusive=False):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + p.name + ".", dir=p.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(value, f, sort_keys=True, indent=2, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        if exclusive:
            os.link(tmp, p)  # fails rather than overwriting an existing frozen record
        else:
            os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


@contextmanager
def input_lock(project):
    import fcntl
    p = Path(project).resolve() / "data/v2/.v3_inputs.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a+b") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        yield


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProtocolError(f"invalid/missing JSON {path}: {exc}") from exc


def verify_legacy_inputs(project):
    project = Path(project).resolve()
    expected_path = project / LEGACY_MANIFEST
    expected = _read_json(expected_path)
    if set(expected) != LEGACY_NAMES or any(not re.fullmatch(r"[0-9a-f]{64}", str(v)) for v in expected.values()):
        raise ProtocolError("legacy expected-hash manifest does not contain exactly the original eleven files")
    files = {}
    for name, digest in sorted(expected.items()):
        rel = "data/v2/" + name
        item = file_record(project / rel)
        if item["sha256"] != digest:
            raise ProtocolError(f"legacy evaluation hash mismatch: {rel}; never regenerate/rebase")
        files[rel] = item
    files[LEGACY_MANIFEST] = file_record(expected_path)
    for rel in CORE_FILES:
        files[rel] = file_record(project / rel)
    return files


def _meta(path, count):
    try:
        rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError) as exc:
        raise ProtocolError(f"invalid metadata: {path}: {exc}") from exc
    if len(rows) != count or any(row.get("index") != i for i, row in enumerate(rows)):
        raise ProtocolError(f"metadata count/order differs: {path}")
    return rows


def _clean_hashes(path, *, expected_count=None, evaluation=False):
    import numpy as np
    with np.load(path, allow_pickle=False) as z:
        clean = z["clean"]
        if clean.dtype != np.float32 or clean.ndim != 4 or clean.shape[1] != 3 or min(clean.shape[2:]) <= 0:
            raise ProtocolError(f"invalid clean shape/dtype: {path}")
        count = len(clean)
        if expected_count is not None and count != expected_count:
            raise ProtocolError(f"wrong sequence count in {path}: {count}, expected {expected_count}")
        if evaluation:
            if set(z.files) != {"clean", "noisy", "flow", "flow_bw"}:
                raise ProtocolError(f"incomplete evaluation arrays: {path}")
            if z["noisy"].shape != clean.shape or not np.isfinite(z["noisy"]).all():
                raise ProtocolError(f"invalid noisy evaluation array: {path}")
            flow_shape = (count, 2, 2) + clean.shape[2:]
            if z["flow"].shape != flow_shape or z["flow_bw"].shape != flow_shape:
                raise ProtocolError(f"invalid evaluation flow shape: {path}")
        if not np.isfinite(clean).all():
            raise ProtocolError(f"nonfinite clean input: {path}")
        return [hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest() for a in clean]


def _collect_fixed(project):
    files = verify_legacy_inputs(project)
    hashes, split_fingerprints, seen = {}, {}, {}
    for name, count in EVAL_COUNTS.items():
        npz_rel, meta_rel = f"data/v2/{name}_seq.npz", f"data/v2/{name}_seq.meta.jsonl"
        files[npz_rel], files[meta_rel] = file_record(project / npz_rel), file_record(project / meta_rel)
        seq = _clean_hashes(project / npz_rel, expected_count=count, evaluation=True)
        meta = _meta(project / meta_rel, count)
        for i, digest in enumerate(seq):
            if digest in seen:
                raise ProtocolError(f"evaluation clean duplicate: {name}[{i}] and {seen[digest]}")
            seen[digest] = f"{name}[{i}]"
        hashes[name] = seq
        split_fingerprints[name] = canonical_sha({"split": name, "count": count, "npz": files[npz_rel],
                                                  "meta": files[meta_rel], "ordered_clean_sha256": seq,
                                                  "metadata_order_sha256": canonical_sha(meta)})
    return {"fixed_files": files, "counts": EVAL_COUNTS.copy(), "sequence_hashes": hashes,
            "split_fingerprints": split_fingerprints}


def _training_audit(project, fixed):
    data = project / "data"
    paths = sorted(p for p in data.rglob("*.npz") if re.fullmatch(r"(?:aux_)?train_\d+\.npz", p.name))
    cache_path = project / "data/v2/.v3_training_separation_cache.json"
    cache = _read_json(cache_path) if cache_path.exists() else {}
    script_sha = file_sha(__file__)
    if cache.get("schema") != "v3_train_separation_cache_v1" or cache.get("eval_fingerprint") != fixed["eval_fingerprint"] or cache.get("script_sha256") != script_sha:
        cache = {"schema": "v3_train_separation_cache_v1", "eval_fingerprint": fixed["eval_fingerprint"], "script_sha256": script_sha, "entries": {}}
    entries = cache["entries"]
    eval_seen = {h: f"{s}[{i}]" for s, seq in fixed["sequence_hashes"].items() for i, h in enumerate(seq)}
    train_seen, old_files, files, aliases = {}, {}, {}, []
    for path in paths:
        rel = path.relative_to(project).as_posix()
        rec = file_record(path)
        files[rel] = rec
        aux = path.name.startswith("aux_")
        if not aux and rec["sha256"] in old_files:
            aliases.append({"path": rel, "same_as": old_files[rec["sha256"]], "sha256": rec["sha256"]})
            continue
        if not aux:
            old_files[rec["sha256"]] = rel
        key = rec["sha256"]
        cached = entries.get(key)
        if cached and cached.get("entry_sha256") == canonical_sha({"count": cached.get("count"), "sequence_hashes": cached.get("sequence_hashes")}):
            seq = cached["sequence_hashes"]
        else:
            seq = _clean_hashes(path)
            payload = {"count": len(seq), "sequence_hashes": seq}
            entries[key] = {**payload, "entry_sha256": canonical_sha(payload)}
        if aux:
            meta_path = path.with_suffix(".meta.jsonl")
            files[meta_path.relative_to(project).as_posix()] = file_record(meta_path)
            _meta(meta_path, len(seq))
        for i, digest in enumerate(seq):
            if digest in eval_seen:
                raise ProtocolError(f"TRAIN/evaluation overlap: {rel}[{i}] and {eval_seen[digest]}")
            if digest in train_seen:
                raise ProtocolError(f"duplicate TRAIN sequence: {rel}[{i}] and {train_seen[digest]}")
            train_seen[digest] = f"{rel}[{i}]"
        if file_record(path) != rec:
            raise ProtocolError(f"training file changed while auditing: {rel}")
    atomic_json(cache_path, cache)
    return {"training_files": files, "training_fingerprint": canonical_sha(files),
            "training_audit": {"unique_sequences": len(train_seen), "deduplicated_legacy_files": aliases,
                               "train_eval_overlap": 0, "duplicate_training_sequences": 0}}


def _verify_locked(project, freeze):
    path = project / "data/v2" / MANIFEST_NAME
    if path.exists():
        fixed = _read_json(path)
        if fixed.get("schema") != "plume_wind_v3_fixed_eval_v1":
            raise ProtocolError("unknown fixed evaluation manifest schema")
        bound = {k: fixed[k] for k in ("fixed_files", "counts", "sequence_hashes", "split_fingerprints")}
        if fixed.get("eval_fingerprint") != canonical_sha(bound) or fixed["counts"] != EVAL_COUNTS:
            raise ProtocolError("fixed evaluation manifest fingerprint/counts invalid")
        verify_legacy_inputs(project)
        for rel, expected in fixed["fixed_files"].items():
            if file_record(project / rel) != expected:
                raise ProtocolError(f"frozen input hash mismatch: {rel}; do not re-freeze or regenerate")
    else:
        if not freeze:
            raise ProtocolError("fixed evaluation manifest missing; generate full splits once then --freeze")
        bound = _collect_fixed(project)
        fixed = {"schema": "plume_wind_v3_fixed_eval_v1", "frozen_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                 **bound, "eval_fingerprint": canonical_sha(bound)}
        claim_path = path.with_name(".v3_fixed_eval_freeze_claim.json")
        if claim_path.exists():
            claim = _read_json(claim_path)
            if claim.get("eval_fingerprint") != fixed["eval_fingerprint"]:
                raise ProtocolError("freeze was already claimed for different bytes; cannot rebase expected hashes")
        else:
            atomic_json(claim_path, {"eval_fingerprint": fixed["eval_fingerprint"]}, exclusive=True)
        _training_audit(project, fixed)  # freeze only a fully separated evaluation/training cohort
        atomic_json(path, fixed, exclusive=True)
    training = _training_audit(project, fixed)
    return {"status": "verified", "schema": fixed["schema"], "eval_fingerprint": fixed["eval_fingerprint"],
            "fixed_files": fixed["fixed_files"], "counts": fixed["counts"],
            "split_fingerprints": fixed["split_fingerprints"], **training}


def verify_inputs(project, freeze=False, *, lock_held=False):
    project = Path(project).resolve()
    if lock_held:
        return _verify_locked(project, freeze)
    with input_lock(project):
        return _verify_locked(project, freeze)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--freeze", action="store_true")
    args = ap.parse_args()
    try:
        result = verify_inputs(args.project, args.freeze)
    except Exception as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, sort_keys=True), flush=True)
        return 1
    print(json.dumps(result, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
