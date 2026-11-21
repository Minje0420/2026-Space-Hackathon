"""Download the public AVIRIS-3 plume tracking experiment (real three-frame methane sequence).

Zenodo record 15185461, CC-BY-4.0: three radiance cubes (ENVI) over a controlled methane release,
15 s and 12 s apart, with matched-filter methane fields. About 1.76 GB. Run on the server.

This is evaluation-only data: one scene cannot train or validate a model. After extraction, convert
the three co-registered methane maps to .npy and run predict.py; see docs/REAL_DATA.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = "https://zenodo.org/api/records/15185461"
EXPECTED = {"AVIRIS3_PlumeTracking.zip": {"size": 1760685195, "md5": "f4a606313d9b36469ad13aa107b29caa"}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--output-dir", default=str(ROOT / "data" / "real" / "aviris3_plume_tracking"))
    ap.add_argument("--list-only", action="store_true")
    ap.add_argument("--extract", action="store_true")
    args = ap.parse_args()

    with urllib.request.urlopen(RECORD, timeout=60) as resp:
        record = json.load(resp)
    files = [{"key": f["key"], "size": f["size"], "checksum": f["checksum"], "url": f["links"]["self"]} for f in record["files"]]
    print(json.dumps({"title": record["metadata"]["title"], "license": record["metadata"]["license"], "files": files}, indent=2))
    for f in files:
        exp = EXPECTED.get(f["key"])
        if exp is None or f["size"] != exp["size"] or f["checksum"] != "md5:" + exp["md5"]:
            sys.exit(f"record content differs from the version reviewed on 2026-11-13: {f['key']}; stop and review")
    if args.list_only:
        return

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    for f in files:
        target = out / f["key"]
        if not target.exists() or target.stat().st_size != f["size"]:
            print("downloading", f["key"], flush=True)
            urllib.request.urlretrieve(f["url"], target)
        md5 = hashlib.md5()
        with open(target, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                md5.update(chunk)
        if md5.hexdigest() != EXPECTED[f["key"]]["md5"]:
            sys.exit(f"md5 mismatch for {target}")
        print("verified", target)
        if args.extract:
            with zipfile.ZipFile(target) as zf:
                zf.extractall(out / "extracted")
            print("extracted to", out / "extracted")
    (out / "provenance.json").write_text(json.dumps(
        {"record": RECORD, "doi": "10.5281/zenodo.15185461", "license": "CC-BY-4.0", "files": files,
         "source_kind": "observed", "use": "evaluation_only"}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
