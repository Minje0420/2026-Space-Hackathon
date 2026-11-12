"""Copy authoritative contracts and the SDK into five standalone directories."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("orbit", "adcs", "power", "scheduling", "methane")


def expected_files():
    sources = {p.name: p for p in (ROOT / "interface_sdk").glob("*.py")}
    sources["contract.json"] = ROOT / "contracts" / "contract.json"
    for path in (ROOT / "contracts" / "schemas").glob("*.json"):
        sources["schemas/" + path.name] = path
    return sources


def synchronize(check=False):
    sources = expected_files()
    mismatches = []
    targets = [ROOT / "interface_sdk", *(ROOT / m / "_interface" for m in MODULES)]
    for target in targets:
        for relative, source in sources.items():
            dest = target / relative
            if dest.resolve() == source.resolve():
                continue
            data = source.read_bytes()
            if not dest.exists() or dest.read_bytes() != data:
                mismatches.append(str(dest.relative_to(ROOT)))
                if not check:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
        existing = [p for p in target.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        extra = [p.relative_to(target).as_posix() for p in existing
                 if p.relative_to(target).as_posix() not in sources]
        mismatches.extend(str((target / p).relative_to(ROOT)) for p in extra)
    return mismatches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Report drift without changing files")
    args = parser.parse_args()
    mismatches = synchronize(args.check)
    print(json.dumps({"status": "drift" if args.check and mismatches else "passed",
                      "files": mismatches}, ensure_ascii=False))
    return 1 if args.check and mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
