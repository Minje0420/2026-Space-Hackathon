"""Validated message history and conservative repair-followup state transitions.

RF, field work and repair reports are messages, not verified physical actions.
Evidence validation checks identifiers/provenance/declared quality, not whether a
satellite flew or a repair succeeded. Existing science artifacts are read only.
"""
from copy import deepcopy
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs, write_json
from _interface.semantics import validate_relations
from _interface.validation import (canonical_hash, check_schema, contract_hash, file_hash,
                                   load_json, read_artifact, validate_artifact, validate_json)
from operations_demo.schema import EVENT, EVIDENCE, KINDS, REQUEST, SUMMARY


class OperationsError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def require(condition, code, message):
    if not condition:
        raise OperationsError(code, message)


def utc(value):
    require(isinstance(value, str) and value.endswith("Z"), "INVALID_UTC", "Use UTC timestamps ending in Z")
    try:
        result = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise OperationsError("INVALID_UTC", str(exc)) from exc
    require(result.utcoffset().total_seconds() == 0, "INVALID_UTC", "Timestamp must be UTC")
    return result


def referenced(reference, base):
    check_schema(reference, {"type": "object", "required": ["path", "sha256"]})
    path = (Path(base) / reference["path"]).resolve()
    require(path.is_file(), "MISSING_EVIDENCE_FILE", f"Missing referenced file: {path}")
    require(file_hash(path) == reference["sha256"], "REFERENCE_HASH_MISMATCH", f"File hash mismatch: {path}")
    return path


def register_schedule_result(reference, base, mission, run_id):
    """Register an immutable model schedule, including an earlier loop's result.

    A registry entry is lineage evidence for a candidate/demo schedule. It does
    not establish satellite execution or numerical power/attitude validation.
    """
    path = referenced(reference, base)
    result = load_json(path)
    validate_json(result, "result.schema.json")
    require(result["module"] == "scheduling" and result["operation"] == "plan"
            and result["mode"] == "model" and result["implementation_status"] == "implemented"
            and result["status"] == "completed" and result["validation"]["interface"] == "passed",
            "SCHEDULE_REGISTRY_RESULT", "Registered schedules need an implemented scheduling.plan result")
    require(result["run_id"] == run_id and result["mission_sha256"] == canonical_hash(mission)
            and result["contract_sha256"] == contract_hash(),
            "SCHEDULE_REGISTRY_LINEAGE", "Registered schedule run, mission or contract differs")
    require(result["parameters_sha256"] == canonical_hash(result["parameters"]),
            "SCHEDULE_REGISTRY_PARAMETERS", "Registered schedule parameters are not hash-bound")
    for original in result["inputs"]:
        referenced(original, path.parent)
    for original in result["artifacts"].values():
        artifact = referenced(original, path.parent)
        require(artifact.is_relative_to(path.parent) and original["source_kind"] == "derived",
                "SCHEDULE_REGISTRY_ARTIFACT", "Registered model artifacts must remain within their original result")
    declared = result["artifacts"].get("observation_schedule")
    require(declared is not None, "SCHEDULE_REGISTRY_ARTIFACT", "Registered result has no schedule")
    schedule_path = referenced(declared, path.parent)
    rows = read_artifact(schedule_path, "observation_schedule")
    validate_relations({"mission": mission}, {"observation_schedule": rows})
    return {"result": {"path": str(path), "sha256": file_hash(path)},
            "schedule": {"path": str(schedule_path), "sha256": file_hash(schedule_path)},
            "run_id": run_id, "mission_sha256": canonical_hash(mission),
            "contract_sha256": contract_hash(), "parameters_sha256": result["parameters_sha256"]}


def validate_analysis_source(source, simulated):
    """Accept completed producers or an explicitly limited fixture envelope.

    Legacy presentation fixtures never claim model execution and deliberately
    omit the common result's execution fields. If those fields are supplied,
    they must not contradict successful fixture preparation. Actual model
    results always need the complete, unchanged 1.1.0 result envelope.
    """
    require(isinstance(source, dict), "SOURCE_RESULT_INVALID", "Source result must be an object")
    if simulated and source.get("mode") == "fixture" and "scope" in source:
        text = {"type": "string", "minLength": 1}
        digest = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
        fixture_schema = {
            "type": "object",
            "required": ["schema_version", "module", "operation", "mode", "run_id",
                         "mission_sha256", "contract_sha256", "scope", "inputs", "artifacts"],
            "properties": {
                "schema_version": {"const": "1.1.0"}, "module": {"const": "methane"},
                "operation": {"const": "detect"}, "mode": {"const": "fixture"},
                "run_id": text, "mission_sha256": digest, "contract_sha256": digest, "scope": text,
                "inputs": {"type": "array", "items": {"type": "object", "required": [
                    "artifact_type", "path", "sha256", "source_kind"]}},
                "artifacts": {"type": "object", "required": ["grid_metadata", "detection_summary"]},
                "status": {"const": "completed"},
                "implementation_status": {"const": "scaffold"},
                "validation": {"type": "object", "required": ["interface", "science"],
                    "properties": {"interface": {"const": "passed"},
                                   "science": {"const": "not_assessed"}}, "additionalProperties": False},
            },
            "additionalProperties": False,
        }
        check_schema(source, fixture_schema)
        return
    validate_json(source, "result.schema.json")
    implemented_model = source["mode"] == "model" and source["implementation_status"] == "implemented"
    full_fixture = simulated and source["mode"] == "fixture" and source["implementation_status"] == "scaffold"
    require((implemented_model or full_fixture) and source["status"] == "completed"
            and source["validation"]["interface"] == "passed",
            "SOURCE_RESULT_NOT_COMPLETED", "Observation evidence needs a completed, implemented producer")
    require(source["parameters_sha256"] == canonical_hash(source["parameters"]),
            "SOURCE_RESULT_PARAMETERS", "Producer parameters do not match their digest")


