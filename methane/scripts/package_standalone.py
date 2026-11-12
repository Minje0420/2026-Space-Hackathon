"""Package this methane folder and selected evidence without environments or caches."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def package(output, evidence=None):
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Package output must remain inside methane")
    baseline = json.loads((ROOT/"docs/PROTECTED_BASELINE.json").read_text(encoding="utf-8"))
    changed = [name for name, digest in baseline.items()
               if hashlib.sha256((ROOT/name).read_bytes()).hexdigest() != digest]
    if changed:
        raise ValueError(f"Protected interface or original examples changed: {changed}")
    paths = [ROOT/name for name in ("README.md", "requirements.txt", "run.py", ".gitignore")]
    for directory in ("src", "tests", "scripts", "config", "docs", "examples", "_interface"):
        paths.extend(p for p in (ROOT/directory).rglob("*")
                     if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"))
    if evidence is not None:
        evidence_paths = evidence if isinstance(evidence, (list, tuple)) else [evidence]
        for directory in evidence_paths:
            directory = Path(directory).resolve()
            if not directory.is_relative_to(ROOT/"outputs") or not (directory/"report.json").is_file():
                raise ValueError("Evidence must be completed validation runs inside methane/outputs")
            paths.extend(p for p in directory.rglob("*") if p.is_file())
    feedback_path = ROOT/"docs/FEEDBACK_BASELINE.json"
    if feedback_path.exists():
        feedback = json.loads(feedback_path.read_text(encoding="utf-8"))
        changed_evidence = [name for name, digest in feedback.items() if name != "src/model.py"
                            and hashlib.sha256((ROOT/name).read_bytes()).hexdigest() != digest]
        if changed_evidence:
            raise ValueError(f"Historical examples/evidence changed: {changed_evidence}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(set(paths)):
            if path.is_symlink():
                raise ValueError("Symlinks cannot enter a standalone package")
            archive.write(path, "methane/"+path.relative_to(ROOT).as_posix())
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix(output.suffix+".sha256").write_text(digest+"  "+output.name+"\n", encoding="ascii")
    print(json.dumps({"zip": str(output), "sha256": digest, "files": len(set(paths)),
                      "protected_files_unchanged": len(baseline)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, nargs="+", help="Completed runs to retain with original relative paths")
    args = parser.parse_args()
    package(args.output, args.evidence)
