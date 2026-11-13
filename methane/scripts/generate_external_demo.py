"""Create explicit synthetic wrapper/evidence demonstrations, never external data."""
from copy import deepcopy
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import write_json
from _interface.validation import load_json
from validation.common import write_case


def generate(destination):
    destination = Path(destination).resolve()
    if not destination.is_relative_to(ROOT) or destination.exists():
        raise ValueError("Use a new demo folder inside methane")
    destination.mkdir(parents=True)
    template = load_json(ROOT/"examples/request.json")
    template["mission"]["mission_id"] = "synthetic-external-wrapper-demo"
    template["mission"]["facilities"] = [dict(facility_id="synthetic-evidence-demo-01", name="Synthetic pipeline demonstration only",
        latitude_deg=36, longitude_deg=129, altitude_m=0)]
    template["mission"]["assumptions"] = {"scope": "Explicit synthetic observations/times/quality, no PALM/EMIT or repair evidence"}
    parameters = load_json(ROOT/"config/detection_physical_area.json")
    cases = []
    for index, kind in enumerate(("positive", "negative", "cloud_unknown")):
        rng = random.Random(3101+index)
        meta = dict(scene_id="synthetic-scene-"+kind, facility_id="synthetic-evidence-demo-01",
            observation_id="synthetic-observation-"+kind, rows=20, columns=20, pixel_size_m=60,
            crs="EPSG:32652", origin_x_m=320000, origin_y_m=4000000, source_kind="synthetic",
            description="Handcrafted wrapper/quality-gate oracle; not PALM or EMIT",
            grid_layout="north_up_square", origin_reference="upper_left_pixel_outer_corner",
            row_direction="south", column_direction="east", source_crs="EPSG:32652", resampling_method="not_applicable")
        grid, truth = [], []
        for row in range(20):
            for col in range(20):
                support = kind != "negative" and 8 <= row < 12 and 9 <= col < 14
                grid.append(dict(row=row, column=col, enhancement_ppm_m=30+.1*row-.2*col+150*support+rng.gauss(0, 2)))
                truth.append(dict(row=row, column=col, is_plume=support))
        path = write_case(destination/kind, template,
            dict(enhancement_grid=grid, grid_metadata=meta, reference_mask=truth), parameters, "wrapper-demo-"+kind)
        quality = dict(source_scope="synthetic_pipeline_demo",
            coordinate_registration=dict(status="passed", evidence_ref="validation_request"),
            valid_pixels=dict(status="passed", minimum_fraction=.9),
            cloud_or_quality=dict(status="failed" if kind == "cloud_unknown" else "passed", evidence_ref="validation_request"),
            noise_background=dict(status="passed", evidence_ref="validation_request"),
            comparison_geometry=dict(crs=meta["crs"], bounds=[320000,3998800,321200,4000000],
                registration_id="synthetic-fixed-20x20-footprint"))
        cases.append(dict(case_id="demo_"+kind, kind="contract_grid", scope="synthetic_pipeline_demo", split="diagnostic",
            request_path=f"{kind}/request.json", facility_id=meta["facility_id"], observation_id=meta["observation_id"],
            scene_id=meta["scene_id"], observed_at_utc=f"2026-11-12T0{index}:00:00Z", timestamp_source="explicit",
            quality=quality, criteria={"scope": "conversion/CLI/evidence-gate regression; no external-performance claim"}))
    request = dict(validation_schema_version="1.0", run_id="external-wrapper-synthetic-demo-v1",
        parameters_path="../../config/detection_physical_area.json", baseline_threshold_ppm_m=100, cases=cases,
        criteria={"scope": "pipeline regression only"})
    write_json(destination/"synthetic_pipeline_demo.json", request)
    probes = []
    for kind in ("palm", "emit"):
        probes.append(dict(case_id=kind+"_acquisition", kind=kind, acquire=True,
            facility_id="unlinked-validation-target", observation_id="requested-"+kind+"-unlinked",
            scene_id="unacquired-"+kind+"-source", quality={"source_scope": "unacquired_external_request"},
            criteria={"require_complete_reference": True}, split="evaluation"))
    request.update(run_id="palm-emit-acquisition-attempt-v1", cases=probes,
        criteria={"scope": "actual external source required; synthetic success is not a substitute"})
    write_json(destination/"external_sources.json", request)
    print(destination)


if __name__ == "__main__":
    generate(ROOT/"examples/external_validation")
