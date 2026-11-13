"""EMIT access and partial-reference safeguards; no mock is observed evidence."""
from contextlib import contextmanager
from copy import deepcopy
import importlib.util
import io
from pathlib import Path
import shutil
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import urllib.error
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from validation.emit.adapter import _check_facts, _confirmed_acquisition, _facts, _provider_checks, prepare_case, quality_valid, validate_descriptors
from validation.emit.acquire import discover, download_manifest, safe_url
from _interface.runtime import load_inputs
from _interface.runtime import write_json
from _interface.validation import file_hash, load_json


@contextmanager
def fresh_directory():
    base = (ROOT / "outputs/_tests").resolve()
    path = base / ("external_emit_" + uuid4().hex)
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        if not path.resolve().is_relative_to(base) or path.resolve() == base:
            raise RuntimeError("Unsafe test cleanup")
        shutil.rmtree(path)


def descriptors(directory, bytes_only=True):
    """Synthetic descriptor/byte fixtures are never reported as acquired EMIT."""
    result = {}
    for role, product in [("enhancement", "CH4ENH"), ("uncertainty", "CH4UNCERT"), ("sensitivity", "CH4SENS")]:
        path = directory / (role + ".tif")
        if bytes_only:
            path.write_bytes(b"II*\x00synthetic-header-only-nonobserved-test")
        result[role] = {"path": str(path), "product": product, "version": "002",
            "scene_id": "synthetic-adapter-test-not-observed", "acquired_utc": "2020-01-01T00:00:00Z",
            "source_url": "https://example.invalid/synthetic-test/" + role,
            "timestamp_source": "Explicit synthetic fixture timestamp; not observation evidence"}
    return result


