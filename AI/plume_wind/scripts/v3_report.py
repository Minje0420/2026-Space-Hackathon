"""Report complete, input-bound result waves; never rank TEST or duplicate conflicting keys."""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from plume_wind.data import sha256_file
from plume_wind.v3 import SUBSETS, THRESHOLDS, subset_masks
from v3_velocity import atomic_json, input_binding, verify_fixed

T = [f"{int(round(value * 100))}" for value in THRESHOLDS]


def is_bound(key):
    parts = key.split("|")
    if len(parts) != 7:
        raise ValueError("invalid combination key in completed result")
    return parts[0] == "oracle" or parts[4] == "oracle"


def pct(record, tolerance):
    return 100.0 * record["success"][tolerance] / max(record["n"], 1)


def table(items, title):
    lines = [f"### {title}", "", "| combination | " + " | ".join(f"±{t}%" for t in T)
             + " | reported | median err | wrong >50% |",
             "|---|" + "---|" * (len(T) + 3)]
    for key, subsets in items:
        record = subsets["all"]
        median = "-" if record["median_abs_rel_error_reported"] is None else f"{100 * record['median_abs_rel_error_reported']:.1f}%"
        lines.append(f"| {key} | " + " | ".join(f"{pct(record, t):.1f}%" for t in T)
                     + f" | {record['reported']}/{record['n']} | {median} | {record['wrong_over_50pct']} |")
    return "\n".join(lines) + "\n"


