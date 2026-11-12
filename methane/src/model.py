"""Statistical segmentation of column enhancement (ppm*m), contract 1.1.0.

Varon et al. (2018), section 5.1 motivates background significance testing and
spatial filtering. This implementation is an explicitly different baseline:
an iteratively clipped affine background, Gaussian-consistent MAD noise scale,
one-sided residual threshold, and connected-component area filtering. It does
not reproduce that paper's upwind 5x5 Student t test, median/Gaussian filters,
or emission-rate calculation. Neither a reference mask nor schedule influences
the numerical detection. The runner owns all file and manifest writes.
"""

import math
from statistics import median

from _interface.errors import InterfaceError
from _interface.grid_geometry import (
    pixel_area_m2, pixel_center_m, validate_grid_geometry,
)


DEFAULT_PARAMETERS = {
    "threshold_method": "robust_plane_mad",
    "threshold_sigma": 3.5,
    "min_enhancement_ppm_m": 0.0,
    "min_pixels": 4,
    "min_area_m2": 0.0,
    "connectivity": 8,
    "background_clip_sigma": 3.0,
    "background_iterations": 8,
    "noise_floor_ppm_m": 1e-6,
    "background_regions": None,
}


def _require(condition, message, code="MODEL_INPUT_INVALID"):
    if not condition:
        raise InterfaceError(code, message)


def _parameters(parameters):
    _require(isinstance(parameters, dict), "parameters must be an object")
    result = {key: parameters.get(key, default)
              for key, default in DEFAULT_PARAMETERS.items()}
    _require(result["threshold_method"] == "robust_plane_mad",
             "threshold_method must equal robust_plane_mad", "MODEL_PARAMETER_INVALID")
    for key in ("threshold_sigma", "min_enhancement_ppm_m", "min_area_m2",
                "background_clip_sigma", "noise_floor_ppm_m"):
        value = result[key]
        _require(isinstance(value, (float, int)) and not isinstance(value, bool)
                 and math.isfinite(value), f"{key} must be finite", "MODEL_PARAMETER_INVALID")
        positive = key in ("threshold_sigma", "background_clip_sigma", "noise_floor_ppm_m")
        _require(value > 0 if positive else value >= 0,
                 f"{key} must be {'positive' if positive else 'nonnegative'}",
                 "MODEL_PARAMETER_INVALID")
    for key in ("min_pixels", "background_iterations", "connectivity"):
        value = result[key]
        _require(isinstance(value, int) and not isinstance(value, bool),
                 f"{key} must be an integer", "MODEL_PARAMETER_INVALID")
    _require(result["min_pixels"] >= 1, "min_pixels must be >= 1", "MODEL_PARAMETER_INVALID")
    _require(1 <= result["background_iterations"] <= 100,
             "background_iterations must be 1..100", "MODEL_PARAMETER_INVALID")
    _require(result["connectivity"] in (4, 8), "connectivity must be 4 or 8",
             "MODEL_PARAMETER_INVALID")
    regions = result["background_regions"]
    if regions is not None:
        _require(isinstance(regions, list) and len(regions) > 0,
                 "background_regions must be null or a nonempty list of half-open rectangles",
                 "MODEL_PARAMETER_INVALID")
        keys = {"row_start", "row_end", "column_start", "column_end"}
        normalized = []
        for region in regions:
            _require(isinstance(region, dict) and set(region) == keys,
                     "Each background region must contain row_start,row_end,column_start,column_end",
                     "MODEL_PARAMETER_INVALID")
            _require(all(isinstance(value, int) and not isinstance(value, bool)
                         for value in region.values()),
                     "Background rectangle coordinates must be integers", "MODEL_PARAMETER_INVALID")
            _require(0 <= region["row_start"] < region["row_end"]
                     and 0 <= region["column_start"] < region["column_end"],
                     "Background rectangles must be nonempty half-open index ranges",
                     "MODEL_PARAMETER_INVALID")
            normalized.append(dict(region))
        result["background_regions"] = normalized
    return result


def _background_indices(metadata, valid_keys, regions):
    """Choose declared background geometry without reading labels or predictions."""
    if regions is None:
        return None
    _require(all(region["row_end"] <= metadata["rows"]
                 and region["column_end"] <= metadata["columns"] for region in regions),
             "Background rectangles must remain within the unchanged grid", "MODEL_PARAMETER_INVALID")
    indices = [i for i, (row, column) in enumerate(valid_keys)
               if any(region["row_start"] <= row < region["row_end"]
                      and region["column_start"] <= column < region["column_end"]
                      for region in regions)]
    _require(len(indices) > 0, "Declared background regions contain no valid enhancement pixels")
    return indices


