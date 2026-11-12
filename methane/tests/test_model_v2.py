"""Analytical regressions for explicit background support and physical area.

These tests intentionally retain known baseline failures. A configured clean
strip is an acquisition assumption supplied before detection, never inferred
from the reference mask. Synthetic cells do not establish sensor performance.
"""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.errors import InterfaceError
from _interface.validation import load_json, validate_artifact
from scripts.generate_synthetic import make_scene
from src.model import analyze_grid, run_model


PHYSICAL_PARAMETERS = {
    "threshold_method": "robust_plane_mad", "threshold_sigma": 2.5,
    "min_pixels": 1, "min_area_m2": 14400.0, "connectivity": 8,
}


def rectangle(row_start=0, row_end=4, column_start=0, column_end=60):
    return dict(row_start=row_start, row_end=row_end,
                column_start=column_start, column_end=column_end)


def scene(rows=40, columns=60, pixel_size=60, support=None, values=None):
    """Hand-specified truth and concentrations; no threshold-derived labels."""
    support = set() if support is None else set(support)
    template = load_json(ROOT/"examples/request.json")
    request = dict(schema_version="1.1.0", run_id="analytical-feedback-v2",
                   module="methane", operation="detect", mission=template["mission"],
                   parameters=deepcopy(PHYSICAL_PARAMETERS), inputs={})
    metadata = dict(scene_id="analytical-feedback-v2", facility_id="fixture-facility-001",
                    observation_id="unlinked-analytical-feedback-v2", rows=rows, columns=columns,
                    pixel_size_m=pixel_size, crs="EPSG:32631", origin_x_m=500000,
                    origin_y_m=3000000, source_kind="synthetic", description="Analytical cells only",
                    grid_layout="north_up_square", origin_reference="upper_left_pixel_outer_corner",
                    row_direction="south", column_direction="east", source_crs="EPSG:32631",
                    resampling_method="not_applicable")
    concentrations = [dict(row=r, column=c,
                           enhancement_ppm_m=(values(r, c) if values else 40.0 + 150.0*((r, c) in support)))
                      for r in range(rows) for c in range(columns)]
    truth = [dict(row=r, column=c, is_plume=(r, c) in support)
             for r in range(rows) for c in range(columns)]
    return request, dict(grid_metadata=metadata, enhancement_grid=concentrations, reference_mask=truth)


def predicted_cells(output):
    return {(p["row"], p["column"]) for p in output["plume_mask"] if p["is_plume"]}


