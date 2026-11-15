"""Fresh nominal joint3 native15 sources for annual observation qualification.

Existing coast30 sources and failed qualifications are immutable. This produces
three actual new365-day runs after the explicitly allocated XZ resource gate.
The frozen observer, not this producer, decides representation qualification.
"""
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor, as_completed
import argparse
import json
import os
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import constellation_gmat as g
from constellation_coast import compress_native


def frozen_save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if g.canonical(json.loads(path.read_text())) != g.canonical(value):
            raise ValueError("Preserve different existing prepared artifact: " + str(path))
    else:
        g.save_json(path, value)


def source_inputs(root, cid):
    base = root / "stage3" / cid
    dp, cp = base / "DESIGN.json", base / "COAST_PLAN.json"
    design, plan = json.loads(dp.read_text()), json.loads(cp.read_text())
    request_path = root / "requests" / (cid + ".json")
    if g.sha256(request_path) != design["source_request_sha256"]:
        raise ValueError("Frozen source request changed")
    selected = json.loads(request_path.read_text())["mission"]
    mission, states = deepcopy(design["mission"]), deepcopy(design["initial_states"])
    if mission["epoch_utc"] != "2025-01-01T00:00:00Z" or mission["epoch_utc"] != selected["epoch_utc"]:
        raise ValueError("Fresh sources must preserve the actual frozen Jan1 epoch")
    if g.canonical(mission["satellites"]) != g.canonical(selected["satellites"]):
        raise ValueError("Frozen satellite elements or masses differ")
    if len(states) != 3 or {s["satellite_id"] for s in mission["satellites"]} != set(states):
        raise ValueError("Exactly three identified initial states are required")
    if any(s["mass_kg"] != 50 for s in mission["satellites"]):
        raise ValueError("All actual force masses must remain50kg")
    jobs = [j for j in plan["jobs"] if j["area_m2"] == .25 and j["flux_sfu"] == 150]
    if len(jobs) != 3:
        raise ValueError("Missing nominal coast source triplet")
    upstream, force = [], None
    for job in jobs:
        folder = Path(job["folder"])
        marker = folder.parent / "COAST_COMPLETED.json"
        coast = json.loads(marker.read_text())
        casep, qp, cfgp = folder / "CASE_COMPLETED.json", folder / "request.json", folder / "configuration.json"
        case, q, cfg = json.loads(casep.read_text()), json.loads(qp.read_text()), json.loads(cfgp.read_text())
        execution_path = folder / "execution.json"
        execution = json.loads(execution_path.read_text())
        sid = job["satellite_id"]
        if coast["status"] != "passed" or case["status"] != "passed" or execution["exit_code"] != 0:
            raise ValueError("Actual upstream source did not complete")
        if coast["run_id"] != case["run_id"] or case["run_id"] != q["run_id"] or cfg["run_id"] != case["run_id"]:
            raise ValueError("Actual upstream run identity mismatch")
        if g.sha256(qp) != case["request_sha256"] or g.sha256(cfgp) != case["configuration_sha256"]:
            raise ValueError("Actual upstream input/configuration SHA mismatch")
        if q["initial_states"] != {sid: states[sid]} or q["mission"]["epoch_utc"] != mission["epoch_utc"]:
            raise ValueError("Upstream initial state/epoch differs from the frozen fresh initial state")
        if cfg["report_frame"] != "EarthGCRS" or cfg["report_units"] != "km,km/s":
            raise ValueError("Upstream coordinate or unit mismatch")
        if cfg["accuracy"] != 1e-12 or cfg["integrator"] != "RungeKutta89":
            raise ValueError("Upstream numerical method differs")
        if force is None:
            force = cfg["force_model"]
        if cfg["force_model"] != force:
            raise ValueError("Upstream force triplet differs")
        upstream.append({"satellite_id": sid, "actual_run_id": case["run_id"], "actual_case_id": case["case_id"],
                         "case_completed_path": casep.relative_to(root).as_posix(), "case_completed_sha256": g.sha256(casep),
                         "coast_completed_path": marker.relative_to(root).as_posix(), "coast_completed_sha256": g.sha256(marker),
                         "request_path": qp.relative_to(root).as_posix(), "request_sha256": g.sha256(qp),
                         "configuration_sha256": g.sha256(cfgp), "actual_exit_code": 0})
    if len({row["actual_run_id"] for row in upstream}) != 3:
        raise ValueError("Three actual upstream single-satellite sources are required")
    if force["mass_kg"] != 50 or force["drag_area_m2"] != .25 or force["f107"] != 150 or force["f107a"] != 150:
        raise ValueError("Nominal physical conditions differ")
    mission["duration_s"] = 365 * g.DAY
    return {"candidate_id": cid, "source_class": design["class"], "mission": mission, "initial_states": states,
            "expected_force_model": force, "upstream_initial_source_runs": upstream,
            "design_path": dp.relative_to(root).as_posix(), "design_sha256": g.sha256(dp),
            "source_request_path": request_path.relative_to(root).as_posix(), "source_request_sha256": g.sha256(request_path)}


