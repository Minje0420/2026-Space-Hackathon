"""Build dist/plume_wind_v3_overlay_v<version>.zip: only the files that version 3 adds or changes.

Unzip it over an existing version 2 checkout (the one that already holds data/v2 and the virtual environment).
Contains no data and no weights. verification/v3_overlay_inventory.json lists the SHA-256 of every file.
"""
from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from plume_wind import __version__  # noqa: E402

FILES = ["src/plume_wind/__init__.py", "src/plume_wind/v2.py", "src/plume_wind/v3.py", "src/plume_wind/nets.py", "train_aux.py",
         "scripts/prepare_v3.py", "scripts/v3_velocity.py", "scripts/v3_merge.py", "scripts/v3_grid.py", "scripts/v3_report.py",
         "scripts/gpu_queue.py", "scripts/package_v3_overlay.py", "tests/test_v3.py"]


def main():
    inventory = {"package": "plume_wind_v3_overlay", "version": __version__,
                 "files": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in FILES}}
    inv = ROOT / "verification" / "v3_overlay_inventory.json"
    inv.write_text(json.dumps(inventory, indent=1), encoding="utf-8")
    dist = ROOT.parent / "dist"
    out = dist / f"plume_wind_v3_overlay_v{__version__}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in FILES:
            zf.write(ROOT / f, Path("plume_wind") / f)
        zf.write(inv, Path("plume_wind") / "verification" / "v3_overlay_inventory.json")
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    with open(str(out) + ".sha256", "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{digest}  {out.name}\n")
    print(f"{out} ({out.stat().st_size / 1e3:.1f} kB, {len(FILES) + 1} files) sha256 {digest}")


if __name__ == "__main__":
    main()