class FeedbackRegressionTests(unittest.TestCase):
    def test_majority_plume_failure_and_predeclared_clean_strip_mitigation(self):
        truth = {(r, c) for r in range(4, 36) for c in range(4, 56)}
        self.assertEqual(1664, len(truth))
        self.assertAlmostEqual(0.6933333333333334, len(truth)/2400)
        request, inputs = scene(support=truth)
        legacy = run_model(request, inputs)
        # An all-grid robust fit is not a certificate that a large plume is absent.
        self.assertEqual(set(), predicted_cells(legacy))
        self.assertEqual(0, legacy["detection_summary"]["metrics"]["recall"])
        request["parameters"]["background_regions"] = [rectangle()]
        fixed = run_model(request, inputs)
        self.assertEqual(truth, predicted_cells(fixed))
        self.assertEqual(dict(precision=1, recall=1, f1=1, iou=1), fixed["detection_summary"]["metrics"])
        self.assertEqual(1, len(fixed["plume_candidates"]))
        candidate = fixed["plume_candidates"][0]
        self.assertEqual(1664*3600, candidate["area_m2"])
        self.assertEqual((19.5, 29.5), (candidate["centroid_row"], candidate["centroid_column"]))
        for name, data in fixed.items():
            validate_artifact(data, name)

    def test_explicit_background_does_not_read_reference_or_mutate_parameters(self):
        request, inputs = scene(support={(r, c) for r in range(4, 36) for c in range(4, 56)})
        request["parameters"]["background_regions"] = [rectangle()]
        parameters_before, inputs_before = deepcopy(request["parameters"]), deepcopy(inputs)
        original = run_model(request, inputs)
        flipped = deepcopy(inputs)
        for item in flipped["reference_mask"]:
            item["is_plume"] = not item["is_plume"]
        changed_labels = run_model(request, flipped)
        blind = run_model(request, {k: v for k, v in inputs.items() if k != "reference_mask"})
        for alternate in (changed_labels, blind):
            self.assertEqual(original["plume_mask"], alternate["plume_mask"])
            self.assertEqual(original["plume_candidates"], alternate["plume_candidates"])
        self.assertTrue(all(value is None for value in blind["detection_summary"]["metrics"].values()))
        self.assertEqual(parameters_before, request["parameters"])
        self.assertEqual(inputs_before, inputs)

    def test_invalid_background_region_definitions_are_rejected(self):
        invalid = [[], {}, [0], [dict(row_start=0, row_end=4, column_start=0)],
                   [rectangle(row_start=-1)], [rectangle(row_end=41)],
                   [rectangle(column_end=61)], [rectangle(row_start=4, row_end=4)],
                   [rectangle(row_start=5, row_end=4)], [rectangle(row_start=False)],
                   [rectangle(column_start=0.5)], [rectangle(row_end=float("nan"))]]
        for regions in invalid:
            with self.subTest(regions=regions):
                request, inputs = scene()
                request["parameters"]["background_regions"] = regions
                with self.assertRaises(InterfaceError):
                    run_model(request, inputs)

    def test_background_with_no_valid_samples_is_rejected(self):
        request, inputs = scene(values=lambda r, c: None if r < 4 else 40.0)
        request["parameters"]["background_regions"] = [rectangle()]
        with self.assertRaises(InterfaceError):
            run_model(request, inputs)

    def test_one_row_background_cannot_constrain_two_dimensional_plane(self):
        request, inputs = scene()
        request["parameters"]["background_regions"] = [rectangle(row_end=1)]
        with self.assertRaises(InterfaceError):
            run_model(request, inputs)

    def test_overlapping_background_rectangles_use_unique_valid_samples(self):
        request, inputs = scene(values=lambda r, c: None if (r, c) == (0, 0) else 40.0)
        request["parameters"]["background_regions"] = [rectangle(), rectangle(row_start=2, row_end=6)]
        _, mask, diagnostics = analyze_grid(inputs["grid_metadata"], inputs["enhancement_grid"], request["parameters"])
        self.assertEqual("explicit_regions", diagnostics["background_selection_mode"])
        self.assertEqual(6*60-1, diagnostics["background_available_pixel_count"])
        self.assertFalse(any(p["is_plume"] for p in mask))
        self.assertEqual(1, diagnostics["nodata_pixel_count"])

    def test_physical_minimum_area_is_applied_at_25_60_and_120_m(self):
        expected_counts = {25: 24, 60: 4, 120: 1}
        for size, count in expected_counts.items():
            for actual in (count-1, count):
                with self.subTest(pixel_size_m=size, selected_pixels=actual):
                    support = {(10, c) for c in range(5, 5+actual)}
                    request, inputs = scene(rows=20, columns=40, pixel_size=size, support=support)
                    request["parameters"]["background_regions"] = [rectangle(row_end=3, column_end=40)]
                    output = run_model(request, inputs)
                    _, _, diagnostics = analyze_grid(inputs["grid_metadata"], inputs["enhancement_grid"], request["parameters"])
                    self.assertEqual(count, diagnostics["effective_min_pixels"])
                    if actual < count:
                        self.assertEqual([], output["plume_candidates"])
                    else:
                        self.assertEqual(support, predicted_cells(output))
                        self.assertEqual(actual*size**2, output["plume_candidates"][0]["area_m2"])
                        self.assertGreaterEqual(output["plume_candidates"][0]["area_m2"], 14400)
        # 25m cannot represent exactly 14400m2 in whole cells: 23*625 is too small.
        self.assertEqual(14375, 23*25**2)
        self.assertEqual(15000, 24*25**2)

    def test_area_threshold_is_inclusive_and_pixel_constraint_still_applies(self):
        request, inputs = scene(pixel_size=120, support={(10, 10)})
        request["parameters"]["background_regions"] = [rectangle()]
        self.assertEqual(14400, run_model(request, inputs)["plume_candidates"][0]["area_m2"])
        request["parameters"]["min_area_m2"] = 14400.01
        self.assertEqual([], run_model(request, inputs)["plume_candidates"])
        request["parameters"]["min_area_m2"] = 14400
        request["parameters"]["min_pixels"] = 4
        self.assertEqual([], run_model(request, inputs)["plume_candidates"])

    def test_curved_nonplume_background_remains_an_explicit_failure_case(self):
        request, _ = scene()
        inputs = make_scene(dict(name="known-curved-negative", seed=213, noise=12, signal=0, curved=True))
        self.assertFalse(any(p["is_plume"] for p in inputs["reference_mask"]))
        output = run_model(request, inputs)
        # The optional support parameter does not make a plane a nonlinear model.
        self.assertGreater(len(predicted_cells(output)), 0)
        self.assertEqual(dict(precision=0, recall=None, f1=0, iou=0), output["detection_summary"]["metrics"])


if __name__ == "__main__":
    unittest.main()
