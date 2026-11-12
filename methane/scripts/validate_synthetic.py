"""Legacy template/noise regression with independent metric calculation.

Seeds differ across tuning/evaluation, but several truth shapes and the UTM
footprint are reused. This suite does not establish spatial/shape generalization.
Use validate_generalization.py for fixed-parameter group-separated experiments.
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
from _interface.grid_geometry import pixel_area_m2, pixel_center_m
from _interface.runtime import load_inputs, write_json
from _interface.validation import load_json, read_artifact
from scripts.analyze_scene import analyze
from src.model import run_model


def components(cells):
    """Independent eight-connected reference evaluator, no model helper calls."""
    cells = set(cells)
    result = []
    while cells:
        seed = min(cells)
        cells.remove(seed)
        group, stack = {seed}, [seed]
        while stack:
            r,c = stack.pop()
            for dr,dc in ((-1,-1),(-1,0),(-1,1),(0,-1),(0,1),(1,-1),(1,0),(1,1)):
                p = (r+dr,c+dc)
                if p in cells:
                    cells.remove(p)
                    group.add(p)
                    stack.append(p)
        result.append(group)
    return result


def ratio(a,b):
    return a/b if b else None


def pixel_metrics(tp, fp, fn):
    return dict(precision=ratio(tp,tp+fp), recall=ratio(tp,tp+fn),
                f1=ratio(2*tp,2*tp+fp+fn), iou=ratio(tp,tp+fp+fn))


def fixed_threshold(inputs, threshold):
    cells={(p["row"],p["column"]) for p in inputs["enhancement_grid"]
           if p["enhancement_ppm_m"] is not None and p["enhancement_ppm_m"]>threshold}
    selected=set().union(*(g for g in components(cells) if len(g)>=4)) if cells else set()
    return [dict(row=p["row"],column=p["column"],is_plume=(p["row"],p["column"]) in selected)
            for p in inputs["enhancement_grid"]]


def assess(inputs, prediction):
    meta = inputs["grid_metadata"]
    valid = {(p["row"],p["column"]) for p in inputs["enhancement_grid"] if p["enhancement_ppm_m"] is not None}
    truth = {(p["row"],p["column"]) for p in inputs["reference_mask"] if p["is_plume"]} & valid
    pred = {(p["row"],p["column"]) for p in prediction if p["is_plume"]} & valid
    tp, fp, fn = len(truth&pred), len(pred-truth), len(truth-pred)
    tc, pc = components(truth), components(pred)
    edges = sorted(((len(t&p)/len(t|p), ti,pi) for ti,t in enumerate(tc) for pi,p in enumerate(pc) if t&p), reverse=True)
    used_t, used_p, matches = set(),set(),[]
    for overlap,ti,pi in edges:
        if overlap < .1 or ti in used_t or pi in used_p:
            continue
        used_t.add(ti); used_p.add(pi)
        t,p = tc[ti],pc[pi]
        tr, tcol = sum(r for r,c in t)/len(t),sum(c for r,c in t)/len(t)
        pr, pcol = sum(r for r,c in p)/len(p),sum(c for r,c in p)/len(p)
        tx,ty = pixel_center_m(meta,tr,tcol)
        px,py = pixel_center_m(meta,pr,pcol)
        matches.append(dict(truth_component=ti,predicted_component=pi,iou=overlap,
                            area_error_m2=pixel_area_m2(meta,len(p))-pixel_area_m2(meta,len(t)),
                            centroid_distance_m=math.hypot(px-tx,py-ty)))
    return dict(valid_pixels=len(valid), tp=tp, fp=fp, fn=fn, tn=len(valid)-tp-fp-fn,
                metrics=pixel_metrics(tp,fp,fn), truth_pixels=len(truth), predicted_pixels=len(pred),
                truth_components=len(tc), predicted_components=len(pc), matched_components=len(matches),
                unmatched_truth_components=len(tc)-len(matches), unmatched_predicted_components=len(pc)-len(matches),
                component_matches=matches, scene_has_truth=bool(truth), scene_has_prediction=bool(pred),
                total_area_error_m2=pixel_area_m2(meta,len(pred))-pixel_area_m2(meta,len(truth)))


def validate(suite_folder, output):
    suite_folder,output = Path(suite_folder),Path(output)
    if output.exists() and any(output.iterdir()):
        raise ValueError("Validation output must be new or empty")
    output.mkdir(parents=True, exist_ok=True)
    suite = load_json(suite_folder/"suite.json")
    cases = []
    for spec in suite["cases"]:
        path = suite_folder/(spec["name"]+".json")
        req = load_json(path)
        _,inputs,_ = load_inputs(req,path)
        cases.append((spec,path,req,inputs))
    tuning = []
    for sigma in suite["tuning_candidates"]:
        scores = []
        for spec,path,req,inputs in cases:
            if spec["split"] != "tuning":
                continue
            request = deepcopy(req)
            request["parameters"]["threshold_sigma"] = sigma
            blind = {k:v for k,v in inputs.items() if k != "reference_mask"}
            prediction = run_model(request,blind)
            result = assess(inputs,prediction["plume_mask"])
            scores.append({"scene":spec["name"],**result["metrics"],"fp":result["fp"]})
        defined = [p["f1"] for p in scores if p["f1"] is not None]
        tuning.append(dict(threshold_sigma=sigma, macro_f1=sum(defined)/len(defined) if defined else 0, scenes=scores))
    chosen = max(tuning,key=lambda x:(x["macro_f1"],x["threshold_sigma"]))
    baseline_tuning=[]
    for threshold in (80,100,120,150,200):
        scores=[assess(inputs,fixed_threshold(inputs,threshold))["metrics"]["f1"]
                for spec,path,req,inputs in cases if spec["split"]=="tuning"]
        defined=[s for s in scores if s is not None]
        baseline_tuning.append(dict(threshold_ppm_m=threshold,macro_f1=sum(defined)/len(defined) if defined else 0))
    baseline_lock=max(baseline_tuning,key=lambda x:(x["macro_f1"],x["threshold_ppm_m"]))
    parameters = deepcopy(cases[0][2]["parameters"])
    parameters["threshold_sigma"] = chosen["threshold_sigma"]
    write_json(output/"parameter_lock.json", dict(parameters=parameters,tuning=tuning,
        selection_rule=suite["selection"], heldout_used_for_selection=False,
        baseline_tuning=baseline_tuning,baseline_lock=baseline_lock))
    reports=[]
    for spec,path,req,inputs in cases:
        folder=output/spec["name"]
        folder.mkdir()
        req=deepcopy(req)
        req["parameters"]=deepcopy(parameters)
        for ref in req["inputs"].values():
            source=(path.parent/ref["path"]).resolve()
            ref["path"]=Path(os.path.relpath(source,folder.resolve())).as_posix()
        write_json(folder/"request.json",req)
        process=subprocess.run([sys.executable,"-X","utf8",str(ROOT/"run.py"),"--mode","model",
                                "--input",str(folder/"request.json"),"--output",str(folder/"result")],
                               capture_output=True,text=True,encoding="utf-8",timeout=60)
        if process.returncode:
            raise RuntimeError(f"{spec['name']}: {process.stderr}")
        pred=read_artifact(folder/"result/plume_mask.csv","plume_mask")
        summary=load_json(folder/"result/detection_summary.json")
        report=assess(inputs,pred)
        report["fixed_threshold_baseline"]=assess(inputs,fixed_threshold(inputs,baseline_lock["threshold_ppm_m"]))
        if summary["metrics"] != report["metrics"]:
            raise AssertionError(f"Independent metric mismatch: {spec['name']}")
        blind_inputs={k:v for k,v in inputs.items() if k != "reference_mask"}
        blind=run_model(req,blind_inputs)
        if blind["plume_mask"] != pred or any(v is not None for v in blind["detection_summary"]["metrics"].values()):
            raise AssertionError("Truth leakage or invented unreferenced score")
        report.update(name=spec["name"],split=spec["split"],truth_leakage_check="passed")
        reports.append(report)
        write_json(folder/"independent_metrics.json",report)
        analyze(folder/"request.json",folder/"result",folder/"analysis")
    evaluation=[r for r in reports if r["split"] == "evaluation"]
    counts={k:sum(r[k] for r in evaluation) for k in ("tp","fp","fn","tn")}
    evaluable=[r for r in evaluation if r["valid_pixels"]]
    negatives=[r for r in evaluable if not r["scene_has_truth"]]
    positives=[r for r in evaluable if r["scene_has_truth"]]
    aggregate=dict(pixel_counts=counts,micro_metrics=pixel_metrics(counts["tp"],counts["fp"],counts["fn"]),
        scene_detection_rate=ratio(sum(r["scene_has_prediction"] for r in positives),len(positives)),
        negative_scene_false_alarm_rate=ratio(sum(r["scene_has_prediction"] for r in negatives),len(negatives)),
        truth_components=sum(r["truth_components"] for r in evaluation),
        matched_components=sum(r["matched_components"] for r in evaluation),
        unmatched_prediction_components=sum(r["unmatched_predicted_components"] for r in evaluation),
        all_missing_scenes_excluded_from_scene_rates=len(evaluation)-len(evaluable))
    baseline_counts={k:sum(r["fixed_threshold_baseline"][k] for r in evaluation) for k in ("tp","fp","fn","tn")}
    aggregate["fixed_threshold_baseline"]={"threshold_ppm_m":baseline_lock["threshold_ppm_m"],
        "pixel_counts":baseline_counts,"micro_metrics":pixel_metrics(baseline_counts["tp"],baseline_counts["fp"],baseline_counts["fn"])}
    result=dict(parameters=parameters,tuning_scene_count=sum(s[0]["split"]=="tuning" for s in cases),evaluation_scene_count=len(evaluation),
                aggregate=aggregate,scenes=reports,empty_denominators="null",object_match_iou_threshold=.1,
                scope="Legacy template/noise regression: truth shapes and UTM footprint repeat across splits; no independent spatial/shape, sensor, or emission-rate claim.")
    write_json(output/"report.json",result)
    lines=["# Legacy synthetic regression with independent metric calculation", "", f"Locked parameters: `{parameters}`", "",
           f"Tuning uses four scenes only. Evaluation uses {len(evaluation)} disjoint seeds and includes intentional failures. Truth shapes and the UTM footprint repeat; this is not independent spatial/shape validation.", "",
           "| Scene | Split | TP | FP | FN | F1 | IoU | Matched/true components |", "|---|---|---:|---:|---:|---:|---:|---:|"]
    fmt=lambda x:"null" if x is None else f"{x:.4f}"
    for r in reports:
        lines.append(f"| {r['name']} | {r['split']} | {r['tp']} | {r['fp']} | {r['fn']} | {fmt(r['metrics']['f1'])} | {fmt(r['metrics']['iou'])} | {r['matched_components']}/{r['truth_components']} |")
    lines.extend(["",f"Heldout micro metrics: `{aggregate['micro_metrics']}`", "",
        f"Scene detection: {aggregate['scene_detection_rate']}; negative-scene false alarm: {aggregate['negative_scene_false_alarm_rate']}.",
        "",f"Fixed raw enhancement baseline (same tuning scenes and four-pixel filter): `{aggregate['fixed_threshold_baseline']}`",
        "", "All undefined denominators are null. Missing enhancement cells are excluded, never set to zero. All-missing scenes are excluded from scene-rate denominators.",
        "Component matches use greedy descending overlap with IoU >= 0.1. Object errors, projected centroid distances, and signed area errors are in report.json.",
        "The curved-background case intentionally tests a nonlinear surface artifact that a plane background cannot fully remove.",
        "The weak and two-pixel scenes expose sensitivity and minimum-area misses. These are mathematical stress cases, not empirical sensor limits.",
        "Each scene includes SVG panels and coordinate diagnostics. No data or result.json science status is edited."])
    (output/"report.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(output/"report.json")
    print(aggregate)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite",type=Path,default=ROOT/"examples/model_cases")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    validate(args.suite,args.output)
