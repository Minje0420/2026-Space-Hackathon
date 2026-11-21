"""Calibration-role-only residual mass calibration and old/new routing.

The frozen mass_v1 package is never edited. This module consumes its emission
prediction and the unchanged old-route prediction for one velocity source.
Inference accepts no truth or metadata noise; only estimated noise and GSD route
the case. NaN/non-output cases remain in every success denominator.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import time

import numpy as np  # file I/O only
import torch

TOLERANCES = (10, 15, 20, 25, 30, 40, 50)
RANK_TOLERANCES = (20, 15, 10, 25, 30, 40, 50)
NOISE_NODES = (25., 50., 100., 200., 400.)
GSD_VALUES = (2.5, 5., 10., 25., 32.5)
SCHEMA = "plume_wind_stage6d_velocity_specific_mass_calibration_v1"
ROOT = Path(__file__).resolve().parent
MASS_PACKAGE_SHA256 = "2abd86fe1000cfaaad9f909a8e6c300bcef98d7ed4e2c8a4141b06b60ac005ab"


def _tensor(value, device, dtype=torch.float64):
    return torch.as_tensor(value, device=device, dtype=dtype)


def _family(name):
    if name.startswith("tcal_main_"):
        return "tcal_main"
    if name.startswith("tcal_"):
        return "tcal"
    return name


def _weighted_scores(predictions, truth, weight):
    """[K,N] candidates -> [K,7] weighted success fractions, including NaNs."""
    if predictions.ndim == 1:
        predictions = predictions[None]
    rel = (predictions-truth[None]).abs()/truth[None]
    denominator = weight.sum().clamp_min(1e-30)
    return torch.stack([((rel <= p/100)*weight[None]).sum(1)/denominator
                        for p in RANK_TOLERANCES], 1)


def _best_index(scores, preference):
    """Lexicographic seven-tolerance rank; exact ties prefer neutral/old."""
    have = torch.ones(scores.shape[0], device=scores.device, dtype=torch.bool)
    for j in range(scores.shape[1]):
        best = scores[:, j].masked_fill(~have, -torch.inf).max()
        have &= (scores[:, j] >= best-1e-12)
    return int(preference.masked_fill(~have, torch.inf).argmin())


def _linear_basis(noise, nodes):
    """Log-noise hat basis [N,5], with end clamping."""
    logs = nodes.log()
    n = noise.clamp(min=float(nodes[0]), max=float(nodes[-1])).log()
    i = torch.searchsorted(logs, n.contiguous()).clamp(1, len(nodes)-1)
    w = (n-logs[i-1])/(logs[i]-logs[i-1])
    basis = torch.zeros((len(noise), len(nodes)), device=noise.device, dtype=noise.dtype)
    basis.scatter_(1, (i-1)[:, None], (1-w)[:, None])
    basis.scatter_add_(1, i[:, None], w[:, None])
    return basis


def _band_ids(noise, nodes):
    cuts = (nodes[:-1]*nodes[1:]).sqrt()
    return torch.bucketize(noise, cuts)


def _summary(pred, truth):
    rel = (pred-truth).abs()/truth
    finite = torch.isfinite(rel)
    reported = rel[finite]
    signed = ((pred-truth)/truth)[finite]
    return {
        "n": len(truth), "reported": int(finite.sum()),
        "no_output": int((~finite).sum()),
        "success": {str(p): int((rel <= p/100).sum()) for p in TOLERANCES},
        "median_absolute_relative_error_reported": float(reported.median()) if len(reported) else None,
        "median_signed_relative_error_reported": float(signed.median()) if len(signed) else None,
    }


def _assigned_gsd(gsd, sizes):
    distance = (gsd[:, None].clamp_min(1e-12).log()-sizes.log()).abs()
    return sizes[distance.argmin(1)]


@torch.no_grad()
def apply_rule(new, old, noise_hat, gsd, config, *, return_diagnostics=False, source_name=None):
    """Apply a frozen source-specific rule to [B] torch prediction tensors.

    ``new`` is the frozen mass_v1 emission for this velocity source, including
    its existing true-velocity factors. A fitted residual multiplier is applied.
    ``old`` retains that velocity route's original mass estimator and bank.
    Inputs may contain NaN. Invalid estimated noise falls back to the old route;
    invalid GSD gives NaN. The old route is preferred in calibration ties.
    """
    if not isinstance(new, torch.Tensor) or not isinstance(old, torch.Tensor):
        raise TypeError("new and old must be torch tensors")
    if config.get("schema") != SCHEMA:
        raise ValueError("Unknown/unsupported Stage6d rule schema")
    if source_name is not None and source_name != config.get("source_tag"):
        raise ValueError("Velocity source does not match frozen calibration")
    device = new.device
    raw = new.to(torch.float64).reshape(-1)
    old = old.to(device=device, dtype=torch.float64).reshape_as(raw)
    noise = _tensor(noise_hat, device).reshape_as(raw)
    g = _tensor(gsd, device).reshape_as(raw)
    if config.get("schema") != SCHEMA:
        raise ValueError("Unsupported Stage6d configuration schema")
    nodes = _tensor(config["noise_nodes_ppm_m"], device)
    sizes = _tensor([float(k) for k in config["gsd_rules"]], device)
    assigned = _assigned_gsd(g, sizes)
    noise_ok = torch.isfinite(noise) & (noise > 0)
    safe_noise = torch.where(noise_ok, noise, nodes[0])
    basis = _linear_basis(safe_noise, nodes)
    band = _band_ids(safe_noise, nodes)
    corrected = torch.full_like(raw, torch.nan)
    selected_new = torch.zeros_like(raw, dtype=torch.bool)
    gains = torch.full_like(raw, torch.nan)
    for size, rule in config["gsd_rules"].items():
        m = assigned == float(size)
        parameters = _tensor(rule["new_residual_factors"], device).log()
        gain = (basis[m]@parameters).exp()
        gains[m] = gain
        corrected[m] = raw[m]*gain
        route = torch.tensor([x == "new" for x in rule["route_by_noise_band"]], device=device)
        selected_new[m] = route[band[m]] & noise_ok[m]
    corrected = torch.where(noise_ok, corrected, torch.nan)
    pred = torch.where(selected_new, corrected, old)
    valid_gsd = torch.isfinite(g) & (g > 0)
    pred = torch.where(valid_gsd, pred, torch.nan)
    if return_diagnostics:
        return {"predictions": pred, "new_recalibrated": corrected,
                "selected_new": selected_new, "residual_factor": gains,
                "noise_band": band, "assigned_gsd_m": assigned}
    return pred


def _load_records(records, device):
    if not records:
        raise ValueError("Calibration records are required")
    data = []
    for record in records:
        if record.get("role") != "cal":
            raise ValueError("Only explicit calibration-role records may fit Stage6d")
        name = record["name"]
        if any(word in name.lower() for word in ("tval", "val2", "test", "dta", "dtb")):
            raise ValueError("Reporting/protected set cannot enter calibration: "+name)
        path = Path(record["path"])
        with np.load(path, allow_pickle=False) as z:
            fields = {k: _tensor(np.array(z[k], copy=True), device).flatten()
                      for k in ("new", "old", "noise_hat", "gsd", "truth")}
        n = len(fields["truth"])
        if not n or any(len(v) != n for v in fields.values()):
            raise ValueError("Empty/misaligned calibration cache: "+name)
        if not bool((torch.isfinite(fields["truth"]) & (fields["truth"] > 0)).all()):
            raise ValueError("Every true emission must be finite and positive")
        if not bool((torch.isfinite(fields["noise_hat"]) & (fields["noise_hat"] > 0)).all()):
            raise ValueError("Calibration estimated noise must be finite and positive")
        if not bool((torch.isfinite(fields["gsd"]) & (fields["gsd"] > 0)).all()):
            raise ValueError("Calibration GSD must be finite and positive")
        with path.open("rb") as stream:
            cache_sha = hashlib.file_digest(stream, "sha256").hexdigest()
        data.append({"name": name, "family": record.get("family", _family(name)),
                     "path": str(path), "n": n, "fields": fields, "cache_sha256": cache_sha})
    # Equal family weight, then equal noise-arm weight within a family. This
    # prevents five paired target levels from swamping general cal2/les_cal_rb.
    families = {d["family"] for d in data}
    family_count = {f: sum(d["family"] == f for d in data) for f in families}
    for d in data:
        d["weight"] = torch.full((d["n"],), 1/(len(families)*family_count[d["family"]]*d["n"]),
                                 device=device, dtype=torch.float64)
    fields = {k: torch.cat([d["fields"][k] for d in data])
              for k in ("new", "old", "noise_hat", "gsd", "truth")}
    fields["weight"] = torch.cat([d["weight"] for d in data])
    return data, fields


@torch.no_grad()
def fit_source(records, source_name, *, device="cuda", min_cell_cases=20, source_binding=None):
    """Return (frozen-ready config, calibration-only report) for one source.

    Uses factor grid0.25..4 (121 log-spaced values plus exactly1), then one
    coordinate sweep on five log-noise knots against the actual interpolated
    prediction. Gate cells use geometric-midpoint noise bands. Sparse cells
    borrow that pixel size's whole-cal route decision. Only input cache records
    with role=cal are opened; no reporting/test discovery occurs here.
    """
    started = time.time()
    if source_binding is not None:
        if source_binding.get("source_tag", source_name) != source_name:
            raise ValueError("Supplied source binding tag differs from fitted source")
        if source_binding.get("mass_package_aggregate_sha256", MASS_PACKAGE_SHA256) != MASS_PACKAGE_SHA256:
            raise ValueError("Source binding names a different frozen mass package")
    data, f = _load_records(records, device)
    nodes = _tensor(NOISE_NODES, device)
    factors = torch.unique(torch.cat([torch.logspace(math.log10(.25), math.log10(4.), 121,
                                                    device=device, dtype=torch.float64),
                                      torch.ones(1, device=device, dtype=torch.float64)]), sorted=True)
    preference = factors.log().abs()
    config = {
        "schema": SCHEMA, "velocity_source": source_name,
        "source_tag": source_name, "mass_package_aggregate_sha256": MASS_PACKAGE_SHA256,
        "source_binding": source_binding or {"source_tag": source_name},
        "noise_nodes_ppm_m": list(NOISE_NODES),
        "noise_band_boundaries_ppm_m": [math.sqrt(a*b) for a, b in zip(NOISE_NODES[:-1], NOISE_NODES[1:])],
        "selection_roles": ["cal"], "metadata_noise_used": False,
        "factor_target": "multiplicative residual on unchanged frozen mass_v1 prediction",
        "old_route": "unchanged original mass path and bank for this velocity source",
        "selection_priority": list(RANK_TOLERANCES), "exact_route_tie": "old",
        "calibration_weighting": "equal named family; equal noise-arm within family; equal cases within arm",
        "min_route_cell_cases": min_cell_cases,
        "factor_bounds": [.25, 4.], "gsd_rules": {},
        "invalid_noise_inference": "old route", "invalid_gsd_inference": "no output",
        "off_grid_gsd": "nearest log-GSD rule; unvalidated intermediate size",
        "calibration_records": [{k: d[k] for k in ("name", "family", "path", "n", "cache_sha256")} for d in data],
    }
    fit_details = []
    for size in GSD_VALUES:
        mask = f["gsd"] == size
        if not bool(mask.any()):
            raise ValueError(f"No calibration material for approved pixel size{size}")
        raw, truth, weight, noise, old = [f[k][mask] for k in ("new", "truth", "weight", "noise_hat", "old")]
        basis = _linear_basis(noise, nodes)
        band = _band_ids(noise, nodes)
        initial_scores = _weighted_scores(factors[:, None]*raw[None], truth, weight)
        index = _best_index(initial_scores, preference)
        common = factors[index]
        log_gains = common.log().expand(len(nodes)).clone()
        # Optimize five coupled knots using their true log-linear interpolation.
        for knot in range(len(nodes)):
            base = basis@log_gains-basis[:, knot]*log_gains[knot]
            gain = (base[None]+factors.log()[:, None]*basis[:, knot][None]).exp()
            scores = _weighted_scores(raw[None]*gain, truth, weight)
            index = _best_index(scores, preference)
            log_gains[knot] = factors[index].log()
        corrected = raw*(basis@log_gains).exp()
        pixel_scores = _weighted_scores(torch.stack([old, corrected]), truth, weight)
        overall_route = "old" if _best_index(pixel_scores, _tensor([0., 1.], device)) == 0 else "new"
        routes, cells = [], []
        for b in range(len(nodes)):
            cell = band == b
            n = int(cell.sum())
            if n < min_cell_cases:
                route = overall_route
                borrowed = True
                score_mask = torch.ones_like(cell)
            else:
                borrowed = False
                score_mask = cell
                scores = _weighted_scores(torch.stack([old[cell], corrected[cell]]), truth[cell], weight[cell])
                route = "old" if _best_index(scores, _tensor([0., 1.], device)) == 0 else "new"
            routes.append(route)
            cells.append({"noise_band_index": b, "n": n, "chosen": route,
                          "borrowed_pixel_rule": borrowed,
                          "old": _summary(old[score_mask], truth[score_mask]),
                          "new_recalibrated": _summary(corrected[score_mask], truth[score_mask])})
        config["gsd_rules"][f"{size:g}"] = {
            "new_residual_factors": log_gains.exp().cpu().tolist(),
            "route_by_noise_band": routes, "pixel_fallback_route": overall_route,
            "cal_n": len(truth), "common_factor_start": float(common),
        }
        fit_details.append({"gsd_m": size, "old": _summary(old, truth),
                            "new_before_residual": _summary(raw, truth),
                            "new_recalibrated": _summary(corrected, truth),
                            "cells": cells})
    result = apply_rule(f["new"], f["old"], f["noise_hat"], f["gsd"], config,
                        return_diagnostics=True)
    old_rank = _weighted_scores(f["old"], f["truth"], f["weight"])[0]
    chosen_rank = _weighted_scores(result["predictions"], f["truth"], f["weight"])[0]
    if bool(chosen_rank[0] < old_rank[0]-1e-12):
        raise RuntimeError("Cal-only cell routing unexpectedly lowered the weighted20% objective")
    per_set = []
    offset = 0
    for d in data:
        n = d["n"]
        sl = slice(offset, offset+n)
        g = f["gsd"][sl]
        methods = {}
        for name, pred in [("old", f["old"][sl]), ("new_before_residual", f["new"][sl]),
                           ("new_recalibrated", result["new_recalibrated"][sl]),
                           ("selected_route", result["predictions"][sl])]:
            methods[name] = {"all": _summary(pred, f["truth"][sl]),
                             "per_pixel_size": {f"{size:g}": _summary(pred[g == size], f["truth"][sl][g == size])
                                                for size in GSD_VALUES}}
        per_set.append({"name": d["name"], "role": "cal", "n": n,
                        "family": d["family"], "methods": methods,
                        "selected_new_cases": int(result["selected_new"][sl].sum())})
        offset += n
    report = {"schema": SCHEMA+"_fit_report", "velocity_source": source_name,
              "calibration_only": True, "elapsed_s": time.time()-started,
              "selection_bias": "reported cal fit results are in-sample, not independent validation",
              "pixel_fit_details": fit_details, "sets": per_set,
              "weighted_global_scores_rank_order": {
                  "old": _weighted_scores(f["old"], f["truth"], f["weight"])[0].cpu().tolist(),
                  "new_recalibrated": _weighted_scores(result["new_recalibrated"], f["truth"], f["weight"])[0].cpu().tolist(),
                  "selected_route": _weighted_scores(result["predictions"], f["truth"], f["weight"])[0].cpu().tolist(),
              }}
    return config, report


def _write_new(path, value):
    path = Path(path).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError("Stage6d output must remain inside its own folder")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def _legacy_binding(source):
    """Bind published model/config receipts, without rehashing weight arrays."""
    base = ROOT.parent/"interval"
    if source == "stageD":
        path = base/"project/outputs/les/pipeline/profiles/d_stageD_s7_ungated_e06_stat001_3000_v1.json"
        raw = path.read_bytes()
        profile = json.loads(raw)["profile"]
        if profile["tag"] != "d_stageD_s7_ungated_e06_stat001_3000_v1":
            raise ValueError("Wrong frozen stageD profile")
        return {"source_tag": source, "profile_tag": profile["tag"],
                "profile_path": str(path), "profile_sha256": hashlib.sha256(raw).hexdigest(),
                "method_key": "d_stageD_s7_ungated_e06_stat001_3000_v1|median|always|DN_mixed|detected|fb0|ime_p95_cal",
                "published_models": profile["models"],
                "input_pipeline": profile["input_pipeline"],
                "velocity_representation": "plume-wide east,north; median|always"}
    folder = {"sealed_target": "selected_cc501528b6bb9755",
              "sealed_general": "selected_845bc1fe2e8f55d7"}[source]
    path = base/"capsules"/folder/"capsule.json"
    raw = path.read_bytes()
    capsule = json.loads(raw)
    return {"source_tag": source, "capsule_path": str(path),
            "capsule_sha256": hashlib.sha256(raw).hexdigest(),
            "method_key": capsule["method_key"], "published_models": capsule["models"],
            "flow": capsule["flow"], "pipeline": capsule["pipeline"],
            "velocity_representation": "plume-wide east,north; unchanged sealed aggregation/confidence"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--cache", type=Path, default=ROOT/"cache")
    parser.add_argument("--output", type=Path, default=ROOT/"calibration")
    parser.add_argument("--device", default="cuda")
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.cache = args.cache.resolve()
    if not args.device.startswith("cuda"):
        raise ValueError("All numerical array work must use CUDA")
    from common import start, end
    import os
    job = "stage6d_fit_"+str(os.getpid())
    start(job)
    try:
        if args.manifest:
            manifest = json.loads(args.manifest.read_text(encoding="utf-8-sig"))
        else:
            expected = [f"{family}_n{sigma:03d}" for family in ("tcal_main", "tcal")
                        for sigma in (25, 50, 100, 200, 400)]+["les_cal_rb", "cal2"]
            sources = {s: [] for s in ("stageD", "sealed_target", "sealed_general")}
            for name in expected:
                marker = args.cache/name/"COMPLETE.json"
                descriptor = json.loads(marker.read_text(encoding="utf-8-sig"))
                if descriptor.get("role") != "cal" or descriptor.get("name") != name:
                    raise ValueError("Calibration cache completion identity/role mismatch")
                for source in sources:
                    if source not in descriptor["methods"]:
                        raise ValueError("Incomplete explicit velocity source cache")
                    sources[source].append({"name": name, "role": "cal",
                                            "path": str(args.cache/name/(source+".npz"))})
            manifest = {"sources": sources, "mass_package_aggregate_sha256": MASS_PACKAGE_SHA256,
                        "source_bindings": {source: _legacy_binding(source) for source in sources}}
        _fit_manifest(manifest, args)
    finally:
        end(job)


def _fit_manifest(manifest, args):
    if not isinstance(manifest.get("sources"), dict):
        raise ValueError("Manifest needs source name -> explicit cal record list")
    if manifest.get("mass_package_aggregate_sha256", MASS_PACKAGE_SHA256) != MASS_PACKAGE_SHA256:
        raise ValueError("Manifest names a different frozen mass package")
    files = {}
    for source, records in manifest["sources"].items():
        binding = manifest.get("source_bindings", {}).get(source)
        config, report = fit_source(records, source, device=args.device, source_binding=binding)
        config_path = args.output/(source+".json")
        report_path = args.output/(source+"_calibration_results.json")
        _write_new(config_path, config)
        _write_new(report_path, report)
        for path in (config_path, report_path):
            files[str(path.relative_to(args.output))] = {
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "bytes": path.stat().st_size}
        print(json.dumps({"source": source, "elapsed_s": report["elapsed_s"],
                          "sets": len(report["sets"]), "config": str(config_path)}), flush=True)
    frozen = {
        "schema": SCHEMA, "selection_roles": ["cal"], "files": files,
        "aggregate_sha256": hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "frozen_unix": time.time(), "mass_v1_unchanged": True,
        "mass_package_aggregate_sha256": MASS_PACKAGE_SHA256}
    _write_new(args.output/"FROZEN_CONFIG_HASHES.json", frozen)
    marker = {"schema": SCHEMA, "completed_unix": time.time(),
              "configs": {source: str((args.output/(source+".json")).relative_to(ROOT))
                          for source in manifest["sources"]},
              "aggregate_sha256": frozen["aggregate_sha256"],
              "mass_package_aggregate_sha256": MASS_PACKAGE_SHA256,
              "calibration_only": True, "mass_v1_unchanged": True}
    _write_new(args.output/"CALIBRATION_COMPLETE.json", marker)
    _write_new(ROOT/"CALIBRATION_COMPLETE.json", marker)


if __name__ == "__main__":
    main()