def validate_evidence(event, event_base, mission, known_schedules, quality_policy, expected_run_id):
    """A failed proof becomes unknown/pending; it never creates an observation."""
    result = {"valid": False, "assessment": "unknown", "reason_codes": [], "provenance": {}}
    if "evidence" not in event:
        result["reason_codes"] = ["EVIDENCE_MISSING"]
        return result
    try:
        document_path = referenced(event["evidence"], event_base)
        document = load_json(document_path)
        check_schema(document, EVIDENCE)
        result["provenance"]["evidence_document"] = {"path": str(document_path), "sha256": file_hash(document_path)}
        require(document["facility_id"] == event["facility_id"], "FACILITY_ID_MISMATCH", "Evidence and event facilities differ")
        require(document["facility_id"] in {r["facility_id"] for r in mission["facilities"]},
                "UNKNOWN_FACILITY", "Evidence facility is not part of this mission")
        observed = utc(document["observed_at_utc"])
        require(observed <= utc(event["occurred_at_utc"]), "FUTURE_OBSERVATION", "Observation occurs after evidence event")
        seconds = (observed - utc(mission["epoch_utc"])).total_seconds()
        require(0 <= seconds <= mission["duration_s"], "OBSERVATION_TIME_OUTSIDE_MISSION", "Observation time is outside mission")
        refs, paths = document["evidence_refs"], {}
        for role, ref in refs.items():
            path = referenced(ref, document_path.parent)
            info = ref["source_info"]
            require(info["mission_sha256"] == canonical_hash(mission), "EVIDENCE_MISSION_MISMATCH", "Evidence source mission differs")
            require(info["run_id"] == expected_run_id, "EVIDENCE_RUN_MISMATCH", "Evidence source does not share the operations run lineage")
            require(event["simulated"] or info["source_kind"] not in {"fixture", "synthetic"},
                    "SYNTHETIC_ACTUAL_MIX", "A real event cannot establish a result using synthetic sources")
            paths[role] = path
            result["provenance"][role] = {"path": str(path), "sha256": file_hash(path), "source_info": info}
        schedule_hash = file_hash(paths["observation_schedule"])
        require(schedule_hash in known_schedules, "UNREGISTERED_OBSERVATION_SCHEDULE", "Evidence schedule is not a registered executed/demo schedule")
        rows = read_artifact(paths["observation_schedule"], "observation_schedule")
        matches = [row for row in rows if row["observation_id"] == document["observation_id"]]
        require(len(matches) == 1, "OBSERVATION_ID_MISMATCH", "Evidence does not match exactly one actual schedule row")
        observation = matches[0]
        require(observation["facility_id"] == document["facility_id"], "FACILITY_ID_MISMATCH", "Schedule facility differs")
        require(observation["start_s"] <= seconds < observation["end_s"], "OBSERVATION_TIME_MISMATCH", "Observation timestamp is outside its scheduled interval")
        metadata = load_json(paths["grid_metadata"])
        validate_artifact(metadata, "grid_metadata")
        require(event["simulated"] or metadata.get("source_kind") == "observed",
                "SYNTHETIC_ACTUAL_MIX", "Actual evidence needs observed underlying scene metadata")
        require(all(metadata[key] == document[key] for key in ("facility_id", "observation_id", "scene_id")),
                "SCENE_BINDING_MISMATCH", "Original scene metadata does not bind the same identifiers")
        summary = load_json(paths["detection_summary"])
        validate_artifact(summary, "detection_summary")
        require(summary["scene_id"] == document["scene_id"], "SCENE_BINDING_MISMATCH", "Detection summary scene differs")
        source = load_json(paths["source_result"])
        validate_analysis_source(source, event["simulated"])
        require(source.get("module") == "methane" and source.get("operation") == "detect"
                and source.get("run_id") == refs["source_result"]["source_info"]["run_id"],
                "SOURCE_RESULT_MISMATCH", "Source result is not the declared methane run")
        require(source.get("mission_sha256") == canonical_hash(mission), "SOURCE_RESULT_MISMATCH", "Source result mission differs")
        require(source.get("contract_sha256") == contract_hash(), "SOURCE_RESULT_MISMATCH", "Source result contract differs")
        require(event["simulated"] or source.get("mode") == "model", "SYNTHETIC_ACTUAL_MIX", "Actual evidence needs an actual model result")
        source_inputs = source.get("inputs", [])
        require(isinstance(source_inputs, list), "SOURCE_RESULT_MISMATCH", "Source inputs must retain their original provenance")
        require(event["simulated"] or all(ref.get("source_kind") not in {"fixture", "synthetic"} for ref in source_inputs),
                "SYNTHETIC_ACTUAL_MIX", "Underlying producer input provenance is synthetic")
        matching_schedule = [ref for ref in source_inputs if ref.get("artifact_type") == "observation_schedule"]
        require(len(matching_schedule) == 1 and matching_schedule[0].get("sha256") == schedule_hash,
                "SOURCE_SCHEDULE_MISMATCH", "Producer did not analyze this exact registered schedule")
        require(referenced(matching_schedule[0], paths["source_result"].parent) == paths["observation_schedule"],
                "SOURCE_SCHEDULE_MISMATCH", "Producer schedule path differs")
        for role in ("grid_metadata", "detection_summary"):
            original = source.get("artifacts", {}).get(role)
            if original is None:
                matches = [ref for ref in source_inputs if ref.get("artifact_type") == role]
                require(len(matches) == 1, "SOURCE_ARTIFACT_MISMATCH", "Source input binding is missing or ambiguous")
                original = matches[0]
            require(original.get("sha256") == refs[role]["sha256"], "SOURCE_ARTIFACT_MISMATCH", "Evidence hash is not in source result")
            require(referenced(original, paths["source_result"].parent) == paths[role],
                    "SOURCE_ARTIFACT_MISMATCH", "Evidence path differs from source result artifact")
        quality = document["quality"]
        require(all(quality[key] is not None for key in quality), "QUALITY_MISSING", "Quality evidence is incomplete")
        require(quality["analysis_valid"] and quality["quality_passed"], "POOR_QUALITY", "Analysis quality does not pass")
        require(quality["cloud_fraction"] <= quality_policy["maximum_cloud_fraction"], "CLOUD_LIMIT", "Evidence is cloudy")
        require(quality["valid_pixel_fraction"] >= quality_policy["minimum_valid_pixel_fraction"], "POOR_QUALITY", "Too few valid pixels")
        assessment = document["assessment"]
        require(assessment != "unknown", "ASSESSMENT_UNKNOWN", "Analysis assessment is unknown")
        require((summary["candidate_count"] > 0) == (assessment == "positive"),
                "ASSESSMENT_SOURCE_MISMATCH", "Assessment contradicts source detection count")
        result.update(valid=True, assessment=assessment, reason_codes=document["reason_codes"],
                      observation_id=document["observation_id"], scene_id=document["scene_id"],
                      observed_at_utc=document["observed_at_utc"], observed_s=seconds, observation_end_s=observation["end_s"],
                      scope="Synthetic presentation evidence" if event["simulated"] else "File/provenance and declared-quality validated evidence")
    except Exception as exc:
        result["reason_codes"] = [getattr(exc, "code", "EVIDENCE_INVALID")]
        result["detail"] = str(exc)
    return result


