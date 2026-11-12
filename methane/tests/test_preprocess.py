"""Independent CRS and NoData checks; raster tests require optional Rasterio."""
import importlib.util
from contextlib import contextmanager
from pathlib import Path
import shutil
import sys
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.preprocess_emit import choose_utm, reproject_scene, write_case
from _interface.grid_geometry import pixel_center_m
from _interface.runtime import load_inputs
from _interface.validation import load_json, read_artifact

RASTERIO_AVAILABLE = importlib.util.find_spec("rasterio") is not None


@contextmanager
def temporary_case_directory():
    # tempfile.mkdtemp mode0700 is unusable with this Windows managed sandbox.
    base = (ROOT / "outputs" / "_tests").resolve()
    base.mkdir(parents=True, exist_ok=True)
    directory = base / ("preprocess_" + uuid4().hex)
    directory.mkdir()
    try:
        yield directory
    finally:
        resolved = directory.resolve()
        if resolved == base or not resolved.is_relative_to(base):
            raise RuntimeError("Refusing test cleanup outside module outputs")
        shutil.rmtree(resolved)


class UtmChoiceTests(unittest.TestCase):
    def test_northern_and_southern_hemispheres(self):
        self.assertEqual("EPSG:32652", choose_utm([126.9, 35.9, 127.1, 36.1]))
        self.assertEqual("EPSG:32756", choose_utm([151.0, -34.0, 151.1, -33.9]))
        self.assertEqual("EPSG:32660", choose_utm([179.5, 0.1, 180.0, 0.2]))

    def test_reject_ambiguous_or_outside_utm_rois(self):
        for roi in ([179, 0, -179, 1], [125.9, 35, 126.1, 36],
                    [127, -0.1, 128, 0.1], [127, 84.1, 128, 84.2],
                    [127, 35, 127, 36], [127, float("nan"), 128, 36]):
            with self.subTest(roi=roi), self.assertRaises(ValueError):
                choose_utm(roi)

    def test_output_cannot_escape_module(self):
        with self.assertRaises(ValueError):
            write_case(ROOT.parent / "forbidden_emit_test", {}, {}, {})

    def test_explicit_parameters_are_preserved_and_template_placeholders_ignored(self):
        template_path = ROOT / "examples/request.json"
        template = load_json(template_path)
        artifacts = {kind: read_artifact(template_path.parent / template["inputs"][kind]["path"], kind)
                     for kind in ("enhancement_grid", "grid_metadata")}
        with temporary_case_directory() as temporary:
            directory = Path(temporary)
            tuned = {"threshold_sigma": 4.5, "min_pixels": 7}
            path = write_case(directory / "explicit", template, artifacts, {}, parameters=tuned)
            self.assertEqual(tuned, load_json(path)["parameters"])
            load_inputs(load_json(path), path)  # Includes exact file/mission/contract/run hash verification.
            path = write_case(directory / "defaults", template, artifacts, {})
            self.assertEqual({}, load_json(path)["parameters"])
            with self.assertRaisesRegex(ValueError, "JSON object"):
                write_case(directory / "invalid", template, artifacts, {}, parameters=[])
            self.assertFalse((directory / "invalid").exists())


