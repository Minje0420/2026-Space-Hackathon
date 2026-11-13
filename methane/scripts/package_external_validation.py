"""Create a local review ZIP with external-validation evidence, no environments."""
import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def package(output, extra_evidence=None):
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT) or output.exists():
        raise ValueError("Use a new ZIP path inside methane")
    baseline = json.loads((ROOT/"docs/EXTERNAL_BASELINE.json").read_text(encoding="utf-8"))
    changed = [name for name, digest in baseline.items()
               if hashlib.sha256((ROOT/name).read_bytes()).hexdigest() != digest]
    if changed:
        raise ValueError(f"Preserved detector/interface/inputs changed: {changed}")
    paths = [ROOT/name for name in ("README.md", "requirements.txt", "run.py", "validate_external.py", ".gitignore")]
    for directory in ("src", "_interface", "scripts", "validation", "config", "tests", "docs", "examples"):
        paths.extend(p for p in (ROOT/directory).rglob("*") if p.is_file()
                     and "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"))
    for directory in ("synthetic_validation_v3", "generalization_validation_v1",
                      "external_sources_attempt_v1", "external_pipeline_final_v3",
                      "emit_acquisition_20261113", "palm_acquisition_20261113_v1"):
        paths.extend(p for p in (ROOT/"outputs"/directory).rglob("*") if p.is_file())
    for directory in extra_evidence or []:
        directory = Path(directory).resolve()
        if not directory.is_relative_to(ROOT/"outputs") or not directory.is_dir():
            raise ValueError("Extra evidence must be a directory inside methane/outputs")
        paths.extend(p for p in directory.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(set(paths)):
            if path.is_symlink():
                raise ValueError("No symlinks in review ZIP")
            archive.write(path, "methane/"+path.relative_to(ROOT).as_posix())
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_suffix(".zip.sha256").write_text(digest+"  "+output.name+"\n", encoding="ascii")
    print(json.dumps({"path": str(output), "sha256": digest, "files": len(set(paths)),
                      "preserved_files": len(baseline), "external_science_status": "blocked"}))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--extra-evidence", type=Path, nargs="*", default=[])
    args = parser.parse_args()
    package(args.output, args.extra_evidence)
