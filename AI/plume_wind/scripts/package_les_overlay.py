"""Build dist/plume_wind_les_overlay_v<n>.zip: only the new files for large-eddy-simulation data.

All files are additions; unzipping over a version 3 checkout changes no existing file.
verification/les_overlay_inventory.json lists the SHA-256 of every file.
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1"
FILES = ["src/plume_wind/les.py", "src/plume_wind/localflux.py", "scripts/prepare_les.py", "scripts/les_check.py", "scripts/les_external.py",
         "scripts/v3_local.py", "scripts/package_les_overlay.py", "tests/test_les.py", "tests/test_localflux.py", "docs/LES_RUN_FORMAT.md"]


def main():
    inventory = {"package": "plume_wind_les_overlay", "version": VERSION,
                 "files": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in FILES}}
    inv = ROOT / "verification" / "les_overlay_inventory.json"
    inv.write_text(json.dumps(inventory, indent=1), encoding="utf-8")
    out = ROOT.parent / "dist" / f"plume_wind_les_overlay_v{VERSION}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in FILES:
            zf.write(ROOT / f, Path("plume_wind") / f)
        zf.write(inv, Path("plume_wind") / "verification" / "les_overlay_inventory.json")
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    with open(str(out) + ".sha256", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{digest}  {out.name}\n")
    print(f"{out} ({out.stat().st_size / 1e3:.1f} kB, {len(FILES) + 1} files) sha256 {digest}")


if __name__ == "__main__":
    main()
