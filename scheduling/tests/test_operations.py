"""Operations adapter tests: real local scheduler plus explicitly synthetic messages."""
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import write_json
from _interface.validation import canonical_hash, file_hash, load_json, read_artifact
from operations_demo.core import EventProcessor, OperationsError, execute
from operations_demo.generate_fixture import generate, generate_causal_demo


class OperationsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = (ROOT / "outputs/_operations_tests").resolve()
        cls.work = cls.base / uuid4().hex
        cls.fixture = cls.work / "fixture"
        cls.request_path = generate(cls.fixture)
        cls.request = load_json(cls.request_path)
        cls.base_request = load_json(cls.fixture / "scheduling_request.json")
        cls.mission = cls.base_request["mission"]
        cls.events = load_json(cls.fixture / "events.json")
        cls.positive = load_json(cls.fixture / "recurrence_events.json")[0]
        cls.facility = "operations-synthetic-facility"

    @classmethod
    def tearDownClass(cls):
        target = cls.work.resolve()
        if target == cls.base or not target.is_relative_to(cls.base):
            raise RuntimeError("Refusing cleanup outside operations test workspace")
        if target.exists():
            shutil.rmtree(target)

    def processor(self, events=None, request=None):
        processor = EventProcessor(deepcopy(request or self.request), self.mission,
                                   [self.fixture / "baseline_result/observation_schedule.csv"])
        for event in self.events if events is None else events:
            processor.append(deepcopy(event), self.fixture)
        return processor

    def bundle(self, events=None, changes=None):
        folder = self.work / uuid4().hex
        folder.mkdir(parents=True)
        request = deepcopy(self.request)
        for key in ("scheduling_request", "baseline_schedule", "baseline_result"):
            request[key]["path"] = str((self.fixture / request[key]["path"]).resolve())
        content = deepcopy(self.events if events is None else events)
        for event in content:
            if "evidence" in event:
                event["evidence"]["path"] = str((self.fixture / event["evidence"]["path"]).resolve())
        event_path = folder / "events.json"
        write_json(event_path, content)
        request["events"] = {"path": str(event_path), "sha256": file_hash(event_path)}
        if changes:
            request.update(deepcopy(changes))
        path = folder / "request.json"
        write_json(path, request)
        return path, folder / "result"

    def changed_evidence(self, event, change):
        event = deepcopy(event)
        original = self.fixture / event["evidence"]["path"]
        evidence = load_json(original)
        for ref in evidence["evidence_refs"].values():
            ref["path"] = str((original.parent / ref["path"]).resolve())
        change(evidence)
        folder = self.work / uuid4().hex
        folder.mkdir()
        path = folder / "evidence.json"
        write_json(path, evidence)
        event["evidence"] = {"path": str(path), "sha256": file_hash(path)}
        return event

    def changed_producer(self, event, changes, model=False):
        """Build controlled producer packets; this never executes methane."""
        def change(evidence):
            original = Path(evidence["evidence_refs"]["source_result"]["path"])
            source = load_json(original)
            for reference in source["inputs"]:
                reference["path"] = str((original.parent / reference["path"]).resolve())
            for reference in source["artifacts"].values():
                reference["path"] = str((original.parent / reference["path"]).resolve())
            if model:
                # A schema-complete, self-declared model packet is used only to
                # exercise the approval boundary, not as actual model evidence.
                complete = load_json(self.fixture / "baseline_result/result.json")
                complete.update(module="methane", operation="detect", parameters={},
                                parameters_sha256=canonical_hash({}),
                                summary="Controlled model-envelope validation fixture; no methane execution.")
                complete["inputs"] = [{**reference, "name": reference["artifact_type"], "source_kind": "derived"}
                                      for reference in source["inputs"]]
                complete["artifacts"] = {name: {**reference, "artifact_type": name, "source_kind": "derived"}
                                         for name, reference in source["artifacts"].items()}
                source = complete
                folder = self.work / uuid4().hex
                folder.mkdir()
                metadata = load_json(evidence["evidence_refs"]["grid_metadata"]["path"])
                metadata["source_kind"] = "observed"
                metadata["description"] = "Self-declared observed protocol test packet; no sensor observation executed."
                metadata_path = folder / "grid_metadata.json"
                write_json(metadata_path, metadata)
                source["artifacts"]["grid_metadata"].update(path=str(metadata_path), sha256=file_hash(metadata_path))
                evidence["evidence_refs"]["grid_metadata"].update(path=str(metadata_path), sha256=file_hash(metadata_path))
                for reference in evidence["evidence_refs"].values():
                    reference["source_info"]["source_kind"] = "derived"
            source.update(deepcopy(changes))
            folder = self.work / uuid4().hex
            folder.mkdir()
            path = folder / "producer_result.json"
            write_json(path, source)
            evidence["evidence_refs"]["source_result"].update(path=str(path), sha256=file_hash(path))
        result = self.changed_evidence(event, change)
        if model:
            result["simulated"] = False
        return result

    def test_later_analysis_of_older_observation_preserves_latest_positive(self):
        processor = self.processor(self.events[:6] + [self.positive])
        state = processor.states[self.facility]
        before = deepcopy(state)
        older = deepcopy(self.events[6])
        older.update(event_id="older-negative-newer-analysis",
                     occurred_at_utc="2026-11-12T00:18:10Z", received_at_utc="2026-11-12T00:18:15Z")
        self.assertEqual("applied", processor.append(older, self.fixture))
        for key in ("status", "last_observed_at_utc", "last_observation_end_s", "statement", "pending_reasons",
                    "negative_observations"):
            self.assertEqual(before[key], state[key], key)
        self.assertEqual("confirmation_needed", state["status"])
        self.assertTrue(state["observations"][-1]["historical_only"])
        self.assertTrue(processor.entries[-1]["validation"]["historical_only"])
        self.assertEqual(older["occurred_at_utc"], state["last_applied_occurred_at_utc"])

    def test_real_cli_delayed_negative_cannot_regress_latest_observation_or_planning_history(self):
        older = deepcopy(self.events[6])
        older.update(event_id="cli-older-negative-new-analysis",
                     occurred_at_utc="2026-11-12T00:18:10Z", received_at_utc="2026-11-12T00:18:15Z")
        path, output = self.bundle(self.events[:6] + [self.positive, older])
        process = subprocess.run([sys.executable, "-B", str(ROOT / "operations_demo/run.py"),
                                  "--input", str(path), "--output", str(output)],
                                 capture_output=True, text=True, timeout=60)
        self.assertEqual(0, process.returncode, process.stderr)
        saved = load_json(output / "facility_states.json")
        state = saved["facilities"][self.facility]
        self.assertEqual("confirmation_needed", state["status"])
        self.assertEqual("2026-11-12T00:17:10Z", state["last_observed_at_utc"])
        self.assertEqual(1060, state["last_observation_end_s"])
        request = load_json(saved["planning"]["request_path"])
        self.assertEqual(1030, request["parameters"]["facility_priorities"][self.facility]["last_observed_s"])
        self.assertEqual(1100, saved["planning"]["replan_time_s"])

    def test_failed_fixture_producer_never_establishes_negative(self):
        changes = [{"status": "failed"}, {"implementation_status": "not_implemented"},
                   {"validation": {"interface": "failed", "science": "not_assessed"}},
                   {"validation": {"interface": "passed", "science": "failed"}}]
        for change in changes:
            with self.subTest(change=change):
                processor = self.processor(self.events[:6])
                event = self.changed_producer(self.events[6], change)
                self.assertEqual("pending", processor.append(event, self.fixture))
                self.assertFalse(processor.entries[-1]["validation"]["valid"])
                self.assertEqual([], processor.states[self.facility]["negative_observations"])

    def test_failed_model_producer_never_establishes_negative(self):
        changes = [{"status": "failed"}, {"implementation_status": "not_implemented"},
                   {"validation": {"interface": "failed", "science": "not_assessed"}},
                   {"validation": {"interface": "passed", "science": "failed"}}]
        for change in changes:
            with self.subTest(change=change):
                processor = self.processor(self.events[:6])
                event = self.changed_producer(self.events[6], change, model=True)
                self.assertEqual("pending", processor.append(event, self.fixture))
                self.assertFalse(processor.entries[-1]["validation"]["valid"])
                self.assertEqual([], processor.states[self.facility]["negative_observations"])

    def test_complete_model_envelope_not_assessed_science_remains_usable(self):
        event = self.changed_producer(self.events[6], {}, model=True)
        processor = self.processor(self.events[:6])
        self.assertEqual("applied", processor.append(event, self.fixture))
        self.assertTrue(processor.entries[-1]["validation"]["valid"])
        self.assertEqual("post_repair_non_detection", processor.states[self.facility]["status"])

    def test_complete_common_fixture_envelope_remains_usable_for_simulated_event(self):
        event = self.changed_producer(self.events[6],
            {"mode": "fixture", "implementation_status": "scaffold"}, model=True)
        event["simulated"] = True
        processor = self.processor(self.events[:6])
        self.assertEqual("applied", processor.append(event, self.fixture))
        self.assertTrue(processor.entries[-1]["validation"]["valid"])
        self.assertEqual("post_repair_non_detection", processor.states[self.facility]["status"])

    def test_real_cli_failed_model_result_remains_pending(self):
        event = self.changed_producer(self.events[6], {"status": "failed"}, model=True)
        path, output = self.bundle(self.events[:6] + [event])
        process = subprocess.run([sys.executable, "-B", str(ROOT / "operations_demo/run.py"),
                                  "--input", str(path), "--output", str(output)],
                                 capture_output=True, text=True, timeout=60)
        self.assertEqual(0, process.returncode, process.stderr)
        state = load_json(output / "facility_states.json")["facilities"][self.facility]
        history = load_json(output / "event_history.json")
        self.assertEqual("awaiting_reobservation", state["status"])
        self.assertEqual([], state["negative_observations"])
        self.assertEqual("pending", history["entries"][-1]["disposition"])
        self.assertFalse(history["entries"][-1]["validation"]["valid"])

    def test_model_envelope_requires_complete_schema_and_parameter_digest(self):
        for change in ({"parameters_sha256": "0" * 64}, {"created_at_utc": "invalid-time"}):
            with self.subTest(change=change):
                processor = self.processor(self.events[:6])
                event = self.changed_producer(self.events[6], change, model=True)
                self.assertEqual("pending", processor.append(event, self.fixture))
                self.assertEqual([], processor.states[self.facility]["negative_observations"])

    def test_seven_stage_fixture_executes_scheduler_and_keeps_negative_limited(self):
        path, output = self.bundle()
        summary = execute(path, output)
        state = load_json(output / "facility_states.json")
        facility = state["facilities"][self.facility]
        self.assertEqual("post_repair_non_detection", facility["status"])
        self.assertIn("Non-detection under the conditions", facility["statement"])
        self.assertIn("not established", facility["statement"])
        self.assertEqual(7, summary["metrics"]["event_count"])
        self.assertEqual("passed", summary["metrics"]["fixture_loop_status"])
        self.assertEqual("not_run", summary["metrics"]["actual_integration_status"])
        self.assertFalse(summary["metrics"]["external_validation_passed"])
        self.assertTrue((output / "event_timeline.svg").is_file())
        plan = state["planning"]
        self.assertEqual(1100, plan["replan_time_s"])
        rows = read_artifact(plan["schedule_path"], "observation_schedule")
        self.assertTrue(rows)
        self.assertTrue(all(row["start_s"] >= 1100 for row in rows))
        transformed = load_json(plan["request_path"])
        priorities = transformed["parameters"]["facility_priorities"][self.facility]
        self.assertEqual({"base_priority", "risk_score", "last_observed_s", "repair_confirmation"}, set(priorities))
        self.assertTrue(priorities["repair_confirmation"])
        self.assertEqual(self.base_request["run_id"], transformed["run_id"])
        for alias, original in self.base_request["inputs"].items():
            self.assertEqual(original["source_run_id"], transformed["inputs"][alias]["source_run_id"])
            self.assertEqual(original["sha256"], transformed["inputs"][alias]["sha256"])

    def test_empty_partial_or_unverified_followup_is_not_complete_fixture_loop(self):
        missing = deepcopy(self.events)
        missing[-1].pop("evidence")
        for events, expected in (([], "not_run"), (self.events[:6], "partial"), (missing, "partial")):
            with self.subTest(expected=expected, events=len(events)):
                path, output = self.bundle(events)
                summary = execute(path, output)
                self.assertEqual("passed", summary["status"])
                self.assertEqual(expected, summary["metrics"]["fixture_loop_status"])

    def test_causal_followup_uses_new_computed_schedules_and_replays_old_registry(self):
        folder = self.work / "causal_loop"
        path = generate_causal_demo(folder)
        summary = load_json(path)
        self.assertEqual("passed", summary["status"])
        self.assertEqual(["awaiting_reobservation", "post_repair_non_detection", "suspected_recurrence"],
                         summary["metrics"]["states"])
        self.assertEqual([1, 2, 3], summary["metrics"]["registered_schedule_counts"])
        first = folder / "stage1_repair_received"
        second = folder / "stage2_followup_negative"
        third = folder / "stage3_recurrence_monitor"
        self.assertEqual("partial", load_json(first / "validation_summary.json")["metrics"]["fixture_loop_status"])
        self.assertEqual("passed", load_json(third / "validation_summary.json")["metrics"]["fixture_loop_status"])
        first_history = load_json(first / "event_history.json")
        second_history = load_json(second / "event_history.json")
        self.assertEqual(first_history["entries"], second_history["entries"][:6])
        first_plan = load_json(first / "facility_states.json")["planning"]
        second_plan = load_json(second / "facility_states.json")["planning"]
        negative = load_json(folder / "negative_analysis/methane_observation_evidence.json")
        positive = load_json(folder / "positive_analysis/methane_observation_evidence.json")
        self.assertEqual(first_plan["schedule_sha256"], negative["evidence_refs"]["observation_schedule"]["sha256"])
        self.assertEqual(second_plan["schedule_sha256"], positive["evidence_refs"]["observation_schedule"]["sha256"])
        self.assertNotEqual(first_plan["schedule_sha256"], second_plan["schedule_sha256"])
        for stage in (first, second, third):
            self.assertEqual("not_run", load_json(stage / "validation_summary.json")["metrics"]["actual_integration_status"])

    def test_registered_schedule_cannot_import_a_different_run(self):
        result = load_json(self.fixture / "baseline_result/result.json")
        result["run_id"] = "unrelated-schedule-run"
        folder = self.work / uuid4().hex
        folder.mkdir()
        invalid = folder / "result.json"
        write_json(invalid, result)
        path, output = self.bundle(changes={"registered_scheduling_results": [
            {"path": str(invalid), "sha256": file_hash(invalid)}]})
        with self.assertRaises(OperationsError) as caught:
            execute(path, output)
        self.assertEqual("SCHEDULE_REGISTRY_LINEAGE", caught.exception.code)

    def test_same_event_new_receipt_is_idempotent_and_every_receipt_logged(self):
        processor = self.processor()
        before = deepcopy(processor.states)
        duplicate = deepcopy(self.events[5])
        duplicate["received_at_utc"] = "2026-11-12T00:18:10Z"
        self.assertEqual("duplicate_ignored", processor.append(duplicate, self.fixture))
        self.assertEqual(before, processor.states)
        self.assertEqual(8, len(processor.entries))
        self.assertEqual(7, len(processor.seen))
        self.assertNotEqual(processor.entries[5]["event"]["received_at_utc"], processor.entries[-1]["event"]["received_at_utc"])
        self.assertEqual(processor.entries[5]["event_sha256"], processor.entries[-1]["event_sha256"])

    def test_changed_immutable_content_same_event_id_conflicts(self):
        processor = self.processor()
        conflicting = deepcopy(self.events[5])
        conflicting["basis"] = "changed immutable payload"
        with self.assertRaises(OperationsError) as caught:
            processor.append(conflicting, self.fixture)
        self.assertEqual("EVENT_ID_CONFLICT", caught.exception.code)
        self.assertEqual(7, len(processor.entries))

    def test_late_event_cannot_roll_back_facility_state(self):
        processor = self.processor()
        before = deepcopy(processor.states)
        late = deepcopy(self.events[4])
        late.update(event_id="late-report", received_at_utc="2026-11-12T00:18:10Z")
        self.assertEqual("late_ignored", processor.append(late, self.fixture))
        self.assertEqual(before, processor.states)

    def test_wrong_facility_future_invalid_and_reversed_times_are_rejected(self):
        mutations = [dict(facility_id="absent-facility"), dict(occurred_at_utc="2026-11-12T00:19:00Z"),
                     dict(received_at_utc="not-a-time"), dict(received_at_utc="2026-11-12T00:00:01Z"),
                     dict(occurred_at_utc="2026-11-12T00:00:20+00:00")]
        for changes in mutations:
            with self.subTest(changes=changes):
                processor = self.processor([])
                event = {**deepcopy(self.events[0]), **changes}
                self.assertEqual("rejected", processor.append(event, self.fixture))
                self.assertEqual("monitoring", processor.states[self.facility]["status"])

    def test_missing_evidence_stays_pending(self):
        processor = self.processor(self.events[:6])
        event = deepcopy(self.events[6])
        event.pop("evidence")
        self.assertEqual("pending", processor.append(event, self.fixture))
        state = processor.states[self.facility]
        self.assertEqual("awaiting_reobservation", state["status"])
        self.assertEqual(["EVIDENCE_MISSING"], state["pending_reasons"])

    def test_wrong_observation_scene_time_hash_or_quality_never_establish_negative(self):
        mutations = [lambda e: e.update(observation_id="invented-observation"),
                     lambda e: e.update(scene_id="invented-scene"),
                     lambda e: e.update(observed_at_utc="2026-11-12T00:15:00Z"),
                     lambda e: e["quality"].update(cloud_fraction=0.95),
                     lambda e: e["quality"].update(analysis_valid=None),
                     lambda e: e["quality"].pop("valid_pixel_fraction"),
                     lambda e: e["evidence_refs"]["source_result"].update(sha256="0"*64)]
        for change in mutations:
            with self.subTest(change=change):
                processor = self.processor(self.events[:6])
                event = self.changed_evidence(self.events[6], change)
                self.assertEqual("pending", processor.append(event, self.fixture))
                self.assertEqual("awaiting_reobservation", processor.states[self.facility]["status"])
                self.assertEqual([], processor.states[self.facility]["negative_observations"])

    def test_derived_labels_cannot_turn_synthetic_scene_into_real_evidence(self):
        processor = self.processor(self.events[:6])
        def change(evidence):
            for ref in evidence["evidence_refs"].values():
                ref["source_info"]["source_kind"] = "derived"
        event = self.changed_evidence(self.events[6], change)
        event["simulated"] = False
        self.assertEqual("pending", processor.append(event, self.fixture))
        self.assertIn("SYNTHETIC_ACTUAL_MIX", processor.entries[-1]["validation"]["reason_codes"])

    def test_evidence_source_run_ids_must_match_operations_lineage(self):
        for role in ("observation_schedule", "grid_metadata", "detection_summary", "source_result"):
            with self.subTest(role=role):
                processor = self.processor(self.events[:6])
                event = self.changed_evidence(self.events[6], lambda evidence:
                    evidence["evidence_refs"][role]["source_info"].update(run_id="unrelated-source-run"))
                self.assertEqual("pending", processor.append(event, self.fixture))
                self.assertIn("EVIDENCE_RUN_MISMATCH", processor.entries[-1]["validation"]["reason_codes"])
                self.assertEqual([], processor.states[self.facility]["negative_observations"])

    def test_pre_repair_observation_cannot_be_retagged_as_followup(self):
        processor = self.processor(self.events[:6])
        event = deepcopy(self.events[1])
        event.update(event_id="old-observation-new-delivery", kind="methane_observation_received",
                     occurred_at_utc="2026-11-12T00:11:10Z", received_at_utc="2026-11-12T00:11:20Z")
        self.assertEqual("pending", processor.append(event, self.fixture))
        self.assertEqual([], processor.states[self.facility]["negative_observations"])
        self.assertNotEqual("suspected_recurrence", processor.states[self.facility]["status"])

    def test_immediate_or_first_post_repair_positive_needs_confirmation(self):
        processor = self.processor(self.events[:6])
        self.assertEqual("applied", processor.append(self.positive, self.fixture))
        state = processor.states[self.facility]
        self.assertEqual("confirmation_needed", state["status"])
        self.assertIn("residual leakage and recurrence are not distinguished", state["statement"])

    def test_suspected_recurrence_requires_prior_valid_negative_and_predeclared_delay(self):
        processor = self.processor()
        processor.append(self.positive, self.fixture)
        self.assertEqual("suspected_recurrence", processor.states[self.facility]["status"])
        for policy_update in ({"minimum_delay_s": 500}, {"minimum_valid_negative_observations": 2}):
            request = deepcopy(self.request)
            request["recurrence_policy"].update(policy_update)
            processor = self.processor(request=request)
            processor.append(self.positive, self.fixture)
            self.assertEqual("confirmation_needed", processor.states[self.facility]["status"])

    def test_repeated_observation_new_event_ids_do_not_inflate_negative_count(self):
        request = deepcopy(self.request)
        request["recurrence_policy"]["minimum_valid_negative_observations"] = 2
        processor = self.processor(request=request)
        repeated = deepcopy(self.events[6])
        repeated.update(event_id="same-observation-new-message", occurred_at_utc="2026-11-12T00:13:20Z",
                        received_at_utc="2026-11-12T00:13:30Z")
        self.assertEqual("pending", processor.append(repeated, self.fixture))
        self.assertEqual(1, len(processor.states[self.facility]["negative_observations"]))
        processor.append(self.positive, self.fixture)
        self.assertEqual("confirmation_needed", processor.states[self.facility]["status"])

    def test_conflicting_valid_evidence_for_same_observation_revokes_negative_basis(self):
        processor = self.processor()
        original = self.fixture / self.events[6]["evidence"]["path"]
        evidence = load_json(original)
        for reference in evidence["evidence_refs"].values():
            reference["path"] = str((original.parent / reference["path"]).resolve())
        folder = self.work / uuid4().hex
        folder.mkdir()
        summary = load_json(evidence["evidence_refs"]["detection_summary"]["path"])
        summary["candidate_count"] = 1
        summary_path = folder / "detection_summary.json"
        write_json(summary_path, summary)
        source = load_json(evidence["evidence_refs"]["source_result"]["path"])
        source["artifacts"]["grid_metadata"] = {
            "path": evidence["evidence_refs"]["grid_metadata"]["path"],
            "sha256": evidence["evidence_refs"]["grid_metadata"]["sha256"]}
        source["artifacts"]["detection_summary"] = {
            "path": summary_path.name, "sha256": file_hash(summary_path)}
        for reference in source["inputs"]:
            reference["path"] = evidence["evidence_refs"]["observation_schedule"]["path"]
        source_path = folder / "synthetic_source_result.json"
        write_json(source_path, source)
        evidence["assessment"] = "positive"
        evidence["evidence_refs"]["detection_summary"].update(
            path=str(summary_path), sha256=file_hash(summary_path))
        evidence["evidence_refs"]["source_result"].update(
            path=str(source_path), sha256=file_hash(source_path))
        evidence_path = folder / "methane_observation_evidence.json"
        write_json(evidence_path, evidence)
        event = deepcopy(self.events[6])
        event.update(event_id="contradictory-observation-message",
                     occurred_at_utc="2026-11-12T00:13:20Z",
                     received_at_utc="2026-11-12T00:13:30Z",
                     evidence={"path": str(evidence_path), "sha256": file_hash(evidence_path)})
        self.assertEqual("pending", processor.append(event, self.fixture))
        state = processor.states[self.facility]
        self.assertEqual("awaiting_reobservation", state["status"])
        self.assertEqual(["OBSERVATION_ASSESSMENT_CONFLICT"], state["pending_reasons"])
        self.assertEqual([], state["negative_observations"])
        processor.append(self.positive, self.fixture)
        self.assertEqual("confirmation_needed", state["status"])

    def test_new_repair_cycle_cannot_reuse_previous_cycle_negative(self):
        processor = self.processor()
        reported, received = deepcopy(self.events[4]), deepcopy(self.events[5])
        reported.update(event_id="second-repair", occurred_at_utc="2026-11-12T00:13:20Z", received_at_utc="2026-11-12T00:13:21Z")
        received.update(event_id="second-uplink", occurred_at_utc="2026-11-12T00:14:10Z", received_at_utc="2026-11-12T00:14:20Z")
        reported["repair_report"]["report_id"] = "synthetic-repair-report-2"
        received["repair_report"]["report_id"] = "synthetic-repair-report-2"
        processor.append(reported, self.fixture)
        processor.append(received, self.fixture)
        self.assertEqual([], processor.states[self.facility]["negative_observations"])
        processor.append(self.positive, self.fixture)
        self.assertEqual("confirmation_needed", processor.states[self.facility]["status"])

    def test_failed_or_unstructured_repair_report_cannot_trigger_completed_followup(self):
        for invalid in ("failed", "partial", "unknown", None):
            with self.subTest(invalid=invalid):
                events = deepcopy(self.events[:6])
                for event in events[4:6]:
                    if invalid is None:
                        event.pop("repair_report")
                    else:
                        event["repair_report"]["status"] = invalid
                processor = self.processor(events)
                self.assertIsNone(processor.states[self.facility]["repair_received_at_utc"])

    def test_durable_history_replay_append_and_policy_change_rejection(self):
        first_path, first_output = self.bundle()
        execute(first_path, first_output)
        history = first_output / "event_history.json"
        path, output = self.bundle([self.positive], {"history": {"path": str(history), "sha256": file_hash(history)}})
        summary = execute(path, output)
        self.assertEqual(8, summary["metrics"]["event_count"])
        state = load_json(output / "facility_states.json")
        self.assertEqual("suspected_recurrence", state["facilities"][self.facility]["status"])
        self.assertEqual(7, len(load_json(history)["entries"]))
        changed = deepcopy(self.request)
        changed["recurrence_policy"]["minimum_delay_s"] = 0
        processor = self.processor([], changed)
        with self.assertRaises(OperationsError) as caught:
            processor.replay(load_json(history))
        self.assertEqual("HISTORY_POLICY_CHANGED", caught.exception.code)

    def test_history_tampering_is_detected(self):
        processor = self.processor()
        history = deepcopy(processor.history())
        history["entries"][0]["event"]["basis"] = "tampered"
        target = self.processor([])
        with self.assertRaises(OperationsError) as caught:
            target.replay(history)
        self.assertEqual("HISTORY_HASH_MISMATCH", caught.exception.code)

    def test_no_future_window_remains_pending_without_fabricated_schedule(self):
        path, output = self.bundle(changes={"as_of_utc": "2026-11-12T00:28:20Z"})
        summary = execute(path, output)
        state = load_json(output / "facility_states.json")["facilities"][self.facility]
        self.assertEqual(0, summary["metrics"]["scheduled_observation_count"])
        self.assertEqual("waiting_no_feasible_window", state["followup_schedule_status"])
        self.assertIn("NO_FEASIBLE_FOLLOWUP_WINDOW", state["pending_reasons"])

    def test_mismatched_operations_run_cannot_retag_existing_sources(self):
        path, output = self.bundle(changes={"run_id": "new-unrelated-run"})
        original = file_hash(self.fixture / "scheduling_request.json")
        with self.assertRaises(OperationsError) as caught:
            execute(path, output)
        self.assertEqual("OPERATIONS_RUN_MISMATCH", caught.exception.code)
        self.assertEqual(original, file_hash(self.fixture / "scheduling_request.json"))

    def test_existing_output_and_outside_module_cli_rejection_do_not_write(self):
        path, output = self.bundle()
        output.mkdir()
        sentinel = output / "keep.bin"
        sentinel.write_bytes(b"existing output must remain untouched")
        before = {p.name: p.read_bytes() for p in output.iterdir()}
        process = subprocess.run([sys.executable, str(ROOT / "operations_demo/run.py"), "--input", str(path), "--output", str(output)],
                                 capture_output=True, text=True, timeout=60)
        self.assertEqual(2, process.returncode)
        self.assertEqual(before, {p.name: p.read_bytes() for p in output.iterdir()})
        outside = ROOT.parent / f"forbidden-operations-{uuid4().hex}"
        process = subprocess.run([sys.executable, str(ROOT / "operations_demo/run.py"), "--input", str(path), "--output", str(outside)],
                                 capture_output=True, text=True, timeout=60)
        self.assertEqual(2, process.returncode)
        self.assertFalse(outside.exists())


if __name__ == "__main__":
    unittest.main()
