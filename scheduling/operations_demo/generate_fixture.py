"""Create synthetic seven-stage messages plus actual local scheduling CLI outputs.

No methane model, RF link, field action or repair is executed by this generator.
It makes separate, explicitly marked analysis fixture files with actual hashes.
"""
import argparse
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import write_artifact, write_json
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json, read_artifact
from operations_demo.core import utc, require


def ref(path, base):
    return {"path": str(Path(path).resolve().relative_to(Path(base).resolve())), "sha256": file_hash(path)}


def analysis_fixture(folder, schedule_path, observation_id, scene_id, mission, run_id, assessment):
    """Explicit synthetic analysis bound to an existing computed schedule row."""
    folder = Path(folder).resolve()
    require(folder.is_relative_to(ROOT) and not folder.exists(), "OUTPUT_EXISTS", "Use a new analysis fixture folder inside scheduling")
    rows = read_artifact(schedule_path, "observation_schedule")
    matches = [row for row in rows if row["observation_id"] == observation_id]
    require(len(matches) == 1, "OBSERVATION_ID_MISMATCH", "The chosen observation must already exist in the computed schedule")
    observation = matches[0]
    require(assessment in {"positive", "negative"}, "FIXTURE_ASSESSMENT", "Use an explicit synthetic assessment")
    folder.mkdir(parents=True)
    metadata = dict(scene_id=scene_id, facility_id=observation["facility_id"], observation_id=observation_id,
        rows=1, columns=1, pixel_size_m=25, crs="EPSG:32652", origin_x_m=300000, origin_y_m=4000000,
        source_kind="synthetic", description="Synthetic analysis message bound to a newly computed candidate; no methane model or sensor executed.",
        grid_layout="north_up_square", origin_reference="upper_left_pixel_outer_corner", row_direction="south", column_direction="east")
    detection = {"scene_id": scene_id, "candidate_count": int(assessment == "positive"),
        "metrics": {"precision": None, "recall": None, "f1": None, "iou": None},
        "note": "Synthetic causal operations fixture; not observed methane or repair effectiveness."}
    write_artifact(folder / "grid_metadata.json", "grid_metadata", metadata)
    write_artifact(folder / "detection_summary.json", "detection_summary", detection)
    source = {"schema_version": "1.1.0", "module": "methane", "operation": "detect", "mode": "fixture", "run_id": run_id,
        "mission_sha256": canonical_hash(mission), "contract_sha256": contract_hash(),
        "scope": "Synthetic supporting analysis record; not an actual methane CLI result.",
        "inputs": [{"artifact_type": "observation_schedule", "path": os.path.relpath(schedule_path, folder),
                    "sha256": file_hash(schedule_path), "source_kind": "synthetic"}],
        "artifacts": {role: ref(folder / f"{role}.json", folder) for role in ("grid_metadata", "detection_summary")}}
    write_json(folder / "synthetic_source_result.json", source)
    files = {"observation_schedule": Path(schedule_path), "grid_metadata": folder / "grid_metadata.json",
             "detection_summary": folder / "detection_summary.json", "source_result": folder / "synthetic_source_result.json"}
    bindings = {role: {"path": os.path.relpath(path, folder), "sha256": file_hash(path),
        "source_info": {"source_kind": "synthetic", "description": "Synthetic fixture only; a computed schedule is not proof of execution.",
                        "run_id": run_id, "mission_sha256": canonical_hash(mission)}} for role, path in files.items()}
    observed = (utc(mission["epoch_utc"]) + timedelta(seconds=(observation["start_s"]+observation["end_s"])/2)).isoformat().replace("+00:00", "Z")
    document = {"schema_version": "1.0", "facility_id": observation["facility_id"], "observation_id": observation_id,
        "scene_id": scene_id, "observed_at_utc": observed, "assessment": assessment,
        "reason_codes": ["SYNTHETIC_CAUSAL_PRESENTATION_FIXTURE"],
        "quality": {"cloud_fraction": 0.1, "valid_pixel_fraction": 1, "analysis_valid": True, "quality_passed": True},
        "evidence_refs": bindings}
    path = folder / "methane_observation_evidence.json"
    write_json(path, document)
    return path


