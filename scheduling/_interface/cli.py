import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .errors import InterfaceError
from .runtime import run_module


def main(module_id, module_root, model):
    parser = argparse.ArgumentParser(description=f"{module_id}: versioned file interface")
    parser.add_argument("--input", type=Path, default=Path(module_root) / "examples" / "request.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mode", choices=("fixture", "model"), required=True,
                        help="fixture checks wiring only; model calls src/model.py")
    arguments = parser.parse_args()
    tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = arguments.output or Path(module_root) / "outputs" / f"{arguments.mode}_{tag}"
    try:
        result = run_module(module_id, module_root, arguments.input, output, arguments.mode, model)
    except InterfaceError as exc:
        print(json.dumps({"status": "error", "code": exc.code, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except Exception as exc:
        print(json.dumps({"status": "error", "code": "MODEL_EXCEPTION", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 3
    print(json.dumps({"status": result["status"], "module": module_id, "mode": result["mode"],
                      "validation": result["validation"], "result": str(output.resolve() / "result.json")}, ensure_ascii=False))
    return 0
