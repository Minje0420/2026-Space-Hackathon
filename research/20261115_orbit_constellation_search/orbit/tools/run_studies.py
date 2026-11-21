"""Execute model cases through the unchanged common runtime and plot results.

Every study root and common result directory must be new. Geometric access is
not image acquisition or methane detection success. No meteorological data is
used: cloud_fraction=0 is an explicit clear-sky assumption.
"""
import argparse
from collections import defaultdict
from copy import deepcopy
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
(ROOT / ".mplconfig").mkdir(exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / ".mplconfig"))
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(ROOT))

from _interface.runtime import load_inputs, run_module, write_json
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json
from src.metrics import facility_metrics
from src.model import AccessAnalysis


def verify_request(path, provenance):
    """Verify real bytes and every inline snapshot hash before runtime checks."""
    path = Path(path).resolve()
    request = load_json(path)
    record = provenance["cases"].get(path.stem)
    if record is None:
        raise ValueError(f"Request not registered in provenance.json: {path}")
    expected = {
        "sha256": file_hash(path),
        "mission_sha256": canonical_hash(request["mission"]),
        "parameters_sha256": canonical_hash(request["parameters"]),
        "contract_sha256": contract_hash(),
        "run_id": request["run_id"],
    }
    for field, actual in expected.items():
        if record.get(field) != actual:
            raise ValueError(f"{path.name}: provenance mismatch for {field}")
    if provenance["schema_version"] != "1.1.0" or provenance["contract_sha256"] != contract_hash():
        raise ValueError("Study provenance version/contract mismatch")
    load_inputs(request, path)
    return request, expected


def source_hashes():
    files = [ROOT / "requirements.txt", *sorted((ROOT / "src").glob("*.py")),
             ROOT / "tools" / "run_studies.py", ROOT / "tools" / "generate_cases.py"]
    return {path.relative_to(ROOT).as_posix(): file_hash(path) for path in files if path.is_file()}


def execute_case(path, output, provenance, sources):
    request, digests = verify_request(path, provenance)
    captured = {}

    def model(checked_request, inputs):
        if inputs:
            raise ValueError("orbit.analyze does not accept artifact inputs")
        analysis = AccessAnalysis(checked_request)
        ephemeris = analysis.ephemeris()
        windows = analysis.windows()
        captured.update({"windows": windows, "propagation": analysis.propagator.metadata(),
                         "frames": analysis.frames.metadata()})
        return {"ephemeris": ephemeris, "observation_windows": windows}

    start = time.perf_counter()
    manifest = run_module("orbit", ROOT, path, output, "model", model)
    elapsed = time.perf_counter() - start
    if manifest["validation"] != {"interface": "passed", "science": "not_assessed"}:
        raise AssertionError("Unexpected common runtime validation statement")
    for name, artifact in manifest["artifacts"].items():
        if file_hash(output / artifact["path"]) != artifact["sha256"]:
            raise AssertionError(f"Written artifact digest mismatch: {name}")
    if manifest["mission_sha256"] != digests["mission_sha256"] or manifest["contract_sha256"] != digests["contract_sha256"]:
        raise AssertionError("Runtime result provenance mismatch")
    metrics = facility_metrics(captured["windows"], request["mission"])
    for row in metrics:
        durations = np.asarray([w["end_s"] - w["start_s"] for w in captured["windows"]
                                if w["facility_id"] == row["facility_id"]])
        row["duration_min_s"] = float(durations.min()) if durations.size else None
        row["duration_median_s"] = float(np.median(durations)) if durations.size else None
        row["duration_max_s"] = float(durations.max()) if durations.size else None
    analysis = {
        "schema_version": "1.1.0", "case": path.stem,
        "request_path": str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path),
        "request_provenance": digests, "source_sha256": sources,
        "mission": request["mission"], "parameters": request["parameters"],
        "elapsed_wall_s": elapsed,
        "common_result_sha256": file_hash(output / "result.json"),
        "common_validation": manifest["validation"],
        "propagation": captured["propagation"], "frames": captured["frames"],
        "metrics": metrics,
        "interpretation": {
            "facility_source_kind": "synthetic; the supplied design requests contain no real facilities",
            "access": "geometric point-target access; ideal tracking; not acquisition or methane detection success",
            "clouds": "cloud_fraction=0: clear-sky assumption; no measured weather information",
            "sensor": "11 km reference instantaneous ground footprint is separate from maximum30 deg off-nadir pointing; no swath enlargement applied to point targets",
            "80_second_access": "single-satellite window duration>=80s is geometric tracking availability only; union duration may combine different satellites and does not establish one continuous exposure",
            "gap": "time from end of one union window to start of next; internal gaps and edge-censored finite-horizon gaps reported separately",
            "rolling_7day": "fraction of eligible continuous7-day start times with at least one union window; null for missions shorter than7days; a deterministic geometric fraction, not a success probability",
        },
    }
    write_json(output / "analysis.json", analysis)
    print(f"{path.stem}: {len(captured['windows'])} satellite windows; {elapsed:.2f}s; interface passed; science not_assessed", flush=True)
    return analysis, captured["windows"]


