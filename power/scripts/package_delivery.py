"""Package just the standalone power folder, with evidence but no environments."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    target = args.output.resolve()
    if not target.is_relative_to(ROOT) or target.exists():
        parser.error("Choose a new ZIP path inside power")
    paths = {ROOT/name for name in ("run.py", "README.md", "requirements.txt")}
    for name in ("src", "tests", "scripts", "docs", "examples", "config", "_interface"):
        paths.update(p for p in (ROOT/name).rglob("*") if p.is_file()
                     and "__pycache__" not in p.parts and p.suffix != ".pyc")
    runs = json.loads((ROOT/"docs/cli_runs.json").read_text(encoding="utf-8"))
    for manifest in runs:
        paths.update(p for p in (ROOT/manifest).parent.iterdir() if p.is_file())
    paths.update(p for p in (ROOT/"outputs/analysis_validation_v1").iterdir() if p.is_file())
    if (ROOT/"docs/feedback_cli_runs.json").exists():
        for manifest in json.loads((ROOT/"docs/feedback_cli_runs.json").read_text(encoding="utf-8")):
            paths.update(p for p in (ROOT/manifest).parent.iterdir() if p.is_file())
    if (ROOT/"outputs/proposal_feedback_validation").exists():
        paths.update(p for p in (ROOT/"outputs/proposal_feedback_validation").iterdir() if p.is_file())
    if (ROOT/"outputs/feedback_regression.json").exists():
        paths.add(ROOT/"outputs/feedback_regression.json")
    for name in ("integration_failure.json", "mission_snapshot.json", "run_context.json"):
        if (ROOT/"outputs/feedback_pipeline_model"/name).exists():
            paths.add(ROOT/"outputs/feedback_pipeline_model"/name)
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(paths):
            archive.write(path, "power/"+path.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix(target.suffix+".sha256").write_text(f"{digest}  {target.name}\n", encoding="ascii")
    print(json.dumps(dict(path=str(target), sha256=digest, files=len(paths), bytes=target.stat().st_size), indent=2))


if __name__ == "__main__":
    main()
