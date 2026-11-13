"""Read-only EMIT discovery and explicit numeric-COG download manifests.

No credentials are saved. Optional EARTHDATA_TOKEN is sent only to NASA hosts.
Metadata discovery never makes an observation into a scientific validation case.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from _interface.runtime import write_json

DEFAULT_ENDPOINTS = [
    "https://cmr.earthdata.nasa.gov/search/granules.json?short_name=EMITL2BCH4ENH&version=002&page_size=1",
    "https://cmr.earthdata.nasa.gov/search/granules.json?short_name=EMITL2BCH4PLM&version=002&page_size=1",
    "https://earth.gov/eic/api/stac/ghgc/collections/emit-ch4plume-v2/items?limit=1",
    "https://data.ghg.center/api/stac/collections/emit-ch4plume-v2/items?limit=1",
]
TIFF_SIGNATURES = (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def safe_url(url):
    """Strip URL credentials and signed/token query values from persisted logs."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if parts.port:
        host += ":" + str(parts.port)
    query = [(k, "REDACTED" if re.search("token|signature|credential|password|secret|key", k, re.I) else v)
             for k, v in urllib.parse.parse_qsl(parts.query)]
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, urllib.parse.urlencode(query), ""))


def safe_error(exc):
    message = str(exc)
    return re.sub(r"https?://[^\s'\"<>]+", lambda match: safe_url(match.group(0)), message)[:600]


