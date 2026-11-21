"""Offline diagnostics, sensitivities and plots; never extends contract outputs.

Use: python scripts/analyze_cases.py --output outputs/analysis_NEW
Matplotlib is optional; without it standalone SVG plots use standard-library XML.
"""
import argparse
from collections import defaultdict
from copy import deepcopy
import csv
import html
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import canonical_hash, file_hash, load_json
from src.model import simulate


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def independent_load(request, inputs):
    """Analytic event-duration sum independent of integration mesh and load code."""
    p, result = request["parameters"], {}
    duration = request["mission"]["duration_s"]
    costs = {(e["satellite_id"], e["from_window_id"], e["to_window_id"]): e for e in inputs.get("maneuver_estimates", [])}
    for satellite in request["mission"]["satellites"]:
        sat = satellite["satellite_id"]
        modes = dict(baseline_wh=p["baseline_load_w"] * duration / 3600,
                     communication_wh=0.0, auxiliary_wh=0.0, imaging_wh=0.0, maneuver_wh=0.0)
        modes["communication_wh"] = sum(e["end_s"] - e["start_s"] for e in p.get("communication_events", [])
                                         if e["satellite_id"] == sat) * p.get("communication_incremental_w", 0) / 3600
        for profile in p.get("periodic_loads", []):
            modes[profile["category"]+"_wh"] += profile["power_w"] * profile["duty_fraction"] * duration / 3600
        if request["operation"] == "verify":
            rows = sorted((e for e in inputs["observation_schedule"] if e["satellite_id"] == sat), key=lambda e: e["start_s"])
            modes["imaging_wh"] = sum((e["end_s"] - e["start_s"]) * p["imaging_incremental_w"][e["mode"]] / 3600 for e in rows)
            modes["maneuver_wh"] = p.get("initial_acquisition_energy_wh", 0) if rows else 0.0
            modes["maneuver_wh"] += sum(costs[(sat, a["window_id"], b["window_id"])]["energy_wh"]
                                        for a, b in zip(rows, rows[1:]) if a["window_id"] != b["window_id"])
            # Pass loads (handoff 2026-11-16: FOG, detector cooling) from lead_s before a pass's first
            # observation to its last observation's end. A new pass starts after a gap > pass_gap_s.
            gap, groups = p.get("pass_gap_s", 1200.0), []
            for e in rows:
                if groups and e["start_s"] - groups[-1][1] <= gap:
                    groups[-1][1] = max(groups[-1][1], e["end_s"])
                else:
                    groups.append([e["start_s"], e["end_s"]])
            for load in p.get("pass_auxiliary_loads", []):
                modes["auxiliary_wh"] += sum((end - max(0.0, start - load["lead_s"])) * load["power_w"] / 3600
                                             for start, end in groups)
        modes["total_wh"] = sum(modes.values())
        result[sat] = modes
    return result


def summarize(request, inputs, calculated):
    expected = independent_load(request, inputs)
    checks = {}
    for sat, d in calculated["diagnostics"].items():
        delta = d["load_wh"] - expected[sat]["total_wh"]
        checks[sat] = dict(analytic_load=expected[sat], load_integral_error_wh=delta,
                           maximum_trace_step_s=max(r["dt_s"] for r in calculated["trace"] if r["satellite_id"] == sat))
        if abs(delta) > 1e-7 or abs(d["energy_balance_residual_wh"]) > 1e-7:
            raise ArithmeticError(f"Energy balance or independent load check failed for {sat}: {d}")
    return dict(diagnostics=calculated["diagnostics"], independent_checks=checks,
                assessment=calculated["outputs"].get("power_assessment"), parameters_sha256=canonical_hash(request["parameters"]))


def series(rows):
    values = {key: [0.0] for key in ("generated_wh", "load_wh", "curtailed_wh", "unserved_wh")}
    for row in rows:
        for key in values:
            values[key].append(values[key][-1] + row[key])
    time = [0.0] + [r["time_s"] / 3600 for r in rows]
    soc = [rows[0]["soc_fraction"]] + [r["soc_fraction"] for r in rows]
    watts = [[rows[0][k]] + [r[k] for r in rows] for k in ("generation_w", "load_w")]
    return time, [("Bus power (W)", [("generation", watts[0]), ("load", watts[1])]),
                  ("SOC (fraction)", [("SOC", soc)]),
                  ("Cumulative energy (Wh)", [("generated", values["generated_wh"]), ("demand", values["load_wh"])]),
                  ("Cumulative discarded / unmet (Wh)", [("curtailed", values["curtailed_wh"]), ("unserved", values["unserved_wh"])])]


def plot(path, title, rows, initial_soc, floor, ceiling):
    time, panels = series(rows)
    panels[1][1][0][1][0] = initial_soc
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return svg_plot(path.with_suffix(".svg"), title, time, panels, floor, ceiling)
    fig, axes = plt.subplots(4, 1, figsize=(12, 10), sharex=True, constrained_layout=True)
    for index, (axis, (ylabel, curves)) in enumerate(zip(axes, panels)):
        for name, values in curves:
            if index == 0:
                axis.step(time, values, where="pre", label=name, linewidth=0.9)
            else:
                axis.plot(time, values, label=name, linewidth=0.9)
        axis.set_ylabel(ylabel)
        axis.legend(loc="upper right", fontsize=8)
        axis.grid(alpha=0.25)
    axes[1].axhline(floor, linestyle="--", color="red", linewidth=0.7)
    axes[1].axhline(ceiling, linestyle="--", color="gray", linewidth=0.7)
    axes[1].set_ylim(0, 1)
    axes[-1].set_xlabel("Time since epoch (h)")
    fig.suptitle(title)
    for extension in ("svg", "png"):
        fig.savefig(path.with_suffix("." + extension), dpi=150)
    plt.close(fig)
    return "matplotlib"


