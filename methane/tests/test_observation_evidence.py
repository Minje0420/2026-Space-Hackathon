"""Independent observation evidence gates; no detector or scheduler state changes."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from validation.evidence import (
    ELIGIBLE_SOURCE_SCOPES, EvidenceValidationError, build_evidence, compare_observations, validate_evidence,
)


class ObservationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = ROOT / "outputs" / "_tests" / ("observation-" + uuid4().hex)
        self.directory.mkdir(parents=True)
        self.addCleanup(self.cleanup_directory)
        self.path = self.directory / "declared_case.json"
        self.path.write_text('{"kind":"synthetic pipeline demonstration"}\n', encoding="utf-8")
        self.refs = [{"path": self.path.name, "sha256": hashlib.sha256(self.path.read_bytes()).hexdigest(),
                      "source": "synthetic pipeline case; not field-measured quality"}]
        self.meta = {"facility_id": "synthetic-facility", "observation_id": "observation-1",
                     "scene_id": "scene-1", "observed_at_utc": "2025-01-01T12:00:00Z",
                     "timestamp_source": "explicit", "timestamp_evidence_ref": self.path.name,
                     "evidence_base_dir": self.directory}
        metadata = {"facility_id": "synthetic-facility", "observation_id": "observation-1", "scene_id": "scene-1",
                    "rows": 2, "columns": 2, "origin_x_m": 400000.0, "origin_y_m": 4000000.0,
                    "pixel_size_m": 60.0, "crs": "EPSG:32652", "grid_layout": "north_up_square",
                    "origin_reference": "upper_left_pixel_outer_corner", "row_direction": "south", "column_direction": "east"}
        self.inputs = {"grid_metadata": metadata,
                       "enhancement_grid": [{"row": row, "column": col, "enhancement_ppm_m": 0.0}
                                            for row in range(2) for col in range(2)]}
        self.outputs = {"plume_candidates": [], "plume_mask": [{"row": row, "column": col, "is_plume": False}
                         for row in range(2) for col in range(2)], "detection_summary": {"candidate_count": 0}}
        gate = {"status": "passed", "evidence_ref": self.path.name,
                "detail": "Declared synthetic input quality, not field measurement"}
        self.quality = {"source_scope": "synthetic_pipeline_demo", "coordinate_registration": deepcopy(gate),
                        "cloud_or_quality": deepcopy(gate), "noise_background": deepcopy(gate),
                        "valid_pixels": {"status": "passed", "minimum_fraction": 1.0}}

    def cleanup_directory(self):
        target = self.directory.resolve()
        base = (ROOT / "outputs" / "_tests").resolve()
        if target.is_relative_to(base) and target != base:
            shutil.rmtree(target)
        else:
            raise RuntimeError("Refusing test cleanup outside methane outputs")

    def build(self, *, positive=False, **kwargs):
        outputs = deepcopy(kwargs.pop("outputs", self.outputs))
        if positive:
            outputs["plume_candidates"] = [{"pixel_count": 1}]
            outputs["plume_mask"][0]["is_plume"] = True
            outputs["detection_summary"]["candidate_count"] = 1
        return build_evidence(kwargs.pop("meta", self.meta), kwargs.pop("inputs", self.inputs), outputs,
                              kwargs.pop("quality", self.quality), kwargs.pop("refs", self.refs))

    def later(self, *, seconds="01", **kwargs):
        meta, inputs = deepcopy(self.meta), deepcopy(self.inputs)
        meta.update(observation_id="observation-2", scene_id="scene-2",
                    observed_at_utc=f"2025-01-01T12:00:{seconds}Z")
        inputs["grid_metadata"].update(observation_id="observation-2", scene_id="scene-2")
        return self.build(meta=meta, inputs=inputs, **kwargs)

    def test_positive_negative_unknown_and_input_immutability(self):
        snapshot = deepcopy((self.inputs, self.outputs, self.quality))
        positive = self.build(positive=True)
        negative = self.build()
        unknown = self.build(quality={})
        self.assertEqual(("positive", "negative", "unknown"),
                         tuple(item["assessment"] for item in (positive, negative, unknown)))
        self.assertIn("under these quality and sensitivity", negative["interpretation"])
        self.assertIn("not field measurements", positive["interpretation"])
        self.assertEqual("synthetic_pipeline_demo", positive["quality"]["source_scope"])
        self.assertEqual(snapshot, (self.inputs, self.outputs, self.quality))
        for evidence in (positive, negative, unknown):
            validate_evidence(evidence, self.directory, verify_files=True)

    def test_timestamp_requires_product_or_explicit_utc_never_file_mtime(self):
        for value, source in ((None, "explicit"), ("not-time", "explicit"),
                              ("2025-01-01T12:00:00", "product_metadata"),
                              ("2025-01-01T21:00:00+09:00", "explicit"),
                              ("2025-01-01T12:00:00Z", "file_mtime")):
            with self.subTest(value=value, source=source):
                meta = {**self.meta, "observed_at_utc": value, "timestamp_source": source}
                evidence = self.build(meta=meta, positive=True)
                self.assertEqual("unknown", evidence["assessment"])
                self.assertIsNone(evidence["observed_at_utc"])
        meta = {**self.meta, "observed_at_utc": "2025-01-01T12:00:00+00:00", "timestamp_source": "product_metadata"}
        self.assertEqual("2025-01-01T12:00:00Z", self.build(meta=meta)["observed_at_utc"])

    def test_missing_timestamp_reference_prevents_assessment(self):
        evidence = self.build(meta={**self.meta, "timestamp_evidence_ref": "not-in-references.json"})
        self.assertEqual("unknown", evidence["assessment"])
        self.assertIn("timestamp_evidence_missing", evidence["reason_codes"])

    def test_cloud_registration_noise_failures_and_unsupported_claims(self):
        for name in ("cloud_or_quality", "coordinate_registration", "noise_background"):
            for state in ("failed", "unknown", "unrecognized"):
                with self.subTest(gate=name, state=state):
                    quality = deepcopy(self.quality)
                    quality[name]["status"] = state
                    evidence = self.build(positive=True, quality=quality)
                    self.assertEqual("unknown", evidence["assessment"])
            quality = deepcopy(self.quality)
            quality[name].pop("evidence_ref")
            self.assertEqual("unknown", self.build(quality=quality)["assessment"])

    def test_nodata_is_excluded_not_negative_and_insufficient_coverage_unknown(self):
        inputs = deepcopy(self.inputs)
        inputs["enhancement_grid"][0]["enhancement_ppm_m"] = None
        self.assertEqual("unknown", self.build(inputs=inputs)["assessment"])
        quality = deepcopy(self.quality)
        quality["valid_pixels"]["minimum_fraction"] = .5
        evidence = self.build(inputs=inputs, quality=quality)
        self.assertEqual("negative", evidence["assessment"])
        self.assertEqual(.75, evidence["quality"]["valid_pixels"]["valid_fraction"])
        self.assertIn("partial_nodata_excluded", evidence["reason_codes"])
        self.assertIn("in NoData areas remain possible", evidence["interpretation"])
        self.assertEqual("unknown", self.build(positive=True, inputs=inputs, quality=quality)["assessment"])
        for cell in inputs["enhancement_grid"]:
            cell["enhancement_ppm_m"] = None
        self.assertEqual("unknown", self.build(inputs=inputs, quality=quality)["assessment"])

    def test_missing_adapter_missing_grid_and_identifier_mismatch(self):
        evidence = self.build(inputs={}, outputs={}, quality={})
        self.assertEqual("unknown", evidence["assessment"])
        self.assertEqual("observation-1", evidence["observation_id"])
        with self.assertRaises(EvidenceValidationError):
            build_evidence({}, {}, {}, {}, [])
        self.assertEqual("unknown", self.build(meta={**self.meta, "scene_id": "mismatched"})["assessment"])
        inputs = deepcopy(self.inputs)
        inputs["grid_metadata"]["crs"] = "EPSG:4326"
        self.assertEqual("unknown", self.build(inputs=inputs)["assessment"])

    def test_hash_integrity_and_malformed_references(self):
        bad = deepcopy(self.refs)
        bad[0]["sha256"] = "0" * 64
        evidence = self.build(refs=bad)
        self.assertEqual("unknown", evidence["assessment"])
        self.assertEqual("failed", evidence["quality"]["evidence_integrity"]["status"])
        with self.assertRaisesRegex(EvidenceValidationError, "hash mismatch"):
            validate_evidence(evidence, self.directory, verify_files=True)
        for refs in ([{**self.refs[0], "sha256": "abc"}], self.refs * 2,
                     [{**self.refs[0], "source": ""}]):
            with self.subTest(refs=refs), self.assertRaises(EvidenceValidationError):
                self.build(refs=refs)
        self.assertEqual("unknown", self.build(refs=[])["assessment"])

    def test_sort_timestamps_including_fractional_seconds_and_conditional_transition(self):
        earlier, later = self.build(positive=True), self.later()
        result = compare_observations([later, earlier])
        self.assertEqual("comparable", result["status"])
        self.assertEqual(["observation-1", "observation-2"],
                         [item["observation_id"] for item in result["ordered_observations"]])
        self.assertEqual("positive_to_negative", result["comparisons"][0]["assessment_pair"])
        self.assertIn("repair is not established", result["comparisons"][0]["interpretation"])
        fractional = self.later(seconds="00.001")
        result = compare_observations([fractional, earlier])
        self.assertEqual("observation-1", result["ordered_observations"][0]["observation_id"])
        self.assertEqual("synthetic_pipeline_demo", result["ordered_observations"][0]["source_scope"])

    def test_duplicates_mixed_facilities_and_unknown_times_remain_unknown(self):
        first, second = self.build(), self.later()
        for mutation, reason in (({"observation_id": first["observation_id"]}, "duplicate_observation_id"),
                                 ({"scene_id": first["scene_id"]}, "duplicate_scene_id"),
                                 ({"observed_at_utc": first["observed_at_utc"]}, "duplicate_observation_timestamp"),
                                 ({"facility_id": "another-facility"}, "mixed_facilities")):
            modified = deepcopy(second)
            modified.update(mutation)
            if "observed_at_utc" in mutation:
                modified["quality"]["timestamp"]["raw_value"] = first["observed_at_utc"]
            result = compare_observations([modified, first])
            self.assertEqual("unknown", result["status"])
            self.assertIn(reason, result["reason_codes"])
        unknown = self.build(meta={**self.meta, "observed_at_utc": None})
        self.assertEqual("unknown", compare_observations([second, unknown])["status"])
        self.assertEqual("unknown", compare_observations([])["status"])

    def test_same_facility_without_matching_roi_is_not_comparable(self):
        first = self.build()
        inputs, meta = deepcopy(self.inputs), deepcopy(self.meta)
        meta.update(observation_id="different-roi", scene_id="scene-2", observed_at_utc="2025-01-02T12:00:00Z")
        inputs["grid_metadata"].update(observation_id="different-roi", scene_id="scene-2", origin_x_m=410000)
        second = self.build(inputs=inputs, meta=meta)
        result = compare_observations([first, second])
        self.assertEqual("unknown", result["status"])
        self.assertIn("incomparable_spatial_footprints", result["comparisons"][0]["reason_codes"])

    def test_explicit_registered_shared_comparison_geometry_supports_different_grids(self):
        quality = deepcopy(self.quality)
        quality["comparison_geometry"] = {"registration_id": "explicit-common-footprint-v1", "crs": "EPSG:32652",
            "bounds": [400000, 3999880, 400120, 4000000], "evidence_ref": self.path.name}
        first = self.build(quality=quality)
        inputs, meta = deepcopy(self.inputs), deepcopy(self.meta)
        meta.update(observation_id="registered-roi", scene_id="scene-2", observed_at_utc="2025-01-02T12:00:00Z")
        inputs["grid_metadata"].update(observation_id="registered-roi", scene_id="scene-2", origin_x_m=400001)
        second = self.build(inputs=inputs, meta=meta, quality=quality)
        result = compare_observations([first, second])
        self.assertEqual("comparable", result["status"])
        self.assertEqual(["explicit_shared_comparison_geometry"], result["comparisons"][0]["reason_codes"])
        second["quality"]["source_scope"] = "observed_product"
        self.assertEqual("unknown", compare_observations([first, second])["status"])

    def test_manual_assessment_or_quality_upgrade_is_rejected(self):
        unknown = self.build(quality={})
        unknown["assessment"] = "positive"
        with self.assertRaises(EvidenceValidationError):
            validate_evidence(unknown)
        negative = self.build()
        negative["quality"]["valid_pixels"]["valid_pixel_count"] = 0
        with self.assertRaises(EvidenceValidationError):
            validate_evidence(negative)

    def test_failed_or_blocked_processing_never_yields_assessment(self):
        for status in ("failed", "blocked", "skipped", "unknown"):
            with self.subTest(status=status):
                quality = {**self.quality, "processing_status": status}
                self.assertEqual("unknown", self.build(positive=True, quality=quality)["assessment"])

    def test_unsupported_scopes_stay_unknown_and_supported_scopes_are_explicit(self):
        for scope in ("unverified", "unverified_external", "unacquired_external_request", "not_a_supported_source_type"):
            for positive in (True, False):
                with self.subTest(scope=scope, positive=positive):
                    evidence = self.build(positive=positive, quality={**self.quality, "source_scope": scope})
                    self.assertEqual("unknown", evidence["assessment"])
                    self.assertFalse(evidence["quality"]["all_gates_passed"])
                    self.assertEqual(scope, evidence["quality"]["source_scope"])
                    self.assertIn("source_scope_unverified_or_unsupported", evidence["reason_codes"])
        for scope in ELIGIBLE_SOURCE_SCOPES:
            self.assertEqual("positive", self.build(positive=True, quality={**self.quality, "source_scope": scope})["assessment"])
        upgraded = self.build(positive=True)
        upgraded["quality"]["source_scope"] = "unverified_external"
        with self.assertRaises(EvidenceValidationError):
            validate_evidence(upgraded)

    def test_valid_coverage_fingerprint_tracks_geometry_and_valid_indices_only(self):
        quality = deepcopy(self.quality)
        quality["valid_pixels"]["minimum_fraction"] = .5
        inputs = deepcopy(self.inputs)
        inputs["enhancement_grid"][0]["enhancement_ppm_m"] = None
        fingerprint = self.build(inputs=inputs, quality=quality)["quality"]["valid_pixels"]["coverage_sha256"]
        reordered = deepcopy(inputs)
        reordered["enhancement_grid"].reverse()
        for cell in reordered["enhancement_grid"]:
            if cell["enhancement_ppm_m"] is not None:
                cell["enhancement_ppm_m"] = 100
        self.assertEqual(fingerprint, self.build(inputs=reordered, quality=quality)["quality"]["valid_pixels"]["coverage_sha256"])
        moved = deepcopy(inputs)
        moved["grid_metadata"]["origin_x_m"] += 1
        self.assertNotEqual(fingerprint, self.build(inputs=moved, quality=quality)["quality"]["valid_pixels"]["coverage_sha256"])
        changed = deepcopy(inputs)
        changed["enhancement_grid"][0]["enhancement_ppm_m"] = 0
        changed["enhancement_grid"][1]["enhancement_ppm_m"] = None
        self.assertNotEqual(fingerprint, self.build(inputs=changed, quality=quality)["quality"]["valid_pixels"]["coverage_sha256"])

    def test_partial_coverage_requires_equal_fingerprints_and_legacy_is_conservative(self):
        quality = deepcopy(self.quality)
        quality["valid_pixels"]["minimum_fraction"] = .5
        first_inputs = deepcopy(self.inputs)
        first_inputs["enhancement_grid"][0]["enhancement_ppm_m"] = None
        first = self.build(inputs=first_inputs, quality=quality)
        meta, later_inputs = deepcopy(self.meta), deepcopy(first_inputs)
        meta.update(observation_id="later-partial", scene_id="later-scene", observed_at_utc="2025-01-02T12:00:00Z")
        later_inputs["grid_metadata"].update(observation_id=meta["observation_id"], scene_id=meta["scene_id"])
        matching = self.build(meta=meta, inputs=later_inputs, quality=quality)
        self.assertEqual("comparable", compare_observations([first, matching])["status"])
        legacy = deepcopy(first)
        legacy["quality"]["valid_pixels"].pop("coverage_sha256")
        validate_evidence(legacy)
        self.assertEqual("unknown", compare_observations([legacy, matching])["status"])
        later_inputs["enhancement_grid"][0]["enhancement_ppm_m"] = 0
        later_inputs["enhancement_grid"][1]["enhancement_ppm_m"] = None
        changed = self.build(meta=meta, inputs=later_inputs, quality=quality)
        result = compare_observations([first, changed])
        self.assertEqual("unknown", result["status"])
        self.assertIn("valid_pixel_coverage_mismatch_or_unknown", result["comparisons"][0]["reason_codes"])

    def test_later_nodata_over_all_twenty_prior_plume_pixels_prevents_comparison(self):
        inputs = deepcopy(self.inputs)
        inputs["grid_metadata"].update(rows=20, columns=20)
        inputs["enhancement_grid"] = [{"row": row, "column": col, "enhancement_ppm_m": 0.0}
                                       for row in range(20) for col in range(20)]
        outputs = {"plume_candidates": [{"pixel_count": 20}],
                   "plume_mask": [{"row": row, "column": col, "is_plume": row == 0}
                                  for row in range(20) for col in range(20)],
                   "detection_summary": {"candidate_count": 1}}
        quality = deepcopy(self.quality)
        quality["valid_pixels"]["minimum_fraction"] = .9
        first = self.build(inputs=inputs, outputs=outputs, quality=quality)
        self.assertEqual("positive", first["assessment"])
        meta = {**self.meta, "observation_id": "later-nodata", "scene_id": "later-scene",
                "observed_at_utc": "2025-01-02T12:00:00Z"}
        inputs["grid_metadata"].update(observation_id=meta["observation_id"], scene_id=meta["scene_id"])
        for cell in inputs["enhancement_grid"]:
            if cell["row"] == 0:
                cell["enhancement_ppm_m"] = None
        for cell in outputs["plume_mask"]:
            cell["is_plume"] = False
        outputs["plume_candidates"] = []
        outputs["detection_summary"]["candidate_count"] = 0
        later = self.build(meta=meta, inputs=inputs, outputs=outputs, quality=quality)
        self.assertEqual(.95, later["quality"]["valid_pixels"]["valid_fraction"])
        self.assertEqual("negative", later["assessment"])
        self.assertEqual("unknown", compare_observations([first, later])["status"])

    def test_shared_geometry_does_not_prove_partial_valid_coverage_on_different_grids(self):
        quality = deepcopy(self.quality)
        quality["valid_pixels"]["minimum_fraction"] = .5
        quality["comparison_geometry"] = {"registration_id": "shared-full-roi", "crs": "EPSG:32652",
            "bounds": [400000, 3999880, 400120, 4000000], "evidence_ref": self.path.name}
        first_inputs = deepcopy(self.inputs)
        first_inputs["enhancement_grid"][0]["enhancement_ppm_m"] = None
        first = self.build(inputs=first_inputs, quality=quality)
        later_inputs, meta = deepcopy(self.inputs), deepcopy(self.meta)
        meta.update(observation_id="higher-grid", scene_id="higher-grid-scene", observed_at_utc="2025-01-02T12:00:00Z")
        later_inputs["grid_metadata"].update(rows=4, columns=4, pixel_size_m=30,
            observation_id=meta["observation_id"], scene_id=meta["scene_id"])
        later_inputs["enhancement_grid"] = [{"row": row, "column": col,
            "enhancement_ppm_m": None if row < 2 and col < 2 else 0.0} for row in range(4) for col in range(4)]
        outputs = {"plume_candidates": [], "plume_mask": [{"row": row, "column": col, "is_plume": False}
            for row in range(4) for col in range(4)], "detection_summary": {"candidate_count": 0}}
        later = self.build(meta=meta, inputs=later_inputs, outputs=outputs, quality=quality)
        self.assertEqual("negative", later["assessment"])
        self.assertEqual("unknown", compare_observations([first, later])["status"])

    def test_legacy_full_coverage_records_remain_comparable_and_bad_fingerprint_rejected(self):
        first, later = self.build(), self.later()
        for evidence in (first, later):
            evidence["quality"]["valid_pixels"].pop("coverage_sha256")
            validate_evidence(evidence)
        self.assertEqual("comparable", compare_observations([first, later])["status"])
        first["quality"]["valid_pixels"]["coverage_sha256"] = "not-sha256"
        with self.assertRaises(EvidenceValidationError):
            validate_evidence(first)

    @unittest.skipUnless(importlib.util.find_spec("jsonschema"), "Optional independent jsonschema unavailable")
    def test_independent_jsonschema_and_round_trip(self):
        import jsonschema
        schema = json.loads((ROOT / "validation/schemas/methane_observation_evidence.schema.json").read_text(encoding="utf-8"))
        validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
        legacy = self.build()
        legacy["quality"]["valid_pixels"].pop("coverage_sha256")
        unsupported = self.build(quality={**self.quality, "source_scope": "unverified_external"})
        for evidence in (self.build(), self.build(positive=True), self.build(inputs={}, outputs={}, quality={}), legacy, unsupported):
            document = json.loads(json.dumps(evidence, allow_nan=False))
            validator.validate(document)
            validate_evidence(document)
        forged = self.build(positive=True)
        forged["quality"]["source_scope"] = "unverified_external"
        with self.assertRaises(jsonschema.ValidationError):
            validator.validate(forged)


if __name__ == "__main__":
    unittest.main()