def prepare(root):
    root = g.verify_gates(root)
    selection = root / "control/FINALISTS_FROZEN_2025.json"
    chosen = json.loads(selection.read_text())["selected"]
    if len(chosen) != 3:
        raise ValueError("This request authorizes exactly three frozen finalist nominal sources")
    method_path = root / "control/NATIVE_ACCESS_INTERPOLATION_METHOD.json"
    method = json.loads(method_path.read_text())
    criteria = method["numerical_criteria"]
    if criteria["maximum_position_error_m"] != 1 or criteria["maximum_velocity_error_m_s"] != .001:
        raise ValueError("Observer representation criteria changed")
    directory = root / "stage3/finalist_nominal15_native"
    directory.mkdir(parents=True, exist_ok=True)
    fixed = {"status": "fixed_before_new_actual_comparisons", "purpose": "Annual observer source representation, not global365day convergence certification.",
             "max_step_s": 15.0, "initial_step_s": 15.0, "accuracy": 1e-12, "duration_s": 365*g.DAY,
             "area_m2": .25, "f107": 150, "f107a": 150, "mass_kg": 50, "mode": "continuous joint3 native; no forced daily restarts",
             "qualification_method_path": method_path.relative_to(root).as_posix(), "qualification_method_sha256": g.sha256(method_path),
             "qualification_criteria": criteria, "source_selection_sha256": g.sha256(selection),
             "on_failure": "Preserve failed frozen gate; notifyroot. No automatic criterion/clean-spacing change or smaller-step propagation.",
             "old_coast30": "All old actual sources and failed qualifications remain unchanged, referenced as upstream initial conditions only.",
             "resource_gate": "Actual XZV2 statuspassed/exit0 and processgone, or explicitfailed processgone, before threeworkers start.",
             "source_sha256": g.sha256(__file__)}
    frozen_save(directory / "CRITERIA.json", fixed)
    jobs = [source_inputs(root, row["case_id"]) for row in chosen]
    for job in jobs:
        job["root"] = str(root)
        job["output"] = str(directory / job["candidate_id"] / "attempt_001")
        frozen_save(directory / job["candidate_id"] / "PREPARED_SOURCE.json", job)
    plan = {"status": "prepared", "criteria_sha256": g.sha256(directory/"CRITERIA.json"), "source_sha256": g.sha256(__file__), "jobs": jobs}
    frozen_save(directory / "PLAN.json", plan)
    return root, directory, plan


def _identity(pid):
    try:
        words = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        return {"state": words[0], "start_tick": words[19]}
    except FileNotFoundError:
        return None


def wait_for_resource(root):
    marker = root / "control/SEARCH_XZ_COMPACTION_EXECUTION_V2.json"
    while True:
        record = json.loads(marker.read_text()) if marker.exists() else {}
        identity = _identity(record.get("pid", -1))
        active = identity is not None and identity["state"] != "Z" and identity["start_tick"] == str(record.get("linux_start_tick"))
        if record.get("status") in ["passed", "failed"] and not active:
            if record["status"] == "passed" and record.get("exit_code") != 0:
                raise ValueError("Successful XZ marker lacks actual exit0")
            guard = {"status": "allocated_resource_released", "marker_path": marker.relative_to(root).as_posix(), "marker_sha256": g.sha256(marker),
                     "actual_marker_status": record["status"], "actual_exit_code": record.get("exit_code"), "recorded_pid": record.get("pid"),
                     "recorded_start_tick": record.get("linux_start_tick"), "current_identity": identity, "original_process_active": active,
                     "scope": "Root explicitresourcecondition only; no claim about XZ scientific qualification."}
            return guard
        time.sleep(30)


