"""Subprocess entry: only real Basilisk execution can produce runtime results."""
import argparse
import json
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from validation.basilisk.runtime import run_runtime


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        context = json.loads(args.context.read_text(encoding="utf-8"))
        result = run_runtime(context, args.output)
        (args.output / "runtime_result.json").write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
    except (ImportError, OSError):
        traceback.print_exc()
        print(json.dumps(dict(status="blocked", message="External engine or native dependency is unavailable; full runtime was not validated.")))
        return 2
    except Exception:
        traceback.print_exc()
        print(json.dumps(dict(status="failed", message="External scenario failed; inspect original stderr.")))
        return 1
    print(json.dumps(dict(status="passed", scope="Actual runtime executed; numerical checks are performed by the parent comparator.")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
