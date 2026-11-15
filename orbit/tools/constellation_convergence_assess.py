"""Read-only assessment of the preregistered GMAT max-step sequence.

The production producer records comparisons against the original 15-second
branch. This additional assessor also compares the final adjacent 7.5/3.75
branches. It never changes an initial state, epoch, criterion or native sample.
"""
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import constellation_gmat as g
from constellation_native_interpolation import NativeHermite5


def compare_samples(coarse, fine, coarse_step, fine_step):
    if not coarse_step > fine_step > 0:
        raise ValueError("Step order must be strictly coarser to finer")
    if set(coarse) != set(fine):
        raise ValueError("Satellite identifiers differ")
    satellites = {}
    for sid, (ct, cy) in coarse.items():
        ft, fy = fine[sid]
        if not np.array_equal(cy[0], fy[0]) or ct[0] != ft[0]:
            raise ValueError("Actual initial Cartesian states or epochs differ")
        curve = NativeHermite5(ft, fy)
        indices = np.flatnonzero((ct >= curve.t[0]) & (ct <= curve.t[-1]))
        if not len(indices):
            raise ValueError("No common actual time range")
        pmax = vmax = 0.0
        for start in range(0, len(indices), 50000):
            chosen = indices[start:start + 50000]
            delta = curve.state(ct[chosen]) - cy[chosen]
            pmax = max(pmax, float(np.linalg.norm(delta[:, :3], axis=1).max()))
            vmax = max(vmax, float(np.linalg.norm(delta[:, 3:], axis=1).max()))
        speed = float(max(np.linalg.norm(cy[:, 3:], axis=1).max(),
                          np.linalg.norm(fy[:, 3:], axis=1).max()))
        endpoints = {}
        for label, index in [("first", 0), ("last", -1)]:
            dt = float(ct[index] - ft[index])
            endpoints[label] = {
                "actual_elapsed_difference_s": dt,
                "raw_actual_position_difference_m": float(np.linalg.norm(cy[index, :3] - fy[index, :3])),
                "raw_actual_velocity_difference_m_s": float(np.linalg.norm(cy[index, 3:] - fy[index, 3:])),
                "position_clock_uncertainty_upper_bound_m": speed * abs(dt),
                "velocity_clock_uncertainty_upper_bound_m_s": 20.0 * abs(dt),
                "uncertainty_applied_to_error": False,
            }
        satellites[sid] = {
            "actual_coarser_samples_compared": len(indices),
            "coarser_step_s": coarse_step,
            "finer_step_s": fine_step,
            "position_max_m": pmax,
            "velocity_max_m_s": vmax,
            "fixed_criteria_pass": pmax <= 1.0 and vmax <= 0.001,
            "actual_native_endpoints_no_interpolation": endpoints,
        }
    return {
        "status": "passed" if all(x["fixed_criteria_pass"] for x in satellites.values()) else "not_converged",
        "satellites": satellites,
        "criteria": {"position_max_m": 1.0, "velocity_max_m_s": 0.001},
        "method": "All coarser actual native nodes against frozen NativeHermite5 of finer native nodes; actual raw endpoints are also compared directly.",
        "no_phase_fit_epoch_shift_or_error_subtraction": True,
    }


def _load(root, envelope_path):
    envelope_path = Path(envelope_path)
    envelope = json.loads(envelope_path.read_text())
    if envelope["status"] != "passed":
        raise ValueError("Actual execution or native parsing did not pass")
    for artifact in envelope["artifacts"]:
        if g.sha256(envelope_path.parent / artifact["path"]) != artifact["sha256"]:
            raise ValueError("Actual source artifact changed")
    config_path = envelope_path.parent / envelope["configuration_path"]
    meta = json.loads(config_path.read_text())
    request_path = config_path.with_name("request.json")
    request = json.loads(request_path.read_text())
    reports, _ = g.parse_case(meta)
    return envelope, meta, request, reports


def assess(root):
    root = g.verify_gates(root)
    g.configure_environment(root)
    base = root / "stage3/original/continuous_convergence_nominal"
    criteria_path = base / "CRITERIA.json"
    criteria = json.loads(criteria_path.read_text())
    if criteria["maximum_position_error_m"] != 1.0 or criteria["maximum_velocity_error_m_s"] != 0.001:
        raise ValueError("Preregistered criteria changed")
    paths = {
        30.0: base / "step30/CONVERGENCE_CASE_COMPLETED.json",
        15.0: root / "stage3/original/annual_native_refinement_15s/A0.25_F150/REFINEMENT_CASE_COMPLETED.json",
        7.5: base / "step7p5/CONVERGENCE_CASE_COMPLETED.json",
        3.75: base / "step3p75/CONVERGENCE_CASE_COMPLETED.json",
    }
    if not all(path.exists() for path in paths.values()):
        raise ValueError("The complete preregistered actual sequence is not available")
    # Only the last adjacent comparison is recomputed. Earlier actual curves
    # remain precisely the producer's immutable comparison records.
    ce, cm, cr, coarse = _load(root, paths[7.5])
    fe, fm, fr, fine = _load(root, paths[3.75])
    if g.canonical(cr["mission"]) != g.canonical(fr["mission"]):
        raise ValueError("Missions differ")
    if g.canonical(cr["initial_states"]) != g.canonical(fr["initial_states"]):
        raise ValueError("Initial states differ")
    # Exact force/numerical configuration comparison, allowing only step and
    # per-run provenance/output locations to differ.
    for key in ["accuracy", "force_model", "integrator", "epoch_utc", "duration_s",
                "report_frame", "report_units", "output_mode", "stop_mode",
                "initial_states_gcrs_m_m_s", "impulses_gcrs_m_s"]:
        if key not in cm or key not in fm or g.canonical(cm[key]) != g.canonical(fm[key]):
            raise ValueError("Physical or numerical configuration differs: " + key)
    if [x["sha256"] for x in cm["supporting_files"]] != [x["sha256"] for x in fm["supporting_files"]]:
        raise ValueError("Physical supporting-file hashes differ")
    result = compare_samples(coarse, fine, 7.5, 3.75)
    result.update({
        "assessment_schema_version": "1.0",
        "scope": "Nominal 500km original design, fixed50kg fullforces, continuous joint3,365days; no assertion that a non-converged annual trajectory meets the fixed numerical criterion.",
        "criteria_path": criteria_path.relative_to(root).as_posix(),
        "criteria_sha256": g.sha256(criteria_path),
        "sources": [{"step_s": step, "path": path.relative_to(root).as_posix(), "sha256": g.sha256(path), "run_id": json.loads(path.read_text())["run_id"]} for step, path in paths.items()],
        "earlier_comparisons": {
            "30_to_15": json.loads(paths[30.0].read_text())["comparison_to_continuous15"],
            "15_to_7p5": ce["comparison_to_continuous15"],
        },
        "stop_rule": "Final3.75-second preregistered branch assessed; no further step or accuracy changes and no criterion inflation.",
        "source_hashes": {Path(__file__).name: g.sha256(Path(__file__)), "constellation_native_interpolation.py": g.sha256(Path(__file__).with_name("constellation_native_interpolation.py"))},
    })
    output = base / "FIXED_SEQUENCE_ASSESSMENT.json"
    if output.exists():
        raise FileExistsError("Preserve existing assessment")
    g.save_json(output, result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    args = parser.parse_args()
    record = assess(args.root)
    print(json.dumps({"status": record["status"], "satellites": record["satellites"]}), flush=True)