def atomic_text(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def unique_records(documents):
    rows = {}
    duplicated = 0
    for document in documents:
        for record in document["records"]:
            key = record["key"]
            if key in rows:
                if rows[key] != record:
                    raise ValueError(f"conflicting result/calibration contexts for {key}; choose one coherent wave or a new method tag")
                duplicated += 1
            else:
                rows[key] = record
    return rows, duplicated


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="val600")
    ap.add_argument("--results-dir", action="append", help="repeat for explicit complete result waves")
    ap.add_argument("--top", type=int, default=30)
    args = ap.parse_args()
    match = re.fullmatch(r"(val600|cal300|val|test)(?:_noise([0-9.]+))?", args.split)
    if not match or match[1] == "test":
        raise SystemExit("rank only validation/calibration or noise hypotheses; final TEST summaries belong to the sealed controller")
    base_split = match[1]
    scale = float(match[2]) if match[2] is not None else 1.0
    verification = verify_fixed()
    metadata_path = ROOT / "data" / "v2" / f"{base_split}_seq.meta.jsonl"
    meta = [json.loads(line) for line in metadata_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    binding = input_binding(base_split, meta, verification)
    subset_n = {name: int(mask.sum()) for name, mask in subset_masks(meta).items()}
    directories = [Path(path).resolve() for path in args.results_dir] if args.results_dir else [
        ROOT / "outputs" / "v3" / "results" / args.split]
    if len(directories) != len(set(directories)):
        raise ValueError("duplicate report result directory")
    documents, sources = [], []
    for directory in directories:
        manifest_path = directory / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if (manifest.get("status") != "complete" or manifest.get("input_binding") != binding
                or manifest.get("noise_scale") != scale or bool(manifest.get("hypothesis")) != (scale != 1.0)):
            raise ValueError("result wave has wrong N/order/input/noise scope or is incomplete")
        files = manifest.get("files", {})
        for name, expected in files.items():
            if Path(name).name != name or sha256_file(directory / name) != expected:
                raise ValueError("completed result member hash/path mismatch")
        for name in sorted(files):
            if not name.endswith(".json"):
                continue
            document = json.loads((directory / name).read_text(encoding="utf-8"))
            if document.get("final") or document.get("split") == "test":
                raise ValueError("final TEST results must not enter validation ranking")
            if (document.get("schema") != "plume_wind_v3_grid_v1" or document.get("status") != "complete" or document.get("input_binding") != binding
                    or document.get("noise_scale") != scale or document.get("subset_n") != subset_n):
                raise ValueError("result record input binding differs")
            for record in document["records"]:
                is_bound(record["key"])
                if set(record["subsets"]) != set(SUBSETS):
                    raise ValueError("missing subset result")
                for subset, count in subset_n.items():
                    part = record["subsets"][subset]
                    if part["n"] != count or set(part["success"]) != set(T):
                        raise ValueError("result denominator/tolerance set differs")
                    successes = [part["success"][t] for t in T]
                    if (not 0 <= part["reported"] <= count or any(not 0 <= value <= part["reported"] for value in successes)
                            or successes != sorted(successes) or not 0 <= part["wrong_over_50pct"] <= part["reported"]):
                        raise ValueError("invalid whole-population result counts")
            documents.append(document)
            sources.append({"path": str(directory / name), "sha256": files[name],
                            "manifest_sha256": sha256_file(manifest_path)})
    records, duplicates = unique_records(documents)
    if not records:
        raise SystemExit("no complete result records in the explicit waves")
    rows = sorted((key, record["subsets"]) for key, record in records.items())
    methods = [row for row in rows if not is_bound(row[0])]
    bounds = [row for row in rows if is_bound(row[0])]
    out = ROOT / "outputs" / "v3" / "report" / args.split
    out.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(["key", "upper_bound"] + [f"{s}:{c}" for s in SUBSETS
                     for c in ["n", "reported"] + [f"within_{t}pct" for t in T] + ["median_abs_err", "wrong_over_50pct"]])
    for key, subsets in rows:
        line = [key, int(is_bound(key))]
        for subset in SUBSETS:
            part = subsets[subset]
            line += [part["n"], part["reported"]] + [part["success"][t] for t in T] + [
                part["median_abs_rel_error_reported"], part["wrong_over_50pct"]]
        writer.writerow(line)
    markdown = [f"# {args.split}: {len(methods)} unique combinations, {len(bounds)} upper bounds", "",
                "Success counts use ALL samples. Missing estimates are failures. Synthetic data.", ""]
    summary = {"split": args.split, "combinations": len(methods), "upper_bound_rows": len(bounds),
               "identical_duplicate_rows_deduplicated": duplicates, "sources": sources, "input_binding": binding,
               "noise_scale": scale, "hypothesis": scale != 1.0, "best": {}}
    if methods:
        for tolerance in ("20", "10", "15", "25", "30", "40", "50"):
            ranked = sorted(methods, key=lambda row: (-row[1]["all"]["success"][tolerance],
                                                       row[1]["all"]["wrong_over_50pct"], row[0]))
            markdown.append(table(ranked[:args.top], f"Top by success within ±{tolerance}%"))
            summary["best"][tolerance] = {"key": ranked[0][0], "subsets": ranked[0][1]}
        bases = [row for row in methods if row[0].endswith("|median|strict|none|thresh|fb0|ime")
                 or row[0].endswith("|median|strict|none|thresh|fb0|band")]
        markdown.append(table(bases, "Version 2 settings for each velocity profile"))
        stage_best = {}
        names = ("velocity", "aggregation", "abstention", "emission filter", "mask", "fallback", "estimator")
        for key, subsets in methods:
            for stage, value in zip(names, key.split("|")):
                prior = stage_best.get((stage, value))
                rank = (-subsets["all"]["success"]["20"], subsets["all"]["wrong_over_50pct"], key)
                if prior is None or rank < prior[0]:
                    stage_best[(stage, value)] = (rank, key, subsets)
        markdown.append("### Best ±20% result with each stage choice\n\n| stage | choice | best ±20% | combination |\n|---|---|---|---|")
        for (stage, value), (_, key, subsets) in sorted(stage_best.items(), key=lambda item: (item[0][0], item[1][0])):
            markdown.append(f"| {stage} | {value} | {pct(subsets['all'], '20'):.1f}% | {key} |")
        markdown.append("")
    markdown.append(table(sorted(bounds, key=lambda row: (-row[1]["all"]["success"]["20"], row[0]))[:15],
                          "Upper bounds, not candidate methods"))
    if verify_fixed()["eval_fingerprint"] != binding["eval_fingerprint"]:
        raise RuntimeError("fixed inputs changed while producing the report")
    atomic_text(out / "ALL_COMBINATIONS.csv", buffer.getvalue())
    atomic_text(out / "TOP.md", "\n".join(markdown) + "\n")
    atomic_json(out / "summary.json", summary)
    print(json.dumps({"report": str(out), "unique_methods": len(methods), "duplicate_rows_removed": duplicates,
                      "best20": summary["best"].get("20")}))


if __name__ == "__main__":
    main()
