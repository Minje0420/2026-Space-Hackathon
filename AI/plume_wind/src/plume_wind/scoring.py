"""Score any flow method on a synthetic split with the same pipeline and the same truth."""
from __future__ import annotations

import math

import numpy as np

from .data import Split
from .emission import emission_rates
from .geometry import angle_difference_deg, speed_bearing
from .pipeline import FlowFn, estimate_sequence


def _parallax_arg(meta: dict, mode: str, nominal_height_m: float):
    if mode == "none":
        return None
    height = meta["plume_height_m"] if mode == "true_height" else nominal_height_m
    return {"height_m": height, "view_angles_deg": meta["view_angles_deg"], "track_bearing_deg": meta["track_bearing_deg"]}


def score_sample(split: Split, i: int, cfg: dict, flow_fn: FlowFn, parallax_mode: str = "none") -> dict:
    """One row of metrics. Flow error is measured against the physical (parallax-free) truth."""
    meta = split.meta[i]
    frames = split.noisy_frames(i)
    gsd = meta["gsd_m"]
    source = (meta["source_row"], meta["source_col"])
    est = estimate_sequence(frames, meta["frame_times_s"], gsd, cfg, flow_fn, source_rc=source,
                            parallax=_parallax_arg(meta, parallax_mode, cfg["emission"]["nominal_plume_height_m"]))
    floor = cfg["truth"]["valid_floor_ppm_m"]
    epe_valid, epe_conf, n_valid, n_conf, n_conf_in_valid = [], [], 0, 0, 0
    for pair, entry in enumerate(est["pairs"]):
        truth = split.physical_truth_flow(i, pair)
        valid = split.truth_valid(i, pair, floor)
        err = np.hypot(entry["flow"][0] - truth[0], entry["flow"][1] - truth[1])
        conf = entry["confidence"]
        n_valid += int(valid.sum())
        n_conf += int(conf.sum())
        both = valid & conf
        n_conf_in_valid += int(both.sum())
        if valid.any():
            epe_valid.append(err[valid])
        if both.any():
            epe_conf.append(err[both])
    true_en = np.mean(np.array(meta["plume_velocity_east_north_mps"]), axis=0)
    true_speed, true_bearing = speed_bearing(float(true_en[0]), float(true_en[1]))
    mean_dt = 0.5 * (meta["dt1_s"] + meta["dt2_s"])
    row = {
        "index": i, "gsd_m": gsd, "noise_sigma_ppm_m": meta["noise_sigma_ppm_m"], "clutter_sigma_ppm_m": meta["clutter_sigma_ppm_m"],
        "emission_true_kgph": meta["emission_mean_kgph"], "true_speed_mps": true_speed, "true_bearing_deg": true_bearing,
        "true_displacement_px": true_speed * mean_dt / gsd, "plume_height_m": meta["plume_height_m"],
        "truth_valid_pixels": n_valid, "confident_pixels": n_conf, "confident_in_valid_pixels": n_conf_in_valid,
        "epe_valid_px": float(np.concatenate(epe_valid).mean()) if epe_valid else math.nan,
        "epe_confident_px": float(np.concatenate(epe_conf).mean()) if epe_conf else math.nan,
        "status": est["status"],
    }
    for key in ("speed_mps", "bearing_error_deg", "speed_error_mps", "vector_error_mps", "emission_ime_kgph",
                "emission_band_kgph", "emission_ime_true_velocity_kgph", "emission_band_true_velocity_kgph"):
        row[key] = math.nan
    # emission with the true velocity isolates the mass-balance error from the motion error
    ref = emission_rates(frames[1], source, float(true_en[0]), float(true_en[1]), gsd, cfg["emission"])
    if ref["status"] == "ok":
        row["emission_ime_true_velocity_kgph"] = ref["emission_ime_kgph"]
        row["emission_band_true_velocity_kgph"] = ref["emission_band_kgph"]
    if est["status"] == "ok":
        row["speed_mps"] = est["speed_mps"]
        row["speed_error_mps"] = est["speed_mps"] - true_speed
        row["bearing_error_deg"] = angle_difference_deg(est["toward_bearing_deg"], true_bearing)
        row["vector_error_mps"] = float(math.hypot(est["east_mps"] - true_en[0], est["north_mps"] - true_en[1]))
        em = est.get("emission", {})
        if em.get("status") == "ok":
            row["emission_ime_kgph"] = em["emission_ime_kgph"]
            row["emission_band_kgph"] = em["emission_band_kgph"]
    return row


def _stat(values):
    v = np.asarray(values, dtype=np.float64)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return None
    return {"n": int(v.size), "mean": float(v.mean()), "median": float(np.median(v)),
            "p90": float(np.percentile(v, 90))}


def summarize(rows: list) -> dict:
    """Aggregate metrics. Rates of abstention are reported next to accuracy, never hidden."""
    n = len(rows)
    ok = [r for r in rows if r["status"] == "ok"]

    def rel(key):
        return [(r[key] - r["emission_true_kgph"]) / r["emission_true_kgph"] for r in rows if np.isfinite(r[key])]

    out = {
        "samples": n,
        "velocity_reported": len(ok),
        "velocity_reported_fraction": len(ok) / n if n else None,
        "epe_valid_px": _stat([r["epe_valid_px"] for r in rows]),
        "epe_confident_px": _stat([r["epe_confident_px"] for r in rows]),
        "confident_coverage_of_valid": _stat([r["confident_in_valid_pixels"] / r["truth_valid_pixels"]
                                               for r in rows if r["truth_valid_pixels"] > 0]),
        "speed_abs_error_mps": _stat([abs(r["speed_error_mps"]) for r in ok]),
        "speed_bias_mps": _stat([r["speed_error_mps"] for r in ok]),
        "vector_error_mps": _stat([r["vector_error_mps"] for r in ok]),
        "bearing_error_deg": _stat([r["bearing_error_deg"] for r in ok]),
        "speed_relative_abs_error": _stat([abs(r["speed_error_mps"]) / r["true_speed_mps"] for r in ok]),
    }
    for key in ("emission_ime_kgph", "emission_band_kgph", "emission_ime_true_velocity_kgph", "emission_band_true_velocity_kgph"):
        e = rel(key)
        out[key] = {"reported": len(e), "relative_error": _stat(e), "relative_abs_error": _stat(np.abs(e))}
    return out


def stratified(rows: list) -> dict:
    """Same summary by noise level and by true displacement size."""
    groups = {}
    for r in rows:
        groups.setdefault(f"noise_{r['noise_sigma_ppm_m']:.0f}", []).append(r)
        d = r["true_displacement_px"]
        groups.setdefault("displacement_lt1px" if d < 1 else "displacement_1to4px" if d < 4 else "displacement_ge4px", []).append(r)
        q = r["emission_true_kgph"]
        groups.setdefault("emission_lt300" if q < 300 else "emission_300to1000" if q < 1000 else "emission_ge1000", []).append(r)
    return {k: summarize(v) for k, v in sorted(groups.items())}


def score_split(split: Split, cfg: dict, flow_fn: FlowFn, parallax_mode: str = "none", limit=None, progress=None):
    n = len(split) if limit is None else min(limit, len(split))
    rows = []
    for i in range(n):
        rows.append(score_sample(split, i, cfg, flow_fn, parallax_mode))
        if progress and (i + 1) % progress == 0:
            print(f"  {split.name}: {i + 1}/{n}", flush=True)
    return rows