def fresh_state(facility_id):
    return {"facility_id": facility_id, "status": "monitoring", "repair_reported_at_utc": None,
            "repair_received_at_utc": None, "repair_event_id": None, "repair_report": None, "last_observed_at_utc": None,
            "last_observation_end_s": None, "last_received_at_utc": None,
            "last_applied_occurred_at_utc": None, "negative_observations": [], "observations": [],
            "pending_reasons": [], "statement": "No repair or methane outcome has been established."}


class EventProcessor:
    def __init__(self, request, mission, schedule_paths, schedule_records=()):
        self.request, self.mission = request, mission
        self.known_schedules = {file_hash(path): str(path) for path in schedule_paths}
        self.states = {r["facility_id"]: fresh_state(r["facility_id"]) for r in mission["facilities"]}
        self.entries, self.seen, self.head = [], {}, "0" * 64
        self.schedule_records = deepcopy(list(schedule_records))
        self.policy_hash = canonical_hash({key: request[key] for key in ("recurrence_policy", "quality_policy", "priority_policy")})

    def append(self, event, event_base):
        digest = canonical_hash({key: value for key, value in event.items() if key != "received_at_utc"}) if isinstance(event, dict) else canonical_hash(event)
        event_id = event.get("event_id") if isinstance(event, dict) else None
        require(event_id, "EVENT_ID_MISSING", "Every event needs an event_id")
        duplicate = event_id in self.seen
        if duplicate:
            require(self.seen[event_id] == digest, "EVENT_ID_CONFLICT", f"Changed content for existing event {event_id}")
        validation = {"valid": False, "reason_codes": []}
        disposition = "rejected"
        try:
            check_schema(event, EVENT)
            require(event["facility_id"] in self.states, "UNKNOWN_FACILITY", "Event facility is absent from mission")
            occurred, received = utc(event["occurred_at_utc"]), utc(event["received_at_utc"])
            epoch = utc(self.mission["epoch_utc"])
            require(occurred <= received <= utc(self.request["as_of_utc"]), "INVALID_EVENT_TIME", "Event is future-dated or precedes occurrence")
            require(utc(self.request["recurrence_policy"]["declared_at_utc"]) <= received,
                    "POLICY_NOT_PREDECLARED", "Policy was declared after event reception")
            require(0 <= (occurred - epoch).total_seconds() <= self.mission["duration_s"],
                    "EVENT_TIME_OUTSIDE_MISSION", "Event occurrence is outside mission")
            state = self.states[event["facility_id"]]
            watermark = state["last_applied_occurred_at_utc"]
            if duplicate:
                disposition = "duplicate_ignored"
                validation = {"valid": True, "reason_codes": ["DUPLICATE_DELIVERY_NO_REAPPLY"]}
            elif watermark and occurred < utc(watermark):
                disposition = "late_ignored"
                validation = {"valid": True, "reason_codes": ["LATE_EVENT_NO_ROLLBACK"]}
            else:
                validation = {"valid": True, "reason_codes": []}
                self.apply(event, state, event_base, validation)
                state["last_applied_occurred_at_utc"] = event["occurred_at_utc"]
                state["last_received_at_utc"] = event["received_at_utc"]
                disposition = "applied" if validation["valid"] else "pending"
        except Exception as exc:
            validation = {"valid": False, "reason_codes": [getattr(exc, "code", "EVENT_INVALID")], "detail": str(exc)}
        entry = {"sequence": len(self.entries) + 1, "event_sha256": digest, "event": deepcopy(event),
                 "event_base_dir": str(Path(event_base).resolve()), "disposition": disposition,
                 "validation": validation, "previous_entry_sha256": self.head}
        entry["entry_sha256"] = canonical_hash(entry)
        self.entries.append(entry)
        self.seen[event_id], self.head = digest, entry["entry_sha256"]
        return disposition

    def apply(self, event, state, event_base, validation):
        kind = event["kind"]
        if kind == "repair_reported":
            report = event.get("repair_report")
            require(report is not None, "STRUCTURED_REPAIR_REPORT_MISSING", "Repair report needs structured status and source")
            require(not event["simulated"] or report["source_type"] == "mock_field_message",
                    "MOCK_FIELD_SOURCE_REQUIRED", "Simulated repair report must identify mock field source")
            state.update(status="repair_reported", repair_reported_at_utc=event["occurred_at_utc"],
                         repair_report=deepcopy(report),
                         statement="Repair was reported; repair effectiveness is unverified.")
        elif kind == "repair_result_received":
            require(state["repair_reported_at_utc"] is not None, "REPAIR_REPORT_MISSING", "Repair result has no prior repair report")
            report = event.get("repair_report")
            require(report is not None and report == state["repair_report"], "REPAIR_REPORT_MISMATCH", "Uplink must carry the same structured repair report")
            require(report["status"] == "completed", "REPAIR_NOT_REPORTED_COMPLETED", "Failed or partial repair reports cannot trigger completed-repair followup")
            require(utc(self.request["recurrence_policy"]["declared_at_utc"]) <= utc(event["received_at_utc"]),
                    "POLICY_NOT_PREDECLARED", "Recurrence policy must precede repair reception")
            state.update(status="awaiting_reobservation", repair_received_at_utc=event["received_at_utc"],
                         repair_event_id=event["event_id"], negative_observations=[],
                         pending_reasons=["FOLLOWUP_REQUIRED"],
                         statement="Repair result message received; a valid post-repair observation is required.")
        elif kind in {"satellite_analysis_completed", "methane_observation_received"}:
            evidence = validate_evidence(event, event_base, self.mission, self.known_schedules,
                                         self.request["quality_policy"], self.request["run_id"])
            validation.update(evidence)
            if not evidence["valid"]:
                state["observations"].append({"event_id": event["event_id"], **deepcopy(evidence)})
                state["pending_reasons"] = evidence["reason_codes"]
                state["status"] = "awaiting_reobservation" if state["repair_received_at_utc"] else "pending_evidence"
                state["statement"] = "Observation evidence is unknown or insufficient; no outcome is established."
                return
            prior_same = [observation for observation in state["observations"]
                          if observation.get("observation_id") == evidence["observation_id"]
                          or observation.get("scene_id") == evidence["scene_id"]]
            if prior_same:
                conflict = any(observation.get("assessment") != evidence["assessment"] for observation in prior_same)
                code = "OBSERVATION_ASSESSMENT_CONFLICT" if conflict else "DUPLICATE_OBSERVATION_EVIDENCE"
                validation.update(valid=False, reason_codes=[code])
                if conflict:
                    state["negative_observations"] = [negative for negative in state["negative_observations"]
                        if negative["observation_id"] != evidence["observation_id"] and negative["scene_id"] != evidence["scene_id"]]
                    state.update(status="awaiting_reobservation", pending_reasons=[code],
                                 statement="Conflicting evidence for one observation is pending independent resolution.")
                return
            require(utc(self.request["recurrence_policy"]["declared_at_utc"]) <= utc(evidence["observed_at_utc"]),
                    "POLICY_NOT_PREDECLARED", "Policy must precede observation evidence")
            latest_observed = state["last_observed_at_utc"]
            if latest_observed and utc(evidence["observed_at_utc"]) < utc(latest_observed):
                # Event occurrence/reception time can be newer even when the
                # acquired observation is older. Preserve that valid history
                # without retroactively replacing the latest outcome or using
                # its late arrival to reclassify that outcome as recurrence.
                validation["historical_only"] = True
                validation["reason_codes"] = sorted(set(evidence["reason_codes"] + [
                    "OLDER_OBSERVATION_RECORDED_NO_STATE_UPDATE"]))
                state["observations"].append({"event_id": event["event_id"],
                    **deepcopy(evidence), "historical_only": True})
                return
            state["observations"].append({"event_id": event["event_id"], **deepcopy(evidence)})
            if state["repair_received_at_utc"] and utc(evidence["observed_at_utc"]) < utc(state["repair_received_at_utc"]):
                validation.update(valid=False, reason_codes=["OBSERVATION_PRECEDES_REPAIR_RECEPTION"])
                state["pending_reasons"] = validation["reason_codes"]
                state["status"] = "awaiting_reobservation"
                return
            state["last_observed_at_utc"] = evidence["observed_at_utc"]
            state["last_observation_end_s"] = evidence["observation_end_s"]
            state["pending_reasons"] = []
            if not state["repair_received_at_utc"]:
                state.update(status="analysis_available", statement="Valid analysis evidence received; physical field action is unverified.")
            elif evidence["assessment"] == "negative":
                state["negative_observations"].append({"event_id": event["event_id"],
                    "observed_at_utc": evidence["observed_at_utc"], "observation_id": evidence["observation_id"], "scene_id": evidence["scene_id"]})
                state.update(status="post_repair_non_detection", statement="Non-detection under the conditions of this observation; repair success and leak termination are not established.")
            else:
                policy, negatives = self.request["recurrence_policy"], state["negative_observations"]
                prior = [negative for negative in negatives if utc(negative["observed_at_utc"]) < utc(evidence["observed_at_utc"])]
                enough = len({negative["observation_id"] for negative in prior}) >= policy["minimum_valid_negative_observations"]
                delayed = prior and (utc(evidence["observed_at_utc"]) - max(utc(negative["observed_at_utc"]) for negative in prior)).total_seconds() >= policy["minimum_delay_s"]
                suspected = bool(enough and delayed)
                state.update(status="suspected_recurrence" if suspected else "confirmation_needed",
                    statement="Recurrence is suspected under the predeclared history policy; confirmation is required." if suspected else
                              "Post-repair positive observation requires confirmation; residual leakage and recurrence are not distinguished.")
        elif kind == "observation_requested":
            state.update(status="observation_requested", statement="Observation request received.")
        elif kind == "ground_message_received":
            state.update(status="ground_notified", statement="Presentation message received; no RF link validation is claimed.")
        elif kind == "field_action_reported":
            state.update(status="field_action_reported", statement="Field action was reported; real field execution is not verified.")

    def replay(self, history):
        require(history.get("schema_version") == "1.0", "HISTORY_VERSION", "History schema mismatch")
        require(history.get("mission_sha256") == canonical_hash(self.mission), "HISTORY_MISSION", "History belongs to another mission")
        require(history.get("policy_sha256") == self.policy_hash, "HISTORY_POLICY_CHANGED", "Previously declared policies cannot be changed during replay")
        require(history.get("run_id") == self.request["run_id"] and history.get("case_id") == self.request["case_id"],
                "HISTORY_LINEAGE", "History run/case differs")
        records = history.get("schedule_registry", [])
        require(history.get("schedule_registry_sha256", canonical_hash([])) == canonical_hash(records),
                "HISTORY_REGISTRY_HASH", "History schedule registry changed")
        for stored in records:
            checked = register_schedule_result(stored["result"], ROOT, self.mission, self.request["run_id"])
            require(checked == stored, "HISTORY_REGISTRY_CHANGED", "Historical schedule registry no longer validates")
            self.known_schedules[checked["schedule"]["sha256"]] = checked["schedule"]["path"]
            if not any(record["result"]["sha256"] == checked["result"]["sha256"] for record in self.schedule_records):
                self.schedule_records.append(checked)
        for stored in history["entries"]:
            payload = {key: value for key, value in stored.items() if key != "entry_sha256"}
            require(stored["entry_sha256"] == canonical_hash(payload) and stored["previous_entry_sha256"] == self.head,
                    "HISTORY_HASH_MISMATCH", "History chain is inconsistent")
            content = {key: value for key, value in stored["event"].items() if key != "received_at_utc"}
            require(stored["event_sha256"] == canonical_hash(content), "HISTORY_HASH_MISMATCH", "Stored event content changed")
            self.append(stored["event"], stored["event_base_dir"])
            require(self.entries[-1] == stored, "HISTORY_REPLAY_CHANGED", "History evidence no longer replays to the same validated record")
        require(history["head_sha256"] == self.head, "HISTORY_HASH_MISMATCH", "History head differs")

    def history(self):
        return {"schema_version": "1.0", "run_id": self.request["run_id"], "case_id": self.request["case_id"],
                "mission_sha256": canonical_hash(self.mission), "policy_sha256": self.policy_hash,
                "schedule_registry": self.schedule_records,
                "schedule_registry_sha256": canonical_hash(self.schedule_records),
                "head_sha256": self.head, "entries": self.entries}