def _job(job):
    root = Path(job["root"])
    g.configure_environment(root)
    folder = Path(job["output"])
    marker = folder.parent / "REFINEMENT_CASE_COMPLETED.json"
    if folder.exists() or marker.exists():
        raise FileExistsError("Fresh actual source output required; no automatic rerun or relabeling")
    before = {name: g.sha256(Path(__file__).with_name(name)) for name in
              ["constellation_gmat.py", "constellation_coast.py", "proposal_gmat_forces.py", Path(__file__).name]}
    if g.sha256(root/job["design_path"]) != job["design_sha256"] or g.sha256(root/job["source_request_path"]) != job["source_request_sha256"]:
        raise ValueError("Prepared frozen design changed")
    parent = {"scope": "Fresh Jan1initial-state branch for observer representation only; not a terminal-state continuation or global convergence pass.",
              "source_design_path": str(root/job["design_path"]), "source_design_sha256": job["design_sha256"],
              "source_frozen_request_sha256": job["source_request_sha256"], "upstream_initial_source_runs": job["upstream_initial_source_runs"]}
    meta, reports, _, completion = g.run_case(root, deepcopy(job["mission"]), deepcopy(job["initial_states"]), folder,
                                             max_step_s=15, accuracy=1e-12, area_m2=.25, flux_sfu=150,
                                             output_mode="native", stop_mode="duration", timeout_s=28800, parent=parent)
    if meta["force_model"] != job["expected_force_model"]:
        raise ValueError("Actual new force model differs from the upstream nominal force")
    if before != {name: g.sha256(Path(__file__).with_name(name)) for name in before}:
        raise ValueError("Implementation changed during actual execution")
    compression = compress_native(root, meta, completion)
    envelope = {"status": "passed", "run_id": completion["run_id"], "case_id": completion["case_id"], "mission": job["mission"],
                "architecture": job["candidate_id"], "candidate_id": job["candidate_id"], "source_class": job["source_class"],
                "altitude_nominal_m": job["mission"]["satellites"][0]["altitude_m"], "max_step_s": 15,
                "configuration_path": "attempt_001/configuration.json", "execution_path": "attempt_001/execution.json",
                "raw_compression": compression, "source_hashes": before,
                "initial_state_source": {"source_request_path": job["source_request_path"], "source_request_sha256": job["source_request_sha256"],
                                         "source_epoch_utc": job["mission"]["epoch_utc"], "source_state_offset_s": 0.0, "offset_s": 0.0,
                                         "source_design_path": job["design_path"], "source_design_sha256": job["design_sha256"],
                                         "scope": "Identical frozen Jan1Cartesian initialstates; full mission/input hashes are not claimed identical."},
                "actual_external_parent_runs": 1, "satellite_ids": list(job["initial_states"]),
                "upstream_initial_source_runs": job["upstream_initial_source_runs"],
                "representation_status": "not_run", "annual_access_status": "not_run", "artifacts": [],
                "scope": "Actual new joint3run execution/native parsing only. Frozen two-gate observer qualification is separate; never a global1m convergence certification."}
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            envelope["artifacts"].append({"path": p.relative_to(folder.parent).as_posix(), "sha256": g.sha256(p)})
    g.save_json(marker, envelope)
    return {"candidate_id": job["candidate_id"], "area_m2": .25, "flux_sfu": 150, "run_id": completion["run_id"],
            "force_completed_path": marker.relative_to(root).as_posix(), "force_completed_sha256": g.sha256(marker), "status": "passed"}


def run(root, prepare_only=False):
    root, directory, plan = prepare(root)
    if prepare_only:
        return {"status": "prepared", "jobs": len(plan["jobs"])}
    guard = wait_for_resource(root)
    frozen_save(directory/"RESOURCE_GATE.json", guard)
    records = []
    with ProcessPoolExecutor(max_workers=3) as pool:
        pending = {pool.submit(_job, job): job for job in plan["jobs"]}
        for future in as_completed(pending):
            try:
                item = future.result()
            except Exception as error:
                item = {"status": "failed", "candidate_id": pending[future]["candidate_id"], "error": str(error)}
            records.append(item)
            g.save_json(directory/"PROGRESS.json", {"completed": len(records), "total": 3, "cases": records})
    manifest = {"status": "passed" if all(row["status"] == "passed" for row in records) else "failed",
                "actual_new_GMAT_runs": sum(row["status"] == "passed" for row in records), "cases": records,
                "criteria_path": (directory/"CRITERIA.json").relative_to(root).as_posix(), "criteria_sha256": plan["criteria_sha256"],
                "scope": "Fresh actual nominal source execution; frozen representation/annual qualification remains separate."}
    frozen_save(root/"control/FINALIST_NOMINAL15_FORCE_MANIFEST.json", manifest)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    result = run(args.root, args.prepare_only)
    print(json.dumps(result), flush=True)
    raise SystemExit(0 if result["status"] in ["prepared", "passed"] else 1)
