"""Reproduce a synthetic later observation hiding the earlier plume with NoData."""
from copy import deepcopy
from pathlib import Path
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs, write_json
from _interface.validation import load_json
from validation.common import write_case


def generate():
    folder = ROOT/"examples/external_validation/coverage_recheck"
    if folder.exists():
        raise FileExistsError("Preserve existing coverage recheck; use its request")
    folder.mkdir()
    original = ROOT/"examples/external_validation/positive/request.json"
    req = load_json(original)
    _, inputs, _ = load_inputs(req, original)
    inputs.pop("reference_mask", None)  # No complete truth for the hidden region.
    # Predetermined spatial dropout, not selected from truth or detector output.
    for cell in inputs["enhancement_grid"]:
        if 8 <= cell["row"] < 12 and 9 <= cell["column"] < 14:
            cell["enhancement_ppm_m"] = None
    meta = inputs["grid_metadata"]
    meta.update(scene_id="synthetic-scene-partial-coverage", observation_id="synthetic-observation-partial-coverage")
    parameters = load_json(ROOT/"config/detection_physical_area.json")
    source = write_case(folder/"partial", req, inputs, parameters, "synthetic-coverage-dropout-source")
    wrapper = load_json(ROOT/"examples/external_validation/synthetic_pipeline_demo.json")
    first, later = deepcopy(wrapper["cases"][0]), deepcopy(wrapper["cases"][0])
    first["request_path"] = "../positive/request.json"
    later.update(case_id="demo_partial_negative", request_path="partial/request.json",
                 scene_id=meta["scene_id"], observation_id=meta["observation_id"], observed_at_utc="2026-11-12T01:00:00Z")
    wrapper.update(run_id="synthetic-valid-coverage-recheck-v1", cases=[first, later],
        parameters_path=Path(os.path.relpath(ROOT/"config/detection_physical_area.json", folder)).as_posix())
    target = folder/"request.json"
    write_json(target, wrapper)
    print(target)


if __name__ == "__main__":
    generate()