def replan(request, request_path, mission, states, output):
    """Translate validated reports into existing priority fields and invoke own CLI."""
    base_path = referenced(request["scheduling_request"], request_path.parent)
    base = load_json(base_path)
    _, inputs, _ = load_inputs(base, base_path)
    planning = output / "planning"
    planning.mkdir()
    transformed = deepcopy(base)
    require(request["run_id"] == base["run_id"], "OPERATIONS_RUN_MISMATCH", "Operations must preserve the original scheduling/source run_id")
    parameters = transformed["parameters"]
    priorities = parameters.setdefault("facility_priorities", {})
    received = [utc(state["repair_received_at_utc"]) for state in states.values() if state["repair_received_at_utc"]]
    snapshot_time = (utc(request["as_of_utc"]) - utc(mission["epoch_utc"])).total_seconds()
    require(0 <= snapshot_time <= mission["duration_s"], "OPERATIONS_TIME_OUTSIDE_MISSION", "Operations snapshot is outside mission")
    now = max([parameters.get("replan_time_s", 0), snapshot_time] + [(time - utc(mission["epoch_utc"])).total_seconds() for time in received])
    now = max([now] + [(utc(state["last_received_at_utc"]) - utc(mission["epoch_utc"])).total_seconds()
                      for state in states.values() if state["last_received_at_utc"]])
    now = max([now] + [state["last_observation_end_s"] for state in states.values()
                      if state["last_observation_end_s"] is not None])
    # Do not plan observations that are already in the operations history.
    observed = [utc(state["last_observed_at_utc"]) for state in states.values() if state["last_observed_at_utc"]]
    if observed:
        now = max(now, max((time - utc(mission["epoch_utc"])).total_seconds() for time in observed))
    parameters["replan_time_s"] = now
    policy = request["priority_policy"]
    parameters["priority_weights"] = deepcopy(policy["priority_weights"])
    for facility, state in states.items():
        if not state["repair_received_at_utc"]:
            continue
        original = priorities.get(facility, {})
        last = (utc(state["last_observed_at_utc"]) - utc(mission["epoch_utc"])).total_seconds() if state["last_observed_at_utc"] else original.get("last_observed_s", 0)
        priorities[facility] = {"base_priority": policy["base_priority"], "risk_score": policy["risk_score"],
                               "last_observed_s": last, "repair_confirmation": policy["repair_confirmation"]}
    parameters["operations_adapter_assumptions"] = {"priority_basis": policy["basis"], "simulated": policy["simulated"],
        "source_request_sha256": file_hash(base_path), "preserved_source_run_id": base["run_id"],
        "handoff": "Copied historical resource inputs are not refreshed measurements; future candidate suffix only, no in-progress prefix, actual SOC or continuous wheel-state handoff."}
    for index, (alias, reference) in enumerate(transformed["inputs"].items()):
        original = (base_path.parent / reference["path"]).resolve()
        destination = planning / f"{index:02d}_{original.name}"
        shutil.copyfile(original, destination)
        reference.update(path=destination.name, sha256=file_hash(destination))
    new_request = planning / "request.json"
    write_json(new_request, transformed)
    load_inputs(transformed, new_request)
    command = [sys.executable, "-X", "utf8", str(ROOT / "run.py"), "--mode", "model", "--input", str(new_request), "--output", str(planning / "result")]
    process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=120)
    (planning / "stdout.log").write_text(process.stdout, encoding="utf-8")
    (planning / "stderr.log").write_text(process.stderr, encoding="utf-8")
    require(process.returncode == 0, "SCHEDULING_CLI_FAILED", process.stderr)
    result_path = planning / "result/result.json"
    result = load_json(result_path)
    schedule_path = result_path.parent / result["artifacts"]["observation_schedule"]["path"]
    require(file_hash(schedule_path) == result["artifacts"]["observation_schedule"]["sha256"], "SCHEDULE_HASH_MISMATCH", "New schedule hash mismatch")
    schedule = read_artifact(schedule_path, "observation_schedule")
    for facility, state in states.items():
        if state["repair_received_at_utc"]:
            matching = [row for row in schedule if row["facility_id"] == facility]
            state["followup_schedule_status"] = "candidate_requires_fresh_budget_and_verify" if matching else "waiting_no_feasible_window"
            if not matching:
                state["pending_reasons"] = sorted(set(state["pending_reasons"] + ["NO_FEASIBLE_FOLLOWUP_WINDOW"]))
    return {"request_path": str(new_request), "schedule_path": str(schedule_path), "result_path": str(result_path),
            "command": command, "returncode": process.returncode, "schedule_sha256": file_hash(schedule_path),
            "scheduled_observation_count": len(schedule), "replan_time_s": now,
            "schedule_status": "candidate_requires_fresh_budget_and_verify"}