def _design_rank(samples, indices):
    """Rank of the available normalized affine design, including degenerate grids."""
    count = len(indices)
    if not count:
        return 0
    matrix = [[math.fsum(samples[i][0][a] * samples[i][0][b] for i in indices) / count
               for b in range(3)] for a in range(3)]
    rank = 0
    for column in range(3):
        pivot = max(range(rank, 3), key=lambda row: abs(matrix[row][column]))
        if abs(matrix[pivot][column]) <= 1e-12:
            continue
        matrix[rank], matrix[pivot] = matrix[pivot], matrix[rank]
        divisor = matrix[rank][column]
        matrix[rank] = [value / divisor for value in matrix[rank]]
        for row in range(rank + 1, 3):
            factor = matrix[row][column]
            matrix[row] = [a - factor * b for a, b in zip(matrix[row], matrix[rank])]
        rank += 1
        if rank == 3:
            break
    return rank


def _effective_min_pixels(metadata, configuration):
    """Combine discrete and physical area limits without dividing into infinity."""
    size = float(metadata["pixel_size_m"])
    numerator, numerator_denominator = float(configuration["min_area_m2"]).as_integer_ratio()
    area_numerator, area_denominator = (size * size).as_integer_ratio()
    # Integer ratios avoid overflow and make this diagnostic consistent with the
    # same finite floating-point pixel area used by pixel_area_m2.
    top = numerator * area_denominator
    bottom = numerator_denominator * area_numerator
    by_area = (top + bottom - 1) // bottom
    return max(configuration["min_pixels"], by_area)


def _indexed_rows(metadata, rows, field):
    """Keep the original complete index space; null values are never zeros."""
    _require(isinstance(rows, list), f"{field} input must be a row list")
    height, width = int(metadata["rows"]), int(metadata["columns"])
    indexed = {}
    for item in rows:
        row, col = item["row"], item["column"]
        _require(isinstance(row, int) and not isinstance(row, bool)
                 and isinstance(col, int) and not isinstance(col, bool)
                 and 0 <= row < height and 0 <= col < width,
                 f"{field}: index outside the unchanged grid")
        key = (row, col)
        _require(key not in indexed, f"{field}: duplicate grid cell {key}")
        value = item[field]
        if field == "enhancement_ppm_m":
            _require(value is None or (isinstance(value, (float, int))
                     and not isinstance(value, bool) and math.isfinite(value)),
                     "Enhancement must be a finite ppm*m number or null")
        else:
            _require(isinstance(value, bool), f"{field}: mask must contain booleans")
        indexed[key] = value
    _require(len(indexed) == height * width, f"{field}: every grid cell must be represented")
    return indexed


def _solve(matrix, vector):
    """Small pivoted linear solve; return None for an unsupported plane axis."""
    count = len(vector)
    augmented = [list(matrix[i]) + [vector[i]] for i in range(count)]
    for col in range(count):
        pivot = max(range(col, count), key=lambda row: abs(augmented[row][col]))
        if abs(augmented[pivot][col]) < 1e-12:
            return None
        augmented[col], augmented[pivot] = augmented[pivot], augmented[col]
        divisor = augmented[col][col]
        augmented[col] = [value / divisor for value in augmented[col]]
        for row in range(count):
            if row == col:
                continue
            factor = augmented[row][col]
            augmented[row] = [a - factor * b
                              for a, b in zip(augmented[row], augmented[col])]
    return [augmented[i][-1] for i in range(count)]


def _fit_plane(samples, selected):
    # Fit constant and only axes supported by the current valid-data footprint.
    # A diagonal-only footprint can have collinear axes; drop one in that case.
    axes = [0] + [axis for axis in (1, 2)
                  if len({samples[i][0][axis] for i in selected}) > 1]
    while axes:
        matrix = [[math.fsum(samples[i][0][a] * samples[i][0][b] for i in selected)
                   for b in axes] for a in axes]
        vector = [math.fsum(samples[i][0][a] * samples[i][1] for i in selected)
                  for a in axes]
        solution = _solve(matrix, vector)
        if solution is not None:
            coefficients = [0.0, 0.0, 0.0]
            for axis, value in zip(axes, solution):
                coefficients[axis] = value
            return coefficients
        axes.pop()
    return [median(samples[i][1] for i in selected), 0.0, 0.0]


