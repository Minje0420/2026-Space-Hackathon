"""Merge complete, identically ordered velocity populations without truncation."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from v3_velocity import (COUNTS, ROOT, TABLE_SCHEMA, append_test_ledger, atomic_json, digest_json, file_lock,
                         input_binding, noise_suffix, now, register_profile, require_registered_profile,
                         safe_tag, sha256_file, validate_table, verify_fixed)


def merge_columns(primary, fallback, mean_when_both=False):
    if set(primary) != set(fallback):
        raise ValueError("merge variant sets differ")
    result = {}
    for key, column in primary.items():
        other = fallback[key]
        if len(column) != len(other):
            raise ValueError("merge populations differ; truncation is forbidden")
        result[key] = [
            [0.5 * (x[0] + y[0]), 0.5 * (x[1] + y[1])]
            if x is not None and y is not None and mean_when_both else (x if x is not None else y)
            for x, y in zip(column, other)]
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=list(COUNTS), default="val600")
    ap.add_argument("--primary", required=True)
    ap.add_argument("--fallback", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--mean-when-both", action="store_true")
    ap.add_argument("--noise-scale", type=float, default=1.0)
    ap.add_argument("--final", action="store_true")
    args = ap.parse_args()
    for tag in (args.primary, args.fallback, args.tag):
        safe_tag(tag)
    if args.tag in (args.primary, args.fallback):
        raise SystemExit("merge tag must differ from both inputs")
    if args.split == "test" and not args.final:
        raise SystemExit("TEST merge requires --final")
    if args.final and (args.split != "test" or args.noise_scale != 1.0):
        raise SystemExit("final merge requires test and original noise")
    verification = verify_fixed()
    metadata = ROOT / "data" / "v2" / f"{args.split}_seq.meta.jsonl"
    meta = [json.loads(line) for line in metadata.read_text(encoding="utf-8").splitlines() if line.strip()]
    binding = input_binding(args.split, meta, verification)
    directory = ROOT / "outputs" / "v3" / "velocity" / (args.split + noise_suffix(args.noise_scale))
    parents, parent_hashes = [], {}
    for tag in (args.primary, args.fallback):
        path = directory / f"{tag}.json"
        parent_hashes[str(path)] = sha256_file(path)
        table = validate_table(json.loads(path.read_text(encoding="utf-8")), binding, tag, args.noise_scale)
        require_registered_profile(table)
        parents.append(table)
    a, b = parents
    if a["profile"]["variant_rules"] != b["profile"]["variant_rules"]:
        raise ValueError("merge aggregation/abstention rules differ")
    profile = {"method": "merge", "primary_profile_sha256": a["profile_sha256"],
               "fallback_profile_sha256": b["profile_sha256"], "mean_when_both": args.mean_when_both,
               "noise_scale": args.noise_scale, "variant_rules": a["profile"]["variant_rules"],
               "merge_code_sha256": digest_json({"function": __import__("inspect").getsource(merge_columns)})}
    signature = register_profile(args.tag, args.noise_scale, profile)
    out = directory / f"{args.tag}.json"
    with file_lock(str(out) + ".lock", nonblocking=True):
        if out.exists():
            prior = validate_table(json.loads(out.read_text(encoding="utf-8")), binding, args.tag, args.noise_scale)
            if args.final or prior["profile_sha256"] != signature:
                raise ValueError("merge output already exists or has different provenance")
            print(json.dumps({"status": "already_complete", "output": str(out), "sha256": sha256_file(out)}))
            return
        columns = merge_columns(a["variants"], b["variants"], args.mean_when_both)
        if any(sha256_file(path) != digest for path, digest in parent_hashes.items()):
            raise RuntimeError("parent velocity table changed during merge")
        if verify_fixed()["eval_fingerprint"] != binding["eval_fingerprint"]:
            raise RuntimeError("fixed input fingerprint changed during merge")
        info = {"schema": TABLE_SCHEMA, "status": "complete", "tag": args.tag, "split": args.split,
                "method": "merge", "utc": now(), "source_kind": "synthetic", "samples": binding["samples"],
                "noise_scale": args.noise_scale, "hypothesis": args.noise_scale != 1.0,
                "input_binding": binding, "profile": profile, "profile_sha256": signature,
                "primary": {k: v for k, v in a.items() if k != "variants"},
                "fallback": {k: v for k, v in b.items() if k != "variants"},
                "parent_table_sha256": parent_hashes, "script_sha256": sha256_file(__file__), "variants": columns}
        validate_table(info, binding, args.tag, args.noise_scale)
        atomic_json(out, info)
        if args.split == "test":
            append_test_ledger({k: v for k, v in {**info, "stage": "merge", "output": str(out),
                                                "output_sha256": sha256_file(out)}.items() if k != "variants"})
        print(json.dumps({"status": "complete", "output": str(out), "sha256": sha256_file(out)}))


if __name__ == "__main__":
    main()
