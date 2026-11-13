"""Independent end-to-end wrapper/evidence checks without pretending external data."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.validation import check_schema, file_hash, load_json
from _interface.runtime import write_json
from validate_external import execute, evaluate, validate_request, assert_source_identity, _criteria
from validation.evidence import validate_evidence


class ExternalWrapperTests(unittest.TestCase):
    def setUp(self):
        self.base = ROOT/"outputs/_tests"/uuid4().hex
        self.base.mkdir(parents=True)

    def tearDown(self):
        path = self.base.resolve()
        if not path.is_relative_to((ROOT/"outputs/_tests").resolve()):
            raise RuntimeError("Unsafe test cleanup")
        shutil.rmtree(path)

    def test_actual_cli_demonstration_and_scheduler_handoff(self):
        source = ROOT/"examples/external_validation/synthetic_pipeline_demo.json"
        model_hash = file_hash(ROOT/"src/model.py")
        summary = execute(source, self.base/"result")
        self.assertEqual("passed", summary["status"])
        self.assertEqual(0, summary["metrics"]["complete_external_evaluation_cases"])
        self.assertTrue(all(v is None for v in summary["metrics"]["external_micro_metrics"].values()))
        check_schema(summary, load_json(ROOT/"validation/schemas/validation_summary.schema.json"))
        expected = {"demo_positive": "positive", "demo_negative": "negative", "demo_cloud_unknown": "unknown"}
        for case, assessment in expected.items():
            folder = self.base/"result"/case
            evidence = load_json(folder/"methane_observation_evidence.json")
            validate_evidence(evidence, folder, verify_files=True)
            self.assertEqual(assessment, evidence["assessment"])
            self.assertEqual("synthetic_pipeline_demo", evidence["quality"]["source_scope"])
            self.assertEqual("not_assessed", load_json(folder/"model/result.json")["validation"]["science"])
            self.assertTrue((folder/"external_comparison.svg").is_file())
        comparison = load_json(self.base/"result/repeated_observation_comparison.json")["facilities"][0]
        self.assertEqual("positive_to_negative", comparison["comparisons"][0]["assessment_pair"])
        self.assertEqual("comparable", comparison["comparisons"][0]["status"])
        self.assertEqual("unknown", comparison["comparisons"][1]["status"])
        self.assertEqual(model_hash, file_hash(ROOT/"src/model.py"))

    def test_missing_external_sources_remain_blocked_and_unknown(self):
        from unittest.mock import patch
        source = ROOT/"examples/external_validation/external_sources.json"
        blocked = dict(status="blocked", limitations=["test: source unavailable"], provenance={})
        with patch("validate_external._prepare", return_value=blocked):
            summary = execute(source, self.base/"blocked")
        self.assertEqual("blocked", summary["status"])
        for case in ("palm_acquisition", "emit_acquisition"):
            folder = self.base/"blocked"/case
            self.assertFalse((folder/"model").exists())
            evidence = load_json(folder/"methane_observation_evidence.json")
            self.assertEqual("unknown", evidence["assessment"])
            self.assertIsNone(evidence["observed_at_utc"])

    def test_positive_proxy_never_becomes_complete_negative_truth(self):
        inputs = dict(enhancement_grid=[dict(row=0,column=0,enhancement_ppm_m=10), dict(row=0,column=1,enhancement_ppm_m=0)])
        outputs = dict(plume_mask=[dict(row=0,column=0,is_plume=True),dict(row=0,column=1,is_plume=True)])
        prepared = dict(reference_kind="partial_positive_reference", positive_reference_mask=[dict(row=0,column=0,is_plume=True)])
        result = evaluate(inputs, outputs, prepared, {}, 100)
        self.assertTrue(all(v is None for v in result["metrics"].values()))
        self.assertEqual(1, result["product_support_coverage"])
        self.assertIsNone(result["fp"])

    def test_synthetic_raster_adapter_result_cannot_count_as_external_emit(self):
        from unittest.mock import patch
        request = load_json(ROOT/"examples/external_validation/synthetic_pipeline_demo.json")
        case = deepcopy(request["cases"][0])
        case.update(kind="emit", split="evaluation", scope="synthetic_adapter_test")
        request["cases"] = [case]
        request["parameters_path"] = str(ROOT/"config/detection_physical_area.json")
        input_path = self.base/"synthetic_emit_claim.json"
        write_json(input_path, request)
        prepared = dict(status="ready", request_path=str(ROOT/"examples/external_validation/positive/request.json"),
                        quality={"source_scope": "synthetic_adapter_test"}, limitations=[])
        with patch("validate_external._prepare", return_value=prepared):
            summary = execute(input_path, self.base/"rejected_synthetic_emit")
        self.assertEqual("failed", summary["status"])
        self.assertEqual(0, summary["metrics"]["complete_external_evaluation_cases"])
        self.assertTrue(all(value is None for value in summary["metrics"]["external_micro_metrics"].values()))
        evidence = load_json(self.base/"rejected_synthetic_emit"/case["case_id"]/"methane_observation_evidence.json")
        self.assertEqual("unknown", evidence["assessment"])

    def test_synthetic_demo_cannot_claim_observed_source_scope(self):
        request = load_json(ROOT/"examples/external_validation/synthetic_pipeline_demo.json")
        request["cases"][0]["quality"]["source_scope"] = "observed_product"
        with self.assertRaises(ValueError):
            validate_request(request)

    def test_palm_transport_cannot_claim_observed_product_evidence(self):
        from unittest.mock import patch
        request = load_json(ROOT/"examples/external_validation/synthetic_pipeline_demo.json")
        case = deepcopy(request["cases"][0])
        case.update(kind="palm", split="evaluation", scope="external_simulation")
        case["quality"]["source_scope"] = "external_observed_EMIT"
        request["cases"] = [case]
        request["parameters_path"] = str(ROOT/"config/detection_physical_area.json")
        source = self.base/"palm_observed_scope_claim.json"
        write_json(source, request)
        prepared = dict(status="ready", request_path=str(ROOT/"examples/external_validation/positive/request.json"), limitations=[])
        with patch("validate_external._prepare", return_value=prepared):
            summary = execute(source, self.base/"rejected_palm_observed_scope")
        self.assertEqual("failed", summary["status"])
        self.assertEqual(0, summary["metrics"]["complete_external_evaluation_cases"])
        evidence = load_json(self.base/"rejected_palm_observed_scope"/case["case_id"]/"methane_observation_evidence.json")
        self.assertEqual("unknown", evidence["assessment"])

    def test_direct_execution_criterion_cannot_be_satisfied_by_public_fallback(self):
        metrics = dict(tp=1, metrics=dict(precision=1, recall=1, f1=1, iou=1))
        prepared = dict(provenance=dict(execution_origin=dict(requested_mode="direct_execution",
            effective_mode="public_result", actual_run_completed=False, public_fallback_used=True)))
        status, checks = _criteria(metrics, {"require_direct_execution": True}, prepared)
        self.assertEqual("blocked", status)
        self.assertIsNone(checks["checks"]["direct_execution_completed"])
        prepared["provenance"]["execution_origin"].update(effective_mode="direct_execution", actual_run_completed=True)
        self.assertEqual("passed", _criteria(metrics, {"require_direct_execution": True}, prepared)[0])
        with self.assertRaises(ValueError):
            _criteria(metrics, {"require_direct_execution": "true"}, prepared)
        with self.assertRaises(ValueError):
            _criteria(metrics, {"unimplemented_quality_certification": True}, prepared)

    def test_duplicate_case_ids_and_cross_split_wind_reuse_rejected(self):
        request = load_json(ROOT/"examples/external_validation/external_sources.json")
        request["cases"][1]["case_id"] = request["cases"][0]["case_id"]
        with self.assertRaises(ValueError):
            validate_request(request)
        request = load_json(ROOT/"examples/external_validation/external_sources.json")
        for index, case in enumerate(request["cases"]):
            case["split"] = "tuning" if index == 0 else "evaluation"
            case["split_group"] = dict(emission_source_id=str(index), wind_direction_deg=360*index, scene_group=str(index))
        with self.assertRaises(ValueError):
            validate_request(request)

    def test_source_metadata_never_silently_overwrites_explicit_identity(self):
        actual = dict(case_meta=dict(scene_id="actual-scene", observed_at_utc="2026-11-12T00:00:00Z"))
        for declared in (dict(scene_id="different-scene"), dict(observed_at_utc="2026-11-12T01:00:00Z")):
            with self.subTest(declared=declared), self.assertRaises(ValueError):
                assert_source_identity(declared, actual)
        assert_source_identity(dict(scene_id="actual-scene", observed_at_utc="2026-11-12T00:00:00+00:00"), actual)

    def test_partial_proxy_coverage_excludes_unreviewed_positive_cells(self):
        inputs = dict(enhancement_grid=[dict(row=0,column=0,enhancement_ppm_m=10),dict(row=0,column=1,enhancement_ppm_m=20)])
        outputs = dict(plume_mask=[dict(row=0,column=0,is_plume=False),dict(row=0,column=1,is_plume=True)])
        prepared = dict(reference_kind="partial_positive_reference",
            positive_reference_mask=[dict(row=0,column=0,is_plume=True),dict(row=0,column=1,is_plume=True)],
            evaluation_mask=[dict(row=0,column=0,is_evaluable=True),dict(row=0,column=1,is_evaluable=False)])
        result = evaluate(inputs, outputs, prepared, {}, 100)
        self.assertEqual(0, result["product_support_coverage"])
        self.assertEqual(1, result["product_positive_support_pixels"])
        self.assertTrue(all(value is None for value in result["metrics"].values()))


if __name__ == "__main__":
    unittest.main()
