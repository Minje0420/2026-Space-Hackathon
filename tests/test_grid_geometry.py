"""Regression checks for metric grid units, origin, direction and indexing."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from interface_sdk.errors import InterfaceError
from interface_sdk.grid_geometry import (pixel_area_m2, pixel_center_m,
                                         validate_grid_geometry)


def metadata():
    return {
        "crs": "EPSG:32652",
        "grid_layout": "north_up_square",
        "origin_reference": "upper_left_pixel_outer_corner",
        "row_direction": "south",
        "column_direction": "east",
        "rows": 3,
        "columns": 4,
        "pixel_size_m": 60,
        "origin_x_m": 300000,
        "origin_y_m": 4000000,
    }


class GridGeometryTests(unittest.TestCase):
    def assert_invalid(self, value):
        with self.assertRaises(InterfaceError) as caught:
            validate_grid_geometry(value)
        self.assertEqual("GRID_GEOMETRY_INVALID", caught.exception.code)

    def test_all_utm_zone_endpoints_and_hemispheres_are_allowed(self):
        for crs in ("EPSG:32601", "EPSG:32660", "EPSG:32701", "EPSG:32760"):
            with self.subTest(crs=crs):
                validate_grid_geometry({**metadata(), "crs": crs})

    def test_geographic_non_utm_and_invalid_zone_codes_are_rejected(self):
        for crs in ("EPSG:4326", "EPSG:3857", "EPSG:32600", "EPSG:32661",
                    "EPSG:32700", "EPSG:32761", "EPSG:32852", "EPSG:3261",
                    "epsg:32652", " EPSG:32652", "EPSG:32652\n", 32652, None):
            with self.subTest(crs=crs):
                self.assert_invalid({**metadata(), "crs": crs})

    def test_layout_origin_and_directions_are_required_and_exact(self):
        alternatives = {
            "grid_layout": "rotated",
            "origin_reference": "upper_left_pixel_center",
            "row_direction": "north",
            "column_direction": "west",
        }
        for key, invalid in alternatives.items():
            with self.subTest(field=key):
                self.assert_invalid({**metadata(), key: invalid})
                missing = metadata()
                del missing[key]
                self.assert_invalid(missing)

    def test_pixel_size_must_be_positive_and_finite(self):
        for size in (0, -1, float("nan"), float("inf"), -float("inf"),
                     True, "60", None, 1e200, 1e-200):
            with self.subTest(size=size):
                self.assert_invalid({**metadata(), "pixel_size_m": size})

    def test_origin_must_be_finite_and_dimensions_integral(self):
        for key in ("origin_x_m", "origin_y_m"):
            for value in (float("nan"), float("inf"), True, "300000"):
                with self.subTest(field=key, value=value):
                    self.assert_invalid({**metadata(), key: value})
        for key in ("rows", "columns"):
            for value in (0, -1, 1.5, float("nan"), float("inf"), True, "3", None):
                with self.subTest(field=key, value=value):
                    self.assert_invalid({**metadata(), key: value})

    def test_first_and_last_pixel_centres_use_half_pixel_offset(self):
        grid = metadata()
        self.assertEqual((300030, 3999970), pixel_center_m(grid, 0, 0))
        self.assertEqual((300210, 3999850), pixel_center_m(grid, 2, 3))
        self.assertNotEqual((grid["origin_x_m"], grid["origin_y_m"]), pixel_center_m(grid, 0, 0))

    def test_rows_increase_south_and_columns_increase_east(self):
        grid = metadata()
        first = pixel_center_m(grid, 0, 0)
        south = pixel_center_m(grid, 1, 0)
        east = pixel_center_m(grid, 0, 1)
        self.assertEqual((0, -60), tuple(b - a for a, b in zip(first, south)))
        self.assertEqual((60, 0), tuple(b - a for a, b in zip(first, east)))

    def test_fractional_centroids_preserve_pixel_centre_index_convention(self):
        grid = metadata()
        self.assertEqual((300120, 3999940), pixel_center_m(grid, 0.5, 1.5))
        a = pixel_center_m(grid, 0, 1)
        b = pixel_center_m(grid, 1, 2)
        self.assertEqual(tuple((x + y) / 2 for x, y in zip(a, b)), pixel_center_m(grid, 0.5, 1.5))

    def test_invalid_pixel_and_centroid_indices_are_rejected(self):
        for row, column in ((-1, 0), (3, 0), (2.5, 0), (0, -1), (0, 4),
                            (0, 3.5), (float("nan"), 0), (0, float("inf")),
                            (True, 0), (0, "1")):
            with self.subTest(row=row, column=column):
                with self.assertRaises(InterfaceError):
                    pixel_center_m(metadata(), row, column)

    def test_planar_area_uses_selected_count_and_accepts_zero(self):
        self.assertEqual(0, pixel_area_m2(metadata(), 0))
        self.assertEqual(14400, pixel_area_m2(metadata(), 4))
        self.assertEqual(43200, pixel_area_m2(metadata(), 12))
        self.assertAlmostEqual(2 * 12.5 ** 2, pixel_area_m2({**metadata(), "pixel_size_m": 12.5}, 2))

    def test_invalid_counts_are_rejected(self):
        for count in (-1, 1.5, 13, True, "2", float("nan"), float("inf")):
            with self.subTest(count=count):
                with self.assertRaises(InterfaceError):
                    pixel_area_m2(metadata(), count)

    def test_selected_area_overflow_is_a_contract_error(self):
        grid = {**metadata(), "pixel_size_m": 10 ** 154}
        validate_grid_geometry(grid)
        with self.assertRaises(InterfaceError) as caught:
            pixel_area_m2(grid, 2)
        self.assertEqual("GRID_GEOMETRY_INVALID", caught.exception.code)

    def test_nodata_filtering_does_not_reindex_remaining_cells(self):
        grid = {**metadata(), "rows": 1, "columns": 3}
        cells = [
            {"row": 0, "column": 0, "value": 10},
            {"row": 0, "column": 1, "value": None},
            {"row": 0, "column": 2, "value": 20},
        ]
        before = deepcopy(cells)
        valid = [cell for cell in cells if cell["value"] is not None]
        centres = [pixel_center_m(grid, cell["row"], cell["column"]) for cell in valid]
        self.assertEqual([(300030, 3999970), (300150, 3999970)], centres)
        self.assertEqual(120, centres[1][0] - centres[0][0])
        self.assertEqual(7200, pixel_area_m2(grid, len(valid)))
        self.assertEqual(before, cells)

    def test_helpers_do_not_modify_metadata(self):
        grid = metadata()
        original = deepcopy(grid)
        validate_grid_geometry(grid)
        pixel_center_m(grid, 0.5, 1.5)
        pixel_area_m2(grid, 3)
        self.assertEqual(original, grid)


if __name__ == "__main__":
    unittest.main()
