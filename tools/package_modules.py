"""Create self-contained team delivery archives without results or virtualenvs."""

import argparse
import hashlib
import json
import fnmatch
import os
from pathlib import Path
import sys
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.sync_interfaces import MODULES, synchronize
from interface_sdk.validation import get_contract

EXCLUDED = {"__pycache__", ".venv", ".venv-analysis", "venv", "outputs", "dist",
            ".tmp", ".mplconfig", ".cache", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".git"}
# Python tempfile workspaces may be left behind after failed setup on Windows.
# Prune them before walking so inaccessible temporary ACLs are never traversed.
EXCLUDED_GLOBS = {"tmp????????"}


def excluded_name(name):
    return name in EXCLUDED or any(fnmatch.fnmatchcase(name, pattern) for pattern in EXCLUDED_GLOBS)


def source_files(directory):
    """Walk source without entering results, nested archives, environments or caches."""
    for parent, directories, files in os.walk(directory, topdown=True):
        directories[:] = sorted(name for name in directories if not excluded_name(name))
        for name in sorted(files):
            if not excluded_name(name):
                yield Path(parent) / name


def package(destination):
    if synchronize(check=True):
        raise SystemExit("Interface drift: run tools/sync_interfaces.py before packaging.")
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    version = get_contract()["schema_version"]
    index = {"schema_version": version, "kind": "module_source_snapshot", "archives": []}
    for module in MODULES:
        target = destination / f"{module}_starter_v{version}.zip"
        with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
            for path in source_files(ROOT / module):
                archive.write(path, (Path(module) / path.relative_to(ROOT / module)).as_posix())
        index["archives"].append({"module": module, "path": target.name,
                                  "sha256": hashlib.sha256(target.read_bytes()).hexdigest()})
    (destination / "package_manifest.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return index


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    arguments = parser.parse_args()
    print(json.dumps(package(arguments.output), ensure_ascii=False))