def timeline(entries, destination):
    rows = []
    for index, entry in enumerate(entries):
        event = entry["event"]
        text = f"{entry['sequence']:02d} {event['received_at_utc']} | {event['kind']} | {event['facility_id']} | {entry['disposition']}"
        badge = "SYNTHETIC MESSAGE" if event.get("simulated") else "REPORTED MESSAGE"
        rows.append(f'<text x="30" y="{90 + index * 34}" font-size="13">{html.escape(text + " | " + badge)}</text>')
    content = '<svg xmlns="http://www.w3.org/2000/svg" width="1500" height="' + str(140 + len(rows) * 34) + '"><rect width="100%" height="100%" fill="#f5f7fb"/><g fill="#15324d" font-family="monospace"><text x="30" y="35" font-size="22">Operations message history - presentation demonstration</text><text x="30" y="60" font-size="13">No RF, field repair, leak termination or physical satellite execution certification.</text>' + ''.join(rows) + '</g></svg>'
    destination.write_text(content, encoding="utf-8")


LIMITATIONS = ["Communications, field action and repairs are messages; synthetic fixtures do not validate RF or field operations.",
               "A non-detection is limited to that observation's conditions and does not establish repair success or leak termination.",
               "A post-repair positive needs confirmation; suspected recurrence is a policy-based history flag, never recurrence confirmation.",
               "Scheduling creates future candidates; no in-progress observation prefix, real SOC or continuous wheel-state handoff is inferred.",
               "Fresh power budget and matching external ADCS/power verification are required before operational feasibility claims.",
               "Evidence provenance and declared quality checks do not validate the methane algorithm or sensor physics."]


