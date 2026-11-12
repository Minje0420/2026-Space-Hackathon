"""Contract, isolated delivery, pipeline routing and failure-mode checks."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from uuid import uuid4
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEST_ROOT = ROOT / ".test_tmp"
TEST_ROOT.mkdir(exist_ok=True)
if not TEST_ROOT.resolve().is_relative_to(ROOT.resolve()):
    raise RuntimeError("Test temporary files must remain inside this workspace")


class WorkspaceTempDirectory:
    """Use inherited directory ACLs, including on Windows Python 3.13+.

    tempfile's restrictive Windows mode can exclude a managed sandbox identity.
    These test folders contain only synthetic fixtures, under a checked root.
    """

    def __init__(self, prefix="case-"):
        self.path = (TEST_ROOT / (prefix + uuid4().hex)).resolve()
        if not self.path.is_relative_to(TEST_ROOT.resolve()):
            raise RuntimeError("Temporary test path leaves the workspace")
        self.path.mkdir()
        self.name = str(self.path)

    def __enter__(self):
        return self.name

    def __exit__(self, *_):
        self.cleanup()

    def cleanup(self):
        target = self.path.resolve()
        if not target.is_relative_to(TEST_ROOT.resolve()) or target == TEST_ROOT.resolve():
            raise RuntimeError("Refusing cleanup outside the test directory")
        if target.exists():
            shutil.rmtree(target)
from interface_sdk.errors import InterfaceError
from interface_sdk.runtime import load_inputs, run_module, write_json, write_artifact
from interface_sdk.semantics import validate_relations
from interface_sdk.validation import (contract_hash, get_contract, load_json, read_artifact,
                                     validate_artifact, validate_json)
from run_pipeline import verify_result
from tools.package_modules import EXCLUDED, EXCLUDED_GLOBS, excluded_name, package
from tools.sync_interfaces import MODULES, synchronize


def command(script, *arguments, cwd=None):
    return subprocess.run([sys.executable, "-X", "utf8", str(script), *map(str, arguments)],
                          cwd=cwd or ROOT, text=True, encoding="utf-8", capture_output=True, timeout=90)


class ContractTests(unittest.TestCase):
    def test_all_examples_validate(self):
        for module in MODULES:
            for path in (ROOT / module / "examples").glob("request*.json"):
                with self.subTest(module=module, request=path.name):
                    load_inputs(load_json(path), path)

    def test_bundles_match_authoritative_contracts_and_sdk(self):
        self.assertEqual([], synchronize(check=True))

    def test_version_mismatch_is_explicit(self):
        request = load_json(ROOT / "orbit/examples/request.json")
        request["schema_version"] = "9.0.0"
        with self.assertRaises(InterfaceError) as caught:
            load_inputs(request, ROOT / "orbit/examples/request.json")
        self.assertEqual("VERSION_MISMATCH", caught.exception.code)

    def test_input_tampering_is_rejected(self):
        path = ROOT / "adcs/examples/request.json"
        request = load_json(path)
        request["inputs"]["ephemeris"]["sha256"] = "0" * 64
        with self.assertRaises(InterfaceError) as caught:
            load_inputs(request, path)
        self.assertEqual("INPUT_HASH_MISMATCH", caught.exception.code)

    def test_mission_and_run_mismatch_are_rejected(self):
        path = ROOT / "adcs/examples/request.json"
        original = load_json(path)
        for field, replacement, code in [("mission_sha256", "0" * 64, "MISSION_MISMATCH"),
                                          ("source_run_id", "another-run", "RUN_MISMATCH"),
                                          ("contract_sha256", "0" * 64, "CONTRACT_MISMATCH")]:
            with self.subTest(field=field):
                request = deepcopy(original)
                request["inputs"]["ephemeris"][field] = replacement
                with self.assertRaises(InterfaceError) as caught:
                    load_inputs(request, path)
                self.assertEqual(code, caught.exception.code)

    def test_nonfinite_numeric_cells_are_rejected(self):
        row = read_artifact(ROOT / "power/examples/fixtures/budget/energy_budget.csv", "energy_budget")[0]
        for value in (float("nan"), float("inf"), -0.1, 1.1, True):
            with self.subTest(value=value):
                changed = {**row, "soc_fraction": value}
                with self.assertRaises(InterfaceError):
                    validate_artifact([changed], "energy_budget")

    def test_duplicate_keys_and_unknown_columns_are_rejected(self):
        rows = read_artifact(ROOT / "orbit/examples/fixtures/analyze/observation_windows.csv", "observation_windows")
        with self.assertRaises(InterfaceError):
            validate_artifact([rows[0], rows[0]], "observation_windows")
        with self.assertRaises(InterfaceError):
            validate_artifact([{**rows[0], "unversioned_column": 1}], "observation_windows")

    def test_duplicate_json_keys_and_nonstandard_numbers_are_rejected(self):
        with WorkspaceTempDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            for raw in ('{"a":1,"a":2}', '{"a":NaN}'):
                path.write_text(raw, encoding="utf-8")
                with self.assertRaises(InterfaceError):
                    load_json(path)

    def test_utc_and_frame_conventions_are_enforced(self):
        request = load_json(ROOT / "orbit/examples/request.json")
        for key, value in [("epoch_utc", "2026-11-12T09:00:00+09:00"), ("position_frame", "TEME")]:
            changed = deepcopy(request)
            changed["mission"][key] = value
            with self.assertRaises(InterfaceError):
                validate_json(changed, "request.schema.json")

    def test_null_enhancement_cells_roundtrip(self):
        with WorkspaceTempDirectory() as tmp:
            path = Path(tmp) / "enhancement.csv"
            rows = [{"row": 0, "column": 0, "enhancement_ppm_m": None}]
            write_artifact(path, "enhancement_grid", rows)
            self.assertEqual(rows, read_artifact(path, "enhancement_grid"))

    def test_optional_reference_mask_is_not_required(self):
        path = ROOT / "methane/examples/request.json"
        request = load_json(path)
        del request["inputs"]["reference_mask"]
        load_inputs(request, path)

    def test_csv_header_order_is_enforced(self):
        with WorkspaceTempDirectory() as tmp:
            path = Path(tmp) / "grid.csv"
            path.write_text("column,row,enhancement_ppm_m\n0,0,1\n", encoding="utf-8")
            with self.assertRaises(InterfaceError):
                read_artifact(path, "enhancement_grid")


class RelationalTests(unittest.TestCase):
    def setUp(self):
        self.request = load_json(ROOT / "scheduling/examples/request.json")
        _, self.data, _ = load_inputs(self.request, ROOT / "scheduling/examples/request.json")
        self.schedule = read_artifact(ROOT / "scheduling/examples/fixtures/plan/observation_schedule.csv", "observation_schedule")

    def test_outside_window_and_overlap_are_rejected(self):
        altered = deepcopy(self.schedule)
        altered[0]["start_s"] = 0
        with self.assertRaises(InterfaceError):
            validate_relations(self.request, {**self.data, "observation_schedule": altered})
        altered = deepcopy(self.schedule)
        altered[1] = {**altered[0], "observation_id": "overlap", "start_s": altered[0]["start_s"] + 1}
        with self.assertRaises(InterfaceError):
            validate_relations(self.request, {**self.data, "observation_schedule": altered})

    def test_missing_maneuver_cost_is_rejected(self):
        with self.assertRaises(InterfaceError):
            validate_relations(self.request, {**self.data, "maneuver_estimates": [], "observation_schedule": self.schedule})

    def test_empty_visibility_table_cannot_produce_a_schedule(self):
        with self.assertRaises(InterfaceError):
            validate_relations(self.request, {**self.data, "observation_windows": [], "observation_schedule": self.schedule})

    def test_scheduled_duration_must_fit_tracking_capability(self):
        data = deepcopy(self.data)
        data["tracking_capability"][0]["max_tracking_s"] = 1
        with self.assertRaises(InterfaceError):
            validate_relations(self.request, {**data, "observation_schedule": self.schedule})

    def test_detection_summary_matches_its_candidate_table(self):
        metadata = load_json(ROOT / "methane/examples/input/grid_metadata.json")
        summary = load_json(ROOT / "methane/examples/fixtures/detect/detection_summary.json")
        with self.assertRaises(InterfaceError):
            validate_relations(self.request, {"grid_metadata": metadata, "plume_candidates": [], "detection_summary": summary})

    def test_unknown_facility_and_impossible_duration_are_rejected(self):
        altered = deepcopy(self.data)
        altered["observation_windows"][0]["facility_id"] = "unknown"
        with self.assertRaises(InterfaceError):
            validate_relations(self.request, altered)
        altered = deepcopy(self.data)
        altered["tracking_capability"][0]["max_tracking_s"] = 10000
        with self.assertRaises(InterfaceError):
            validate_relations(self.request, altered)

    def test_incomplete_grid_is_rejected(self):
        metadata = load_json(ROOT / "methane/examples/input/grid_metadata.json")
        with self.assertRaises(InterfaceError):
            validate_relations(self.request, {"grid_metadata": metadata,
                                              "enhancement_grid": [{"row": 0, "column": 0, "enhancement_ppm_m": 1}]})


class DeliveryTests(unittest.TestCase):
    def test_a_replacement_model_returns_data_through_the_same_interface(self):
        def adapter(request, inputs):
            # Deliberately a test adapter, not a scientific orbit implementation.
            return {name: read_artifact(ROOT / "orbit/examples/fixtures/analyze" /
                                        get_contract()["artifacts"][name]["filename"], name)
                    for name in ("ephemeris", "observation_windows")}
        with WorkspaceTempDirectory() as tmp:
            result = run_module("orbit", ROOT / "orbit", ROOT / "orbit/examples/request.json",
                                Path(tmp) / "model", "model", adapter)
            self.assertEqual("model", result["mode"])
            self.assertEqual("implemented", result["implementation_status"])
            self.assertEqual("not_assessed", result["validation"]["science"])
            self.assertTrue((Path(tmp) / "model/observation_windows.csv").exists())

    def test_invalid_model_output_is_rejected_before_publishing_a_result(self):
        with WorkspaceTempDirectory() as tmp:
            output = Path(tmp) / "bad-model"
            with self.assertRaises(InterfaceError):
                run_module("orbit", ROOT / "orbit", ROOT / "orbit/examples/request.json",
                           output, "model", lambda request, inputs: {"ephemeris": []})
            self.assertFalse((output / "result.json").exists())

    def test_each_module_runs_in_an_isolated_directory_with_spaces_and_korean(self):
        with WorkspaceTempDirectory(prefix="methane delivery ") as tmp:
            for module in MODULES:
                with self.subTest(module=module):
                    target = Path(tmp) / ("팀원 " + module)
                    shutil.copytree(ROOT / module, target,
                                    ignore=shutil.ignore_patterns(*EXCLUDED, *EXCLUDED_GLOBS))
                    process = command(target / "run.py", "--mode", "fixture", "--output", target / "result", cwd=Path(tmp))
                    self.assertEqual(0, process.returncode, process.stderr)
                    result = load_json(target / "result/result.json")
                    self.assertEqual("scaffold", result["implementation_status"])
                    self.assertEqual("not_assessed", result["validation"]["science"])
                    if module == "power":
                        verify = command(target / "run.py", "--mode", "fixture", "--input",
                                         target / "examples/request_verify.json", "--output", target / "verified", cwd=Path(tmp))
                        self.assertEqual(0, verify.returncode, verify.stderr)

    def test_model_mode_does_not_fall_back_to_fixture(self):
        with WorkspaceTempDirectory() as tmp:
            for module in MODULES:
                with self.subTest(module=module):
                    # Exercise the runtime's unimplemented-adapter failure in
                    # an isolated copy. Production adapters are implemented;
                    # their scientific success must not invalidate this guard.
                    target = Path(tmp) / ("isolated-" + module)
                    shutil.copytree(ROOT / module, target,
                                    ignore=shutil.ignore_patterns(*EXCLUDED, *EXCLUDED_GLOBS))
                    (target / "src/model.py").write_text(
                        'from _interface.errors import ModelNotImplemented\n\n'
                        'def run_model(request, inputs):\n'
                        '    raise ModelNotImplemented("Injected missing model for no-fallback regression")\n',
                        encoding="utf-8")
                    output = Path(tmp) / ("failed-" + module)
                    process = command(target / "run.py", "--mode", "model", "--output", output,
                                      cwd=Path(tmp))
                    self.assertNotEqual(0, process.returncode)
                    self.assertIn("MODEL_NOT_IMPLEMENTED", process.stderr)
                    self.assertFalse((output / "result.json").exists())
                    self.assertFalse(output.exists(), "Failed adapter must not publish fixture artifacts")

    def test_reusing_a_nonempty_output_directory_is_rejected(self):
        with WorkspaceTempDirectory() as tmp:
            output = Path(tmp) / "out"
            self.assertEqual(0, command(ROOT / "orbit/run.py", "--mode", "fixture", "--output", output).returncode)
            digest = (output / "result.json").read_bytes()
            repeated = command(ROOT / "orbit/run.py", "--mode", "fixture", "--output", output)
            self.assertIn("OUTPUT_EXISTS", repeated.stderr)
            self.assertEqual(digest, (output / "result.json").read_bytes())

    def test_delivery_archives_are_self_contained(self):
        with WorkspaceTempDirectory() as tmp:
            index = package(Path(tmp) / "packages")
            self.assertEqual("module_source_snapshot", index["kind"])
            self.assertEqual(set(MODULES), {row["module"] for row in index["archives"]})
            for item in index["archives"]:
                with self.subTest(module=item["module"]):
                    with ZipFile(Path(tmp) / "packages" / item["path"]) as archive:
                        names = archive.namelist()
                        self.assertFalse(any(any(excluded_name(part) for part in Path(n).parts) for n in names))
                        self.assertIn(item["module"] + "/_interface/contract.json", names)
                        self.assertIn(item["module"] + "/src/model.py", names)
                        archive.extractall(Path(tmp) / "unpacked")
                    module = Path(tmp) / "unpacked" / item["module"]
                    process = command(module / "run.py", "--mode", "fixture", "--output", module / "result")
                    self.assertEqual(0, process.returncode, process.stderr)


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = WorkspaceTempDirectory()
        cls.output = Path(cls.temp.name) / "pipeline"
        cls.process = command(ROOT / "run_demo.py", "--output", cls.output, "--run-id", "integration-test")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_six_steps_across_five_modules_complete(self):
        self.assertEqual(0, self.process.returncode, self.process.stderr)
        result = load_json(self.output / "integration_result.json")
        self.assertEqual(6, len(result["steps"]))
        self.assertEqual(set(MODULES), {row["module"] for row in result["steps"]})
        self.assertEqual("not_assessed", result["scientific_status"])

    def test_consumer_uses_producer_outputs_instead_of_its_own_examples(self):
        request = load_json(self.output / "requests/scheduling.json")
        self.assertIn("steps", request["inputs"]["observation_windows"]["path"])
        self.assertIn("orbit", request["inputs"]["observation_windows"]["path"])
        self.assertEqual("integration-test", request["inputs"]["observation_windows"]["source_run_id"])
        methane = load_json(self.output / "requests/methane.json")
        self.assertIn("scheduling", methane["inputs"]["observation_schedule"]["path"])

    def test_all_producers_share_mission_and_contract_hashes(self):
        result = load_json(self.output / "integration_result.json")
        for step in result["steps"]:
            value = load_json(self.output / step["result"])
            self.assertEqual(result["mission_sha256"], value["mission_sha256"])
            self.assertEqual(contract_hash(), value["contract_sha256"])

    def test_fixture_never_claims_power_or_detection_performance(self):
        power = load_json(self.output / "steps/power_verify/power_assessment.json")
        methane = load_json(self.output / "steps/methane/detection_summary.json")
        self.assertIsNone(power["feasible"])
        self.assertTrue(all(v is None for v in methane["metrics"].values()))

    def test_corrupted_producer_manifest_is_rejected(self):
        path = self.output / "steps/orbit/result.json"
        with WorkspaceTempDirectory() as tmp:
            altered = load_json(path)
            altered["run_id"] = "different"
            write_json(Path(tmp) / "result.json", altered)
            with self.assertRaises(InterfaceError) as caught:
                verify_result(Path(tmp) / "result.json", "integration-test",
                              load_json(self.output / "mission_snapshot.json"), "fixture", "orbit", "analyze")
            self.assertEqual("RUN_MISMATCH", caught.exception.code)

    def test_model_pipeline_stops_without_a_fake_success(self):
        with WorkspaceTempDirectory() as tmp:
            # Inject a known failing first adapter in an isolated pipeline.
            # This tests fail-stop routing independently of live model runtime,
            # dependencies, hardware assumptions or implementation progress.
            isolated = Path(tmp) / "isolated-pipeline"
            isolated.mkdir()
            shutil.copy2(ROOT / "run_pipeline.py", isolated / "run_pipeline.py")
            for directory in ("interface_sdk", "contracts", "config"):
                shutil.copytree(ROOT / directory, isolated / directory,
                                ignore=shutil.ignore_patterns(*EXCLUDED, *EXCLUDED_GLOBS))
            (isolated / "tools").mkdir()
            shutil.copy2(ROOT / "tools/sync_interfaces.py", isolated / "tools/sync_interfaces.py")
            shutil.copytree(ROOT / "examples/scene", isolated / "examples/scene")
            for module in MODULES:
                shutil.copytree(ROOT / module / "_interface", isolated / module / "_interface",
                                ignore=shutil.ignore_patterns("__pycache__"))
            (isolated / "orbit/examples").mkdir()
            shutil.copy2(ROOT / "orbit/examples/request.json", isolated / "orbit/examples/request.json")
            (isolated / "power/config").mkdir()
            shutil.copy2(ROOT / "power/config/model_parameters.json", isolated / "power/config/model_parameters.json")
            shutil.copy2(ROOT / "orbit/run.py", isolated / "orbit/run.py")
            (isolated / "orbit/src").mkdir()
            (isolated / "orbit/src/__init__.py").write_text("", encoding="utf-8")
            (isolated / "orbit/src/model.py").write_text(
                'from _interface.errors import ModelNotImplemented\n\n'
                'def run_model(request, inputs):\n'
                '    raise ModelNotImplemented("Injected first-step failure for pipeline regression")\n',
                encoding="utf-8")
            output = Path(tmp) / "model"
            result = command(isolated / "run_pipeline.py", "--mode", "model", "--output", output, cwd=isolated)
            self.assertNotEqual(0, result.returncode)
            self.assertTrue((output / "integration_failure.json").exists())
            self.assertFalse((output / "integration_result.json").exists())
            failure = load_json(output / "integration_failure.json")
            self.assertEqual("orbit", failure["failed_step"])
            self.assertEqual([], failure["completed_steps"])
            self.assertIn("MODEL_NOT_IMPLEMENTED", failure["message"])
            self.assertFalse((output / "steps/orbit/result.json").exists())


@unittest.skipUnless(importlib.util.find_spec("jsonschema"), "Optional jsonschema development validation")
class IndependentSchemaTests(unittest.TestCase):
    def test_draft_2020_12_schemas_and_examples(self):
        from jsonschema import Draft202012Validator, FormatChecker
        for path in (ROOT / "contracts/schemas").glob("*.json"):
            Draft202012Validator.check_schema(load_json(path))
        request_schema = load_json(ROOT / "contracts/schemas/request.schema.json")
        for module in MODULES:
            for path in (ROOT / module / "examples").glob("request*.json"):
                Draft202012Validator(request_schema, format_checker=FormatChecker()).validate(load_json(path))
        for module in MODULES:
            for path in (ROOT / module / "examples/fixtures").rglob("*"):
                if not path.is_file():
                    continue
                artifact_type = path.stem
                descriptor = get_contract()["artifacts"][artifact_type]
                schema = load_json(ROOT / "contracts/schemas" / descriptor["schema_file"])
                Draft202012Validator(schema).validate(read_artifact(path, artifact_type))


if __name__ == "__main__":
    unittest.main()
