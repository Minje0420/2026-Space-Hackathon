"""Validate a power scenario with the actual Basilisk runtime, independently of run.py.

python validate_external.py --input validation/basilisk/cases/suite.json --output outputs/external_NEW
Exit 0: checks passed; 1: failed; 2: blocked/not_run/input error. A missing engine
never falls back to a Python imitation, an isolated function, or an import pass.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from _interface.validation import file_hash, load_json
from src.model import simulate
from validation.basilisk.mapping import prepare_context
from validation.basilisk.runtime import reserve_mapping, RuntimeMappingError


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def write_rows(path, rows):
    import csv
    if not rows:
        return
    with Path(path).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def artifact_index(out):
    return {p.relative_to(out).as_posix(): dict(path=p.relative_to(out).as_posix(), sha256=file_hash(p))
            for p in sorted(out.rglob("*")) if p.is_file() and p != out/"validation_summary.json"}


def base_summary(spec):
    return dict(validation_schema_version="1.0", module="power", run_id=spec.get("run_id", "invalid"),
        case_id=spec.get("case_id", "invalid"), status="not_run",
        created_at_utc=datetime.now(timezone.utc).isoformat(),
        tool_versions=dict(driver_python=platform.python_version(), basilisk="not_executed", requested_basilisk="2.12.2"),
        input_hashes={}, criteria={}, metrics={}, artifacts={}, limitations=[])


def plot(out, own, external_rows, context, status):
    """Standalone PPT figures; absent external data are explicitly labelled."""
    cache = ROOT / ".cache/basilisk/matplotlib"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(cache))
    rows = [r for r in own["trace"] if r["satellite_id"] == context["satellite_id"]]
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        from scripts.analyze_cases import plot as fallback
        p = context["request"]["parameters"]
        fallback(out/"power_comparison", f"OWN MODEL ONLY - external {status}", rows,
                 p["initial_soc_fraction"], p["minimum_soc_fraction"], p.get("maximum_soc_fraction", 1))
        return
    fig, axes = plt.subplots(3, 1, sharex=True, figsize=(12, 8), constrained_layout=True)
    time = [r["time_s"]/3600 for r in rows]
    axes[0].plot(time, [r["generation_w"] for r in rows], label="Project point-Sun generation", lw=.8)
    axes[1].plot(time, [r["load_w"] for r in rows], label="Requested bus load", lw=.8)
    axes[2].plot(time, [r["soc_fraction"] for r in rows], label="Project nominal energy SOC", lw=.8)
    if external_rows:
        external_time = [r["time_s"]/3600 for r in external_rows]
        axes[0].plot(external_time, [r["generation_w"] for r in external_rows], label="Basilisk finite-Sun generation", lw=.8)
        axes[1].plot(external_time, [r["load_w"] for r in external_rows], label="Basilisk sink", lw=.8)
        axes[2].plot(external_time, [r["soc_fraction"] for r in external_rows], label="Basilisk reserve-mapped SOC", lw=.8)
    else:
        axes[0].text(.5, .55, f"EXTERNAL {status.upper()} - NO BASILISK DATA", transform=axes[0].transAxes,
                     ha="center", color="darkred", bbox=dict(facecolor="white", alpha=.8))
    for axis, label in zip(axes, ("Generation W", "Bus load W", "Nominal SOC")):
        axis.set_ylabel(label)
        axis.grid(alpha=.25)
        axis.legend(fontsize=8, loc="upper right")
    axes[2].set_ylim(0, 1)
    axes[-1].set_xlabel("Time since mission epoch (h)")
    fig.suptitle(f"{context['satellite_id']} / external {status} / {context['attitude_mode']}")
    fig.savefig(out/"power_comparison.svg")
    fig.savefig(out/"power_comparison.png", dpi=160)
    plt.close(fig)


def execute_case(input_path, out):
    spec = load_json(input_path)
    summary = base_summary(spec)
    own = context = None
    external_rows = []
    write_json(out/"external_request_snapshot.json", spec)
    try:
        context, hashes = prepare_context(spec, input_path)
        summary["input_hashes"] = hashes
        summary["comparison_settings"] = {k: context[k] for k in
            ("step_s", "attitude_mode", "battery_mapping", "eclipse_model")}
        summary["criteria"] = context["criteria"]
        summary["criteria"]["snapshot_sha256"] = hashes["criteria"]
        summary["source_hashes"] = {name: file_hash(ROOT/name) for name in
            ("src/model.py", "validation/basilisk/runtime.py", "validation/basilisk/comparison.py",
             "validation/basilisk/mapping.py", "validate_external.py")}
        own = simulate(context["request"], context["inputs"])
        summary["metrics"]["original_model"] = own["diagnostics"][context["satellite_id"]]
        summary["original_model_assessment"] = own["outputs"].get("power_assessment")
        write_json(out/"original_model_diagnostics.json", own["diagnostics"])
        write_rows(out/"original_model_trace.csv", [r for r in own["trace"] if r["satellite_id"] == context["satellite_id"]])
        write_json(out/"model_request_snapshot.json", context["request"])
        write_json(out/"criteria_snapshot.json", summary["criteria"])
        summary["limitations"] += [
            "The unchanged contract remains ideal_sun_tracking / attitude_power_coupling=not_modelled.",
            "Shared prescribed spacecraft and low-order Sun geometry is controlled forcing, not independent orbit/Sun ephemeris certification.",
            "Basilisk finite solar disk differs from the project point-Sun eclipse; penumbra changes are separately bounded.",
            "Native SimpleBattery does not validate eta<1 losses, voltage/current/thermal dynamics, hardware degradation, or flight hardware."]
        try:
            mapped = reserve_mapping(context["request"]["parameters"], context["battery_mapping"])
        except RuntimeMappingError as exc:
            summary.update(status="not_run", reason=str(exc))
            summary["limitations"].append("Original-model diagnostics were computed; native BSK equivalence was not assessed for this policy.")
            (out/"runtime.stderr.log").write_text(str(exc)+"\n", encoding="utf-8")
        else:
            summary["battery_mapping"] = mapped
            context_path = out/"runtime_context.json"
            write_json(context_path, context)
            default_python = ROOT/".venv-basilisk"/("Scripts/python.exe" if os.name == "nt" else "bin/python")
            engine_python = (Path(input_path).parent/spec["basilisk_python"]).resolve() if "basilisk_python" in spec else default_python
            argv = [str(engine_python), "-B", str(ROOT/"validation/basilisk/worker.py"),
                    "--context", str(context_path), "--output", str(out)]
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", MPLCONFIGDIR=str(ROOT/".cache/basilisk/matplotlib"))
            summary["execution"] = dict(command=argv, external_python=str(engine_python))
            try:
                result = subprocess.run(argv, cwd=ROOT, env=env, capture_output=True, text=True,
                                        encoding="utf-8", errors="replace", timeout=180)
                stdout, stderr, code = result.stdout, result.stderr, result.returncode
            except (OSError, subprocess.TimeoutExpired):
                stdout, stderr, code = "", traceback.format_exc(), 2
            (out/"runtime.stdout.log").write_text(stdout, encoding="utf-8")
            (out/"runtime.stderr.log").write_text(stderr, encoding="utf-8")
            summary["execution"]["returncode"] = code
            if code != 0:
                summary["status"] = "blocked" if code == 2 else "failed"
                summary["reason"] = "Actual Basilisk runtime did not complete; see original runtime.stderr.log"
                summary["metrics"]["external"] = None
            else:
                from validation.basilisk.comparison import compare
                external = load_json(out/"runtime_result.json")
                evidence = external["runtime_evidence"]
                counts = evidence.get("module_update_counts", {})
                if not evidence.get("full_runtime_executed") or len(evidence.get("module_classes", [])) != 4 or len(counts) < 4 or not all(n > 0 for n in counts.values()):
                    raise ValueError("Missing actual runtime module-execution evidence")
                if external["tool_versions"].get("bsk_distribution") != "2.12.2":
                    raise ValueError("External engine version differs from the fixed validation version")
                external_rows = external["rows"]
                comparison = compare(context, external_rows)
                summary["tool_versions"].update(external["tool_versions"])
                summary["metrics"].update(comparison["metrics"])
                summary["checks"] = comparison["checks"]
                summary["limitations"].extend(comparison["limitations"])
                summary["status"] = comparison["comparison_status"]
                summary["runtime_evidence"] = evidence
                write_rows(out/"comparison.csv", comparison["rows"])
                write_json(out/"comparison.json", comparison)
        if context["attitude_mode"] == "trace":
            summary["limitations"].append("Separate prescribed-attitude generation experiment; source="+context.get("attitude_source", "explicit input")+"; no actual ADCS closed-loop linkage was demonstrated.")
    except Exception:
        summary.update(status="failed", reason="Input, scenario, or comparison error; see validation.stderr.log")
        (out/"validation.stderr.log").write_text(traceback.format_exc(), encoding="utf-8")
    if own is not None:
        if not external_rows:
            # Honest partial comparison artifacts: missing external values are
            # null/empty, never a copy of our reference trajectory.
            diagnostics = own["diagnostics"][context["satellite_id"]]
            partial = [dict(metric=k, project_value=diagnostics[k], basilisk_value=None,
                            difference=None, external_status=summary["status"])
                       for k in ("generated_wh", "load_wh", "final_energy_wh", "minimum_soc_fraction",
                                 "unserved_wh", "curtailed_wh", "charge_loss_wh", "discharge_loss_wh")]
            write_rows(out/"comparison.csv", partial)
            write_json(out/"comparison.json", dict(status=summary["status"], external_values_available=False,
                note="Own-model diagnostics only; external module output does not exist.", metrics=partial))
        try:
            plot(out, own, external_rows, context, summary["status"])
        except Exception:
            (out/"plot.stderr.log").write_text(traceback.format_exc(), encoding="utf-8")
            summary["limitations"].append("Plot export failed; numerical/raw logs remain authoritative.")
    summary["artifacts"] = artifact_index(out)
    write_json(out/"validation_summary.json", summary)
    return summary


def run(input_path, out):
    spec = load_json(input_path)
    if "cases" not in spec:
        return execute_case(input_path, out)
    if spec.get("validation_schema_version") != "1.0" or spec.get("module") != "power" or not isinstance(spec["cases"], list):
        raise ValueError("Invalid external suite")
    summary = base_summary(spec)
    results = []
    for index, path in enumerate(spec["cases"]):
        case_path = (Path(input_path).resolve().parent/path).resolve()
        case_out = out/f"case_{index:02d}_{case_path.stem}"
        case_out.mkdir()
        result = execute_case(case_path, case_out)
        results.append(dict(case_id=result["case_id"], status=result["status"],
                            summary=(case_out/"validation_summary.json").relative_to(out).as_posix()))
        print(f"{result['case_id']}: {result['status']}", flush=True)
    return finalize_suite(spec, input_path, out, results)


def _native_runtime_completed(child, directory):
    """Require recorded native execution, bound to its actual saved files."""
    evidence = child.get("runtime_evidence", {})
    counts = evidence.get("module_update_counts", {})
    if (not evidence.get("full_runtime_executed") or len(evidence.get("module_classes", [])) != 4
            or len(counts) < 4 or not all(n > 0 for n in counts.values())
            or child.get("tool_versions", {}).get("bsk_distribution") != "2.12.2"):
        return False
    for name in ("basilisk_raw_outputs.csv", "basilisk_geometry_load_inputs.csv",
                 "basilisk_runtime_evidence.json", "runtime_result.json"):
        path = directory/name
        if (not path.is_file() or not path.stat().st_size
                or child.get("artifacts", {}).get(name, {}).get("sha256") != file_hash(path)):
            return False
    return True


def finalize_suite(spec, input_path, out, results):
    """Collect completed cases without repeating runtime work after interruption."""
    summary = base_summary(spec)
    states = [r["status"] for r in results]
    summary["status"] = "failed" if "failed" in states else "blocked" if "blocked" in states else "passed" if "passed" in states else "not_run"
    summary["input_hashes"] = dict(suite=file_hash(input_path))
    summary["criteria"] = dict(source="Each child snapshot with pre-run SHA256; no result-dependent tolerance change")
    summary["metrics"] = dict(case_count=len(results), status_counts={state: states.count(state) for state in sorted(set(states))})
    summary["cases"] = results
    summary["limitations"] = ["No suite pass substitutes for external runtime evidence in each child.",
        "Reserve-window unsupported initial conditions and native-efficiency differences remain not_run."]
    convergence = []
    grouped = {}
    passed_convergence = set()
    children_by_id = {}
    native_completed = {}
    criteria_path = (Path(input_path).resolve().parent/spec["criteria_path"]).resolve()
    if file_hash(criteria_path) != spec["criteria_sha256"]:
        raise ValueError("Predeclared suite criteria SHA256 mismatch")
    criteria = load_json(criteria_path)
    minimum_resolutions = criteria["convergence"]["minimum_resolutions"]
    expected_not_run = set()
    requested_ids = set()
    for path in spec["cases"]:
        wrapper = load_json((Path(input_path).resolve().parent/path).resolve())
        requested_ids.add(wrapper["case_id"])
        if (wrapper.get("case_id") in {"initial_below_floor", "native_efficiency"}
                and wrapper.get("expected_status") == "not_run"):
            expected_not_run.add(wrapper["case_id"])
    actual_versions = set()
    completed_runtime_cases = 0
    for result in results:
        child = load_json(out/result["summary"])
        children_by_id[child["case_id"]] = child
        native_completed[child["case_id"]] = _native_runtime_completed(child, (out/result["summary"]).parent)
        if native_completed[child["case_id"]]:
            completed_runtime_cases += 1
            actual_versions.add(child["tool_versions"].get("basilisk", "unknown"))
        hashes = child.get("input_hashes", {})
        settings = child.get("comparison_settings", {})
        digest = hashes.get("model_request")
        key = (digest, settings.get("attitude_mode"), settings.get("battery_mapping"), hashes.get("criteria"))
        if digest:
            grouped.setdefault(key, []).append(child)
    for key, children in grouped.items():
        resolutions = {c.get("comparison_settings", {}).get("step_s") for c in children}
        if len(children) < minimum_resolutions or len(resolutions) < minimum_resolutions:
            continue
        children.sort(key=lambda c: c["comparison_settings"]["step_s"])
        items = [dict(case_id=c["case_id"], status=c["status"], step_s=c["comparison_settings"]["step_s"],
                      metrics=c.get("metrics", {})) for c in children]
        item = dict(model_request_sha256=key[0], attitude_mode=key[1], battery_mapping=key[2],
            status="not_run", cases=items,
            note="Convergence needs successful external executions at multiple fixed resolutions; no import/skip substitution.")
        if all(c["status"] == "passed" and native_completed[c["case_id"]] for c in children):
            finest = children[0]
            finest_metrics = finest["metrics"]["basilisk"]
            differences, checks = [], []
            for child in children[1:]:
                bound_inputs = child["metrics"]["bounds"]
                bound_wh = 1e-6 + bound_inputs["maximum_input_clear_power_w"] * bound_inputs["transition_cells"] * finest["comparison_settings"]["step_s"] / 3600
                # The fixed criterion explicitly scales with transition cells;
                # it is never increased to match a measured discrepancy.
                deltas = {name: child["metrics"]["basilisk"][name]-finest_metrics[name]
                    for name in ("generated_wh", "load_wh", "final_energy_wh", "minimum_soc_fraction", "unserved_wh", "curtailed_wh")}
                # Both SOC metrics use the same nominal capacity. Bound is in
                # Wh, so obtain capacity from the explicit reserve mapping.
                capacity = child["battery_mapping"]["nominal_capacity_wh"]
                passed = all(abs(value) <= (bound_wh/capacity if name == "minimum_soc_fraction" else 1e-6 if name == "load_wh" else bound_wh)
                             for name, value in deltas.items())
                differences.append(dict(case_id=child["case_id"], difference_from_finest=deltas,
                    transition_energy_bound_wh=bound_wh, passed=passed))
                checks.append(passed)
            item.update(status="passed" if all(checks) else "failed", differences=differences)
            if item["status"] == "failed":
                summary["status"] = "failed"
            else:
                passed_convergence.add(key)
        convergence.append(item)
    write_json(out/"convergence_comparison.json", convergence)
    required = ("normal_verify", "capacity_shortage") if criteria["decision_rules"]["normal_and_shortage_cases_required"] else ()
    required_pass = {name: name in children_by_id and children_by_id[name]["status"] == "passed"
                     and native_completed[name] for name in required}
    required_convergence = {}
    for name in required:
        child = children_by_id.get(name, {})
        hashes = child.get("input_hashes", {})
        settings = child.get("comparison_settings", {})
        key = (hashes.get("model_request"), settings.get("attitude_mode"),
               settings.get("battery_mapping"), hashes.get("criteria"))
        required_convergence[name] = required_pass[name] and key in passed_convergence
    cases_complete = (len(results) == len(spec["cases"]) and bool(results)
        and set(children_by_id) == requested_ids and all(
        (c["status"] == "passed" and native_completed[c["case_id"]]
         and c.get("input_hashes", {}).get("criteria") == spec["criteria_sha256"])
        or (c["status"] == "not_run" and c["case_id"] in expected_not_run)
        for c in children_by_id.values()))
    summary["checks"] = dict(required_cases=required_pass, required_convergence=required_convergence,
                             requested_cases_complete=cases_complete)
    if summary["status"] == "passed" and not (cases_complete and all(required_pass.values())
                                               and all(required_convergence.values())):
        summary.update(status="not_run", reason="Required cases, native execution evidence, or convergence are incomplete")
    summary["metrics"]["actual_runtime_completed_cases"] = completed_runtime_cases
    summary["tool_versions"]["actual_basilisk_versions"] = sorted(actual_versions)
    summary["artifacts"] = artifact_index(out)
    write_json(out/"validation_summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    if not out.is_relative_to(ROOT) or out.exists():
        parser.error("--output must be a new directory inside power")
    out.mkdir(parents=True)
    try:
        summary = run(args.input.resolve(), out)
    except Exception:
        summary = base_summary({})
        summary.update(status="failed", reason="Invalid external request; see validation.stderr.log")
        (out/"validation.stderr.log").write_text(traceback.format_exc(), encoding="utf-8")
        summary["artifacts"] = artifact_index(out)
        write_json(out/"validation_summary.json", summary)
    print(json.dumps(dict(status=summary["status"], summary=str(out/"validation_summary.json")), ensure_ascii=False))
    return 0 if summary["status"] == "passed" else 1 if summary["status"] == "failed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