def execute(input_path, output_path):
    input_path, output = Path(input_path).resolve(), Path(output_path).resolve()
    require(output != ROOT and output.is_relative_to(ROOT), "OUTPUT_OUTSIDE_MODULE", "Operations outputs must stay inside scheduling")
    require(not output.exists() or not any(output.iterdir()), "OUTPUT_EXISTS", "Choose a new or empty output directory")
    output.mkdir(parents=True, exist_ok=True)
    request = load_json(input_path)
    check_schema(request, REQUEST)
    base_path = referenced(request["scheduling_request"], input_path.parent)
    base = load_json(base_path)
    _, inputs, _ = load_inputs(base, base_path)
    require(request["run_id"] == base["run_id"], "OPERATIONS_RUN_MISMATCH", "Operations run_id must preserve original source lineage")
    mission = base["mission"]
    baseline = referenced(request["baseline_schedule"], input_path.parent)
    baseline_rows = read_artifact(baseline, "observation_schedule")
    validate_relations(base, {**inputs, "observation_schedule": baseline_rows})
    baseline_result_path = referenced(request["baseline_result"], input_path.parent)
    baseline_result = load_json(baseline_result_path)
    require(baseline_result.get("module") == "scheduling" and baseline_result.get("mode") == "model"
            and baseline_result.get("run_id") == base["run_id"] and baseline_result.get("status") == "completed"
            and baseline_result.get("parameters_sha256") == canonical_hash(base["parameters"])
            and baseline_result.get("mission_sha256") == canonical_hash(mission)
            and baseline_result.get("contract_sha256") == contract_hash(),
            "BASELINE_RESULT_MISMATCH", "Baseline must be a model scheduling result for this mission and contract")
    original_schedule = baseline_result.get("artifacts", {}).get("observation_schedule", {})
    require(referenced(original_schedule, baseline_result_path.parent) == baseline
            and original_schedule.get("sha256") == file_hash(baseline) and original_schedule.get("source_kind") == "derived",
            "BASELINE_RESULT_MISMATCH", "Baseline schedule must match original result artifact")
    events_path = referenced(request["events"], input_path.parent)
    events = load_json(events_path)
    require(isinstance(events, list), "EVENT_LIST_REQUIRED", "Events must be a JSON list")
    require(utc(request["recurrence_policy"]["declared_at_utc"]) <= utc(request["as_of_utc"]),
            "POLICY_NOT_PREDECLARED", "Recurrence policy must precede operations snapshot")
    schedule_records = [register_schedule_result(request["baseline_result"], input_path.parent,
                                                 mission, request["run_id"])]
    for reference in request.get("registered_scheduling_results", []):
        record = register_schedule_result(reference, input_path.parent, mission, request["run_id"])
        if not any(previous["result"]["sha256"] == record["result"]["sha256"] for previous in schedule_records):
            schedule_records.append(record)
    processor = EventProcessor(request, mission, [record["schedule"]["path"] for record in schedule_records], schedule_records)
    if "history" in request:
        history_path = referenced(request["history"], input_path.parent)
        processor.replay(load_json(history_path))
    duplicate_count = 0
    for event in events:
        duplicate_count += processor.append(event, events_path.parent) == "duplicate_ignored"
    plan = replan(request, input_path, mission, processor.states, output)
    external = {"status": "not_run", "metrics": {"external_validation_passed": False,
                 "candidate_status": "pending_external_validation"}, "limitations": ["No external replay configured."]}
    if request.get("external"):
        from operations_demo.external_runner import replay_external
        configuration = request["external"]
        power_parameters = referenced(configuration["power_parameters"], input_path.parent)
        external = replay_external(Path(plan["request_path"]), Path(plan["schedule_path"]), power_parameters,
                                   configuration.get("config", {}), output / "external")
    history_path, state_path = output / "event_history.json", output / "facility_states.json"
    write_json(history_path, processor.history())
    write_json(state_path, {"schema_version": "1.0", "run_id": request["run_id"], "case_id": request["case_id"],
                           "facilities": processor.states, "planning": plan, "external": external})
    timeline(processor.entries, output / "event_timeline.svg")
    dispositions = {kind: sum(entry["disposition"] == kind for entry in processor.entries)
                    for kind in ("applied", "pending", "rejected", "late_ignored", "duplicate_ignored")}
    accepted = [entry for entry in processor.entries if entry["disposition"] == "applied"]
    covered = {entry["event"]["kind"] for entry in accepted}
    fixture_loop = "not_run"
    if processor.entries and all(entry["event"].get("simulated") for entry in processor.entries):
        completed_followup = any(entry["event"]["kind"] == "methane_observation_received"
                                 and entry["validation"].get("valid") is True for entry in accepted)
        fixture_loop = "passed" if set(KINDS) <= covered and completed_followup else "partial"
    summary = {"validation_schema_version": "1.0", "module": "operations_demo", "run_id": request["run_id"],
               "case_id": request["case_id"], "status": "passed", "tool_versions": {"python": sys.version.split()[0], "runtime": "standard library"},
               "input_hashes": {"operations_request": file_hash(input_path), "scheduling_request": file_hash(base_path),
                                "baseline_schedule": file_hash(baseline), "events": file_hash(events_path),
                                "mission": canonical_hash(mission), "contract": contract_hash(), "policy": processor.policy_hash},
               "criteria": {"event_idempotency": "Same event_id and canonical content do not reapply; every receipt is logged and changed content conflicts.",
                            "late_events": "Preserve reception order; older occurred_at cannot roll state back.",
                            "recurrence": deepcopy(request["recurrence_policy"]), "quality": deepcopy(request["quality_policy"])},
               "metrics": {"fixture_loop_status": fixture_loop, "fixture_stages_applied": sorted(covered),
                           "actual_integration_status": external.get("status", "not_run"), "duplicate_events_ignored": duplicate_count,
                           "event_count": len(processor.seen), "receipt_count": len(processor.entries), **dispositions,
                           "scheduled_observation_count": plan["scheduled_observation_count"],
                           "physical_successful_observation_count": None,
                           "external_validation_passed": external.get("metrics", {}).get("external_validation_passed", False)},
               "artifacts": {"history": {"path": history_path.name, "sha256": file_hash(history_path)},
                             "states": {"path": state_path.name, "sha256": file_hash(state_path)},
                             "timeline": {"path": "event_timeline.svg", "sha256": file_hash(output / "event_timeline.svg")},
                             "schedule": {"path": str(Path(plan["schedule_path"]).relative_to(output)), "sha256": plan["schedule_sha256"]}},
               "limitations": LIMITATIONS}
    check_schema(summary, SUMMARY)
    write_json(output / "validation_summary.json", summary)
    return summary