def compact_case(analysis):
    result = {k: analysis[k] for k in ("case", "elapsed_wall_s", "request_provenance",
                                     "common_validation", "common_result_sha256")}
    result["epoch_utc"] = analysis["mission"]["epoch_utc"]
    result["duration_days"] = analysis["mission"]["duration_s"] / 86400
    result["metrics"] = [{k: v for k, v in row.items() if k not in {"union_intervals_s"}}
                         for row in analysis["metrics"]]
    return result


def write_aggregate(output, cases, started, sources):
    summary = {
        "schema_version": "1.1.0", "contract_sha256": contract_hash(),
        "started_at_utc": started, "source_sha256": sources,
        "cases": [compact_case(a) for a in cases],
        "total_case_wall_s": sum(a["elapsed_wall_s"] for a in cases),
        "interpretation": "Synthetic clear-sky geometric access; no actual acquisition/detection success claims. Common runtime science remains not_assessed.",
    }
    write_json(output / "summary.json", summary)
    rows = []
    for case in cases:
        for metric in case["metrics"]:
            row = {"case": case["case"], "epoch_utc": case["mission"]["epoch_utc"],
                   "duration_days": case["mission"]["duration_s"] / 86400,
                   "elapsed_wall_s": case["elapsed_wall_s"],
                   **{k: v for k, v in metric.items() if k not in {"satellite_counts", "union_intervals_s"}}}
            row["satellite_counts_json"] = json.dumps(metric["satellite_counts"], sort_keys=True)
            rows.append(row)
    if rows:
        with (output / "summary.csv").open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def comparison_plots(output, cases, windows_by_case):
    lookup = {a["case"]: a for a in cases}
    for days in (7, 90):
        names = [f"baseline_40_{days}d", f"comparison_45_{days}d",
                 f"sso_three_plane_{days}d", f"sso_same_plane_{days}d"]
        names = [name for name in names if name in lookup]
        if not names:
            continue
        facilities = lookup[names[0]]["mission"]["facilities"]
        ids = [f["facility_id"] for f in facilities]
        labels = [f"{f['latitude_deg']:g} deg" for f in facilities]
        x = np.arange(len(ids))
        width = .8 / len(names)
        fig, axes = plt.subplots(3, 1, figsize=(11, 11), sharex=True, constrained_layout=True)
        for index, name in enumerate(names):
            rows = {r["facility_id"]: r for r in lookup[name]["metrics"]}
            offsets = x - .4 + width * (index + .5)
            label = name.replace(f"_{days}d", "").replace("_", " ")
            axes[0].bar(offsets, [rows[f]["union_opportunities_per_day"] for f in ids], width, label=label)
            axes[1].bar(offsets, [rows[f]["max_gap_with_censored_edges_s"] / 3600 for f in ids], width)
            axes[2].bar(offsets, [rows[f]["single_satellite_stare_opportunities"] * 86400 /
                                  lookup[name]["mission"]["duration_s"] for f in ids], width)
        for ax, title in zip(axes, ["Facility union opportunities/day", "Maximum gap including clipped mission edges (hours)",
                                   "Single-satellite windows with >=80s geometric access/day"]):
            ax.set_ylabel(title)
            ax.grid(axis="y", alpha=.3)
            ax.set_axisbelow(True)
        axes[0].legend(fontsize=9)
        axes[-1].set_xticks(x, labels)
        axes[-1].set_xlabel("Synthetic targets at longitude127 deg; no weather data")
        fig.suptitle(f"{days}-day comparison:3 satellites,500km,30deg pointing,Sun elevation>=30deg")
        fig.savefig(output / f"comparison_{days}d.png", dpi=160)
        plt.close(fig)
    names = [name for name in windows_by_case if name.endswith("_7d") and
             name.startswith(("baseline_", "comparison_", "sso_"))]
    if names:
        fig, ax = plt.subplots(figsize=(10, 5), constrained_layout=True)
        for name in names:
            durations = [w["end_s"] - w["start_s"] for w in windows_by_case[name]]
            if durations:
                ax.hist(durations, bins=np.linspace(0, 130, 27), histtype="step", linewidth=1.8,
                        label=name.replace("_7d", "").replace("_", " "))
        ax.axvline(80, color="black", linestyle="--", label="80s target")
        ax.set(xlabel="Single-satellite geometric window duration(s)", ylabel="Window count",
               title="7-day duration distribution, all synthetic facilities")
        ax.legend(fontsize=9)
        ax.grid(alpha=.25)
        fig.savefig(output / "access_durations_7d.png", dpi=160)
        plt.close(fig)
    seasonal = [a for a in cases if a["case"] == "baseline_40_7d" or a["case"].startswith(("seasonal_", "phase_"))]
    if len(seasonal) > 1:
        fig, ax = plt.subplots(figsize=(12, 5), constrained_layout=True)
        for fid in [f["facility_id"] for f in seasonal[0]["mission"]["facilities"]]:
            ax.plot(range(len(seasonal)), [next(r for r in a["metrics"] if r["facility_id"] == fid)["union_opportunities_per_day"]
                                          for a in seasonal], marker="o", label=fid)
        ax.set_xticks(range(len(seasonal)), [a["case"].replace("_7d", "").replace("_", " ") for a in seasonal], rotation=25, ha="right")
        ax.set(ylabel="Union opportunities/day", title="Prescribed season/phase sensitivity:7-day finite horizons")
        ax.legend()
        ax.grid(alpha=.25)
        fig.savefig(output / "season_phase_sensitivity.png", dpi=160)
        plt.close(fig)