def _request(url, *, use_earthdata_token=False):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.username or parsed.password:
        raise ValueError("Use an HTTPS source URL without embedded credentials")
    headers = {"User-Agent": "methane-contract-1.1-external-validation", "Accept-Encoding": "identity"}
    nasa_host = (parsed.hostname or "").endswith(".nasa.gov")
    if use_earthdata_token and nasa_host and os.environ.get("EARTHDATA_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["EARTHDATA_TOKEN"]
    return urllib.request.Request(url, headers=headers)


class _NasaOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        redirected = super().redirect_request(request, response, code, message, headers, new_url)
        if redirected is not None and not (urllib.parse.urlsplit(new_url).hostname or "").endswith(".nasa.gov"):
            redirected.remove_header("Authorization")
        return redirected


def _open_url(request, timeout):
    return urllib.request.build_opener(_NasaOnlyRedirect()).open(request, timeout=timeout)


def discover(output_dir, timeout=12, endpoints=None):
    """Attempt official catalog endpoints and persist exact access outcomes."""
    output = Path(output_dir).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Acquisition outputs must remain inside methane")
    output.mkdir(parents=True, exist_ok=True)
    attempts, candidates = [], []
    for url in endpoints or DEFAULT_ENDPOINTS:
        attempt = {"url": safe_url(url), "attempted_at_utc": utc_now(),
                   "authentication": "earthdata_token" if os.environ.get("EARTHDATA_TOKEN") and ".nasa.gov" in url else "public_no_credentials"}
        try:
            with _open_url(_request(url, use_earthdata_token=True), timeout=timeout) as response:
                attempt.update(http_status=response.status, content_type=response.headers.get("Content-Type"))
                payload = response.read(4_000_001)
                if len(payload) > 4_000_000:
                    raise ValueError("Discovery response exceeds 4 MB")
                content = json.loads(payload)
                if not isinstance(content, dict):
                    raise ValueError("Discovery JSON must be an object")
                for entry in content.get("feed", {}).get("entry", []):
                    candidates.append({"scene_or_granule_id": entry.get("producer_granule_id"),
                        "acquired_utc": entry.get("time_start"), "source": safe_url(url),
                        "links": [safe_url(link["href"]) for link in entry.get("links", []) if link.get("href", "").lower().endswith(".tif")]})
                for item in content.get("features", []):
                    candidates.append({"scene_or_granule_id": item.get("id"),
                        "acquired_utc": item.get("properties", {}).get("datetime"), "source": safe_url(url),
                        "links": [safe_url(asset["href"]) for asset in item.get("assets", {}).values()
                                  if asset.get("href", "").lower().endswith(".tif")]})
                attempt["status"] = "metadata_accessible"
        except urllib.error.HTTPError as exc:
            attempt.update(status="blocked", reason="HTTP access denied" if exc.code in (401, 403) else "HTTP request failed",
                           http_status=exc.code, error_type=type(exc).__name__)
        except (urllib.error.URLError, OSError) as exc:
            attempt.update(status="blocked", reason="Network/proxy/TLS access failed", error_type=type(exc).__name__, detail=safe_error(exc))
        except (ValueError, TypeError) as exc:
            attempt.update(status="failed", reason="Invalid discovery payload", error_type=type(exc).__name__, detail=safe_error(exc))
        attempts.append(attempt)
    result = {"status": "blocked", "created_at_utc": utc_now(), "attempts": attempts,
              "candidates": candidates, "numeric_cogs_acquired": 0,
              "reason": "No paired numeric ENH/UNCERT/SENS/PLM COG case acquired by metadata discovery",
              "authentication_note": "Earthdata account/token may be required for protected NASA data; GHGC OIDC is separate. No token value is logged.",
              "limitations": ["Metadata accessibility is not numeric data acquisition", "No acquired UTC inferred from filenames or filesystem times"]}
    write_json(output / "acquisition_report.json", result)
    return result


class _IncompleteDownload(ValueError):
    """A response body is not a verified complete source object."""


def _positive_size(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(name + " must be a positive integer")
    return value


def _response_extent(response):
    """Inspect HTTP framing before treating any bytes as a complete artifact."""
    status = response.status
    headers = getattr(response, "headers", {})
    if status not in (200, 206):
        raise ValueError("Expected HTTP 200 or 206, received " + str(status))
    if headers.get("Content-Encoding", "identity").lower() != "identity":
        raise ValueError("Encoded download cannot be checked against source byte lengths")
    length = headers.get("Content-Length")
    if length is not None:
        if not re.fullmatch(r"[0-9]+", str(length)):
            raise ValueError("Invalid HTTP Content-Length")
        length = _positive_size(int(length), "Content-Length")
    content_range = headers.get("Content-Range")
    extent = {"http_status": status, "content_length": length, "content_range": content_range}
    if status == 206:
        match = re.fullmatch(r"bytes\s+(\d+)-(\d+)/(\d+)", content_range or "", flags=re.IGNORECASE)
        if not match:
            raise _IncompleteDownload("HTTP 206 requires a known complete-object Content-Range")
        start, end, total = map(int, match.groups())
        if not 0 <= start <= end < total:
            raise ValueError("Invalid HTTP Content-Range bounds")
        if length is not None and length != end - start + 1:
            raise ValueError("Content-Length contradicts Content-Range")
        extent.update(range_start=start, range_end=end, source_total_bytes=total,
                      full_object_range=(start == 0 and end == total - 1))
    elif content_range is not None:
        raise ValueError("Unexpected Content-Range on HTTP 200 response")
    return extent


def download_manifest(manifest, output_dir, timeout=30, max_bytes=512_000_000):
    """Download explicitly selected HTTPS TIFFs; preserve source IDs and hashes."""
    _positive_size(max_bytes, "max_bytes")
    if max_bytes < 4:
        raise ValueError("max_bytes must accommodate a TIFF signature")
    output = Path(output_dir).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Acquisition outputs must remain inside methane")
    if output.exists():
        raise FileExistsError("Choose a fresh download output directory")
    output.mkdir(parents=True)
    result = {"status": "ready", "created_at_utc": utc_now(), "artifacts": {}, "attempts": [], "limitations": []}
    for role, descriptor in manifest.get("artifacts", {}).items():
        if not re.fullmatch(r"[a-z_]+", role):
            raise ValueError("Invalid artifact role")
        url = descriptor.get("url", descriptor.get("source_url", ""))
        attempt = {"role": role, "url": safe_url(url), "attempted_at_utc": utc_now()}
        path = output / (role + ".tif")
        partial_path = output / (role + ".tif.partial")
        digest, count = hashlib.sha256(), 0
        try:
            for key in ("product", "version", "scene_id", "acquired_utc"):
                if not descriptor.get(key):
                    raise ValueError("Explicit source descriptor missing " + key)
            expected_size = descriptor.get("size_bytes")
            if expected_size is not None:
                _positive_size(expected_size, "descriptor.size_bytes")
            expected_sha = descriptor.get("sha256")
            if expected_sha is not None and (not isinstance(expected_sha, str)
                                             or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha)):
                raise ValueError("Source SHA256 must contain 64 hexadecimal characters")
            with _open_url(_request(url, use_earthdata_token=True), timeout=timeout) as response:
                extent = _response_extent(response)
                attempt.update(extent)
                if extent.get("range_start", 0) != 0:
                    raise _IncompleteDownload("Nonzero HTTP range is not a complete TIFF object; no reassembly performed")
                source_length = extent.get("source_total_bytes", extent["content_length"])
                if source_length is not None and source_length > max_bytes:
                    raise _IncompleteDownload("Source object exceeds configured maximum bytes")
                if expected_size is not None and source_length is not None and expected_size != source_length:
                    raise ValueError("Expected source size contradicts HTTP complete-object length")
                first = response.read(4)
                if first not in TIFF_SIGNATURES:
                    raise ValueError("Downloaded bytes are not TIFF (login/PNG responses rejected)")
                count = len(first)
                digest.update(first)
                with partial_path.open("wb") as destination:
                    destination.write(first)
                    while chunk := response.read(min(1024 * 1024, max_bytes - count + 1)):
                        count += len(chunk)
                        if count > max_bytes:
                            # Keep the hash and file restricted to bytes actually saved.
                            count -= len(chunk)
                            raise _IncompleteDownload("COG download exceeds configured maximum bytes")
                        digest.update(chunk)
                        destination.write(chunk)
                if extent["content_length"] is not None and count != extent["content_length"]:
                    raise _IncompleteDownload("Response body length differs from Content-Length")
                if extent["http_status"] == 206:
                    if not extent["full_object_range"] or count != extent["source_total_bytes"]:
                        raise _IncompleteDownload("HTTP 206 contains only part of the source object; no reassembly performed")
                if expected_size is not None and count != expected_size:
                    raise _IncompleteDownload("Response body length differs from expected source size")
                sha = digest.hexdigest()
                if expected_sha and expected_sha.lower() != sha:
                    raise ValueError("Source SHA256 does not match downloaded bytes")
                if source_length is None and expected_size is None and expected_sha is None:
                    raise _IncompleteDownload("No complete-object length or expected checksum to verify download")
                partial_path.replace(path)
                clean = {k: v for k, v in descriptor.items() if k not in {"url", "source_url"}}
                clean.update(path=str(path), sha256=sha, size_bytes=count, source_url=safe_url(url), retrieved_at_utc=utc_now())
                result["artifacts"][role] = clean
                attempt.update(status="downloaded", bytes=count, sha256=sha,
                               hash_scope="complete_source_object", downloaded_body_complete=True)
        except (_IncompleteDownload, http.client.IncompleteRead) as exc:
            attempt.update(status="partial", reason=safe_error(exc), error_type=type(exc).__name__,
                           downloaded_body_complete=False, bytes=count)
            if partial_path.exists():
                attempt.update(saved_partial_path=str(partial_path), partial_bytes_sha256=digest.hexdigest(),
                               hash_scope="downloaded_partial_bytes")
            if result["status"] != "failed":
                result["status"] = "blocked"
        except urllib.error.HTTPError as exc:
            attempt.update(status="blocked", http_status=exc.code, reason="HTTP download blocked", error_type=type(exc).__name__)
            if result["status"] != "failed":
                result["status"] = "blocked"
        except (urllib.error.URLError, OSError) as exc:
            attempt.update(status="blocked", reason="Network/proxy/TLS download blocked", error_type=type(exc).__name__, detail=safe_error(exc))
            if result["status"] != "failed":
                result["status"] = "blocked"
        except (ValueError, TypeError) as exc:
            attempt.update(status="failed", reason=safe_error(exc), error_type=type(exc).__name__)
            result["status"] = "failed"
        if attempt.get("status") != "partial" and partial_path.exists():
            partial_path.unlink()
        result["attempts"].append(attempt)
    if not result["artifacts"]:
        result["status"] = "blocked" if not manifest.get("artifacts") else result["status"]
        result["limitations"].append("No numeric COG artifact acquired")
    result["limitations"].append("TIFF signature only checks container; numeric geospatial and identity checks run in adapter")
    write_json(output / "download_manifest.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--timeout", type=float, default=12)
    args = parser.parse_args()
    if args.manifest:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
        result = download_manifest(manifest, args.output, timeout=args.timeout)
    else:
        result = discover(args.output, timeout=args.timeout)
    print(json.dumps({"status": result["status"], "output": str(args.output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
