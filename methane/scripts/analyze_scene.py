"""Write scientific SVG panels and coordinate diagnostics outside the official outputs."""
from __future__ import annotations
import argparse
from html import escape
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.grid_geometry import pixel_center_m
from _interface.runtime import load_inputs, write_json
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json, read_artifact
from src.model import analyze_grid


def analyze(request_path, result_folder, destination):
    request_path, result_folder, destination = map(Path, (request_path, result_folder, destination))
    if destination.exists() and any(destination.iterdir()):
        raise ValueError("Analysis destination must be new or empty")
    destination.mkdir(parents=True, exist_ok=True)
    request = load_json(request_path)
    _, inputs, _ = load_inputs(request, request_path)
    manifest = load_json(result_folder/"result.json")
    if (manifest["run_id"] != request["run_id"] or manifest["mode"] != "model"
            or manifest["module"] != "methane" or manifest["operation"] != "detect"
            or manifest["mission_sha256"] != canonical_hash(request["mission"])
            or manifest["contract_sha256"] != contract_hash()
            or manifest["parameters_sha256"] != canonical_hash(request["parameters"])):
        raise ValueError("Analysis request and model result provenance differ")
    actual_inputs = {p["name"]: p["sha256"] for p in manifest["inputs"]}
    requested_inputs = {name: file_hash(request_path.resolve().parent/ref["path"])
                        for name, ref in request["inputs"].items()}
    if actual_inputs != requested_inputs:
        raise ValueError("Analysis result was computed from different input files")
    for artifact in manifest["artifacts"].values():
        path = (result_folder/artifact["path"]).resolve()
        if not path.is_relative_to(result_folder.resolve()) or file_hash(path) != artifact["sha256"]:
            raise ValueError("Analysis result artifact path/hash mismatch")
    meta = inputs["grid_metadata"]
    prediction = read_artifact(result_folder/"plume_mask.csv", "plume_mask")
    candidates = read_artifact(result_folder/"plume_candidates.csv", "plume_candidates")
    truth = {(p["row"], p["column"]): p["is_plume"] for p in inputs.get("reference_mask", [])}
    pred = {(p["row"], p["column"]): p["is_plume"] for p in prediction}
    values = {(p["row"], p["column"]): p["enhancement_ppm_m"] for p in inputs["enhancement_grid"]}
    observed = sorted(v for v in values.values() if v is not None)
    lo, hi = (observed[int(.01*(len(observed)-1))], observed[int(.99*(len(observed)-1))]) if observed else (0, 1)
    hi = max(hi, lo + 1e-9)
    cell = 5
    panel_w, panel_h = meta["columns"]*cell, meta["rows"]*cell
    width, height = 2*panel_w+90, 2*panel_h+150
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<style>text{font:13px sans-serif;fill:#18202a}</style>',
             f'<text x="20" y="20">{escape(meta["scene_id"])} | {meta["crs"]}; input ppm*m; pixel {meta["pixel_size_m"]} m</text>']
    titles = [f"Enhancement (1-99% scale {lo:.1f} to {hi:.1f} ppm*m)", "Truth (evaluation only)" if truth else "Truth unavailable",
              "Prediction", "Errors: TP green / FP red / FN blue" if truth else "Errors unavailable without truth"]
    for i, title in enumerate(titles):
        ox = 20 + (i%2)*(panel_w+40)
        oy = 55 + (i//2)*(panel_h+50)
        parts.append(f'<text x="{ox}" y="{oy-8}">{escape(title)}</text>')
        for (r, c), value in values.items():
            if value is None:
                color = "#a0a0a0"
            elif i == 0:
                t = min(1, max(0, (value-lo)/(hi-lo)))
                color = f"rgb({int(250*t)},{int(80+110*(1-t))},{int(230*(1-t))})"
            elif i == 1:
                color = "#253f86" if truth.get((r,c), False) else "#eeeeee"
            elif i == 2:
                color = "#253f86" if pred[(r,c)] else "#eeeeee"
            else:
                t, p = truth.get((r,c)), pred[(r,c)]
                color = "#eeeeee" if t is None else "#29a36b" if t and p else "#e64040" if p else "#306de6" if t else "#eeeeee"
            parts.append(f'<rect x="{ox+c*cell}" y="{oy+r*cell}" width="{cell}" height="{cell}" fill="{color}"/>')
    parts.extend([f'<text x="20" y="{height-25}">Gray = NoData, excluded from evaluation; indices retain original grid positions.</text>', '</svg>'])
    (destination/"panels.svg").write_text("\n".join(parts), encoding="utf-8")
    diagnostics = {"scene_id": meta["scene_id"], "crs": meta["crs"], "coordinate_convention": "centres from upper-left outer corner; row south / column east",
        "candidates": [{"plume_id": p["plume_id"], "centroid_row": p["centroid_row"], "centroid_column": p["centroid_column"],
                         "centroid_x_m": pixel_center_m(meta, p["centroid_row"], p["centroid_column"])[0],
                         "centroid_y_m": pixel_center_m(meta, p["centroid_row"], p["centroid_column"])[1], "area_m2": p["area_m2"]} for p in candidates],
        "valid_pixel_count": len(observed), "nodata_pixel_count": len(values)-len(observed),
        "enhancement_display_limits_ppm_m": [lo,hi], "source_kind": meta["source_kind"],
        "source_crs": meta.get("source_crs"), "resampling_method": meta.get("resampling_method"),
        "native_resolution": ("Not applicable for synthetic scenes; target pixel size is not sensor resolution."
            if meta["source_kind"] == "synthetic" else
            "Read original product resolution from preprocessing.json; target pixel size is sampling, not sensor resolution."),
        "model_diagnostics": analyze_grid(meta, inputs["enhancement_grid"], request["parameters"])[2]}
    write_json(destination/"coordinates.json", diagnostics)
    return diagnostics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    analyze(args.input, args.result, args.output)