def _background(samples, parameters, background_indices=None):
    """Fit the background without any truth labels or observation schedule."""
    # Scaling the target protects the normal equations for large finite inputs.
    amplitude = max(1.0, max(abs(sample[1]) for sample in samples))
    normalized = [(features, value / amplitude) for features, value in samples]
    permitted = list(range(len(samples))) if background_indices is None else background_indices
    selected = permitted
    floor = parameters["noise_floor_ppm_m"] / amplitude
    iterations = 0
    for iterations in range(1, parameters["background_iterations"] + 1):
        coefficients = _fit_plane(normalized, selected)
        residual = [value - math.fsum(a * b for a, b in zip(features, coefficients))
                    for features, value in normalized]
        location = median(residual[i] for i in selected)
        scale = max(floor, 1.482602218505602 * median(
            abs(residual[i] - location) for i in selected))
        retained = [i for i in permitted
                    if abs(residual[i] - location) <= parameters["background_clip_sigma"] * scale]
        if not retained or retained == selected:
            break
        selected = retained
    # Refit after the final clipping step, including an iteration-limit exit.
    if background_indices is not None:
        _require(_design_rank(samples, selected) == _design_rank(samples, permitted),
                 "Background clipping removed support needed to constrain the declared affine background")
    coefficients = _fit_plane(normalized, selected)
    residual = [value - math.fsum(a * b for a, b in zip(features, coefficients))
                for features, value in normalized]
    location = median(residual[i] for i in selected)
    scale = max(floor, 1.482602218505602 * median(
        abs(residual[i] - location) for i in selected))
    coefficients[0] += location
    coefficients = [value * amplitude for value in coefficients]
    residual = [(value - location) * amplitude for value in residual]
    scale *= amplitude
    _require(all(math.isfinite(value) for value in [*coefficients, *residual, scale]),
             "Background fit exceeded finite arithmetic")
    return coefficients, residual, scale, len(selected), iterations


def _components(selected, connectivity):
    remaining = set(selected)
    offsets = [(dr, dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1)
               if (dr or dc) and (connectivity == 8 or abs(dr) + abs(dc) == 1)]
    # Stable row-major IDs are independent of input CSV order.
    for start in sorted(selected):
        if start not in remaining:
            continue
        remaining.remove(start)
        component, stack = [], [start]
        while stack:
            row, col = stack.pop()
            component.append((row, col))
            for dr, dc in offsets:
                neighbor = (row + dr, col + dc)
                if neighbor in remaining:
                    remaining.remove(neighbor)
                    stack.append(neighbor)
        yield sorted(component)


def analyze_grid(metadata, enhancement_rows, parameters):
    """Return (candidates, mask, diagnostics), with no file writes.

    Diagnostics are for separate analysis scripts only. Official run_model
    outputs have exactly the three contracted keys. Background coefficients
    apply to [1, row_normalized, column_normalized], axes spanning [-1, 1].
    Optional background_regions are supplied half-open index rectangles chosen
    independently of truth; no automatic clean-background inference is made.
    """
    validate_grid_geometry(metadata)
    configuration = _parameters(parameters)
    indexed = _indexed_rows(metadata, enhancement_rows, "enhancement_ppm_m")
    height, width = int(metadata["rows"]), int(metadata["columns"])
    valid_keys = sorted(key for key, value in indexed.items() if value is not None)
    samples = [([1.0, 2.0 * row / max(1, height - 1) - 1.0,
                 2.0 * col / max(1, width - 1) - 1.0], indexed[(row, col)])
               for row, col in valid_keys]
    background_indices = _background_indices(metadata, valid_keys, configuration["background_regions"])
    if background_indices is not None:
        _require(_design_rank(samples, background_indices) == _design_rank(samples, range(len(samples))),
                 "Declared background does not constrain the affine axes of the valid target footprint")
    diagnostics = {"parameters": configuration, "valid_pixel_count": len(valid_keys),
                   "nodata_pixel_count": height * width - len(valid_keys),
                   "background_coefficients_ppm_m": None, "noise_sigma_ppm_m": None,
                   "residual_threshold_ppm_m": None, "background_pixel_count": 0,
                   "iterations": 0, "projected_centroids": [],
                   "background_selection_mode": ("all_valid_pixels" if background_indices is None else "explicit_regions"),
                   "background_available_pixel_count": len(valid_keys) if background_indices is None else len(background_indices),
                   "effective_min_pixels": _effective_min_pixels(metadata, configuration),
                   "background_model_assumptions": (
                       "Affine background and representative noise; all-grid fitting assumes a predominantly clean ROI. "
                       "Explicit regions require externally justified uncontaminated samples; no clean-background certification. "
                       "Broad plumes may be absorbed into background and nonlinear artifacts may be false positives. "
                       "No candidates does not establish absence of a plume.")}
    selected = set()
    if samples:
        coefficients, residuals, noise, count, iterations = _background(samples, configuration, background_indices)
        threshold = max(configuration["threshold_sigma"] * noise,
                        configuration["min_enhancement_ppm_m"])
        _require(math.isfinite(threshold), "Detection threshold exceeded finite arithmetic")
        selected = {key for key, value in zip(valid_keys, residuals) if value > threshold}
        diagnostics.update(background_coefficients_ppm_m=coefficients,
                           noise_sigma_ppm_m=noise, residual_threshold_ppm_m=threshold,
                           background_pixel_count=count, iterations=iterations)
    candidates, accepted = [], set()
    for component in _components(selected, configuration["connectivity"]):
        count = len(component)
        area = pixel_area_m2(metadata, count)
        if count < configuration["min_pixels"] or area < configuration["min_area_m2"]:
            continue
        values = [indexed[key] for key in component]
        centroid_row = math.fsum(row for row, _ in component) / count
        centroid_col = math.fsum(col for _, col in component) / count
        x, y = pixel_center_m(metadata, centroid_row, centroid_col)
        plume_id = f"{metadata['scene_id']}_plume_{len(candidates) + 1:03d}"
        candidate = {
            "scene_id": metadata["scene_id"], "plume_id": plume_id,
            "centroid_row": centroid_row, "centroid_column": centroid_col,
            "pixel_count": count, "area_m2": area,
            "max_enhancement_ppm_m": max(values),
            "mean_enhancement_ppm_m": math.fsum(value / count for value in values),
        }
        candidates.append(candidate)
        diagnostics["projected_centroids"].append({
            "plume_id": plume_id, "easting_m": x, "northing_m": y, "crs": metadata["crs"],
        })
        accepted.update(component)
    mask = [{"row": row, "column": col, "is_plume": (row, col) in accepted}
            for row in range(height) for col in range(width)]
    return candidates, mask, diagnostics


