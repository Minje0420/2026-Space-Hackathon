"""Geometry of the explicitly projected, north-up square methane grid.

Only WGS84 UTM metre CRSs EPSG:32601..32660 and EPSG:32701..32760
are accepted. This module does not reproject data, infer a CRS from coordinates,
or certify geodesic positions/areas. A geographic EMIT raster must actually be
reprojected before it is represented by this interface.
"""

import math
import re

from .errors import InterfaceError


_UTM_CRS = re.compile(r"EPSG:(326|327)([0-9]{2})")
_CONVENTIONS = {
    "grid_layout": "north_up_square",
    "origin_reference": "upper_left_pixel_outer_corner",
    "row_direction": "south",
    "column_direction": "east",
}


def _require(condition, message):
    if not condition:
        raise InterfaceError("GRID_GEOMETRY_INVALID", message)


def _finite(value, name):
    _require(isinstance(value, (int, float)) and not isinstance(value, bool),
             f"{name} must be a finite number")
    try:
        normalized = float(value)
    except (OverflowError, ValueError):
        raise InterfaceError("GRID_GEOMETRY_INVALID", f"{name} must be a finite number") from None
    _require(math.isfinite(normalized), f"{name} must be a finite number")
    return normalized


def _integer(value, name, minimum):
    _require(isinstance(value, (int, float)) and not isinstance(value, bool),
             f"{name} must be an integer >= {minimum}")
    if isinstance(value, float):
        _require(math.isfinite(value) and value.is_integer(),
                 f"{name} must be an integer >= {minimum}")
    result = int(value)
    _require(result >= minimum, f"{name} must be an integer >= {minimum}")
    return result


def validate_grid_geometry(metadata):
    """Validate the grid conventions and finite planar geometry; return None.

    The origin is the *outer* upper-left pixel corner, not the centre of pixel
    (0, 0). Extra scientific metadata fields are left to the JSON schema.
    """
    _require(isinstance(metadata, dict), "grid_metadata must be an object")
    crs = metadata.get("crs")
    match = _UTM_CRS.fullmatch(crs) if isinstance(crs, str) else None
    _require(match is not None and 1 <= int(match.group(2)) <= 60,
             "crs must be canonical EPSG:32601..32660 or EPSG:32701..32760 (WGS84 UTM metres)")
    for name, expected in _CONVENTIONS.items():
        _require(metadata.get(name) == expected, f"{name} must equal {expected!r}")
    rows = _integer(metadata.get("rows"), "rows", 1)
    columns = _integer(metadata.get("columns"), "columns", 1)
    size = _finite(metadata.get("pixel_size_m"), "pixel_size_m")
    _require(size > 0, "pixel_size_m must be greater than zero")
    origin_x = _finite(metadata.get("origin_x_m"), "origin_x_m")
    origin_y = _finite(metadata.get("origin_y_m"), "origin_y_m")
    try:
        square_area = size * size
        east = origin_x + columns * size
        south = origin_y - rows * size
    except OverflowError:
        raise InterfaceError("GRID_GEOMETRY_INVALID", "Grid extents exceed finite metre coordinates") from None
    _require(math.isfinite(square_area) and square_area > 0,
             "pixel_size_m must yield a finite positive square-metre pixel area")
    _require(math.isfinite(east) and math.isfinite(south),
             "Grid extents must be finite metre coordinates")


def pixel_center_m(metadata, row, column):
    """Return (easting_m, northing_m) at a pixel-centre index.

    Integer indices identify cells. Fractional indices identify centroids in the
    same unchanged index system, within [0, rows-1] and [0, columns-1]. A NoData
    cell retains its original index; callers must never compact/renumber rows or
    columns after filtering values.
    """
    validate_grid_geometry(metadata)
    row = _finite(row, "row")
    column = _finite(column, "column")
    _require(0 <= row <= metadata["rows"] - 1, "row must be a pixel-centre index within the grid")
    _require(0 <= column <= metadata["columns"] - 1, "column must be a pixel-centre index within the grid")
    size = metadata["pixel_size_m"]
    x = metadata["origin_x_m"] + (column + 0.5) * size
    y = metadata["origin_y_m"] - (row + 0.5) * size
    _require(math.isfinite(x) and math.isfinite(y), "Pixel centre must be finite")
    return x, y


def pixel_area_m2(metadata, pixel_count):
    """Return count * pixel_size_m**2 in the UTM projection plane.

    This is planar area, not a geodesic/ground-area certification. The caller
    supplies the selected pixel count after applying its valid-data mask.
    """
    validate_grid_geometry(metadata)
    count = _integer(pixel_count, "pixel_count", 0)
    _require(count <= metadata["rows"] * metadata["columns"],
             "pixel_count cannot exceed the number of grid cells")
    size = float(metadata["pixel_size_m"])
    try:
        area = count * (size * size)
    except OverflowError:
        raise InterfaceError("GRID_GEOMETRY_INVALID", "Selected planar area must be finite") from None
    _require(math.isfinite(area), "Selected planar area must be finite")
    return area
