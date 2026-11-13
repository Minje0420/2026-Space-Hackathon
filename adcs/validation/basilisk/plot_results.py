"""Regenerate external-validation figures from saved raw CSV files only.

Run from ADCS with:
    python -m validation.basilisk.plot_results --output outputs/<external-run>

This command does not run a plant or change qualification summaries. A saved
basilisk_control_trace.csv is required before a plot receives a Basilisk label.
"""
import argparse
import json
import os
from pathlib import Path
import sys

# Support both the module CLI and direct execution of this file.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import numpy as np

from validation.basilisk.artifacts import (
    plot_comparison, plot_local_sampling, read_trace, sha, write_json,
)


def _read(path):
    trace = read_trace(path)
    # read_trace preserves numbered applied_u columns as scalar fields. Restore
    # their vector shape so the graph uses measured motor torque where saved.
    keys = [f"applied_u_{i}" for i in range(trace["u"].shape[1])]
    if all(key in trace for key in keys):
        trace["applied_u"] = np.column_stack([trace[key] for key in keys])
    return trace


def regenerate(output):
    """Write figures and a graph-only manifest without touching source CSVs."""
    adcs_root = Path(__file__).resolve().parents[2]
    output = Path(output).resolve()
    if not output.is_relative_to(adcs_root):
        raise ValueError("Output must stay inside ADCS")
    if output.is_relative_to(adcs_root / "_interface"):
        raise ValueError("Output cannot be inside the read-only _interface folder")
    if not output.is_dir():
        raise ValueError("--output must name an existing external output folder")

    candidates = {
        path.parent
        for name in ("local_matched_causal_trace.csv", "basilisk_control_trace.csv")
        for path in output.rglob(name)
    }
    if not candidates:
        raise ValueError("No saved local or Basilisk control traces found")

    # Keep Matplotlib's font/config cache within the user's allowed ADCS tree.
    # This changes only this process, not the user's environment configuration.
    os.environ["MPLCONFIGDIR"] = str(output / ".matplotlib-cache")

    records = []
    for folder in sorted(candidates):
        relative = folder.relative_to(output)
        case_id = folder.name if relative == Path(".") else relative.as_posix()
        causal = folder / "local_matched_causal_trace.csv"
        midpoint = folder / "local_native_midpoint_trace.csv"
        external = folder / "basilisk_control_trace.csv"
        record = {"case_id": case_id, "graphs": [], "input_hashes": {}}
        try:
            resolved = folder.resolve()
            if (not resolved.is_relative_to(adcs_root)
                    or resolved.is_relative_to(adcs_root / "_interface")):
                raise ValueError("Plot folder must remain inside writable ADCS scope")
            if not causal.is_file():
                raise ValueError("Missing local_matched_causal_trace.csv comparator")
            local_trace = _read(causal)
            record["input_hashes"][causal.name] = sha(causal)
            if external.is_file():
                external_trace = _read(external)
                record["input_hashes"][external.name] = sha(external)
                graph = folder / "comparison.png"
                plot_comparison(graph, external_trace, local_trace,
                                case_id + " — saved Basilisk/local comparison")
                record["scope"] = "saved Basilisk/local comparison; no new dynamics run"
                record["graphs"].append(graph)
            else:
                record["scope"] = "local preparation only; Basilisk NOT executed"
            if midpoint.is_file():
                record["input_hashes"][midpoint.name] = sha(midpoint)
                plot_local_sampling(folder, case_id)
                record["graphs"].append(folder / "local_sampling_only.png")
            elif not external.is_file():
                graph = folder / "local_sampling_only.png"
                plot_comparison(graph, local_trace, local_trace,
                                case_id + " — local preparation only; Basilisk NOT executed",
                                labels=("local causal hold", "local causal hold (same saved trace)"))
                record["graphs"].append(graph)
            record["graphs"] = {
                path.relative_to(output).as_posix(): {"sha256": sha(path), "bytes": path.stat().st_size}
                for path in record["graphs"]
            }
            record["status"] = "rendered"
        except (OSError, ValueError, KeyError, ImportError) as exc:
            record["status"] = "failed"
            record["error"] = str(exc)
            record["graphs"] = [path.relative_to(output).as_posix() for path in record["graphs"]]
        records.append(record)
    manifest = {
        "plot_schema_version": "1.0",
        "operation": "Regenerate figures from saved raw CSV; no dynamics execution or qualification change",
        "cases": records,
    }
    write_json(output / "plot_regeneration.json", manifest)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True,
                        help="Existing external output folder inside ADCS")
    args = parser.parse_args(argv)
    try:
        result = regenerate(args.output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if any(case["status"] == "failed" for case in result["cases"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