def evaluate_mask(metadata, reference_rows, mask_rows, enhancement_rows):
    """Pixel metrics on finite enhancement cells; undefined denominators -> null.

    Both-empty truth/prediction has precision, recall, F1 and IoU all null.
    Empty prediction with nonempty truth: precision null, recall/F1/IoU zero.
    Empty truth with nonempty prediction: recall null, precision/F1/IoU zero.
    """
    truth = _indexed_rows(metadata, reference_rows, "is_plume")
    prediction = _indexed_rows(metadata, mask_rows, "is_plume")
    values = _indexed_rows(metadata, enhancement_rows, "enhancement_ppm_m")
    tp = fp = fn = 0
    for key, value in values.items():
        if value is None:
            continue
        tp += prediction[key] and truth[key]
        fp += prediction[key] and not truth[key]
        fn += not prediction[key] and truth[key]
    def ratio(numerator, denominator):
        return numerator / denominator if denominator else None
    return {"precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn),
            "f1": ratio(2 * tp, 2 * tp + fp + fn), "iou": ratio(tp, tp + fp + fn)}


def run_model(request, inputs):
    """Compute only plume_candidates, plume_mask and detection_summary."""
    _require(request.get("operation") == "detect", "Only operation detect is supported")
    metadata, enhancement = inputs["grid_metadata"], inputs["enhancement_grid"]
    schedule_note = "No schedule supplied; acquisition linkage is unverified."
    if "observation_schedule" in inputs:
        matches = [row for row in inputs["observation_schedule"]
                   if row["observation_id"] == metadata["observation_id"]]
        _require(len(matches) == 1 and matches[0]["facility_id"] == metadata["facility_id"],
                 "Scene observation/facility does not match the supplied schedule")
        schedule_note = ("Declared observation/facility IDs match schedule; "
                         "actual acquisition provenance is not independently verified.")
    candidates, mask, diagnostics = analyze_grid(metadata, enhancement, request["parameters"])
    metrics = dict.fromkeys(("precision", "recall", "f1", "iou"))
    evaluation_note = "No reference mask; all performance metrics are null."
    if "reference_mask" in inputs:
        metrics = evaluate_mask(metadata, inputs["reference_mask"], mask, enhancement)
        evaluation_note = ("Pixel agreement with supplied reference on valid enhancement cells; "
                           "zero-denominator metrics are null; reference provenance determines validity.")
    note = (f"robust_plane_mad; valid={diagnostics['valid_pixel_count']}, "
            f"NoData={diagnostics['nodata_pixel_count']}; NoData retained as false in mask "
            "and excluded from fitting, candidate area, and evaluation. "
            "Candidate maximum/mean are raw column enhancement ppm*m; centroids are "
            "unweighted row/column pixel-centre indices; areas are UTM planar m2. "
            f"{evaluation_note} {schedule_note} "
            f"Background={diagnostics['background_selection_mode']}; "
            f"min_pixels={diagnostics['parameters']['min_pixels']}, "
            f"min_area_m2={diagnostics['parameters']['min_area_m2']}. "
            "Affine/representative clean-background assumptions are unverified for external scenes; "
            "broad plumes can be absorbed and curved artifacts can be false positives. "
            "No candidates does not establish absence of a plume. "
            "No emission rate or sensor detection-limit claim.")
    return {"plume_candidates": candidates, "plume_mask": mask,
            "detection_summary": {"scene_id": metadata["scene_id"],
                                  "candidate_count": len(candidates),
                                  "metrics": metrics, "note": note}}
