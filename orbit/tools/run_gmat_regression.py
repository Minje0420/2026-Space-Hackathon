"""Re-run existing orbit checks and the standalone 500/650km model CLIs.

This does not run GMAT or change the common science-validation marker. Every
subprocess and its original stdout/stderr are preserved in a new directory.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def protected_hashes():
    paths = [ROOT / "run.py", ROOT / "requirements.txt"]
    paths += list((ROOT / "src").glob("*.py"))
    paths += [p for p in (ROOT / "_interface").rglob("*")
              if p.is_file() and p.suffix in {".py", ".json"}]
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in sorted(paths)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = (args.output or ROOT / "outputs" / ("gmat_regression_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ"))).resolve()
    if not output.is_relative_to(ROOT):
        parser.error("Output must remain inside orbit")
    output.mkdir(parents=True, exist_ok=False)
    before = protected_hashes()
    py = [sys.executable, "-X", "utf8"]
    definitions = [
        ("unittest", ["-m", "unittest", "discover", "-s", "tests", "-v"]),
        ("fixture", ["run.py", "--mode", "fixture", "--output", str(output / "fixture")]),
        ("model_500km", ["run.py", "--mode", "model", "--input", "examples/external_validation/03_original_500km_model.json", "--output", str(output / "model_500km")]),
        ("model_650km", ["run.py", "--mode", "model", "--input", "examples/external_validation/04_changed_650km_v4_model.json", "--output", str(output / "model_650km")]),
        ("independent_dynamics", ["tools/validate_dynamics.py", "--output", str(output / "independent_dynamics")]),
        ("access_numerics", ["tools/validate_access.py", "--output", str(output / "access_numerics")]),
    ]
    results = []
    for name, arguments in definitions:
        command = py + arguments
        start = time.perf_counter()
        process = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=240)
        stdout, stderr = output / f"{name}.stdout.log", output / f"{name}.stderr.log"
        stdout.write_text(process.stdout, encoding="utf-8")
        stderr.write_text(process.stderr, encoding="utf-8")
        record = {"name": name, "command": command, "cwd": str(ROOT),
                  "returncode": process.returncode, "elapsed_s": time.perf_counter() - start,
                  "stdout": stdout.name, "stdout_sha256": digest(stdout),
                  "stderr": stderr.name, "stderr_sha256": digest(stderr)}
        results.append(record)
        print(json.dumps({"name": name, "returncode": process.returncode, "elapsed_s": record["elapsed_s"]}), flush=True)
    after = protected_hashes()
    differences = sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))
    summary = {"created_utc": datetime.now(timezone.utc).isoformat(), "python": sys.version,
               "python_executable": sys.executable, "results": results,
               "protected_hashes_before": before, "protected_hashes_after": after,
               "changed_protected_files": differences,
               "status": "passed" if not differences and all(x["returncode"] == 0 for x in results) else "failed",
               "limitations": ["These are the existing internal regressions and model CLI runs; this file is not evidence of external GMAT execution."]}
    (output / "regression_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "status": summary["status"], "changed_protected_files": differences}), flush=True)
    return 0 if summary["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
