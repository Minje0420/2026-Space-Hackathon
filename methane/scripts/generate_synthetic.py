"""Legacy template/noise regression; labels are noise-independent but shapes repeat.

No observation, independent site/shape validation, or sensor simulation claim.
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

PARAMETERS = {"threshold_method": "robust_plane_mad", "threshold_sigma": 3.5,
              "min_pixels": 4, "connectivity": 8}


def specs():
    """Fixed mathematical cases; ellipse truth is independent of noise, not split geometry."""
    return [
        dict(name="tune_strong", split="tuning", seed=101, noise=15, signal=150),
        dict(name="tune_medium_gradient", split="tuning", seed=102, noise=25, signal=110, gradient=3),
        dict(name="tune_blank", split="tuning", seed=103, noise=30, signal=0, gradient=2),
        dict(name="tune_missing", split="tuning", seed=104, noise=20, signal=130, missing=.12),
        dict(name="eval_strong", split="evaluation", seed=201, noise=15, signal=170),
        dict(name="eval_medium", split="evaluation", seed=202, noise=25, signal=120),
        dict(name="eval_weak", split="evaluation", seed=203, noise=30, signal=45),
        dict(name="eval_multiple", split="evaluation", seed=204, noise=20, signal=140, multiple=True),
        dict(name="eval_gradient", split="evaluation", seed=205, noise=20, signal=140, gradient=6),
        dict(name="eval_missing", split="evaluation", seed=206, noise=20, signal=145, missing=.22),
        dict(name="eval_blank", split="evaluation", seed=207, noise=30, signal=0),
        dict(name="eval_blank_gradient", split="evaluation", seed=208, noise=30, signal=0, gradient=5),
        dict(name="eval_tiny", split="evaluation", seed=209, noise=15, signal=200, tiny=True),
        dict(name="eval_impulse_noise", split="evaluation", seed=210, noise=20, signal=0, impulses=True),
        dict(name="eval_curved_background", split="evaluation", seed=211, noise=12, signal=110, curved=True),
        dict(name="eval_all_missing", split="evaluation", seed=212, noise=20, signal=0, missing=1),
        dict(name="eval_curved_blank", split="evaluation", seed=213, noise=12, signal=0, curved=True),
    ]


def make_scene(spec, rows=48, columns=64):
    rng = random.Random(spec["seed"])
    name = spec["name"]
    metadata = dict(scene_id=name, facility_id="synthetic-facility", observation_id="synthetic-" + name,
                    rows=rows, columns=columns, pixel_size_m=60.0, crs="EPSG:32652",
                    origin_x_m=320000.0, origin_y_m=4000000.0, source_kind="synthetic",
                    description="Seeded mathematical test field; no real scene or sensor resolution claim.",
                    grid_layout="north_up_square", origin_reference="upper_left_pixel_outer_corner",
                    row_direction="south", column_direction="east", source_crs="EPSG:32652",
                    resampling_method="not_applicable")
    enhancement, truth = [], []
    centers = [(23, 27, 6, 10)]
    if spec.get("multiple"):
        centers = [(14, 17, 4, 7), (33, 47, 5, 8)]
    for row in range(rows):
        for col in range(columns):
            support = False
            amplitude = 0.0
            if spec.get("tiny"):
                support = row == 24 and col in (29, 30)
                amplitude = spec["signal"] if support else 0.0
            elif spec["signal"]:
                for cy, cx, ry, rx in centers:
                    d = ((row - cy)/ry)**2 + ((col - cx)/rx)**2
                    if d <= 1:
                        support = True
                        amplitude += spec["signal"] * (.65 + .35 * (1 - d))
            bg = 40 + spec.get("gradient", 0) * (col - columns/2) + .4 * spec.get("gradient", 0) * (row - rows/2)
            if spec.get("curved"):
                bg += 210 * math.exp(-((row-13)**2/35 + (col-47)**2/75))
            value = bg + amplitude + rng.gauss(0, spec["noise"])
            if spec.get("impulses") and (row, col) in ((4, 5), (18, 45), (38, 12)):
                value += 1200
            if rng.random() < spec.get("missing", 0):
                value = None
            enhancement.append(dict(row=row, column=col, enhancement_ppm_m=value))
            truth.append(dict(row=row, column=col, is_plume=support))
    return {"grid_metadata": metadata, "enhancement_grid": enhancement, "reference_mask": truth}


def mission():
    value = deepcopy(load_json(ROOT/"examples/request.json")["mission"])
    value["mission_id"] = "methane-independent-synthetic-v1"
    value["facilities"] = [dict(facility_id="synthetic-facility", name="Mathematical field, no real facility",
                                latitude_deg=36, longitude_deg=129, altitude_m=0)]
    value["assumptions"] = {"validation": "Seeded enhancement/truth fields only; no satellite or sensor simulation."}
    return value


def request_for(name, folder, datasets, parameters=None):
    run_id = "synthetic-" + name + "-v1"
    result = dict(schema_version="1.1.0", run_id=run_id, module="methane", operation="detect",
                  mission=mission(), parameters=deepcopy(parameters or PARAMETERS), inputs={})
    for kind in datasets:
        extension = "json" if kind == "grid_metadata" else "csv"
        path = folder/f"{kind}.{extension}"
        result["inputs"][kind] = dict(path=f"{name}/{path.name}", artifact_type=kind, source_kind="synthetic",
            sha256=file_hash(path), mission_sha256=canonical_hash(result["mission"]),
            contract_sha256=contract_hash(), source_run_id=run_id)
    return result


def generate(destination):
    destination = Path(destination)
    if destination.exists() and any(destination.iterdir()):
        raise ValueError("Synthetic destination must be new or empty; original cases are preserved")
    destination.mkdir(parents=True, exist_ok=True)
    for spec in specs():
        folder = destination/spec["name"]
        folder.mkdir()
        datasets = make_scene(spec)
        for kind, data in datasets.items():
            write_artifact(folder/(kind + (".json" if kind == "grid_metadata" else ".csv")), kind, data)
        write_json(folder/"generation.json", {**spec, "truth": "Noise-independent ellipse or two-pixel support; NoData does not erase underlying truth.",
            "preprocessing": "Generated directly on UTM plane; no reprojection or resampling; blank CSV cells preserve missing positions."})
        write_json(destination/(spec["name"]+".json"), request_for(spec["name"], folder, datasets))
    write_json(destination/"suite.json", {"generator_version": "1", "cases": specs(),
        "tuning_candidates": [2.5, 3.0, 3.5, 4.0], "selection": "Tuning macro F1 over defined scenes; tie chooses larger sigma.",
        "claims": "Mathematical segmentation tests; not sensor detection limits or controlled-release evidence."})
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"examples/model_cases")
    print(generate(parser.parse_args().output))
