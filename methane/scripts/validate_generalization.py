"""Evaluate new geometry/region groups with an immutable historical threshold.

There is no tuning loop here. Shape reuse, region reuse, and synthetic facility
reuse are audited before model execution; known limitation cases stay visible.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import math
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.grid_geometry import pixel_area_m2
from _interface.runtime import load_inputs, write_json
from _interface.validation import canonical_hash, file_hash, load_json, read_artifact
from scripts.analyze_scene import analyze
from scripts.validate_synthetic import assess, components, pixel_metrics, ratio
from src.model import run_model


def _case(path):
    request = load_json(path)
    _, inputs, _ = load_inputs(request, path)
    support = sorted((p["row"], p["column"]) for p in inputs["reference_mask"] if p["is_plume"])
    if support:
        r0, c0 = min(r for r, c in support), min(c for r, c in support)
        normalized = [(r-r0, c-c0) for r, c in support]
    else:
        normalized = []
    meta = inputs["grid_metadata"]
    return dict(path=path, request=request, inputs=inputs, support=support,
        support_sha256=canonical_hash(support), shape_sha256=canonical_hash(normalized),
        region=dict(crs=meta["crs"], left=meta["origin_x_m"], top=meta["origin_y_m"],
            right=meta["origin_x_m"]+meta["columns"]*meta["pixel_size_m"],
            bottom=meta["origin_y_m"]-meta["rows"]*meta["pixel_size_m"]), facility_id=meta["facility_id"])


def _regions_overlap(a, b):
    return (a["crs"] == b["crs"] and max(a["left"], b["left"]) < min(a["right"], b["right"])
        and max(a["bottom"], b["bottom"]) < min(a["top"], b["top"]))


def audit_split(suite_folder, legacy_folder=ROOT/"examples/model_cases"):
    suite_folder, legacy_folder = Path(suite_folder), Path(legacy_folder)
    suite, legacy_suite = load_json(suite_folder/"suite.json"), load_json(legacy_folder/"suite.json")
    old = [(spec, _case(legacy_folder/(spec["name"]+".json"))) for spec in legacy_suite["cases"]]
    new = [(spec, _case(suite_folder/(spec["name"]+".json"))) for spec in suite["cases"]]
    legacy_cross_split_repeats = []
    for a_spec, a in old:
        if a_spec["split"] != "tuning" or not a["support"]:
            continue
        for b_spec, b in old:
            if b_spec["split"] == "evaluation" and a["shape_sha256"] == b["shape_sha256"]:
                legacy_cross_split_repeats.append(dict(tuning=a_spec["name"], evaluation=b_spec["name"],
                    shared_truth_pixels=len(a["support"]), translation_normalized_shape_sha256=a["shape_sha256"]))
    violations, entries = [], []
    for spec, new_case in new:
        same_support, same_shape, same_region, same_facility = [], [], [], []
        for old_spec, old_case in old:
            if new_case["support"] and old_case["support"]:
                if new_case["support_sha256"] == old_case["support_sha256"]:
                    same_support.append(old_spec["name"])
                if new_case["shape_sha256"] == old_case["shape_sha256"]:
                    same_shape.append(old_spec["name"])
            if _regions_overlap(new_case["region"], old_case["region"]):
                same_region.append(old_spec["name"])
            if new_case["facility_id"] == old_case["facility_id"]:
                same_facility.append(old_spec["name"])
        entry = dict(name=spec["name"], group=spec["group"], truth_pixels=len(new_case["support"]),
            support_sha256=new_case["support_sha256"], translation_normalized_shape_sha256=new_case["shape_sha256"],
            region=new_case["region"], synthetic_facility_id=new_case["facility_id"],
            reused_legacy_exact_support=same_support, reused_legacy_translated_shape=same_shape,
            overlapping_legacy_regions=same_region, reused_legacy_facilities=same_facility)
        entries.append(entry)
        if same_support or same_shape or same_region or same_facility:
            violations.append(entry)
    intentional_new_pairs, unexpected_new_pairs = [], []
    for i, (a_spec, a) in enumerate(new):
        for b_spec, b in new[i+1:]:
            same_shape = bool(a["support"] and b["support"] and a["shape_sha256"] == b["shape_sha256"])
            same_region = _regions_overlap(a["region"], b["region"])
            same_facility = a["facility_id"] == b["facility_id"]
            if same_shape or same_region or same_facility:
                record = dict(a=a_spec["name"], b=b_spec["name"], same_translated_shape=same_shape,
                    region_overlap=same_region, same_synthetic_facility=same_facility)
                paired = (a_spec.get("scenario_pair") == b_spec["name"] or b_spec.get("scenario_pair") == a_spec["name"])
                (intentional_new_pairs if paired else unexpected_new_pairs).append(record)
    if unexpected_new_pairs:
        violations.extend(unexpected_new_pairs)
    report = dict(status="passed" if not violations else "failed", legacy_cases=len(old), new_cases=len(new),
        legacy_tuning_positive_shape_fingerprints=len({c["shape_sha256"] for s, c in old if s["split"] == "tuning" and c["support"]}),
        legacy_tuning_evaluation_shape_repeats=legacy_cross_split_repeats,
        legacy_unique_projected_regions=len({canonical_hash(c["region"]) for _, c in old}),
        new_unique_projected_regions=len({canonical_hash(c["region"]) for _, c in new}),
        new_nonempty_shape_fingerprints=len({c["shape_sha256"] for _, c in new if c["support"]}),
        legacy_overlap_violations=violations, intentional_paired_mitigation=intentional_new_pairs, cases=entries,
        interpretation="Exact and translation-normalized support comparison, projected extent and synthetic ID group split; not independent observed facilities, acquisitions, or sensor evidence.",
        blank_mask_rule="Empty support has no shape identity and is excluded from shape reuse detection")
    return report, new


def fixed_threshold(inputs, threshold, parameters):
    """Raw baseline with exactly the same physical-area and count post-filter."""
    cells = {(p["row"], p["column"]) for p in inputs["enhancement_grid"]
        if p["enhancement_ppm_m"] is not None and p["enhancement_ppm_m"] > threshold}
    accepted = set()
    for group in components(cells):
        if len(group) >= parameters["min_pixels"] and pixel_area_m2(inputs["grid_metadata"], len(group)) >= parameters["min_area_m2"]:
            accepted.update(group)
    return [dict(row=p["row"], column=p["column"], is_plume=(p["row"], p["column"]) in accepted)
        for p in inputs["enhancement_grid"]]


def assert_consistency(inputs, outputs):
    """Independent component/candidate arithmetic, including raw ppm*m stats."""
    candidates, mask = outputs["plume_candidates"], outputs["plume_mask"]
    selected = {(p["row"], p["column"]) for p in mask if p["is_plume"]}
    groups = components(selected)
    if len(candidates) != len(groups) or outputs["detection_summary"]["candidate_count"] != len(groups):
        raise AssertionError("Candidate/mask/summary component count mismatch")
    values = {(p["row"], p["column"]): p["enhancement_ppm_m"] for p in inputs["enhancement_grid"]}
    # The model assigns stable row-major IDs; match groups by their exact centroid.
    remaining = list(candidates)
    for group in groups:
        centroid = (sum(r for r, c in group)/len(group), sum(c for r, c in group)/len(group))
        matches = [p for p in remaining if math.isclose(p["centroid_row"], centroid[0], abs_tol=1e-12)
            and math.isclose(p["centroid_column"], centroid[1], abs_tol=1e-12)]
        if len(matches) != 1:
            raise AssertionError("Candidate centroid differs from its mask component")
        candidate = matches[0]
        remaining.remove(candidate)
        if any(values[key] is None for key in group):
            raise AssertionError("NoData included in prediction")
        raw = [values[key] for key in group]
        expected = dict(pixel_count=len(group), area_m2=pixel_area_m2(inputs["grid_metadata"], len(group)),
            max_enhancement_ppm_m=max(raw), mean_enhancement_ppm_m=math.fsum(raw)/len(raw))
        for key, value in expected.items():
            if not math.isclose(candidate[key], value, rel_tol=1e-12, abs_tol=1e-9):
                raise AssertionError(f"Candidate {key} differs from its actual pixels")


def aggregate(reports, baseline=False):
    values = [r["fixed_threshold_baseline"] if baseline else r for r in reports]
    counts = {key: sum(r[key] for r in values) for key in ("tp", "fp", "fn", "tn")}
    positives = [r for r in values if r["valid_pixels"] and r["scene_has_truth"]]
    negatives = [r for r in values if r["valid_pixels"] and not r["scene_has_truth"]]
    return dict(scene_count=len(values), pixel_counts=counts,
        micro_metrics=pixel_metrics(counts["tp"], counts["fp"], counts["fn"]),
        positive_scenes=len(positives), detected_positive_scenes=sum(r["scene_has_prediction"] for r in positives),
        negative_scenes=len(negatives), false_alarm_scenes=sum(r["scene_has_prediction"] for r in negatives),
        scene_detection_rate=ratio(sum(r["scene_has_prediction"] for r in positives), len(positives)),
        negative_scene_false_alarm_rate=ratio(sum(r["scene_has_prediction"] for r in negatives), len(negatives)),
        truth_components=sum(r["truth_components"] for r in values), matched_components=sum(r["matched_components"] for r in values),
        unmatched_prediction_components=sum(r["unmatched_predicted_components"] for r in values))


def validate(suite_folder, output, legacy_folder=ROOT/"examples/model_cases"):
    suite_folder, output = Path(suite_folder).resolve(), Path(output).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError("Validation output must remain inside methane")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Choose a new or empty validation output")
    output.mkdir(parents=True, exist_ok=True)
    suite = load_json(suite_folder/"suite.json")
    lock = load_json(suite_folder/"parameter_lock.json")
    if file_hash(suite_folder/"parameter_lock.json") != suite["source_lock_sha256"]:
        raise ValueError("Suite parameter lock changed")
    if file_hash(ROOT/lock["source_lock_path"]) != lock["source_lock_sha256"]:
        raise ValueError("Historical tuning evidence changed")
    if file_hash(ROOT/lock["profile_path"]) != lock["profile_sha256"]:
        raise ValueError("Physical-area profile changed after case creation")
    if canonical_hash(lock["parameters"]) != lock["parameters_sha256"] or lock["new_evaluation_used_for_selection"]:
        raise ValueError("Invalid fixed parameter lock")
    # This file precedes every evaluation, with no outcome-dependent selection.
    write_json(output/"parameter_lock.json", {**lock, "source_suite_lock_sha256": file_hash(suite_folder/"parameter_lock.json")})
    split_report, cases = audit_split(suite_folder, legacy_folder)
    write_json(output/"split_audit.json", split_report)
    if split_report["status"] != "passed":
        raise ValueError("New cases reuse legacy shape/region/facility groups")
    reports, logs = [], []
    for spec, case in cases:
        folder = output/spec["name"]
        folder.mkdir()
        req, inputs = deepcopy(case["request"]), case["inputs"]
        expected_parameters = deepcopy(lock["parameters"])
        if spec.get("background_regions"):
            expected_parameters["background_regions"] = spec["background_regions"]
        if req["parameters"] != expected_parameters:
            raise ValueError("Case parameters differ from fixed profile")
        for ref in req["inputs"].values():
            source = (case["path"].parent/ref["path"]).resolve()
            ref["path"] = Path(os.path.relpath(source, folder)).as_posix()
        write_json(folder/"request.json", req)
        command = [sys.executable, "-X", "utf8", str(ROOT/"run.py"), "--mode", "model",
            "--input", str(folder/"request.json"), "--output", str(folder/"result")]
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=60)
        logs.append(dict(case=spec["name"], command=command, returncode=process.returncode,
            stdout=process.stdout, stderr=process.stderr))
        if process.returncode:
            write_json(output/"execution_log.json", logs)
            raise RuntimeError(f"{spec['name']}: {process.stderr}")
        outputs = {kind: read_artifact(folder/"result"/(kind+(".json" if kind == "detection_summary" else ".csv")), kind)
            for kind in ("plume_candidates", "plume_mask", "detection_summary")}
        assert_consistency(inputs, outputs)
        report = assess(inputs, outputs["plume_mask"])
        if report["metrics"] != outputs["detection_summary"]["metrics"]:
            raise AssertionError("Independent metric mismatch")
        blind_inputs = {key: value for key, value in inputs.items() if key != "reference_mask"}
        blind = run_model(req, blind_inputs)
        flipped_inputs = deepcopy(inputs)
        for row in flipped_inputs["reference_mask"]:
            row["is_plume"] = not row["is_plume"]
        flipped = run_model(req, flipped_inputs)
        for result in (blind, flipped):
            if outputs["plume_candidates"] != result["plume_candidates"] or outputs["plume_mask"] != result["plume_mask"]:
                raise AssertionError("Reference influenced detection")
        if any(value is not None for value in blind["detection_summary"]["metrics"].values()):
            raise AssertionError("Invented score without reference")
        report["fixed_threshold_baseline"] = assess(inputs,
            fixed_threshold(inputs, lock["fixed_raw_baseline_ppm_m"], lock["parameters"]))
        meta = inputs["grid_metadata"]
        generation = load_json(case["path"].parent/spec["name"]/"generation.json")
        report.update(name=spec["name"], group=spec["group"], shape=spec["shape"], pixel_size_m=meta["pixel_size_m"],
            truth_occupancy=generation["truth_occupancy"], truth_leakage_check="passed_removed_and_flipped",
            candidate_consistency="passed", candidate_count=len(outputs["plume_candidates"]),
            scenario_pair=spec.get("scenario_pair"), parameters_sha256=canonical_hash(req["parameters"]))
        if spec["group"] == "physical_area":
            count = spec["pixel_count"]
            expected = count*meta["pixel_size_m"]**2 >= lock["parameters"]["min_area_m2"]
            if report["scene_has_prediction"] != expected:
                raise AssertionError("Physical area cutoff changed with pixel sampling")
            report["area_oracle"] = dict(true_area_m2=count*meta["pixel_size_m"]**2,
                cutoff_m2=lock["parameters"]["min_area_m2"], expected_detected=expected, passed=True)
        reports.append(report)
        write_json(folder/"independent_metrics.json", report)
        analyze(folder/"request.json", folder/"result", folder/"analysis")
    write_json(output/"execution_log.json", logs)
    groups = {group: dict(model=aggregate([r for r in reports if r["group"] == group]),
        fixed_threshold_baseline=aggregate([r for r in reports if r["group"] == group], True))
        for group in ("geometry_holdout", "stress", "physical_area")}
    all_evaluation = [r for r in reports if r["group"] != "mitigation"]
    result = dict(profile=lock, no_new_tuning=True, geometry_split_audit=split_report["status"],
        total_scene_count=len(reports), evaluation_scene_count=len(all_evaluation), mitigation_scene_count=1,
        aggregate_all_evaluation=dict(model=aggregate(all_evaluation), fixed_threshold_baseline=aggregate(all_evaluation, True)),
        groups=groups, scenes=reports,
        interpretation="Fixed historical threshold on new mathematical geometry and projected regions. Known-audit stress cases and paired mitigation are explicit; no independent field validation or random population estimate.",
        object_matching="Greedy one-to-one descending IoU >=0.1, same independent evaluator as legacy audit",
        undefined_metric_denominators="null; valid enhancement only; no reference -> all null")
    write_json(output/"report.json", result)
    fmt = lambda value: "null" if value is None else f"{value:.4f}"
    lines = ["# Fixed-profile geometry/region validation", "",
        "No new tuning: k=2.5 and raw threshold=100 come from the historical four tuning scenes. Physical filter=14400 m2, min_pixels=1.",
        "The full profile, source/profile hashes, and fixed lock were saved before evaluation. New data are mathematical fields, not observed facilities.", "",
        f"Split audit: {split_report['status']}; legacy/new translated-shape, projected-region and synthetic-facility overlaps=0. Paired mitigation is intentionally repeated and excluded from aggregate performance.", "",
        "| Scene | Group | TP | FP | FN | F1 | IoU |", "|---|---|---:|---:|---:|---:|---:|"]
    for report in reports:
        lines.append(f"| {report['name']} | {report['group']} | {report['tp']} | {report['fp']} | {report['fn']} | {fmt(report['metrics']['f1'])} | {fmt(report['metrics']['iou'])} |")
    for group, values in groups.items():
        lines.extend(["", f"{group}: model `{values['model']}`", f"Raw-threshold baseline: `{values['fixed_threshold_baseline']}`"])
    lines.extend(["", f"All evaluation cases, including unsupported stress and physical oracles: `{result['aggregate_all_evaluation']}`", "",
        "The broad all-grid and curved/stripe background failures remain visible. A predeclared clean-strip background is a conditional mitigation, not automatic broad-plume recognition.",
        "Physical oracles prove projected-area settings across pixel spacing; they do not prove sensor resolution or retrieval sensitivity.",
        "Known stress cases were motivated by the prior audit. The suite was specified before model evaluation, but this is not a blinded real-observation holdout.",
        "All masks/candidates/summary statistics were independently checked, and truth removal and inversion leave detection unchanged.",
        "Each case contains a portable request, runner artifacts, independent_metrics.json and SVG panels/coordinate diagnostics."])
    (output/"report.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    print(output/"report.json")
    print(result["aggregate_all_evaluation"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, default=ROOT/"examples/generalization_cases")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    validate(args.suite, args.output)
