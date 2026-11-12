"""Local science evidence; never edits shared output/result science status.

Run from the independent adcs root:
  python scripts/validate_model.py --output outputs/validation_YYYYMMDD_HHMMSS
The destination must be new. Failed goals are retained in JSON and traces.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from _interface.runtime import load_inputs
from _interface.validation import canonical_hash, file_hash, load_json
from src.dynamics import (Config, State, simulate, initial_state,
                          quat_from_rotvec, quat_log, quat_multiply,
                          quat_conjugate)
from src.geometry import Ephemeris, Reference
from src.model import analyze, acquired_state, settling_time, trace_metrics


def native(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(k): native(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [native(v) for v in value]
    return value


def write_json(path, value):
    path.write_text(json.dumps(native(value), indent=2, ensure_ascii=False,
                               allow_nan=False)+"\n", encoding="utf-8")


def write_trace(path, trace):
    """Flatten every state/diagnostic field; preserve rad/rad/s conventions."""
    columns = []
    for name, values in trace.items():
        values = np.asarray(values)
        if values.ndim == 1:
            columns.append((name, values))
        else:
            columns.extend((f"{name}_{j}", values[:, j]) for j in range(values.shape[1]))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([name for name, _ in columns])
        writer.writerows(zip(*(values for _, values in columns)))


def plot_trace(path, trace, title, config, tolerance):
    t = trace["time_s"]-trace["time_s"][0]
    fig, axes = plt.subplots(4, 1, figsize=(9, 11), sharex=True)
    axes[0].plot(t, trace["pointing_error_rad"], label="LOS pointing")
    axes[0].plot(t, trace["attitude_error_rad"], label="full attitude", alpha=.7)
    axes[0].axhline(tolerance, color="red", ls="--", label="attitude tolerance")
    axes[0].set_ylabel("Error [rad]")
    axes[0].legend(loc="best")
    axes[1].plot(t, np.linalg.norm(trace["w"], axis=1))
    axes[1].axhline(np.deg2rad(.8), color="red", ls="--", label="tracking 0.8 deg/s target")
    axes[1].set_ylabel("Body rate [rad/s]")
    axes[1].legend(loc="best")
    for j in range(trace["u"].shape[1]):
        axes[2].plot(t, trace["u"][:, j], label=f"wheel {j+1}")
        axes[3].plot(t, trace["h"][:, j], label=f"wheel {j+1}")
    axes[2].axhline(float(np.max(config.u_limit)), color="red", ls="--")
    axes[2].axhline(-float(np.max(config.u_limit)), color="red", ls="--")
    axes[3].axhline(float(np.max(config.h_limit)), color="red", ls="--")
    axes[3].axhline(-float(np.max(config.h_limit)), color="red", ls="--")
    axes[2].set_ylabel("Wheel torque [N m]")
    axes[3].set_ylabel("Wheel momentum [N m s]")
    axes[3].set_xlabel("Elapsed time [s]")
    axes[2].legend(ncol=4, loc="best")
    for ax in axes:
        ax.grid(alpha=.25)
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)


def reference_for(request, inputs, window, parameters=None):
    p = request["parameters"] if parameters is None else parameters
    facility = next(f for f in request["mission"]["facilities"]
                    if f["facility_id"] == window["facility_id"])
    ephemeris = Ephemeris(inputs["ephemeris"], window["satellite_id"],
                          p.get("max_ephemeris_step_s", 5.))
    return Reference(ephemeris, facility, request["mission"], p)


def goal_verdicts(request, output):
    target = request["mission"]["constraints"]
    return dict(
        stare_80s=[dict(window_id=r["window_id"],
                       passed=r["max_tracking_s"] >= target["stare_duration_target_s"],
                       exported_tracking_s=r["max_tracking_s"],
                       tracking_rate_target_pass=r["peak_rate_rad_s"] <= np.deg2rad(target["stare_peak_rate_target_deg_s"]))
                   for r in output["tracking_capability"]],
        transitions=[dict(from_window_id=r["from_window_id"], to_window_id=r["to_window_id"],
                          duration_s=r["duration_s"], within_20s=r["duration_s"] <= target["transition_time_target_s"][1],
                          within_15_to_20s=target["transition_time_target_s"][0] <= r["duration_s"] <= target["transition_time_target_s"][1])
                     for r in output["maneuver_estimates"]])


def run(output_dir):
    output_dir.mkdir(parents=True, exist_ok=False)
    traces_dir = output_dir/"traces"
    plots_dir = output_dir/"plots"
    traces_dir.mkdir()
    plots_dir.mkdir()
    summary = dict(
        generated_utc=datetime.now(timezone.utc).isoformat(),
        python=platform.python_version(), numpy=np.__version__, matplotlib=matplotlib.__version__,
        scope="Reduced rigid gyrostat, perfect state knowledge, synthetic physical orbit; not navigation/jitter certification",
        cost_bound="Sampled numerical engineering envelopes with safety padding; no mathematical continuum guarantee",
        cases={}, feedforward_comparison={}, static_maneuvers={}, step_convergence=[],
        reference_step_convergence=[], departure_step_convergence={}, initial_acquisition={})

    cases = sorted((ROOT/"examples"/"model_cases").glob("request_*.json"))
    nominal = None
    nominal_inputs = None
    for path in cases:
        request = load_json(path)
        _, inputs, provenance = load_inputs(request, path)
        name = path.stem.removeprefix("request_")
        print(f"case {name}", flush=True)
        result, diagnostics, traces = analyze(request, inputs, detailed=True)
        record = dict(request_file=path.relative_to(ROOT).as_posix(), request_sha256=file_hash(path),
                      run_id=request["run_id"], mission_sha256=canonical_hash(request["mission"]),
                      parameters=request["parameters"], provenance=provenance,
                      outputs=result, diagnostics=diagnostics, goals=goal_verdicts(request, result))
        summary["cases"][name] = record
        write_json(output_dir/f"diagnostics_{name}.json", record)
        c = Config.from_parameters(request["parameters"])
        for key, trace in traces.items():
            write_trace(traces_dir/f"{name}_{key}.csv", trace)
        for key in [key for key in traces if key.startswith("tracking_")][:1]:
            plot_trace(plots_dir/f"{name}_{key}.png", traces[key], name+" "+key, c,
                       request["parameters"].get("pointing_tolerance_rad", .001))
        transition_keys = [key for key in traces if key.startswith("transition_")]
        if transition_keys:
            key = transition_keys[len(transition_keys)//2]
            plot_trace(plots_dir/f"{name}_transition.png", traces[key], name+" "+key, c,
                       request["parameters"].get("pointing_tolerance_rad", .001))
        if name == "nominal":
            nominal, nominal_inputs = request, inputs

    if nominal is None:
        raise ValueError("request_nominal.json is required")
    p = nominal["parameters"]
    first = nominal_inputs["observation_windows"][0]
    c = Config.from_parameters(p)
    ref = reference_for(nominal, nominal_inputs, first)
    a, b = first["start_s"], first["end_s"]

    print("feedforward comparison", flush=True)
    fig, axes = plt.subplots(2, 1, figsize=(9, 7), sharex=True)
    for mode in ("pd", "rate_ff", "full_ff"):
        sim = simulate(c, ref, a, b, acquired_state(c, ref, a), controller_mode=mode)
        tr = sim["trace"]
        summary["feedforward_comparison"][mode] = dict(sim["summary"],
            full_window_attitude_tolerance_pass=sim["summary"]["attitude_error_rad"] <= p.get("pointing_tolerance_rad", .001))
        write_trace(traces_dir/f"feedforward_{mode}.csv", tr)
        axes[0].plot(tr["time_s"]-a, tr["attitude_error_rad"], label=mode)
        axes[1].plot(tr["time_s"]-a, tr["rate_error_rad_s"], label=mode)
    axes[0].axhline(p.get("pointing_tolerance_rad", .001), color="red", ls="--", label="tolerance")
    axes[0].set_ylabel("Full attitude error [rad]")
    axes[1].set_ylabel("Rate error [rad/s]")
    axes[1].set_xlabel("Elapsed time [s]")
    for ax in axes:
        ax.set_yscale("symlog", linthresh=1e-9)
        ax.grid(alpha=.25)
        ax.legend()
    fig.suptitle("Moving target tracking: same gains, acquired entry, 80 s")
    fig.tight_layout()
    fig.savefig(plots_dir/"feedforward_comparison.png", dpi=140)
    plt.close(fig)

    print("static maneuver comparison", flush=True)
    fixed_q = quat_from_rotvec([0., np.deg2rad(8.), 0.])
    static_ref = lambda t: (fixed_q, np.zeros(3), np.zeros(3))
    for name, record in summary["cases"].items():
        cp = Config.from_parameters(record["parameters"])
        for duration in (20., 40.):
            key = f"{name}_{int(duration)}s"
            sim = simulate(cp, static_ref, 0., duration,
                           State(np.array([1., 0., 0., 0.]), np.zeros(3), cp.h0.copy()))
            tr = sim["trace"]
            settle = settling_time(tr, record["parameters"])
            summary["static_maneuvers"][key] = dict(sim["summary"], angle_rad=np.deg2rad(8.),
                settled_duration_including_hold_s=settle, transition_20s_goal_pass=settle is not None and settle <= 20.)
            write_trace(traces_dir/f"static_{key}.csv", tr)
            if duration == 40.:
                plot_trace(plots_dir/f"static_{name}.png", tr, f"Static 8 deg, {name}", cp,
                           record["parameters"].get("pointing_tolerance_rad", .001))

    print("step convergence", flush=True)
    second = nominal_inputs["observation_windows"][1]
    ref_to = reference_for(nominal, nominal_inputs, second)
    departure = .5*(first["start_s"]+first["end_s"])
    transition_end = min(departure+p.get("transition_max_s", 60.), second["end_s"])
    for dt in (.2, .1, .05):
        cp = Config.from_parameters(dict(p, integration_step_s=dt))
        tracking = simulate(cp, ref, a, b, acquired_state(cp, ref, a))
        transition = simulate(cp, ref_to, departure, transition_end, acquired_state(cp, ref, departure))
        summary["step_convergence"].append(dict(integration_step_s=dt,
            tracking=tracking["summary"], transition=transition["summary"],
            transition_settle_s=settling_time(transition["trace"], p),
            tracking_final_quaternion_wxyz=tracking["final_state"].q,
            transition_final_quaternion_wxyz=transition["final_state"].q))
        write_trace(traces_dir/f"convergence_tracking_dt{dt}.csv", tracking["trace"])
        write_trace(traces_dir/f"convergence_transition_dt{dt}.csv", transition["trace"])
    finest = summary["step_convergence"][-1]
    for row in summary["step_convergence"]:
        for branch in ("tracking", "transition"):
            qe = quat_multiply(quat_conjugate(finest[branch+"_final_quaternion_wxyz"]),
                               row[branch+"_final_quaternion_wxyz"])
            row[branch+"_final_attitude_difference_from_finest_rad"] = float(np.linalg.norm(quat_log(qe)))

    for ref_step in (.1, .05):
        rp = dict(p, reference_step_s=ref_step)
        rr = reference_for(nominal, nominal_inputs, first, rp)
        sim = simulate(c, rr, a, b, acquired_state(c, rr, a))
        summary["reference_step_convergence"].append(dict(reference_step_s=ref_step, **sim["summary"]))

    print("departure sampling convergence", flush=True)
    for stride in (20., 10.):
        req = deepcopy(nominal)
        req["parameters"]["transition_sample_step_s"] = stride
        result, diagnostics, _ = analyze(req, nominal_inputs)
        summary["departure_step_convergence"][str(stride)] = dict(outputs=result["maneuver_estimates"],
                                                                  transitions=diagnostics["transitions"])

    print("configured initial acquisition (uncharged)", flush=True)
    initial_end = min(float(p.get("initial_acquisition_max_s", 120.)), float(ref.t[-1]))
    initial_start = float(ref.t[0])
    sim = simulate(c, ref, initial_start, initial_end, initial_state(c))
    summary["initial_acquisition"] = dict(sim["summary"], initial_quaternion_wxyz=c.q0,
        initial_body_rate_rad_s=c.w0, initial_wheel_momentum_nms=c.h0,
        settled_duration_including_hold_s=settling_time(sim["trace"], p),
        charged_to_shared_maneuver_energy=False,
        statement="First-target acquisition is not expressible completely by contract1.1.0; excluded from shared pair costs")
    write_trace(traces_dir/"configured_initial_acquisition.csv", sim["trace"])
    plot_trace(plots_dir/"configured_initial_acquisition.png", sim["trace"],
               "Configured initial acquisition: uncharged local diagnostic", c,
               p.get("pointing_tolerance_rad", .001))

    summary["artifact_counts"] = dict(csv_traces=len(list(traces_dir.glob("*.csv"))),
                                      png_plots=len(list(plots_dir.glob("*.png"))))
    write_json(output_dir/"summary.json", summary)
    print(json.dumps(dict(output=str(output_dir), cases=list(summary["cases"]),
                          artifacts=summary["artifact_counts"])), flush=True)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        default=ROOT/"outputs"/("validation_"+datetime.now().strftime("%Y%m%d_%H%M%S")))
    args = parser.parse_args()
    run(args.output.resolve())
