"""Verify every file listed in verification/inventory.json (written by package_server.py)."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    inv = json.loads((ROOT / "verification" / "inventory.json").read_text(encoding="utf-8"))
    bad = []
    for rel, expected in inv["files"].items():
        path = ROOT / rel
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            bad.append(rel)
    print(f"{len(inv['files']) - len(bad)}/{len(inv['files'])} files verified")
    if bad:
        print("MISMATCH:", *bad, sep="\n  ")
        sys.exit(1)


if __name__ == "__main__":
    main()