def convergence_study(output, sources):
    source = ROOT / "examples" / "model_cases" / "baseline_40_3d.json"
    original_provenance = load_json(source.parent / "provenance.json")
    base, _ = verify_request(source, original_provenance)
    request_root = output / "convergence_requests"
    request_root.mkdir()
    provenance = {"schema_version": "1.1.0", "contract_sha256": contract_hash(), "cases": {}}
    paths = []
    for step in (120, 60, 30, 10):
        request = deepcopy(base)
        name = f"convergence_3d_step{step}"
        request["run_id"] = f"{name}-v1"
        request["parameters"]["event_step_s"] = float(step)
        path = request_root / f"{name}.json"
        write_json(path, request)
        provenance["cases"][name] = {"sha256": file_hash(path), "mission_sha256": canonical_hash(request["mission"]),
                                      "parameters_sha256": canonical_hash(request["parameters"]),
                                      "contract_sha256": contract_hash(), "run_id": request["run_id"]}
        paths.append(path)
    write_json(request_root / "provenance.json", provenance)
    analyses, windows = [], {}
    for path in paths:
        analysis, win = execute_case(path, output / path.stem, provenance, sources)
        analyses.append(analysis)
        windows[path.stem] = win
    reference = windows["convergence_3d_step10"]

    def grouped(rows):
        groups = defaultdict(list)
        for row in rows:
            groups[(row["satellite_id"], row["facility_id"])].append((row["start_s"], row["end_s"]))
        return {key: sorted(value) for key, value in groups.items()}

    reference_groups = grouped(reference)
    comparisons = []
    for analysis in analyses:
        candidate = windows[analysis["case"]]
        groups = grouped(candidate)
        same_counts = set(groups) == set(reference_groups) and all(len(groups[k]) == len(reference_groups[k]) for k in groups)
        max_difference = max((float(np.max(np.abs(np.asarray(groups[k]) - np.asarray(reference_groups[k])))) for k in groups), default=0.) if same_counts else None
        comparisons.append({"event_step_s": analysis["parameters"]["event_step_s"],
                            "window_count": len(candidate), "same_counts_per_satellite_facility": same_counts,
                            "max_boundary_difference_from_10s_s": max_difference,
                            "elapsed_wall_s": analysis["elapsed_wall_s"]})
    write_json(output / "convergence.json", {"reference_event_step_s": 10., "duration_s": base["mission"]["duration_s"],
                                             "frame_interpolation_step_s": base["parameters"]["frame_interpolation_step_s"],
                                             "comparisons": comparisons})
    return analyses, windows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="new study root, relative to orbit if not absolute")
    parser.add_argument("--cases", nargs="+", help="case names or paths registered in generated provenance")
    parser.add_argument("--convergence", action="store_true", help="also execute3-day event-grid120/60/30/10s convergence")
    args = parser.parse_args()
    directory = ROOT / "examples" / "model_cases"
    provenance_path = directory / "provenance.json"
    provenance = load_json(provenance_path)
    if args.cases:
        paths = []
        for name in args.cases:
            candidate = Path(name)
            if candidate.suffix == ".json":
                path = candidate if candidate.is_absolute() else ROOT / candidate
                if not path.exists():
                    path = directory / candidate.name
            else:
                path = directory / f"{name}.json"
            paths.append(path.resolve())
    else:
        paths = [directory / f"{name}.json" for name in provenance["cases"]]
    if len(set(paths)) != len(paths):
        raise ValueError("Duplicate study case selection")
    for path in paths:
        verify_request(path, provenance)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    output = args.output or Path("outputs") / f"studies_{timestamp}"
    output = output if output.is_absolute() else ROOT / output
    output = output.resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Study outputs must remain inside the independent orbit folder")
    output.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc).isoformat()
    sources = source_hashes()
    analyses, windows = [], {}
    try:
        for path in paths:
            analysis, win = execute_case(path, output / path.stem, provenance, sources)
            analyses.append(analysis)
            windows[path.stem] = win
            write_aggregate(output, analyses, started, sources)
        if args.convergence:
            extra, wins = convergence_study(output, sources)
            analyses.extend(extra)
            windows.update(wins)
            write_aggregate(output, analyses, started, sources)
        comparison_plots(output, analyses, windows)
    except Exception:
        write_json(output / "failure.json", {"completed_cases": [a["case"] for a in analyses],
                                             "traceback": traceback.format_exc()})
        raise
    print(f"Saved {len(analyses)} validated model cases and separate analysis products: {output}", flush=True)


if __name__ == "__main__":
    main()