class EmitSafeguardTests(unittest.TestCase):
    def test_absent_cogs_are_blocked_without_fabricated_scene(self):
        with fresh_directory() as directory:
            result = prepare_case({"acquire": False}, directory, directory / "prepared")
            self.assertEqual("blocked", result["status"])
            self.assertIsNone(result["metadata"])
            self.assertNotIn("request_path", result)
            self.assertNotIn("observed_at_utc", result)
            self.assertTrue((directory / "prepared/preparation.json").is_file())

    def test_discovery_network_failure_has_exact_blocked_evidence(self):
        with fresh_directory() as directory, patch("validation.emit.acquire._open_url", side_effect=urllib.error.URLError("network-test-block")):
            report = discover(directory / "probe", endpoints=["https://cmr.earthdata.nasa.gov/test"])
            self.assertEqual("blocked", report["status"])
            self.assertEqual(0, report["numeric_cogs_acquired"])
            self.assertEqual("URLError", report["attempts"][0]["error_type"])
            self.assertEqual([], report["candidates"])

    def test_scene_pairing_timestamp_and_hash_are_required(self):
        with fresh_directory() as directory:
            case = {"artifacts": descriptors(directory)}
            self.assertEqual(3, len(validate_descriptors(case, directory)))
            for field, value in [("scene_id", "other-scene"), ("acquired_utc", "2020-01-02T00:00:00Z"),
                                 ("sha256", "0" * 64), ("timestamp_source", "filesystem mtime")]:
                modified = deepcopy(case)
                modified["artifacts"]["uncertainty"][field] = value
                with self.subTest(field=field), self.assertRaises(ValueError):
                    validate_descriptors(modified, directory)

    def test_quality_roles_cannot_reuse_one_source_file(self):
        with fresh_directory() as directory:
            artifacts = descriptors(directory)
            artifacts["uncertainty"]["path"] = artifacts["enhancement"]["path"]
            with self.assertRaisesRegex(ValueError, "distinct physical source"):
                validate_descriptors({"artifacts": artifacts}, directory)

    def test_collection_alias_needs_explicit_quality_variable(self):
        with fresh_directory() as directory:
            artifacts = descriptors(directory)
            artifacts["uncertainty"]["product"] = "EMITL2BCH4ENH"
            with self.assertRaisesRegex(ValueError, "explicit variable or source_role"):
                validate_descriptors({"artifacts": artifacts}, directory)
            artifacts["uncertainty"]["variable"] = "EMIT_L2B_CH4UNCERT"
            self.assertEqual(3, len(validate_descriptors({"artifacts": artifacts}, directory)))
            artifacts["sensitivity"]["product"] = "EMITL2BCH4ENH"
            artifacts["sensitivity"]["source_role"] = "sensitivity"
            self.assertEqual(3, len(validate_descriptors({"artifacts": artifacts}, directory)))

    def test_full_provider_granule_alias_is_shared_but_native_band_is_specific(self):
        name = "EMIT_L2B_CH4ENH_002_20240101T000000_01234"
        descriptor = {"scene_id": name, "version": "002", "acquired_utc": "2024-01-01T00:00:00Z"}
        provider = _facts({"product_name": name}, "provider", granule=True)
        for role in ("enhancement", "uncertainty", "sensitivity"):
            with self.subTest(role=role):
                confirmed = _check_facts(role, descriptor, provider)
                self.assertTrue({"product", "version", "scene_id", "acquired_utc"} <= confirmed)
        native = _facts({"product_name": name}, "raster.dataset_tags")
        with self.assertRaisesRegex(ValueError, "product contradicts"):
            _check_facts("uncertainty", descriptor, native)

    def test_every_supplied_product_identity_must_agree_with_role(self):
        with fresh_directory() as directory:
            original = descriptors(directory)
            contradictions = [
                {"product": "EMITL2BCH4ENH", "variable": "CH4SENS", "source_role": "uncertainty"},
                {"product": "CH4UNCERT", "variable": "CH4SENS"},
                {"product": "EMITL2BCH4ENH", "variable": "CH4UNCERT", "source_role": "sensitivity"},
            ]
            for values in contradictions:
                with self.subTest(values=values):
                    artifacts = deepcopy(original)
                    artifacts["uncertainty"].update(values)
                    with self.assertRaisesRegex(ValueError, "contradicts"):
                        validate_descriptors({"artifacts": artifacts}, directory)

    def test_wrong_nodata_tag_fails_before_any_interpolation(self):
        # Header/dispatch regression only: no fake raster is observed evidence.
        with fresh_directory() as directory:
            artifacts = descriptors(directory)
            header = SimpleNamespace(count=1, dtypes=["float32"], nodata=0)
            opened = MagicMock()
            opened.__enter__.return_value = header
            fake_rasterio = SimpleNamespace(open=MagicMock(return_value=opened))
            with patch.dict(sys.modules, {"rasterio": fake_rasterio}), \
                 patch("validation.emit.adapter.importlib.util.find_spec", return_value=object()), \
                 patch("validation.emit.adapter.reproject_scene") as warp:
                result = prepare_case({"artifacts": artifacts, "source_kind": "synthetic"}, directory, directory / "prepared")
            self.assertEqual("failed", result["status"])
            self.assertTrue(any("official finite -9999" in item for item in result["limitations"]))
            warp.assert_not_called()

    def test_native_metadata_contradictions_are_rejected_before_warp(self):
        with fresh_directory() as directory:
            artifacts = descriptors(directory)
            cases = [({"product": "CH4SENS"}, None, (1,), (0,)),
                     ({"product_version": "001"}, None, (1,), (0,)),
                     ({"scene_id": "contradictory-native-scene"}, None, (1,), (0,)),
                     ({"acquired_utc": "1999-01-01T00:00:00Z"}, None, (1,), (0,)),
                     ({"UNITS": "kg m-3"}, None, (1,), (0,)),
                     ({}, ("kg m-3",), (1,), (0,)),
                     ({}, ("ppm m",), (1000,), (0,)),
                     ({}, ("ppm m",), (1,), (17,))]
            for index, (tags, units, scales, offsets) in enumerate(cases):
                with self.subTest(index=index):
                    header = SimpleNamespace(count=1, dtypes=["float32"], nodata=-9999,
                        tags=lambda *args: tags, units=units, scales=scales, offsets=offsets)
                    opened = MagicMock()
                    opened.__enter__.return_value = header
                    with patch.dict(sys.modules, {"rasterio": SimpleNamespace(open=MagicMock(return_value=opened))}), \
                         patch("validation.emit.adapter.importlib.util.find_spec", return_value=object()), \
                         patch("validation.emit.adapter.reproject_scene") as warp:
                        result = prepare_case({"artifacts": artifacts, "source_kind": "synthetic"}, directory, directory / ("native_" + str(index)))
                    self.assertEqual("failed", result["status"])
                    self.assertTrue(any("supplier/native" in item for item in result["limitations"]))
                    warp.assert_not_called()

    def test_provider_contradictions_fail_even_without_rasterio(self):
        with fresh_directory() as directory:
            original = descriptors(directory)
            for index, contradictory in enumerate(({"product": "CH4PLM"}, {"version": "001"},
                    {"scene_id": "other"}, {"acquired_utc": "1999-01-01T00:00:00Z"},
                    {"units": "kg m-3"}, {"scale_factor": 1000}, {"add_offset": 17})):
                with self.subTest(contradictory=contradictory):
                    source = directory / ("provider_" + str(index) + ".json")
                    write_json(source, contradictory)
                    artifacts = deepcopy(original)
                    artifacts["enhancement"]["provider_metadata_path"] = str(source)
                    artifacts["enhancement"]["provider_metadata_sha256"] = file_hash(source)
                    with patch("validation.emit.adapter.importlib.util.find_spec", return_value=None):
                        result = prepare_case({"artifacts": artifacts}, directory, directory / ("provider_case_" + str(index)))
                    self.assertEqual("failed", result["status"], result["limitations"])
                    self.assertTrue(any("supplier/native" in item for item in result["limitations"]))

    def test_observed_declarations_and_fake_api_attributes_do_not_confirm_metadata(self):
        with fresh_directory() as directory:
            artifacts = descriptors(directory)
            header = MagicMock(count=1, dtypes=["float32"], nodata=-9999)
            opened = MagicMock()
            opened.__enter__.return_value = header
            with patch.dict(sys.modules, {"rasterio": SimpleNamespace(open=MagicMock(return_value=opened))}), \
                 patch("validation.emit.adapter.importlib.util.find_spec", return_value=object()), \
                 patch("validation.emit.adapter.reproject_scene") as warp:
                result = prepare_case({"artifacts": artifacts}, directory, directory / "unconfirmed")
            self.assertEqual("blocked", result["status"])
            self.assertIsNone(result["case_meta"]["observed_at_utc"])
            self.assertEqual("unknown", result["case_meta"]["timestamp_source"])
            self.assertNotIn("request_path", result)
            self.assertEqual([], result["provenance"]["metadata_checks"]["enhancement"]["native"]["confirmed"])
            warp.assert_not_called()

    def test_provider_cmr_and_stac_metadata_are_hashed_and_cross_checked(self):
        with fresh_directory() as directory:
            original = descriptors(directory)
            descriptor = original["enhancement"]
            payloads = [
                {"type": "Feature", "id": descriptor["scene_id"], "collection": "EMITL2BCH4ENH",
                 "properties": {"version": "002", "datetime": descriptor["acquired_utc"]}},
                {"GranuleUR": descriptor["scene_id"], "CollectionReference": {"ShortName": "EMITL2BCH4ENH", "Version": "002"},
                 "TemporalExtent": {"RangeDateTime": {"BeginningDateTime": descriptor["acquired_utc"]}}},
            ]
            for index, payload in enumerate(payloads):
                with self.subTest(format=index):
                    path = directory / ("supplier_" + str(index) + ".json")
                    write_json(path, payload)
                    artifacts = deepcopy(original)
                    artifacts["enhancement"].update(provider_metadata_path=str(path), provider_metadata_sha256=file_hash(path))
                    with patch("validation.emit.adapter.importlib.util.find_spec", return_value=None):
                        result = prepare_case({"artifacts": artifacts}, directory, directory / ("matched_" + str(index)))
                    self.assertEqual("blocked", result["status"])  # No native numeric/warp validation was executed.
                    self.assertEqual(descriptor["acquired_utc"], result["case_meta"]["observed_at_utc"])
                    self.assertEqual("product_metadata", result["case_meta"]["timestamp_source"])
                    self.assertTrue(any(ref["path"] == str(path) and ref["sha256"] == file_hash(path) for ref in result["evidence_refs"]))
            artifacts["enhancement"]["provider_metadata_sha256"] = "0" * 64
            with patch("validation.emit.adapter.importlib.util.find_spec", return_value=None):
                result = prepare_case({"artifacts": artifacts}, directory, directory / "bad_supplier_hash")
            self.assertEqual("failed", result["status"])
            self.assertTrue(any("provider metadata SHA256" in item for item in result["limitations"]))

    def test_unrelated_provider_metadata_cannot_replace_native_timestamp_reference(self):
        with fresh_directory() as directory:
            descriptor = descriptors(directory)["enhancement"]
            provider_path = directory / "unrelated_provider.json"
            write_json(provider_path, {"description": "No acquisition metadata in this JSON"})
            descriptor["provider_metadata_path"] = str(provider_path)
            provider = _provider_checks("enhancement", descriptor, directory)
            self.assertEqual([], provider["confirmed"])
            result = {"case_meta": {}}
            _confirmed_acquisition(result, descriptor, {"provider": provider,
                "native": {"confirmed": ["scene_id", "acquired_utc"]}})
            self.assertEqual(descriptor["path"], result["case_meta"]["timestamp_evidence_ref"])
            self.assertNotEqual(str(provider_path), result["case_meta"]["timestamp_evidence_ref"])

    def test_correct_nodata_tag_preserves_a_valid_zero_through_adapter(self):
        # GDAL is mocked; this specifically checks that adapter quality cleanup
        # preserves valid zero after dispatch with the correct source fill tag.
        with fresh_directory() as directory:
            descriptors_ = descriptors(directory)
            metadata = load_json(ROOT / "examples/input/grid_metadata.json")
            metadata.update(rows=1, columns=2, source_kind="synthetic", scene_id=descriptors_["enhancement"]["scene_id"],
                            facility_id="fixture-facility-001", observation_id="synthetic-unlinked")
            cells = [{"row": 0, "column": 0, "enhancement_ppm_m": 0.0},
                     {"row": 0, "column": 1, "enhancement_ppm_m": 100.0}]
            header = SimpleNamespace(count=1, dtypes=["float32"], nodata=-9999)
            opened = MagicMock()
            opened.__enter__.return_value = header
            fake_rasterio = SimpleNamespace(open=MagicMock(return_value=opened))
            class QualityArray:
                def __getitem__(self, index):
                    return 1.0
            case = {"artifacts": descriptors_, "source_kind": "synthetic", "roi": [3, 0, 3.02, .02],
                    "facility_id": "fixture-facility-001", "observation_id": "synthetic-unlinked"}
            with patch.dict(sys.modules, {"rasterio": fake_rasterio}), \
                 patch("validation.emit.adapter.importlib.util.find_spec", return_value=object()), \
                 patch("validation.emit.adapter.reproject_scene", return_value=({"enhancement_grid": cells, "grid_metadata": metadata}, {})), \
                 patch("validation.emit.adapter._aligned", return_value=(QualityArray(), {})):
                result = prepare_case(case, directory, directory / "prepared")
            self.assertEqual("ready", result["status"], result["limitations"])
            self.assertEqual(0.0, result["enhancement"][0]["enhancement_ppm_m"])
            _, loaded, _ = load_inputs(load_json(result["request_path"]), result["request_path"])
            self.assertEqual(0.0, loaded["enhancement_grid"][0]["enhancement_ppm_m"])

    def test_png_bytes_and_plume_without_metadata_association_are_rejected(self):
        with fresh_directory() as directory:
            artifacts = descriptors(directory)
            Path(artifacts["enhancement"]["path"]).write_bytes(b"\x89PNG\r\n")
            with self.assertRaisesRegex(ValueError, "not TIFF"):
                validate_descriptors({"artifacts": artifacts}, directory)
            artifacts = descriptors(directory)
            artifacts["plume"] = {**artifacts["enhancement"], "product": "CH4PLM", "scene_id": "synthetic-plume-id"}
            with self.assertRaisesRegex(ValueError, "association"):
                validate_descriptors({"artifacts": artifacts}, directory)

    def test_missing_rasterio_blocks_geometry_and_observation_claim(self):
        with fresh_directory() as directory, patch("validation.emit.adapter.importlib.util.find_spec", return_value=None):
            result = prepare_case({"artifacts": descriptors(directory)}, directory, directory / "prepared")
            self.assertEqual("blocked", result["status"])
            self.assertNotIn("coordinate_registration", result)
            self.assertNotIn("request_path", result)
            self.assertIsNone(result["reference_mask"])

    def test_quality_support_does_not_replace_invalid_values_with_zero(self):
        self.assertTrue(quality_valid(10, 1, {}))
        for values in [(None, 1), (10, None), (float("nan"), 1), (-1, 1), (1, 0), (1, -1)]:
            with self.subTest(values=values):
                self.assertFalse(quality_valid(*values, {}))
        self.assertFalse(quality_valid(20, .5, {"max_uncertainty_ppm_m": 10, "min_sensitivity": .8}))
        with self.assertRaises(ValueError):
            quality_valid(None, None, {"min_sensitivity": -1})

    def test_signed_urls_are_redacted_and_html_download_is_failed(self):
        self.assertNotIn("very-secret", safe_url("https://user:password@example.org/a?token=very-secret&version=002"))
        with fresh_directory() as directory:
            artifact = {"url": "https://example.invalid/test.tif", "product": "CH4ENH", "version": "002",
                        "scene_id": "synthetic", "acquired_utc": "2020-01-01T00:00:00Z"}
            class Response(io.BytesIO):
                status = 200
            with patch("validation.emit.acquire._open_url", return_value=Response(b"<html>login</html>")):
                result = download_manifest({"artifacts": {"enhancement": artifact}}, directory / "download")
            self.assertEqual("failed", result["status"])
            self.assertEqual({}, result["artifacts"])
            self.assertFalse((directory / "download/enhancement.tif").exists())


