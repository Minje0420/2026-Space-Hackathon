"""Adapter tests use simulated subprocess results, not physical integration evidence."""
from copy import deepcopy
from datetime import datetime, timezone
import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import write_artifact
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json
from operations_demo.external_runner import ReplayError, replay_external


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class ExternalReplayTests(unittest.TestCase):
    def setUp(self):
        (ROOT / "outputs").mkdir(exist_ok=True)
        self.base = ROOT / "outputs" / ("external_adapter_tests_" + uuid4().hex)
        self.base.mkdir()
        self.addCleanup(self.clean_owned_directory)
        self.request = load_json(ROOT / "examples/request.json")
        self.request["run_id"] = "unit-adapter-test"
        self.request["inputs"].pop("power_feedback", None)
        self.request_path = self.base / "request.json"
        for ref in self.request["inputs"].values():
            target = self.base / Path(ref["path"]).name
            shutil.copyfile(ROOT / "examples" / ref["path"], target)
            ref.update(path=str(target), source_kind="derived", sha256=file_hash(target),
                       mission_sha256=canonical_hash(self.request["mission"]),
                       contract_sha256=contract_hash(), source_run_id=self.request["run_id"])
        save(self.request_path, self.request)
        self.schedule = [{"observation_id": "test-observation-A1", "satellite_id": "sat-A",
                          "facility_id": "fixture-facility-001", "window_id": "window-A1",
                          "start_s": 100., "end_s": 180., "mode": "inspection", "priority_score": 1.}]
        self.schedule_path = self.base / "schedule.csv"
        write_artifact(self.schedule_path, "observation_schedule", self.schedule)
        self.parameters = {"solar_pointing_model": "ideal_sun_tracking", "attitude_power_coupling": "not_modelled",
                           "maneuver_energy_basis": "incremental_bus_wh_above_baseline",
                           "usable_energy_basis": "deliverable_bus_wh_above_soc_floor", "unit_test_only": True}
        self.parameters_path = self.base / "power_parameters.json"
        save(self.parameters_path, self.parameters)
        self.cli = self.base / "unit_test_validator.py"
        self.cli.write_text("# Simulated in unit tests; never real validation evidence.\n", encoding="utf-8")
        self.config = {"case_id": "adapter-unit-case",
                       "adcs": {"python": sys.executable, "cli": str(self.cli)},
                       "power": {"python": sys.executable, "cli": str(self.cli)},
                       "source_results": {}}
        ephemeris = self.base / "test_ephemeris.csv"
        ephemeris.write_text("unit_test_placeholder_only\n", encoding="utf-8")
        self.config["artifacts"] = {"ephemeris": {"path": str(ephemeris), "sha256": file_hash(ephemeris),
            "artifact_type": "ephemeris", "source_kind": "derived", "source_run_id": self.request["run_id"],
            "mission_sha256": canonical_hash(self.request["mission"]), "contract_sha256": contract_hash()}}
        for module, operation, names, parameters in (
                ("adcs", "analyze", ["maneuver_estimates", "tracking_capability"], {}),
                ("power", "budget", ["energy_budget"], self.parameters)):
            directory = self.base / "source_results" / (module + "_" + operation)
            directory.mkdir(parents=True)
            artifacts = {}
            for name in names:
                path = directory / (name + ".csv")
                shutil.copyfile(self.request["inputs"][name]["path"], path)
                artifacts[name] = {"path": path.name, "artifact_type": name, "sha256": file_hash(path), "source_kind": "derived"}
            input_refs = {"ephemeris": self.config["artifacts"]["ephemeris"]}
            if module == "adcs":
                input_refs["observation_windows"] = self.request["inputs"]["observation_windows"]
            provenance = [{"name": name, "artifact_type": ref["artifact_type"], "path": ref["path"],
                           "sha256": ref["sha256"], "source_kind": ref["source_kind"]}
                          for name, ref in input_refs.items()]
            result = self.manifest(module, operation, parameters, artifacts, provenance)
            path = directory / "result.json"
            save(path, result)
            self.config["source_results"]["adcs" if module == "adcs" else "power_budget"] = {"path": str(path), "sha256": file_hash(path)}

    def clean_owned_directory(self):
        target = self.base.resolve()
        if not target.is_relative_to((ROOT / "outputs").resolve()) or not target.name.startswith("external_adapter_tests_"):
            raise RuntimeError("Refusing cleanup outside owned adapter test directory")
        shutil.rmtree(target)

    def manifest(self, module, operation, parameters, artifacts, inputs=None):
        return {"schema_version": "1.1.0", "run_id": self.request["run_id"], "module": module,
                "operation": operation, "mode": "model", "status": "completed", "implementation_status": "implemented",
                "validation": {"interface": "passed", "science": "not_assessed"},
                "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "mission_sha256": canonical_hash(self.request["mission"]),
                "contract_sha256": contract_hash(), "inputs": inputs or [], "artifacts": artifacts,
                "summary": "SIMULATED UNIT TEST RESULT, not a numerical validation.",
                "parameters": parameters, "parameters_sha256": canonical_hash(parameters)}

    def fake_validator(self, command, **kwargs):
        self.assertIs(kwargs["shell"], False)
        self.assertEqual("1", kwargs["env"]["PYTHONDONTWRITEBYTECODE"])
        packet = load_json(command[command.index("--input") + 1])
        output = Path(command[command.index("--output") + 1])
        output.mkdir()
        trace = output / "unit_evidence.json"
        save(trace, {"test_only": True})
        module = output.name
        metrics = {"exact_schedule_replayed": True}
        if module == "adcs":
            metrics["observations"] = [{**r, "passed": True} for r in self.schedule]
        else:
            metrics.update(feasible=True, requires_replan=False)
        value = {"validation_schema_version": "1.0", "module": module, "run_id": packet["run_id"],
                 "invocation_id": packet["invocation_id"],
                 "case_id": packet["case_id"], "status": "passed", "validation_kind": "numerical_replay",
                 "tool_versions": {"unit_test_simulator": "1"}, "input_hashes": packet["input_hashes"],
                 "criteria": {"unit_test_assertion": True}, "metrics": metrics,
                 "artifacts": {"trace": {"path": trace.name, "sha256": file_hash(trace)}},
                 "limitations": ["This is a mocked unit test, not numerical evidence."]}
        save(output / "validation_summary.json", value)
        return subprocess.CompletedProcess(command, 0, "", "")

    def invoke(self, config=None):
        return replay_external(self.request_path, self.schedule_path, self.parameters_path,
                               self.config if config is None else config, self.base / "output")

    def configure_failure_refresh(self):
        self.config["previous_failure"] = {"schedule_sha256": file_hash(self.schedule_path),
            "energy_budget_sha256": self.request["inputs"]["energy_budget"]["sha256"],
            "power_assessment_sha256": "a" * 64}
        self.config["budget_refresh"] = {"python": sys.executable, "cli": str(self.cli)}
        ephemeris = self.base / "test_ephemeris.csv"
        ephemeris.write_text("unit_test_placeholder_only\n", encoding="utf-8")
        self.config["artifacts"] = {"ephemeris": {"path": str(ephemeris), "sha256": file_hash(ephemeris),
            "artifact_type": "ephemeris", "source_kind": "derived", "source_run_id": self.request["run_id"],
            "mission_sha256": canonical_hash(self.request["mission"]), "contract_sha256": contract_hash()}}

    def fake_with_refresh(self, command, **kwargs):
        payload = load_json(command[command.index("--input") + 1])
        if "module" not in payload:
            return self.fake_validator(command, **kwargs)
        output = Path(command[command.index("--output") + 1])
        output.mkdir()
        if payload["module"] == "power":
            name, source = "energy_budget", Path(self.request["inputs"]["energy_budget"]["path"])
        else:
            name, source = "observation_schedule", self.schedule_path
        artifact = output / (name + ".csv")
        shutil.copyfile(source, artifact)
        artifacts = {name: {"path": artifact.name, "artifact_type": name,
                           "source_kind": "derived", "sha256": file_hash(artifact)}}
        if payload["module"] == "scheduling":
            decisions = output / "scheduling_decisions.json"
            save(decisions, {"decisions": []})
            artifacts["scheduling_decisions"] = {"path": decisions.name,
                "artifact_type": "scheduling_decisions", "source_kind": "derived", "sha256": file_hash(decisions)}
        provenance = [{"name": key, "artifact_type": value["artifact_type"], "path": value["path"],
                       "sha256": value["sha256"], "source_kind": value["source_kind"]}
                      for key, value in payload["inputs"].items()]
        save(output / "result.json", self.manifest(payload["module"], payload["operation"],
                                                   payload["parameters"], artifacts, provenance))
        return subprocess.CompletedProcess(command, 0, "", "")

    def test_missing_cli_remains_pending_and_writes_standard_summary(self):
        self.config["adcs"]["cli"] = str(self.base / "not_installed.py")
        self.config["power"]["cli"] = str(self.base / "not_installed_either.py")
        with patch("operations_demo.external_runner.subprocess.run") as process:
            result = self.invoke()
        process.assert_not_called()
        self.assertEqual("blocked", result["status"])
        self.assertFalse(result["metrics"]["external_validation_passed"])
        self.assertTrue((self.base / "output/validation_summary.json").is_file())

    def test_both_exact_bound_results_required_for_candidate_status(self):
        with patch("operations_demo.external_runner.subprocess.run", side_effect=self.fake_validator) as process:
            result = self.invoke()
        self.assertEqual(2, process.call_count)
        self.assertEqual("passed", result["status"], result.get("error"))
        self.assertEqual("externally_verified_candidate", result["metrics"]["candidate_status"])
        self.assertTrue(result["metrics"]["external_validation_passed"])
        self.assertFalse(result["metrics"]["freshness_required"])
        self.assertIsNone(result["metrics"]["fresh_after_failure"])
        self.assertEqual(file_hash(self.schedule_path), result["input_hashes"]["observation_schedule"])

    def test_exit_zero_with_changed_schedule_hash_is_rejected(self):
        def wrong(command, **kwargs):
            response = self.fake_validator(command, **kwargs)
            output = Path(command[command.index("--output") + 1])
            path = output / "validation_summary.json"
            value = load_json(path)
            value["input_hashes"]["observation_schedule"] = "0" * 64
            save(path, value)
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=wrong):
            result = self.invoke()
        self.assertEqual("failed", result["status"])
        self.assertIn("hash mismatch", result["error"])

    def test_replay_of_shifted_intervals_does_not_validate_same_candidate(self):
        def shifted(command, **kwargs):
            response = self.fake_validator(command, **kwargs)
            output = Path(command[command.index("--output") + 1])
            if output.name == "adcs":
                value = load_json(output / "validation_summary.json")
                value["metrics"]["observations"][0]["start_s"] += 1
                save(output / "validation_summary.json", value)
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=shifted):
            result = self.invoke()
        self.assertEqual("failed", result["status"])
        self.assertIn("exact unchanged schedule", result["error"])

    def test_fixture_inputs_never_become_real_replay(self):
        self.request["inputs"]["energy_budget"]["source_kind"] = "fixture"
        save(self.request_path, self.request)
        with patch("operations_demo.external_runner.subprocess.run") as process:
            result = self.invoke()
        process.assert_not_called()
        self.assertEqual("blocked", result["status"])
        self.assertIn("fixture", result["error"])

    def test_budget_and_verify_power_parameters_must_be_identical(self):
        self.parameters["unit_test_only"] = "changed after budget"
        save(self.parameters_path, self.parameters)
        with patch("operations_demo.external_runner.subprocess.run") as process:
            result = self.invoke()
        process.assert_not_called()
        self.assertEqual("failed", result["status"])
        self.assertIn("same power parameters", result["error"])

    def test_old_failure_requires_real_refresh_configuration(self):
        self.config["previous_failure"] = {"schedule_sha256": file_hash(self.schedule_path),
            "energy_budget_sha256": self.request["inputs"]["energy_budget"]["sha256"],
            "power_assessment_sha256": "a" * 64}
        with patch("operations_demo.external_runner.subprocess.run") as process:
            result = self.invoke()
        process.assert_not_called()
        self.assertEqual("blocked", result["status"])
        self.assertIn("fresh budget subprocess", result["error"])

    def test_changed_schedule_hash_without_refresh_cannot_clear_failure(self):
        self.config["previous_failure"] = {"schedule_sha256": "b" * 64,
            "energy_budget_sha256": self.request["inputs"]["energy_budget"]["sha256"],
            "power_assessment_sha256": "a" * 64}
        with patch("operations_demo.external_runner.subprocess.run") as process:
            result = self.invoke()
        process.assert_not_called()
        self.assertEqual("blocked", result["status"])
        self.assertIn("fresh budget subprocess", result["error"])

    def test_missing_source_manifests_does_not_establish_integration(self):
        self.config["source_results"] = {}
        with patch("operations_demo.external_runner.subprocess.run", side_effect=self.fake_validator):
            result = self.invoke()
        self.assertEqual("blocked", result["status"])
        self.assertFalse(result["metrics"]["external_validation_passed"])

    def test_fresh_invocations_can_legitimately_reproduce_identical_budget_and_schedule_bytes(self):
        self.configure_failure_refresh()
        with patch("operations_demo.external_runner.subprocess.run", side_effect=self.fake_with_refresh) as process:
            result = self.invoke()
        self.assertEqual("passed", result["status"], result.get("error"))
        self.assertEqual(4, process.call_count)  # budget, plan, ADCS replay, power replay
        self.assertTrue(result["criteria"]["fresh_budget_and_schedule_invocations"])
        self.assertEqual(self.config["previous_failure"]["schedule_sha256"], result["input_hashes"]["observation_schedule"])
        self.assertEqual(self.config["previous_failure"]["energy_budget_sha256"], result["input_hashes"]["energy_budget"])

    def test_cached_budget_result_is_rejected_despite_successful_process_exit(self):
        self.configure_failure_refresh()
        def cached(command, **kwargs):
            response = self.fake_with_refresh(command, **kwargs)
            path = Path(command[command.index("--output") + 1]) / "result.json"
            if path.is_file():
                value = load_json(path)
                value["created_at_utc"] = "2000-01-01T00:00:00Z"
                save(path, value)
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=cached):
            result = self.invoke()
        self.assertEqual("failed", result["status"])
        self.assertIn("old result", result["error"])

    def test_old_validator_summary_nonce_cannot_confirm_new_replay(self):
        def stale(command, **kwargs):
            response = self.fake_validator(command, **kwargs)
            path = Path(command[command.index("--output") + 1]) / "validation_summary.json"
            value = load_json(path)
            value["invocation_id"] = "a-previous-invocation"
            save(path, value)
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=stale):
            result = self.invoke()
        self.assertEqual("failed", result["status"])
        self.assertIn("stale invocation", result["error"])

    def test_pending_validator_is_not_promoted_by_process_success(self):
        def pending(command, **kwargs):
            response = self.fake_validator(command, **kwargs)
            output = Path(command[command.index("--output") + 1])
            value = load_json(output / "validation_summary.json")
            value["status"] = "blocked"
            save(output / "validation_summary.json", value)
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=pending):
            result = self.invoke()
        self.assertEqual("blocked", result["status"])
        self.assertFalse(result["metrics"]["external_validation_passed"])

    def test_artifact_tampering_is_detected(self):
        def tampered(command, **kwargs):
            response = self.fake_validator(command, **kwargs)
            output = Path(command[command.index("--output") + 1])
            (output / "unit_evidence.json").write_text("tampered", encoding="utf-8")
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=tampered):
            result = self.invoke()
        self.assertEqual("failed", result["status"])
        self.assertIn("Evidence hash mismatch", result["error"])

    def test_output_must_stay_inside_scheduling(self):
        with self.assertRaises(ReplayError):
            replay_external(self.request_path, self.schedule_path, self.parameters_path,
                            self.config, ROOT.parent / "forbidden_adapter_output")

    def test_explicitly_pending_validator_is_not_invoked(self):
        self.config["adcs"].update(enabled=False, pending_reason="Awaiting compatible output-root protocol")
        with patch("operations_demo.external_runner.subprocess.run", side_effect=self.fake_validator) as process:
            result = self.invoke()
        self.assertEqual(1, process.call_count)
        self.assertEqual("blocked", result["status"])
        self.assertEqual("not_run", result["adapter_results"]["adcs"]["status"])
        self.assertIn("output-root", result["adapter_results"]["adcs"]["reason"])

    def test_additional_artifact_cannot_escape_output_using_its_name(self):
        self.config["artifacts"] = {"../../outside": {
            "path": self.request["inputs"]["energy_budget"]["path"],
            "sha256": self.request["inputs"]["energy_budget"]["sha256"],
            "artifact_type": "energy_budget", "source_kind": "derived"}}
        with patch("operations_demo.external_runner.subprocess.run") as process:
            result = self.invoke()
        process.assert_not_called()
        self.assertFalse(result["metrics"]["external_validation_passed"])
        self.assertIn("declared contract artifact", result["error"])
        self.assertFalse((self.base / "outside.csv").exists())

    def change_source(self, name, change):
        reference = self.config["source_results"][name]
        path = Path(reference["path"])
        value = load_json(path)
        change(value)
        save(path, value)
        reference["sha256"] = file_hash(path)

    def assert_source_rejected(self):
        with patch("operations_demo.external_runner.subprocess.run") as process:
            result = self.invoke()
        process.assert_not_called()
        self.assertFalse(result["metrics"]["external_validation_passed"])
        return result

    def test_producer_adcs_input_window_hash_must_match_staged_window(self):
        self.change_source("adcs", lambda value: next(row for row in value["inputs"]
            if row["artifact_type"] == "observation_windows").update(sha256="0" * 64))
        result = self.assert_source_rejected()
        self.assertIn("Source input hash mismatch: observation_windows", result["error"])

    def test_producer_adcs_ephemeris_must_match_explicit_staged_ephemeris(self):
        self.change_source("adcs", lambda value: next(row for row in value["inputs"]
            if row["artifact_type"] == "ephemeris").update(sha256="0" * 64))
        self.assertIn("Source input hash mismatch: ephemeris", self.assert_source_rejected()["error"])

    def test_producer_budget_ephemeris_must_match_explicit_staged_ephemeris(self):
        self.change_source("power_budget", lambda value: value["inputs"][0].update(sha256="0" * 64))
        self.assertIn("Source input hash mismatch: ephemeris", self.assert_source_rejected()["error"])

    def test_producer_fixture_input_is_rejected_even_with_matching_hash(self):
        self.change_source("power_budget", lambda value: value["inputs"][0].update(source_kind="fixture"))
        self.assertIn("not derived", self.assert_source_rejected()["error"])

    def test_producer_synthetic_input_is_not_promoted_by_derived_outputs(self):
        self.change_source("adcs", lambda value: value["inputs"][0].update(source_kind="synthetic"))
        self.assertIn("not derived", self.assert_source_rejected()["error"])

    def test_missing_producer_input_lineage_is_rejected(self):
        self.change_source("adcs", lambda value: value.update(inputs=[]))
        self.assertIn("mandatory input lineage", self.assert_source_rejected()["error"])

    def test_duplicate_producer_input_lineage_is_rejected(self):
        self.change_source("adcs", lambda value: value["inputs"].append(deepcopy(value["inputs"][0])))
        self.assertIn("Duplicate source input", self.assert_source_rejected()["error"])

    def test_producer_input_alias_type_identity_is_bound(self):
        self.change_source("adcs", lambda value: value["inputs"][0].update(name="observation_windows"))
        self.assertIn("alias/type identity", self.assert_source_rejected()["error"])

    def test_fresh_schedule_must_use_requested_parameters(self):
        self.configure_failure_refresh()
        def changed(command, **kwargs):
            response = self.fake_with_refresh(command, **kwargs)
            path = Path(command[command.index("--output") + 1]) / "result.json"
            if path.parent.name == "fresh_schedule":
                result = load_json(path)
                result["parameters"] = {"unrelated_problem": True}
                result["parameters_sha256"] = canonical_hash(result["parameters"])
                save(path, result)
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=changed) as process:
            result = self.invoke()
        self.assertEqual(2, process.call_count)
        self.assertEqual("failed", result["status"])
        self.assertIn("requested parameters mismatch", result["error"])

    def test_fresh_schedule_needs_complete_requested_input_lineage(self):
        self.configure_failure_refresh()
        def missing(command, **kwargs):
            response = self.fake_with_refresh(command, **kwargs)
            path = Path(command[command.index("--output") + 1]) / "result.json"
            if path.parent.name == "fresh_schedule":
                result = load_json(path)
                result["inputs"] = []
                save(path, result)
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=missing) as process:
            result = self.invoke()
        self.assertEqual(2, process.call_count)
        self.assertEqual("failed", result["status"])
        self.assertIn("mandatory input lineage", result["error"])

    def fake_power_verify(self, command, **kwargs):
        payload = load_json(command[command.index("--input") + 1])
        if payload.get("module") != "power":
            return self.fake_validator(command, **kwargs)
        output = Path(command[command.index("--output") + 1])
        output.mkdir()
        assessment = output / "power_assessment.json"
        save(assessment, {"feasible": True, "requires_replan": False, "violations": [],
                          "note": "MOCK acceptance test, not physical simulation."})
        timeline = output / "power_timeline.csv"
        timeline.write_text("unit-test trace only\n", encoding="utf-8")
        artifacts = {name: {"path": path.name, "artifact_type": name, "source_kind": "derived", "sha256": file_hash(path)}
                     for name, path in (("power_assessment", assessment), ("power_timeline", timeline))}
        provenance = [{"name": name, "artifact_type": ref["artifact_type"], "path": ref["path"],
                       "sha256": ref["sha256"], "source_kind": ref["source_kind"]}
                      for name, ref in payload["inputs"].items()]
        save(output / "result.json", self.manifest("power", "verify", payload["parameters"], artifacts, provenance))
        return subprocess.CompletedProcess(command, 0, "", "")

    def test_power_verify_requires_derived_input_and_output_provenance(self):
        self.config["power"]["protocol"] = "power_verify"
        def fixture(command, **kwargs):
            response = self.fake_power_verify(command, **kwargs)
            output = Path(command[command.index("--output") + 1])
            if output.name == "power":
                value = load_json(output / "result.json")
                for ref in value["inputs"]:
                    ref["source_kind"] = "fixture"
                for ref in value["artifacts"].values():
                    ref["source_kind"] = "fixture"
                save(output / "result.json", value)
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=fixture):
            result = self.invoke()
        self.assertEqual("failed", result["status"])
        self.assertFalse(result["metrics"]["external_validation_passed"])
        self.assertIn("not derived", result["error"])

    def test_power_verify_fixture_output_alone_is_rejected(self):
        self.config["power"]["protocol"] = "power_verify"
        def fixture_output(command, **kwargs):
            response = self.fake_power_verify(command, **kwargs)
            output = Path(command[command.index("--output") + 1])
            if output.name == "power":
                value = load_json(output / "result.json")
                value["artifacts"]["power_assessment"]["source_kind"] = "fixture"
                save(output / "result.json", value)
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=fixture_output):
            result = self.invoke()
        self.assertEqual("failed", result["status"])
        self.assertIn("not derived", result["error"])

    def test_valid_power_verify_model_result_retains_partial_success(self):
        self.config["power"]["protocol"] = "power_verify"
        with patch("operations_demo.external_runner.subprocess.run", side_effect=self.fake_power_verify):
            result = self.invoke()
        self.assertEqual("passed", result["status"], result.get("error"))
        self.assertIs(result["metrics"]["power_feasible"], True)

    def test_future_power_result_cannot_satisfy_freshness(self):
        self.config["power"]["protocol"] = "power_verify"
        def future(command, **kwargs):
            response = self.fake_power_verify(command, **kwargs)
            output = Path(command[command.index("--output") + 1])
            if output.name == "power":
                value = load_json(output / "result.json")
                value["created_at_utc"] = "2099-01-01T00:00:00Z"
                save(output / "result.json", value)
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=future):
            result = self.invoke()
        self.assertEqual("failed", result["status"])
        self.assertIn("future result timestamp", result["error"])

    def test_validation_exit_two_without_summary_is_pending(self):
        def unavailable(command, **kwargs):
            output = Path(command[command.index("--output") + 1])
            if output.name == "adcs":
                return subprocess.CompletedProcess(command, 2, "", "Runtime unavailable: blocked")
            return self.fake_validator(command, **kwargs)
        with patch("operations_demo.external_runner.subprocess.run", side_effect=unavailable):
            result = self.invoke()
        self.assertEqual("blocked", result["status"])
        self.assertEqual("pending_external_validation", result["metrics"]["candidate_status"])
        self.assertFalse(result["metrics"]["external_validation_passed"])

    def test_validation_exit_two_with_bound_blocked_summary_is_pending(self):
        def unavailable(command, **kwargs):
            response = self.fake_validator(command, **kwargs)
            output = Path(command[command.index("--output") + 1])
            if output.name == "adcs":
                value = load_json(output / "validation_summary.json")
                value["status"] = "blocked"
                value["artifacts"] = {}
                value["metrics"] = {}
                save(output / "validation_summary.json", value)
                return subprocess.CompletedProcess(command, 2, "", "Runtime unavailable")
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=unavailable):
            result = self.invoke()
        self.assertEqual("blocked", result["status"])

    def test_validation_exit_two_does_not_accept_malformed_summary(self):
        def malformed(command, **kwargs):
            response = self.fake_validator(command, **kwargs)
            output = Path(command[command.index("--output") + 1])
            if output.name == "adcs":
                value = load_json(output / "validation_summary.json")
                value.update(status="blocked", invocation_id="wrong-invocation")
                save(output / "validation_summary.json", value)
                return subprocess.CompletedProcess(command, 2, "", "Runtime unavailable")
            return response
        with patch("operations_demo.external_runner.subprocess.run", side_effect=malformed):
            result = self.invoke()
        self.assertEqual("failed", result["status"])
        self.assertIn("stale invocation", result["error"])


if __name__ == "__main__":
    unittest.main()
