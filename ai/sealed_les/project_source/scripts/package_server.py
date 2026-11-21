"""Build dist/plume_wind_training_ready_v<version>.zip with a per-file SHA-256 inventory.

Contains code, configs, docs, tests, references, prepared synthetic data, readiness/baseline
figures and baseline metrics. Excludes caches, virtual environments and any trained weights.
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

INCLUDE = ["README.md", "train.py", "evaluate.py", "predict.py", "train_v2.py", "evaluate_v2.py", "data/v2", "outputs/v2/baseline_lk", "pytest.ini", "requirements-preflight.txt",
           "requirements-server.txt", "configs", "docs", "references", "scripts", "src", "tests", "data/synthetic",
           "figures", "outputs/evaluation", "verification/regeneration_check.json", "verification/preflight.json",
           "verification/pytest_local.xml"]
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".venv"}
SKIP_SUFFIX = {".pyc", ".pt"}


def main():
    files = []
    for item in INCLUDE:
        p = ROOT / item
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            files += [f for f in sorted(p.rglob("*")) if f.is_file()]
    files = [f for f in files if not (set(f.parts) & SKIP_PARTS) and f.suffix not in SKIP_SUFFIX]
    inventory = {"package": "plume_wind", "version": __version__, "prepared_cohort_training_started": False,
                 "files": {f.relative_to(ROOT).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}}
    inv_path = ROOT / "verification" / "inventory.json"
    inv_path.write_text(json.dumps(inventory, indent=1), encoding="utf-8")
    dist = ROOT.parent / "dist"
    dist.mkdir(exist_ok=True)
    out = dist / f"plume_wind_training_ready_v{__version__}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files + [inv_path]:
            zf.write(f, Path("plume_wind") / f.relative_to(ROOT))
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    Path(str(out) + ".sha256").write_text(f"{digest}  {out.name}\n", encoding="utf-8")
    print(f"{out} ({out.stat().st_size / 1e6:.1f} MB, {len(files) + 1} files) sha256 {digest}")


if __name__ == "__main__":
    main()