@unittest.skipUnless(importlib.util.find_spec("rasterio") is not None, "Rasterio unavailable: external EMIT raster alignment not executed")
class EmitRasterAdapterTests(unittest.TestCase):
    def test_real_geotiff_native_metadata_conflict_is_rejected(self):
        """A generated raster checks metadata reading, never EMIT observations."""
        import numpy as np
        import rasterio
        from rasterio.transform import from_origin
        with fresh_directory() as directory:
            artifacts = descriptors(directory, bytes_only=False)
            for role, descriptor in artifacts.items():
                with rasterio.open(descriptor["path"], "w", driver="GTiff", height=2, width=2, count=1,
                        dtype="float32", crs="EPSG:4326", transform=from_origin(3, .02, .001, .001), nodata=-9999) as dst:
                    dst.write(np.ones((2, 2), dtype="float32"), 1)
                    if role == "enhancement":
                        dst.update_tags(product_version="001", scene_id="different-native-scene", UNITS="kg m-3")
                        dst.scales = (1000,)
                        dst.offsets = (17,)
            with patch("validation.emit.adapter.reproject_scene") as warp:
                result = prepare_case({"artifacts": artifacts, "source_kind": "synthetic"}, directory, directory / "prepared")
            self.assertEqual("failed", result["status"])
            warp.assert_not_called()

    def test_partial_plume_support_never_becomes_complete_truth(self):
        import numpy as np
        import rasterio
        from rasterio.transform import from_origin
        with fresh_directory() as directory:
            artifacts = descriptors(directory, bytes_only=False)
            profile = dict(driver="GTiff", height=20, width=20, count=1, dtype="float32", crs="EPSG:4326",
                           transform=from_origin(3, .02, .001, .001), nodata=-9999)
            for role, descriptor in artifacts.items():
                values = np.ones((20, 20), dtype="float32") * (100 if role == "enhancement" else 1)
                values[5:8, 5:8] = -9999
                with rasterio.open(descriptor["path"], "w", **profile) as dst:
                    dst.write(values, 1)
            plume_path = directory / "plume.tif"
            plume_values = np.full((20, 20), -9999, dtype="float32")
            plume_values[12:16, 12:16] = 100
            with rasterio.open(plume_path, "w", **profile) as dst:
                dst.write(plume_values, 1)
            artifacts["plume"] = {**artifacts["enhancement"], "path": str(plume_path), "product": "CH4PLM",
                "scene_id": "synthetic-plume-not-observed", "associated_enhancement_scene_ids": [artifacts["enhancement"]["scene_id"]],
                "association_source": "Explicit synthetic test association only"}
            case = {"artifacts": artifacts, "source_kind": "synthetic", "roi": [3, 0, 3.02, .02],
                    "facility_id": "fixture-facility-001", "observation_id": "synthetic-unlinked", "parameters": {"threshold_sigma": 3.5}}
            result = prepare_case(case, directory, directory / "prepared")
            self.assertEqual("ready", result["status"], result["limitations"])
            self.assertIsNone(result["reference_mask"])
            self.assertEqual("partial_positive_reference", result["reference_kind"])
            request = load_json(result["request_path"])
            self.assertNotIn("reference_mask", request["inputs"])
            self.assertEqual(case["parameters"], request["parameters"])
            self.assertEqual("synthetic", result["metadata"]["source_kind"])
            self.assertEqual("passed", result["coordinate_registration"]["status"])
            self.assertTrue(any(row["is_evaluable"] for row in result["evaluation_mask"]))
            self.assertTrue(any(not row["is_evaluable"] for row in result["evaluation_mask"]))
            load_inputs(request, result["request_path"])


if __name__ == "__main__":
    unittest.main()
