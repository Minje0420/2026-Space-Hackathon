"""Separate local operations demonstration CLI; no common runner changes."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import write_json
from operations_demo.core import execute


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    arguments = parser.parse_args()
    resolved_output = arguments.output.resolve()
    owned_output = (resolved_output != ROOT and resolved_output.is_relative_to(ROOT)
                    and (not resolved_output.exists() or
                         resolved_output.is_dir() and not any(resolved_output.iterdir())))
    try:
        result = execute(arguments.input, arguments.output)
        print(f"operations_demo: {result['status']}; actual integration={result['metrics']['actual_integration_status']}")
        return 0
    except Exception as exc:
        error = {"validation_schema_version": "1.0", "module": "operations_demo", "run_id": "unresolved", "case_id": "unresolved",
                 "status": "failed", "tool_versions": {"python": sys.version.split()[0]}, "input_hashes": {},
                 "criteria": {}, "metrics": {"error_code": getattr(exc, "code", "OPERATIONS_ERROR")},
                 "artifacts": {}, "limitations": [str(exc)]}
        # Never overwrite evidence already present in a requested output folder.
        if owned_output and resolved_output.exists() and not (resolved_output / "validation_summary.json").exists():
            write_json(resolved_output / "validation_summary.json", error)
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
