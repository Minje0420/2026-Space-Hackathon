"""Small HTTP byte fixtures test acquisition integrity, never actual EMIT data."""
from contextlib import contextmanager
import hashlib
import io
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch
from uuid import uuid4

from validation.emit.acquire import ROOT, download_manifest


@contextmanager
def fresh_directory():
    base = ROOT / "outputs/_tests"
    path = base / ("emit_download_" + uuid4().hex)
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        if not path.resolve().is_relative_to(base.resolve()) or path.resolve() == base.resolve():
            raise RuntimeError("Unsafe test cleanup")
        shutil.rmtree(path)


class Response(io.BytesIO):
    def __init__(self, data, status=200, headers=None):
        super().__init__(data)
        self.status = status
        self.headers = headers or {}
        self.bytes_read = 0

    def read(self, size=-1):
        data = super().read(size)
        self.bytes_read += len(data)
        return data


class EmitDownloadIntegrityTests(unittest.TestCase):
    # A TIFF prefix is sufficient only for this transport test. Raster validation
    # remains the adapter's job and these bytes are explicitly nonobservational.
    data = b"II*\x00transport-test-fixture"
    descriptor = {"url": "https://example.invalid/synthetic-transport.tif",
                  "product": "CH4ENH", "version": "002", "scene_id": "not-observed",
                  "acquired_utc": "2020-01-01T00:00:00Z"}

    def download(self, directory, response, descriptor=None, **kwargs):
        with patch("validation.emit.acquire._open_url", return_value=response):
            return download_manifest({"artifacts": {"enhancement": descriptor or self.descriptor}},
                                     directory / "download", **kwargs)

    def test_complete_200_is_promoted_only_after_length_and_checksum_match(self):
        with fresh_directory() as directory:
            sha = hashlib.sha256(self.data).hexdigest()
            result = self.download(directory, Response(self.data, headers={"Content-Length": str(len(self.data))}),
                                   {**self.descriptor, "sha256": sha, "size_bytes": len(self.data)})
            self.assertEqual("ready", result["status"])
            self.assertEqual(sha, result["artifacts"]["enhancement"]["sha256"])
            self.assertEqual(self.data, Path(result["artifacts"]["enhancement"]["path"]).read_bytes())
            self.assertEqual("complete_source_object", result["attempts"][0]["hash_scope"])
            self.assertFalse((directory / "download/enhancement.tif.partial").exists())

    def test_audit_14_byte_206_is_partial_with_only_partial_hash(self):
        blob = b"II*\x00" + b"x" * 10
        with fresh_directory() as directory:
            result = self.download(directory, Response(blob, 206, {
                "Content-Length": "14", "Content-Range": "bytes 0-13/1000000"}))
            self.assertEqual("blocked", result["status"])
            self.assertEqual({}, result["artifacts"])
            attempt = result["attempts"][0]
            self.assertEqual("partial", attempt["status"])
            self.assertFalse(attempt["downloaded_body_complete"])
            self.assertNotIn("sha256", attempt)
            self.assertEqual(hashlib.sha256(blob).hexdigest(), attempt["partial_bytes_sha256"])
            self.assertEqual(blob, Path(attempt["saved_partial_path"]).read_bytes())
            self.assertFalse((directory / "download/enhancement.tif").exists())

    def test_complete_206_range_can_be_verified(self):
        size = len(self.data)
        with fresh_directory() as directory:
            result = self.download(directory, Response(self.data, 206, {
                "Content-Length": str(size), "Content-Range": f"bytes 0-{size-1}/{size}"}))
            self.assertEqual("ready", result["status"])
            self.assertTrue(result["attempts"][0]["full_object_range"])

    def test_missing_or_unknown_206_extent_stays_partial(self):
        for headers in ({}, {"Content-Range": "bytes 0-13/*"}, {"Content-Range": "bytes 100-113/1000"}):
            with self.subTest(headers=headers), fresh_directory() as directory:
                result = self.download(directory, Response(self.data, 206, headers))
                self.assertEqual("blocked", result["status"])
                self.assertEqual("partial", result["attempts"][0]["status"])
                self.assertEqual({}, result["artifacts"])

    def test_truncated_body_does_not_satisfy_content_length(self):
        with fresh_directory() as directory:
            result = self.download(directory, Response(self.data, headers={"Content-Length": "1000"}))
            self.assertEqual("blocked", result["status"])
            self.assertEqual({}, result["artifacts"])
            self.assertEqual(len(self.data), result["attempts"][0]["bytes"])

    def test_checksum_or_expected_size_contradictions_fail(self):
        for expected in ({"sha256": "0" * 64}, {"size_bytes": len(self.data) + 1}):
            with self.subTest(expected=expected), fresh_directory() as directory:
                result = self.download(directory, Response(self.data, headers={"Content-Length": str(len(self.data))}),
                                       {**self.descriptor, **expected})
                self.assertEqual("failed", result["status"])
                self.assertEqual({}, result["artifacts"])
                self.assertFalse((directory / "download/enhancement.tif").exists())

    def test_malformed_expected_checksum_is_reported_without_opening_source(self):
        with fresh_directory() as directory, patch("validation.emit.acquire._open_url") as opened:
            result = download_manifest({"artifacts": {"enhancement": {
                **self.descriptor, "sha256": int("1" * 64)}}}, directory / "download")
            self.assertEqual("failed", result["status"])
            self.assertEqual({}, result["artifacts"])
            opened.assert_not_called()

    def test_unframed_body_needs_expected_size_or_checksum(self):
        with fresh_directory() as directory:
            result = self.download(directory, Response(self.data))
            self.assertEqual("blocked", result["status"])
            self.assertEqual({}, result["artifacts"])
        with fresh_directory() as directory:
            result = self.download(directory, Response(self.data),
                                   {**self.descriptor, "sha256": hashlib.sha256(self.data).hexdigest()})
            self.assertEqual("ready", result["status"])

    def test_over_limit_is_blocked_before_read(self):
        response = Response(self.data, headers={"Content-Length": "1000000"})
        with fresh_directory() as directory:
            result = self.download(directory, response, max_bytes=100)
            self.assertEqual("blocked", result["status"])
            self.assertEqual(0, response.bytes_read)
            self.assertEqual({}, result["artifacts"])

    def test_encoded_or_contradictory_range_headers_are_failed(self):
        variants = [(200, {"Content-Encoding": "gzip"}),
                    (200, {"Content-Range": "bytes 0-13/14"}),
                    (206, {"Content-Range": "bytes 0-13/14", "Content-Length": "15"})]
        for status, headers in variants:
            with self.subTest(status=status, headers=headers), fresh_directory() as directory:
                result = self.download(directory, Response(self.data, status, headers))
                self.assertEqual("failed", result["status"])
                self.assertEqual({}, result["artifacts"])


if __name__ == "__main__":
    unittest.main()
