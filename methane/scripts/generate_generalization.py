"""New synthetic geometry/region groups evaluated with a historical parameter lock.

This suite is a prospective mathematical stress check, not independent observed
facilities or sensor simulation. Existing cases and results are never replaced.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import math
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import write_artifact, write_json
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json


def specifications():
    ordinary = [
        ("new_rotated_ellipse", "rotated", 56, 72, 16, 160, 1.2, .0),
        ("new_tapered", "tapered", 52, 76, 18, 145, -1.3, .0),
        ("new_curved_tube", "tube", 60, 80, 16, 155, 1.5, .0),
        ("new_multi_lobe", "multi", 58, 74, 18, 160, .5, .0),
        ("new_edge_plume", "edge", 54, 70, 15, 170, -1.0, .0),
        ("new_missing_rotated", "rotated_missing", 60, 68, 17, 165, .9, .18),
        ("new_l_shape", "l_shape", 50, 74, 16, 155, -.8, .0),
        ("new_weak_tapered", "tapered_weak", 53, 73, 28, 42, .8, .0),
        ("new_blank_noise", "blank", 57, 71, 25, 0, 0, .0),
        ("new_blank_gradient", "blank", 51, 77, 22, 0, 5.2, .0),
        ("new_blank_missing", "blank", 59, 75, 22, 0, -1.5, .25),
        ("new_blank_impulses", "impulses", 55, 69, 18, 0, .6, .0),
        ("stress_broad_allgrid", "broad", 56, 72, 5, 150, .25, .0),
        ("stress_curve_positive", "curve_positive", 56, 78, 12, 145, .5, .0),
        ("stress_curve_blank", "curve_blank", 62, 74, 12, 0, -.4, .0),
        ("stress_stripe_blank", "stripe_blank", 54, 78, 10, 0, .2, .0),
    ]
    result = []
    for i, (name, shape, rows, columns, noise, signal, gradient, missing) in enumerate(ordinary):
        result.append(dict(name=name, shape=shape, rows=rows, columns=columns,
            noise=noise, signal=signal, gradient=gradient, missing=missing,
            seed=8001+i, pixel_size_m=60.0, group="stress" if name.startswith("stress_") else "geometry_holdout",
            intended_scope="outside_affine_background_assumption" if name.startswith("stress_") else "varied_affine_background"))
    for size, counts in ((25.0, (23, 24)), (60.0, (3, 4)), (120.0, (1,))):
        for count in counts:
            result.append(dict(name=f"physical_{int(size)}m_{count}px", shape="physical_patch", rows=32,
                columns=48, noise=0, signal=200, gradient=0, missing=0,
                seed=9000+len(result), pixel_size_m=size, pixel_count=count,
                group="physical_area", intended_scope="exact_planar_area_filter"))
    broad = deepcopy(next(s for s in result if s["name"] == "stress_broad_allgrid"))
    broad.update(name="mitigation_broad_clean_strip", group="mitigation",
        scenario_pair="stress_broad_allgrid", intended_scope="predeclared_external_background",
        background_regions=[dict(row_start=0, row_end=7, column_start=0, column_end=72)])
    result.append(broad)
    return result


def _signal(spec, row, col):
    """Truth and deterministic amplitude are independent of sampled noise."""
    shape, rows, columns = spec["shape"], spec["rows"], spec["columns"]
    positive, taper = False, 1.0
    if shape in ("rotated", "rotated_missing", "curve_positive"):
        cy, cx = (18.0, 49.0) if shape == "rotated" else (37.0, 17.0)
        angle = .67 if shape == "rotated" else -1.03
        ry, rx = (4.7, 11.1) if shape == "rotated" else (6.3, 8.7)
        if shape == "curve_positive":
            cy, cx, angle, ry, rx = 40.0, 23.0, .24, 4.9, 10.8
        dr, dc = row-cy, col-cx
        u, v = dc*math.cos(angle)+dr*math.sin(angle), -dc*math.sin(angle)+dr*math.cos(angle)
        d = (u/rx)**2+(v/ry)**2
        positive, taper = d <= 1, .7+.3*max(0, 1-d)
    elif shape in ("tapered", "tapered_weak"):
        start, stop = (9, 47) if shape == "tapered" else (24, 63)
        t = (col-start)/(stop-start)
        centre = rows*.66 + .16*(col-start)
        width = 1.1+5.8*max(0, t)
        positive = 0 <= t <= 1 and abs(row-centre) <= width
        taper = .6+.4*(1-max(0, min(1, t)))
    elif shape == "tube":
        centre = 20+9*math.sin((col-12)/12)
        positive = 11 <= col <= 62 and abs(row-centre) <= 2.7
    elif shape == "multi":
        d1 = ((row-13)/3.7)**2+((col-58)/6.2)**2
        d2 = ((row-40)/6.1)**2+((col-24)/4.2)**2
        d3 = ((row-29)/3.0)**2+((col-46)/3.1)**2
        positive = min(d1, d2, d3) <= 1
    elif shape == "edge":
        positive = ((row-2)/5.4)**2+((col-45)/9.3)**2 <= 1
    elif shape == "l_shape":
        positive = (9 <= row <= 30 and 52 <= col <= 55) or (27 <= row <= 30 and 38 <= col <= 55)
    elif shape == "broad":
        positive = 9 <= row < 52 and 3 <= col < 69
    elif shape == "physical_patch":
        offset = (row-11)*12+(col-17)
        positive = 11 <= row < 14 and 17 <= col < 29 and 0 <= offset < spec["pixel_count"]
    return bool(positive), spec["signal"]*taper if positive else 0.0


def make_scene(spec, region_number=0):
    height, width, size = spec["rows"], spec["columns"], spec["pixel_size_m"]
    # Every holdout uses a new synthetic facility/UTM region; paired mitigation
    # intentionally shares its array and geometry with its all-grid stress case.
    if spec.get("scenario_pair"):
        region_number = next(i for i, s in enumerate(specifications()) if s["name"] == spec["scenario_pair"])
    crs = "EPSG:32631" if region_number % 2 == 0 else "EPSG:32756"
    origin_x = 450000.0+region_number*5000.0
    origin_y = (1000000.0 if region_number % 2 == 0 else 6200000.0)+region_number*6000.0
    facility = f"synthetic-new-region-{region_number:02d}"
    metadata = dict(scene_id=spec["name"], facility_id=facility, observation_id="synthetic-new-"+spec["name"],
        rows=height, columns=width, pixel_size_m=size, crs=crs, origin_x_m=origin_x, origin_y_m=origin_y,
        source_kind="synthetic", description="New mathematical geometry/region holdout; no actual facility or sensor claim.",
        grid_layout="north_up_square", origin_reference="upper_left_pixel_outer_corner", row_direction="south",
        column_direction="east", source_crs=crs, resampling_method="not_applicable")
    rng = random.Random(spec["seed"])
    enhancement, truth = [], []
    for row in range(height):
        for col in range(width):
            support, amplitude = _signal(spec, row, col)
            background = 35+spec.get("gradient", 0)*(col-width/2)+.27*spec.get("gradient", 0)*(row-height/2)
            if spec["shape"] in ("curve_positive", "curve_blank"):
                background += 210*math.exp(-((row-height*.23)**2/40+(col-width*.75)**2/85))
            elif spec["shape"] == "stripe_blank":
                background += 110*math.exp(-((col-48-.2*row)/2.6)**2)
            value = background+amplitude+rng.gauss(0, spec["noise"])
            if spec["shape"] == "impulses" and (row, col) in ((3, 7), (26, 49), (47, 31)):
                value += 1500
            if rng.random() < spec.get("missing", 0):
                value = None
            enhancement.append(dict(row=row, column=col, enhancement_ppm_m=value))
            truth.append(dict(row=row, column=col, is_plume=support))
    return dict(enhancement_grid=enhancement, grid_metadata=metadata, reference_mask=truth)


def scene_mission(metadata):
    mission = deepcopy(load_json(ROOT/"examples/request.json")["mission"])
    mission["mission_id"] = "methane-group-holdout-v2"
    mission["facilities"] = [dict(facility_id=metadata["facility_id"], name="Synthetic region only; not an observed facility",
        latitude_deg=9 if metadata["crs"].startswith("EPSG:326") else -34, longitude_deg=3 if metadata["crs"].startswith("EPSG:326") else 153,
        altitude_m=0)]
    mission["assumptions"] = {"validation": "No real facilities, acquisitions, sensor simulations, or emission-rate claims."}
    return mission


def historical_lock(source):
    source = Path(source).resolve()
    old = load_json(source)
    profile = ROOT/"config/detection_physical_area.json"
    parameters = load_json(profile)
    if (parameters["threshold_sigma"] != old["parameters"]["threshold_sigma"]
            or parameters["min_pixels"] != 1 or parameters["min_area_m2"] != 14400.0):
        raise ValueError("Physical profile must preserve the historical threshold and predeclared area policy")
    return dict(parameters=parameters, threshold_selection="Historical four-scene tuning only; no new-case tuning",
        source_lock_path=source.relative_to(ROOT).as_posix(), source_lock_sha256=file_hash(source),
        profile_path=profile.relative_to(ROOT).as_posix(), profile_sha256=file_hash(profile),
        parameters_sha256=canonical_hash(parameters),
        source_parameters=old["parameters"], fixed_raw_baseline_ppm_m=old["baseline_lock"]["threshold_ppm_m"],
        physical_area_policy="14400 m2 from legacy 4 x 60m cells; explicit example configuration, not hardware sensitivity",
        new_evaluation_used_for_selection=False)


def generate(destination, source_lock=ROOT/"outputs/synthetic_validation_v3/parameter_lock.json"):
    destination = Path(destination).resolve()
    if not destination.is_relative_to(ROOT):
        raise ValueError("Generalization cases must remain inside methane")
    if destination.exists() and any(destination.iterdir()):
        raise ValueError("Choose a new or empty case folder; previous data are preserved")
    destination.mkdir(parents=True, exist_ok=True)
    lock = historical_lock(source_lock)
    # Write the fixed profile before constructing any new enhancement arrays.
    write_json(destination/"parameter_lock.json", lock)
    case_specs = specifications()
    for region, spec in enumerate(case_specs):
        datasets = make_scene(spec, region)
        folder = destination/spec["name"]
        folder.mkdir()
        parameters = deepcopy(lock["parameters"])
        if spec.get("background_regions"):
            parameters["background_regions"] = spec["background_regions"]
        request = dict(schema_version="1.1.0", run_id="generalization-"+spec["name"]+"-v2", module="methane",
            operation="detect", mission=scene_mission(datasets["grid_metadata"]), parameters=parameters, inputs={})
        for kind, data in datasets.items():
            path = folder/(kind+(".json" if isinstance(data, dict) else ".csv"))
            write_artifact(path, kind, data)
            request["inputs"][kind] = dict(path=f"{spec['name']}/{path.name}", artifact_type=kind, source_kind="synthetic",
                sha256=file_hash(path), mission_sha256=canonical_hash(request["mission"]), contract_sha256=contract_hash(),
                source_run_id=request["run_id"])
        support = [(p["row"], p["column"]) for p in datasets["reference_mask"] if p["is_plume"]]
        generation = {**spec, "support_sha256": canonical_hash(support), "truth_pixels": len(support),
            "truth_occupancy": len(support)/(spec["rows"]*spec["columns"]),
            "truth_method": "Deterministic geometry before noise; never a thresholded enhancement mask",
            "background_choice": "Predeclared rows 0..6, separate mitigation only" if spec.get("background_regions") else "all valid input cells",
            "facility_meaning": "Synthetic region identifier only; no observed facility or acquisition independence claimed"}
        write_json(folder/"generation.json", generation)
        write_json(destination/(spec["name"]+".json"), request)
    write_json(destination/"suite.json", dict(generator_version="2", cases=case_specs,
        evaluation_policy="No tuning. Geometry, synthetic facility and projected region groups separated from legacy cases.",
        groups={"geometry_holdout": "New supports in new regions, affine backgrounds; includes weak-signal limitation",
            "stress": "Predeclared unsupported backgrounds/large plume occupancy; all failures retained",
            "physical_area": "Exact mathematical area acceptance at 25/60/120m sampling, not sensor resolution",
            "mitigation": "Paired broad scene using a predeclared clean strip; excluded from performance aggregates"},
        source_lock_sha256=file_hash(destination/"parameter_lock.json")))
    print(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"examples/generalization_cases")
    parser.add_argument("--source-lock", type=Path, default=ROOT/"outputs/synthetic_validation_v3/parameter_lock.json")
    args = parser.parse_args()
    generate(args.output, args.source_lock)