def generate(destination):
    destination = Path(destination).resolve()
    require(destination.is_relative_to(ROOT) and destination != ROOT, "OUTPUT_OUTSIDE_MODULE", "Fixture files must stay in scheduling")
    require(not destination.exists() or not any(destination.iterdir()), "OUTPUT_EXISTS", "Choose new/empty fixture folder")
    destination.mkdir(parents=True, exist_ok=True)
    mission = deepcopy(load_json(ROOT / "examples/request.json")["mission"])
    mission.update(mission_id="operations-synthetic-seven-stage-v1", duration_s=1800,
                   facilities=[dict(facility_id="operations-synthetic-facility", name="Synthetic presentation facility; not a real target",
                                    latitude_deg=36, longitude_deg=127, altitude_m=0)])
    mission["satellites"] = mission["satellites"][:1]
    mission["assumptions"] = {"operations_fixture": "Entire geometry/resources/analysis/messages are synthetic; only scheduling CLI calculation is actual local execution."}
    run_id = "operations-synthetic-v1"
    request = {"schema_version": "1.1.0", "run_id": run_id, "module": "scheduling", "operation": "plan",
               "mission": mission, "parameters": {"algorithm": "transition_aware", "requested_duration_s": 60,
               "observation_mode": "inspection", "observation_extra_power_w": 60,
               "facility_priorities": {"operations-synthetic-facility": {"base_priority": 1, "risk_score": 0,
                                         "last_observed_s": 0, "repair_confirmation": False}},
               "priority_weights": {"base": 1, "risk": 1, "age": 0, "repair": 5},
               "configuration_status": "Synthetic presentation assumptions; not flight hardware."}, "inputs": {}}
    windows = [dict(window_id=f"ops-{name}", satellite_id="sat-A", facility_id="operations-synthetic-facility",
                    start_s=start, end_s=start+80, off_nadir_max_deg=20, sun_elevation_min_deg=45, cloud_fraction=0.1)
               for name, start in (("initial", 100), ("negative", 600), ("positive", 1000), ("monitor", 1300))]
    datasets = {"observation_windows": windows,
                "tracking_capability": [dict(window_id=w["window_id"], max_tracking_s=60, pointing_error_rad=0.001,
                    peak_rate_rad_s=0.01, peak_torque_nm=0.01, peak_momentum_nms=0.03) for w in windows],
                "maneuver_estimates": [dict(transition_id=f"{a['window_id']}--{b['window_id']}", satellite_id="sat-A",
                    from_window_id=a["window_id"], to_window_id=b["window_id"], reference_time_s=0,
                    duration_s=20, energy_wh=0.1, peak_torque_nm=0.01, peak_momentum_nms=0.03)
                    for a in windows for b in windows if a != b],
                "energy_budget": [dict(satellite_id="sat-A", time_s=t, generation_w=80, baseline_load_w=25,
                    soc_fraction=0.8, usable_energy_wh=10) for t in (0, 400, 800, 1200, 1800)]}
    for role, data in datasets.items():
        path = destination / f"{role}.csv"
        write_artifact(path, role, data)
        request["inputs"][role] = {**ref(path, destination), "artifact_type": role, "source_kind": "synthetic",
            "mission_sha256": canonical_hash(mission), "contract_sha256": contract_hash(), "source_run_id": run_id}
    schedule_request = destination / "scheduling_request.json"
    write_json(schedule_request, request)
    process = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "run.py"), "--mode", "model", "--input", str(schedule_request),
                              "--output", str(destination / "baseline_result")], capture_output=True, text=True, encoding="utf-8", timeout=120)
    require(process.returncode == 0, "FIXTURE_SCHEDULER_FAILED", process.stderr)
    baseline_schedule = destination / "baseline_result/observation_schedule.csv"
    rows = {row["window_id"]: row for row in read_artifact(baseline_schedule, "observation_schedule")}

    def timestamp(seconds):
        return (utc(mission["epoch_utc"]) + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")

    evidence_paths = {}
    for name, assessment in (("initial", "positive"), ("negative", "negative"), ("positive", "positive")):
        folder = destination / f"synthetic_analysis_{name}"
        folder.mkdir()
        observation = rows[f"ops-{name}"]
        scene_id = f"operations-synthetic-scene-{name}"
        metadata = dict(scene_id=scene_id, facility_id=observation["facility_id"], observation_id=observation["observation_id"],
            rows=1, columns=1, pixel_size_m=25, crs="EPSG:32652", origin_x_m=300000, origin_y_m=4000000,
            source_kind="synthetic", description="Hand-authored synthetic presentation analysis fixture; no methane model executed.",
            grid_layout="north_up_square", origin_reference="upper_left_pixel_outer_corner", row_direction="south", column_direction="east")
        summary = {"scene_id": scene_id, "candidate_count": int(assessment == "positive"),
                   "metrics": {"precision": None, "recall": None, "f1": None, "iou": None},
                   "note": "Synthetic operations fixture only; not sensor observation or methane-model computation."}
        write_artifact(folder / "grid_metadata.json", "grid_metadata", metadata)
        write_artifact(folder / "detection_summary.json", "detection_summary", summary)
        source = {"schema_version": "1.1.0", "module": "methane", "operation": "detect", "mode": "fixture", "run_id": run_id,
                  "mission_sha256": canonical_hash(mission), "contract_sha256": contract_hash(),
                  "scope": "Synthetic supporting record, not a common-runner methane execution result.",
                  "artifacts": {role: ref(folder / f"{role}.json", folder) for role in ("grid_metadata", "detection_summary")}}
        import os
        source["inputs"] = [{"artifact_type": "observation_schedule", "path": os.path.relpath(baseline_schedule, folder),
                             "sha256": file_hash(baseline_schedule), "source_kind": "synthetic"}]
        write_json(folder / "synthetic_source_result.json", source)
        files = {"observation_schedule": baseline_schedule, "grid_metadata": folder / "grid_metadata.json",
                 "detection_summary": folder / "detection_summary.json", "source_result": folder / "synthetic_source_result.json"}
        bindings = {}
        for role, path in files.items():
            # Relative paths may legitimately refer to the generator's own sibling fixture files.
            import os
            bindings[role] = {"path": os.path.relpath(path, folder), "sha256": file_hash(path),
                "source_info": {"source_kind": "synthetic", "description": "Synthetic presentation fixture; not flight evidence.",
                                "run_id": run_id, "mission_sha256": canonical_hash(mission)}}
        evidence = {"schema_version": "1.0", "facility_id": observation["facility_id"], "observation_id": observation["observation_id"],
                    "scene_id": scene_id, "observed_at_utc": timestamp(observation["start_s"]+30), "assessment": assessment,
                    "reason_codes": ["SYNTHETIC_PRESENTATION_FIXTURE"], "quality": {"cloud_fraction": 0.1,
                    "valid_pixel_fraction": 1, "analysis_valid": True, "quality_passed": True}, "evidence_refs": bindings}
        path = folder / "methane_observation_evidence.json"
        write_json(path, evidence)
        evidence_paths[name] = path

    def event(event_id, kind, occurred, received, **extra):
        return dict(event_id=event_id, facility_id="operations-synthetic-facility", occurred_at_utc=timestamp(occurred),
            received_at_utc=timestamp(received), kind=kind, basis="Synthetic presentation message; no real RF/field/repair execution.", simulated=True, **extra)

    repair_report = dict(report_id="synthetic-repair-report-1", status="completed", source_type="mock_field_message",
                         description="Synthetic completed-repair report; effectiveness remains unverified.")
    events = [event("stage1-request", "observation_requested", 20, 21),
              event("stage2-analysis", "satellite_analysis_completed", 170, 171, evidence=ref(evidence_paths["initial"], destination)),
              event("stage3-ground", "ground_message_received", 180, 181),
              event("stage4-field", "field_action_reported", 200, 201),
              event("stage5-repair", "repair_reported", 250, 251, repair_report=repair_report),
              event("stage6-uplink", "repair_result_received", 300, 320, repair_report=repair_report),
              event("stage7-followup", "methane_observation_received", 670, 680, evidence=ref(evidence_paths["negative"], destination))]
    write_json(destination / "events.json", events)
    recurrence = event("stage8-recurrence-candidate", "methane_observation_received", 1070, 1080,
                       evidence=ref(evidence_paths["positive"], destination))
    write_json(destination / "recurrence_events.json", [recurrence])
    ops = {"schema_version": "1.0", "run_id": run_id, "case_id": "synthetic-seven-stage", "as_of_utc": timestamp(1100),
           "scheduling_request": ref(schedule_request, destination), "baseline_schedule": ref(baseline_schedule, destination),
           "baseline_result": ref(destination / "baseline_result/result.json", destination), "events": ref(destination / "events.json", destination),
           "recurrence_policy": {"declared_at_utc": timestamp(0), "minimum_delay_s": 300,
                                 "minimum_valid_negative_observations": 1, "delay_reference": "latest_valid_negative"},
           "quality_policy": {"maximum_cloud_fraction": 0.5, "minimum_valid_pixel_fraction": 0.8},
           "priority_policy": {"base_priority": 2, "risk_score": 0, "repair_confirmation": True,
               "priority_weights": {"base": 1, "risk": 1, "age": 0, "repair": 5},
               "basis": "Synthetic policy assumes priority boost after received completed-repair report; no measured facility risk.", "simulated": True}}
    write_json(destination / "ops_request.json", ops)
    write_json(destination / "fixture_manifest.json", {"schema_version": "1.0", "simulated": True,
        "scope": "Seven-stage synthetic communication/field/repair/analysis messages with actual local scheduling CLI calculation; not actual integration.",
        "operations_request": ref(destination / "ops_request.json", destination), "recurrence_events": ref(destination / "recurrence_events.json", destination)})
    return destination / "ops_request.json"


def generate_causal_demo(destination):
    """Run repair -> fresh candidate -> bound analysis -> next monitoring loop.

    Only scheduling/operations CLIs execute. Analysis, RF, field and repair are
    explicitly synthetic. Every stage retains its original source lineage.
    """
    destination = Path(destination).resolve()
    require(destination.is_relative_to(ROOT) and destination != ROOT and not destination.exists(),
            "OUTPUT_EXISTS", "Use a new causal-demo folder inside scheduling")
    destination.mkdir(parents=True)
    initial_request = generate(destination / "initial_fixture")
    initial = initial_request.parent
    template = load_json(initial_request)
    mission = load_json(initial / "scheduling_request.json")["mission"]
    events = load_json(initial / "events.json")[:6]
    for event in events:
        if "evidence" in event:
            event["evidence"]["path"] = str((initial / event["evidence"]["path"]).resolve())
    logs = []

    def absolute_reference(path):
        return {"path": str(Path(path).resolve()), "sha256": file_hash(path)}

    def timestamp(seconds):
        return (utc(mission["epoch_utc"]) + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")

    def run_stage(name, stage_events, as_of, scheduling_request, baseline_result, history=None):
        stage_request = deepcopy(template)
        stage_request["as_of_utc"] = timestamp(as_of)
        stage_request["scheduling_request"] = absolute_reference(scheduling_request)
        stage_request["baseline_result"] = absolute_reference(baseline_result)
        manifest = load_json(baseline_result)
        baseline = Path(baseline_result).parent / manifest["artifacts"]["observation_schedule"]["path"]
        stage_request["baseline_schedule"] = absolute_reference(baseline)
        event_path = destination / f"{name}_events.json"
        write_json(event_path, stage_events)
        stage_request["events"] = absolute_reference(event_path)
        if history is not None:
            stage_request["history"] = absolute_reference(history)
        path = destination / f"{name}_request.json"
        write_json(path, stage_request)
        output = destination / name
        command = [sys.executable, "-B", "-X", "utf8", str(ROOT / "operations_demo/run.py"),
                   "--input", str(path), "--output", str(output)]
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=120)
        logs.append({"command": command, "returncode": process.returncode,
                     "stdout": process.stdout, "stderr": process.stderr})
        require(process.returncode == 0, "CAUSAL_OPERATIONS_FAILED", process.stderr)
        state = load_json(output / "facility_states.json")
        return output, state

    first, first_state = run_stage("stage1_repair_received", events, 320,
        initial / "scheduling_request.json", initial / "baseline_result/result.json")
    first_plan = first_state["planning"]
    first_rows = read_artifact(first_plan["schedule_path"], "observation_schedule")
    negative_row = next(row for row in first_rows if row["window_id"] == "ops-negative")
    negative_evidence = analysis_fixture(destination / "negative_analysis", first_plan["schedule_path"],
        negative_row["observation_id"], "causal-synthetic-negative", mission, template["run_id"], "negative")
    negative_event = dict(event_id="causal-followup-negative", facility_id=negative_row["facility_id"],
        occurred_at_utc=timestamp(670), received_at_utc=timestamp(680), kind="methane_observation_received",
        basis="Synthetic analysis of an observation selected by the post-repair scheduling CLI; no physical observation.",
        simulated=True, evidence=absolute_reference(negative_evidence))
    second, second_state = run_stage("stage2_followup_negative", [negative_event], 680,
        first_plan["request_path"], first_plan["result_path"], first / "event_history.json")
    second_plan = second_state["planning"]
    second_rows = read_artifact(second_plan["schedule_path"], "observation_schedule")
    positive_row = next(row for row in second_rows if row["window_id"] == "ops-positive")
    positive_evidence = analysis_fixture(destination / "positive_analysis", second_plan["schedule_path"],
        positive_row["observation_id"], "causal-synthetic-later-positive", mission, template["run_id"], "positive")
    positive_event = dict(event_id="causal-later-positive", facility_id=positive_row["facility_id"],
        occurred_at_utc=timestamp(1070), received_at_utc=timestamp(1080), kind="methane_observation_received",
        basis="Synthetic later analysis; policy suspicion only, not confirmed recurrence.",
        simulated=True, evidence=absolute_reference(positive_evidence))
    third, third_state = run_stage("stage3_recurrence_monitor", [positive_event], 1080,
        second_plan["request_path"], second_plan["result_path"], second / "event_history.json")
    facility = "operations-synthetic-facility"
    statuses = [state["facilities"][facility]["status"] for state in (first_state, second_state, third_state)]
    require(statuses == ["awaiting_reobservation", "post_repair_non_detection", "suspected_recurrence"],
            "CAUSAL_STATE_MISMATCH", f"Unexpected causal fixture states: {statuses}")
    write_json(destination / "commands.json", logs)
    summary = {"validation_schema_version": "1.0", "module": "operations_demo", "run_id": template["run_id"],
        "case_id": "synthetic-causal-repair-followup", "status": "passed",
        "tool_versions": {"python": sys.version.split()[0], "runtime": "standard library"},
        "input_hashes": {"initial_operations_request": file_hash(initial_request), "mission": canonical_hash(mission), "contract": contract_hash()},
        "criteria": {"repair_before_new_schedule": True, "negative_bound_to_new_post_repair_schedule": True,
                     "later_positive_bound_to_next_computed_schedule": True, "historical_schedule_registry_replayed": True},
        "metrics": {"fixture_loop_status": "passed", "actual_integration_status": "not_run", "operations_cli_calls": 3,
                    "states": statuses, "physical_successful_observation_count": None,
                    "registered_schedule_counts": [len(load_json(path / "event_history.json")["schedule_registry"]) for path in (first, second, third)]},
        "artifacts": {name: ref(path / "validation_summary.json", destination) for name, path in
                      (("repair", first), ("negative", second), ("monitoring", third))},
        "limitations": ["Synthetic analysis, communication, field action and repair messages only; no methane CLI, RF or physical repair executed.",
                        "Each followup is bound to a newly computed schedule; a candidate is not proof of spacecraft execution.",
                        "Fresh numerical ADCS/power validation, actual SOC and continuous execution state remain pending."]}
    write_json(destination / "validation_summary.json", summary)
    return destination / "validation_summary.json"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--causal", action="store_true", help="Execute three operations CLI stages with newly scheduled followups")
    arguments = parser.parse_args()
    print((generate_causal_demo if arguments.causal else generate)(arguments.output))