@unittest.skipUnless(RASTERIO_AVAILABLE, "Optional rasterio unavailable: actual raster reprojection has not been validated")
class RasterReprojectionTests(unittest.TestCase):
    def test_real_warp_metres_nodata_masks_and_hashes(self):
        import numpy as np
        import rasterio
        from rasterio.transform import from_origin
        from rasterio.warp import transform

        # A synthetic geographic raster is a geometry oracle, never an observation.
        with temporary_case_directory() as temporary:
            directory = Path(temporary)
            source = directory / "synthetic_geographic.tif"
            reference = directory / "synthetic_reference.tif"
            values = np.zeros((20, 20), dtype="float32")
            values[4:9, 4:9] = -9999
            values[12:16, 12:16] = 120
            profile = dict(driver="GTiff", height=20, width=20, count=1, dtype="float32",
                           crs="EPSG:4326", transform=from_origin(3, .02, .001, .001), nodata=-9999)
            with rasterio.open(source, "w", **profile) as dst:
                dst.write(values, 1)
            with rasterio.open(reference, "w", **profile) as dst:
                dst.write((values == 120).astype("float32"), 1)
            artifacts, record = reproject_scene(source, roi=[3, 0, 3.02, .02], pixel_size_m=60,
                scene_id="synthetic-geographic-oracle", facility_id="fixture-facility-001",
                observation_id="unlinked-synthetic", source_kind="synthetic", product="synthetic-coordinate-oracle",
                product_version="1", native_resolution_m=111.3, reference=reference)
            metadata = artifacts["grid_metadata"]
            self.assertEqual("EPSG:32631", metadata["crs"])
            self.assertEqual("EPSG:4326", metadata["source_crs"])
            # Independent known coordinate: UTM central meridian on equator.
            east, north = transform("EPSG:4326", metadata["crs"], [3], [0])
            self.assertAlmostEqual(500000, east[0], places=5)
            self.assertAlmostEqual(0, north[0], places=5)
            self.assertGreater(metadata["origin_x_m"], 499900)
            self.assertGreater(metadata["origin_y_m"], 2000)
            x, y = pixel_center_m(metadata, 0, 0)
            self.assertEqual(metadata["origin_x_m"] + 30, x)
            self.assertEqual(metadata["origin_y_m"] - 30, y)
            self.assertEqual(metadata["rows"] * metadata["columns"], len(artifacts["enhancement_grid"]))
            cells = [r["enhancement_ppm_m"] for r in artifacts["enhancement_grid"]]
            self.assertIn(None, cells)
            self.assertIn(0.0, cells)  # Valid zero is distinct from NoData.
            self.assertGreater(record["nodata_cells"], 0)
            self.assertEqual("nearest", record["reference_mask_resampling"])
            # Independent registration check: inverse geographic pixel indexing,
            # including a NoData block strictly inside the geographic ROI.
            count_internal_missing = count_reference_positive = 0
            reference_by_index = {(p["row"], p["column"]): p["is_plume"] for p in artifacts["reference_mask"]}
            for cell in artifacts["enhancement_grid"]:
                r, c = cell["row"], cell["column"]
                x, y = pixel_center_m(metadata, r, c)
                lon, lat = transform(metadata["crs"], "EPSG:4326", [x], [y])
                sr = int((.02 - lat[0]) // .001)
                sc = int((lon[0] - 3) // .001)
                if 4 <= sr < 9 and 4 <= sc < 9:
                    count_internal_missing += 1
                    self.assertIsNone(cell["enhancement_ppm_m"])
                    self.assertFalse(reference_by_index[r, c])
                if cell["enhancement_ppm_m"] is not None:
                    expected_reference = 12 <= sr < 16 and 12 <= sc < 16
                    self.assertEqual(expected_reference, reference_by_index[r, c])
                    count_reference_positive += expected_reference
            self.assertGreater(count_internal_missing, 0)
            self.assertGreater(count_reference_positive, 0)
            path = write_case(directory / "fresh_case", load_json(ROOT / "examples/request.json"), artifacts, record)
            _, loaded, _ = load_inputs(load_json(path), path)
            self.assertEqual(artifacts["enhancement_grid"], loaded["enhancement_grid"])
            self.assertNotIn("observation_schedule", load_json(path)["inputs"])

    def test_coarse_average_window_matches_full_source_warp(self):
        import numpy as np
        import rasterio
        from rasterio.transform import from_origin, Affine
        from rasterio.warp import Resampling, reproject
        with temporary_case_directory() as temporary:
            source = Path(temporary) / "fine_synthetic.tif"
            rr, cc = np.indices((600, 600))
            values = (rr ** 2 + cc * 13 + (rr % 11) * 79).astype("float64")
            source_transform = from_origin(3, .06, .0001, .0001)
            with rasterio.open(source, "w", driver="GTiff", height=600, width=600, count=1,
                               dtype="float64", crs="EPSG:4326", transform=source_transform) as dst:
                dst.write(values, 1)
            artifacts, record = reproject_scene(source, roi=[3.0203, .0197, 3.0391, .0413], pixel_size_m=400,
                scene_id="synthetic-coarse-average", facility_id="fixture-facility-001", observation_id="unlinked",
                source_kind="synthetic", product="synthetic", product_version="1", native_resolution_m=11.13,
                resampling_method="average")
            metadata = artifacts["grid_metadata"]
            full = np.full((metadata["rows"], metadata["columns"]), np.nan)
            reproject(values, full, src_transform=source_transform, src_crs="EPSG:4326",
                      dst_transform=Affine(*record["target_transform"]), dst_crs=metadata["crs"],
                      dst_nodata=np.nan, resampling=Resampling.average)
            comparisons = 0
            for cell in artifacts["enhancement_grid"]:
                if cell["enhancement_ppm_m"] is not None:
                    self.assertAlmostEqual(full[cell["row"], cell["column"]], cell["enhancement_ppm_m"], delta=1e-6)
                    comparisons += 1
            self.assertGreater(comparisons, 0)
            self.assertLess(record["source_read_window"][2] * record["source_read_window"][3], values.size)

    def test_reject_fake_geographic_crs(self):
        import numpy as np
        import rasterio
        from rasterio.transform import from_origin
        with temporary_case_directory() as temporary:
            directory = Path(temporary)
            source = directory / "wrong_crs.tif"
            with rasterio.open(source, "w", driver="GTiff", height=2, width=2, count=1,
                               dtype="float32", crs="EPSG:32631", transform=from_origin(3, .02, .001, .001)) as dst:
                dst.write(np.zeros((2, 2), dtype="float32"), 1)
            with self.assertRaisesRegex(ValueError, "EPSG:4326"):
                reproject_scene(source, roi=[3, 0, 3.001, .001], pixel_size_m=60,
                    scene_id="synthetic", facility_id="fixture-facility-001", observation_id="unlinked",
                    source_kind="synthetic", product="synthetic", product_version="1", native_resolution_m=60)

    def test_reject_concentration_reference_and_incomplete_truth(self):
        import numpy as np
        import rasterio
        from rasterio.transform import from_origin
        with temporary_case_directory() as temporary:
            directory = Path(temporary)
            source, reference = directory / "enh.tif", directory / "ref.tif"
            profile = dict(driver="GTiff", height=20, width=20, count=1, dtype="float32",
                           crs="EPSG:4326", transform=from_origin(3, .02, .001, .001), nodata=-9999)
            with rasterio.open(source, "w", **profile) as dst:
                dst.write(np.ones((20, 20), dtype="float32"), 1)
            parameters = dict(roi=[3, 0, 3.02, .02], pixel_size_m=60, scene_id="synthetic",
                facility_id="fixture-facility-001", observation_id="unlinked", source_kind="synthetic",
                product="synthetic", product_version="1", native_resolution_m=111.3, reference=reference)
            for reference_value, expected in [(200, "other than 0/1"), (-9999, "unknown labels")]:
                with self.subTest(reference_value=reference_value):
                    with rasterio.open(reference, "w", **profile) as dst:
                        dst.write(np.full((20, 20), reference_value, dtype="float32"), 1)
                    with self.assertRaisesRegex(ValueError, expected):
                        reproject_scene(source, **parameters)


if __name__ == "__main__":
    unittest.main()