def svg_plot(path, title, time, panels, floor, ceiling):
    """Portable fallback: labelled axes, units, legends and all data in polylines."""
    colors = ("#0072B2", "#D55E00")
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1040" viewBox="0 0 1200 1040">',
             '<rect width="1200" height="1040" fill="white"/>', '<g font-family="sans-serif" font-size="12">',
             f'<text x="90" y="28" font-size="18">{html.escape(title)}</text>']
    for index, (ylabel, curves) in enumerate(panels):
        top, left, width, height = 62 + index * 235, 90, 1000, 175
        high = 1.0 if index == 1 else max(1e-9, max(max(v) for _, v in curves)) * 1.06
        y = lambda v: top + height - height * v / high
        x = lambda v: left + width * v / max(time[-1], 1e-9)
        parts.append(f'<text x="{left}" y="{top-12}">{html.escape(ylabel)}</text>')
        for tick in range(5):
            val = high * tick / 4
            parts.append(f'<path d="M {left} {y(val):.3f} H {left+width}" stroke="#ddd"/><text x="{left-8}" y="{y(val)+4:.3f}" text-anchor="end">{val:.3g}</text>')
        for tick in range(7):
            val = time[-1] * tick / 6
            parts.append(f'<text x="{x(val):.3f}" y="{top+height+18}" text-anchor="middle">{val:.3g}</text>')
        for color, (name, values) in zip(colors, curves):
            samples = [(time[0], values[0])]
            for previous, current, value in zip(time, time[1:], values[1:]):
                samples.extend([(previous, value), (current, value)] if index == 0 else [(current, value)])
            points = " ".join(f"{x(t):.3f},{y(v):.3f}" for t, v in samples)
            parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="1.1" points="{points}"/>')
            parts.append(f'<text x="{left+width-160}" y="{top+18+colors.index(color)*16}" fill="{color}">{html.escape(name)}</text>')
        if index == 1:
            for val in (floor, ceiling):
                parts.append(f'<path d="M {left} {y(val):.3f} H {left+width}" stroke="red" stroke-dasharray="5 5"/>')
        parts.append(f'<text x="{left+width/2}" y="{top+height+38}" text-anchor="middle">Time since epoch (h)</text>')
    parts.append('</g></svg>')
    path.write_text("\n".join(parts), encoding="utf-8")
    return "stdlib SVG"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    if not out.is_relative_to(ROOT) or out.exists():
        parser.error("--output must be a new directory inside this power module")
    out.mkdir(parents=True)
    summary, loaded = {}, {}
    for path in sorted((ROOT / "examples/model_cases").glob("request_*.json")):
        request = load_json(path)
        _, inputs, _ = load_inputs(request, path)
        result = simulate(request, inputs)
        label = path.stem.removeprefix("request_")
        item = summarize(request, inputs, result)
        item.update(request=path.relative_to(ROOT).as_posix(), request_sha256=file_hash(path),
                    run_id=request["run_id"], operation=request["operation"], mission_sha256=canonical_hash(request["mission"]))
        with (out / (label + "_trace.csv")).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(result["trace"][0]))
            writer.writeheader()
            writer.writerows(result["trace"])
        by_sat = defaultdict(list)
        for row in result["trace"]:
            by_sat[row["satellite_id"]].append(row)
        for sat, rows in by_sat.items():
            p = request["parameters"]
            item["plot_engine"] = plot(out / (label + "_" + sat), label + " / " + sat, rows,
                p["initial_soc_fraction"], p["minimum_soc_fraction"], p["maximum_soc_fraction"])
        summary[label] = item
        loaded[label] = (request, inputs)
        print("Analyzed " + label, flush=True)
    write_json(out / "summary.json", summary)
    sensitivity, convergence = {}, {}
    for label in ("24h_verify_sufficient", "24h_verify_shortage"):
        original, inputs = loaded[label]
        sensitivity[label] = []
        changes = [(f"capacity_{v:g}Wh", {"battery_capacity_wh": v}) for v in (60, 120, 240)]
        changes += [(f"efficiency_{v:g}", {"charge_efficiency": v, "discharge_efficiency": v}) for v in (0.8, 0.9, 1.0)]
        changes += [(f"degradation_{v:g}", {"panel_degradation_factor": v}) for v in (0.7, 0.85, 1.0)]
        changes += [("initial_soc_0.31", {"initial_soc_fraction": 0.31})]
        for name, patch in changes:
            request = deepcopy(original)
            request["parameters"].update(patch)
            item = summarize(request, inputs, simulate(request, inputs))
            item.update(case=name, changed_parameters=patch)
            sensitivity[label].append(item)
        convergence[label] = []
        for step in (40, 20, 10, 5):
            request = deepcopy(original)
            request["parameters"].update(integration_step_s=step, eclipse_search_step_s=step)
            item = summarize(request, inputs, simulate(request, inputs))
            item["requested_step_s"] = step
            convergence[label].append(item)
        finest = convergence[label][-1]["diagnostics"]
        for item in convergence[label]:
            item["difference_from_5s"] = {sat: {k: d[k] - finest[sat][k]
                for k in ("generated_wh", "final_energy_wh", "minimum_soc_fraction", "unserved_wh")}
                for sat, d in item["diagnostics"].items()}
        print("Sensitivity and convergence " + label, flush=True)
    write_json(out / "sensitivity.json", sensitivity)
    write_json(out / "convergence.json", convergence)
    print(str(out), flush=True)


if __name__ == "__main__":
    main()
