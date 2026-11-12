"""Reproject a local EPSG:4326 enhancement GeoTIFF into contract 1.1 UTM cells.

This is an explicit preprocessing tool, never part of the three-output model API.
Rasterio/GDAL performs the coordinate transform; assigning a CRS is insufficient.
No PNG, RGB rendering, emission-rate conversion, or observation association is used.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import math
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.grid_geometry import pixel_center_m, validate_grid_geometry
from _interface.runtime import load_inputs, write_artifact, write_json
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json


def choose_utm(roi):
    """Small WGS84 ROI -> WGS84 UTM zone; reject ambiguous/cross-zone ROIs."""
    west, south, east, north = roi
    if not (-180 <= west < east <= 180 and -80 <= south < north <= 84):
        raise ValueError("ROI must be west,south,east,north inside UTM coverage without antimeridian crossing")
    zone = min(60, int(math.floor(((west + east) / 2 + 180) / 6)) + 1)
    if west < -180 + 6 * (zone - 1) or east > -180 + 6 * zone or south < 0 < north:
        raise ValueError("Use a small ROI within one UTM zone and hemisphere")
    return f"EPSG:{32600 + zone if (south + north) / 2 >= 0 else 32700 + zone}"


def _source_window_for_target(dataset, target_crs, target_bounds, halo=2):
    """Cover the full output pixel footprints, including padding, in source cells.

    Inverse-densified target bounds matter for coarse average output pixels: a
    small fixed halo around the requested ROI alone can truncate their support.
    Inverse affine corners also support rotated optional reference rasters.
    """
    from rasterio.warp import transform_bounds
    from rasterio.windows import Window

    left, bottom, right, top = transform_bounds(target_crs, dataset.crs, *target_bounds, densify_pts=21)
    inverse = ~dataset.transform
    corners = [inverse * (x, y) for x in (left, right) for y in (bottom, top)]
    col0 = max(0, math.floor(min(c[0] for c in corners)) - halo)
    row0 = max(0, math.floor(min(c[1] for c in corners)) - halo)
    col1 = min(dataset.width, math.ceil(max(c[0] for c in corners)) + halo)
    row1 = min(dataset.height, math.ceil(max(c[1] for c in corners)) + halo)
    if col1 <= col0 or row1 <= row0:
        raise ValueError("Target grid does not overlap the source raster")
    return Window(col0, row0, col1 - col0, row1 - row0)


def reproject_scene(source, *, roi, pixel_size_m, scene_id, facility_id,
                    observation_id, source_kind, product, product_version,
                    native_resolution_m, resampling_method="bilinear", reference=None):
    """Return (artifacts, provenance); source is a single-band EPSG:4326 raster.

    Missing enhancement values remain NaN during warping, then become CSV null.
    A separate source-validity mask is warped nearest-neighbour and intersected
    with finite warped values; interpolation never fills a missing source centre.
    Reference rasters must be 0/1 with a known label for every valid output cell.
    """
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.warp import Resampling, reproject, transform_bounds

    if source_kind not in {"observed", "synthetic"}:
        raise ValueError("source_kind must be observed or synthetic")
    if resampling_method not in {"bilinear", "average"}:
        raise ValueError("Continuous resampling must be bilinear or average")
    if not math.isfinite(pixel_size_m) or pixel_size_m <= 0:
        raise ValueError("pixel_size_m must be finite and positive")
    if not math.isfinite(native_resolution_m) or native_resolution_m <= 0:
        raise ValueError("Original nominal spatial resolution must be positive")
    target_crs = choose_utm(roi)
    with rasterio.open(source) as src:
        if src.crs is None or src.crs.to_epsg() != 4326 or src.count != 1:
            raise ValueError("Expected a single-band EPSG:4326 enhancement GeoTIFF")
        if src.transform.b != 0 or src.transform.d != 0 or src.transform.a <= 0 or src.transform.e >= 0:
            raise ValueError("Expected north-up geographic source COG")
        west, south, east, north = roi
        if not (src.bounds.left <= west < east <= src.bounds.right and
                src.bounds.bottom <= south < north <= src.bounds.top):
            raise ValueError("ROI must lie inside the source raster bounds")
        left, bottom, right, top = transform_bounds(src.crs, target_crs, *roi, densify_pts=21)
        left = math.floor(left / pixel_size_m) * pixel_size_m
        top = math.ceil(top / pixel_size_m) * pixel_size_m
        width = math.ceil((right - left) / pixel_size_m)
        height = math.ceil((top - bottom) / pixel_size_m)
        if width * height > 2_000_000:
            raise ValueError("CSV ROI exceeds two million cells; use a smaller ROI or coarser grid")
        dst_transform = from_origin(left, top, pixel_size_m, pixel_size_m)
        target_bounds = (left, top - height * pixel_size_m, left + width * pixel_size_m, top)
        window = _source_window_for_target(src, target_crs, target_bounds)
        source_data = src.read(1, window=window, masked=True).astype("float64")
        src_values = source_data.filled(np.nan)
        source_valid = (~np.ma.getmaskarray(source_data) & np.isfinite(src_values)).astype("uint8")
        src_values[source_valid == 0] = np.nan
        source_transform = src.window_transform(window)
        destination = np.full((height, width), np.nan, dtype="float64")
        valid = np.zeros((height, width), dtype="uint8")
        common = dict(src_transform=source_transform, src_crs=src.crs,
                      dst_transform=dst_transform, dst_crs=target_crs)
        reproject(src_values, destination, src_nodata=np.nan, dst_nodata=np.nan,
                  resampling=getattr(Resampling, resampling_method), **common)
        reproject(source_valid, valid, dst_nodata=0,
                  resampling=Resampling.nearest, **common)
        # Clip to requested geographic ROI; padded projected bounding cells stay null.
        from rasterio.warp import transform
        xs = left + (np.arange(width) + 0.5) * pixel_size_m
        ys = top - (np.arange(height) + 0.5) * pixel_size_m
        xx, yy = np.meshgrid(xs, ys)
        lon, lat = transform(target_crs, "EPSG:4326", xx.ravel(), yy.ravel())
        lon, lat = np.asarray(lon).reshape(valid.shape), np.asarray(lat).reshape(valid.shape)
        valid &= ((lon >= west) & (lon <= east) & (lat >= south) & (lat <= north)).astype("uint8")
        destination[(valid == 0) | ~np.isfinite(destination)] = np.nan
        valid = np.isfinite(destination)
        metadata = {
            "scene_id": scene_id, "facility_id": facility_id, "observation_id": observation_id,
            "rows": height, "columns": width, "pixel_size_m": pixel_size_m,
            "crs": target_crs, "origin_x_m": left, "origin_y_m": top,
            "source_kind": source_kind,
            "description": f"{product} {product_version}; actual EPSG:4326 to UTM ROI reprojection; units ppm*m",
            "grid_layout": "north_up_square", "origin_reference": "upper_left_pixel_outer_corner",
            "row_direction": "south", "column_direction": "east", "source_crs": "EPSG:4326",
            "resampling_method": resampling_method,
        }
        validate_grid_geometry(metadata)
        grid = [{"row": r, "column": c,
                 "enhancement_ppm_m": float(destination[r, c]) if valid[r, c] else None}
                for r in range(height) for c in range(width)]
        artifacts = {"enhancement_grid": grid, "grid_metadata": metadata}
        provenance = {
            "source_path": str(Path(source).resolve()), "source_sha256": file_hash(source),
            "product": product, "product_version": product_version, "scene_id": scene_id,
            "source_kind": source_kind, "units": "ppm*m", "source_crs": src.crs.to_string(),
            "source_bounds_wgs84": list(src.bounds), "source_pixel_size_degrees": list(src.res),
            "source_nominal_spatial_resolution_m": native_resolution_m,
            "source_transform": list(src.transform)[:6], "source_nodata": str(src.nodata),
            "source_tags": src.tags(), "source_shape": [src.height, src.width],
            "source_read_window": [window.col_off, window.row_off, window.width, window.height],
            "window_policy": "Full padded target pixel bounds inverse-transformed with densify_pts=21, then two source-cell interpolation halo and source clamp",
            "roi_wgs84": list(roi), "utm_selection": "ROI centre longitude zone; hemisphere from latitude; single zone ROI enforced",
            "target_crs": target_crs, "target_pixel_size_m": pixel_size_m,
            "target_transform": list(dst_transform)[:6], "target_shape": [height, width],
            "continuous_resampling": resampling_method, "validity_resampling": "nearest",
            "reference_mask_resampling": "nearest" if reference else "not_applicable",
            "nodata_policy": "GDAL masked NaN interpolation plus nearest source-validity mask; centres outside ROI are null; indices retained",
            "valid_cells": int(valid.sum()), "nodata_cells": int((~valid).sum()),
            "pixel_0_0_center_m": list(pixel_center_m(metadata, 0, 0)),
            "sensor_resolution_claim": "Output sampling differs from original nominal spatial resolution; no resolution improvement claimed",
            "observation_link": "Unverified external scene; no schedule attached or observation attribution inferred",
            "software": {"rasterio": rasterio.__version__, "GDAL": rasterio.__gdal_version__, "numpy": np.__version__},
        }
    if reference is not None:
        with rasterio.open(reference) as ref:
            if ref.crs is None or ref.count != 1:
                raise ValueError("Reference must be a single-band georeferenced 0/1 raster")
            reference_window = _source_window_for_target(ref, target_crs, target_bounds)
            labels = ref.read(1, window=reference_window, masked=True).astype("float64").filled(np.nan)
            if not np.isin(labels[np.isfinite(labels)], [0, 1]).all():
                raise ValueError("Reference contains values other than 0/1; supply a binary mask, not a PLM concentration raster")
            warped = np.full((height, width), np.nan, dtype="float64")
            reproject(labels, warped, src_transform=ref.window_transform(reference_window), src_crs=ref.crs,
                      dst_transform=dst_transform, dst_crs=target_crs,
                      src_nodata=np.nan, dst_nodata=np.nan, resampling=Resampling.nearest)
            if np.any(valid & ~np.isfinite(warped)):
                raise ValueError("Reference has unknown labels at valid enhancement cells; partial labels need a future contract")
            artifacts["reference_mask"] = [{"row": r, "column": c, "is_plume": bool(valid[r, c] and warped[r, c] == 1)}
                                           for r in range(height) for c in range(width)]
            provenance["reference_source"] = {"path": str(Path(reference).resolve()), "sha256": file_hash(reference),
                                               "read_window": [reference_window.col_off, reference_window.row_off,
                                                               reference_window.width, reference_window.height],
                                               "crs": ref.crs.to_string(), "interpretation": "Reference agreement only; independent truth requires separate evidence"}
    return artifacts, provenance


def write_case(output, template, artifacts, provenance, run_id=None, parameters=None):
    """Write a fresh local case with explicit parameters and fingerprinted inputs.

    Template parameters are intentionally ignored: old scaffold placeholders must
    not silently enter a scientific run. Supply a deliberate parameter snapshot.
    """
    output = Path(output).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Output must remain inside the methane folder")
    if output.exists():
        raise FileExistsError("Choose a new preprocessing output directory")
    if parameters is not None and not isinstance(parameters, dict):
        raise ValueError("Explicit model parameters must be a JSON object")
    request = {key: template[key] for key in ("schema_version", "module", "operation", "mission")}
    request.update(run_id=run_id or "preprocess-" + uuid4().hex,
                   parameters=deepcopy(parameters) if parameters is not None else {}, inputs={})
    if request["schema_version"] != "1.1.0" or request["module"] != "methane" or request["operation"] != "detect":
        raise ValueError("Template must be a methane/detect 1.1.0 request")
    output.mkdir(parents=True)
    for kind, data in artifacts.items():
        filename = kind + (".json" if isinstance(data, dict) else ".csv")
        path = output / filename
        write_artifact(path, kind, data)
        request["inputs"][kind] = {"path": filename, "artifact_type": kind,
            "source_kind": artifacts["grid_metadata"]["source_kind"], "sha256": file_hash(path),
            "mission_sha256": canonical_hash(request["mission"]), "contract_sha256": contract_hash(),
            "source_run_id": request["run_id"]}
    write_json(output / "request.json", request)
    load_inputs(request, output / "request.json")
    write_json(output / "preprocessing.json", provenance)
    return output / "request.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--roi", type=float, nargs=4, required=True, metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    parser.add_argument("--pixel-size-m", type=float, default=60)
    parser.add_argument("--scene-id", required=True)
    parser.add_argument("--facility-id", required=True)
    parser.add_argument("--observation-id", required=True, help="External identifier only; no schedule attribution inferred")
    parser.add_argument("--product", required=True)
    parser.add_argument("--product-version", required=True)
    parser.add_argument("--native-resolution-m", type=float, required=True)
    parser.add_argument("--source-kind", choices=["observed", "synthetic"], required=True)
    parser.add_argument("--units", choices=["ppm_m"], required=True)
    parser.add_argument("--resampling", choices=["bilinear", "average"], default="bilinear")
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--template", type=Path, default=ROOT / "examples/request.json")
    parser.add_argument("--parameters", type=Path, help="Explicit model parameters JSON object; omitted means model defaults")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    artifacts, provenance = reproject_scene(args.source, roi=args.roi, pixel_size_m=args.pixel_size_m,
        scene_id=args.scene_id, facility_id=args.facility_id, observation_id=args.observation_id,
        source_kind=args.source_kind, product=args.product, product_version=args.product_version,
        native_resolution_m=args.native_resolution_m, resampling_method=args.resampling, reference=args.reference)
    print(write_case(args.output, load_json(args.template), artifacts, provenance,
                     parameters=load_json(args.parameters) if args.parameters else None))


if __name__ == "__main__":
    main()
