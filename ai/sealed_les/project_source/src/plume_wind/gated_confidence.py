"""Opt-in confidence adapter for zero-padded plume observations.

This is a project hypothesis, not a change to the frozen V3 algorithm. A value
called sigma here is an observed scale, not a probability or coverage guarantee.
Clean concentration may enter only fit_denoised_alpha, never inference helpers.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
from scipy import ndimage

from .confidence import forward_backward_error
from . import v3
from .geometry import flow_to_velocity

SCHEMA = "plume_wind_gated_confidence_alpha_v2"
CONFIG = {"version": 2, "smooth_px": 1.5, "smooth_mode": "nearest",
          "valid_gate_min": .5, "background_exclusion_px": 6,
          "background_exclusion_connectivity": 1, "minimum_background_pixels": 128,
          "sigma_definition": "1.4826*median(abs(x-median(x)))",
          "zero_noise_policy": "unavailable_no_signal_selection"}


def canonical_sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    allow_nan=False).encode()).hexdigest()


def source_sha():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def _sha(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _mad(values):
    a = np.asarray(values, dtype=np.float64)
    return float(1.4826 * np.median(np.abs(a - np.median(a))))


def _smooth(frame):
    return ndimage.gaussian_filter(np.asarray(frame, dtype=np.float64),
                                   CONFIG["smooth_px"], mode=CONFIG["smooth_mode"])


def _inputs(raw, gate):
    raw = np.asarray(raw)
    gate = np.asarray(gate, dtype=np.float64)
    if (raw.ndim != 3 or raw.shape[0] != 3 or gate.shape != raw.shape[1:]
            or not np.isfinite(raw).all() or not np.isfinite(gate).all()
            or (gate < 0).any() or (gate > 1).any()):
        raise ValueError("Complete finite triplet and common G in [0,1] required")
    return raw, gate


def background_statistics(raw_frame, gate):
    """Estimate scale BEFORE zero padding; never consult clean or metadata SNR."""
    frame = np.asarray(raw_frame)
    gate = np.asarray(gate, dtype=np.float64)
    if (frame.ndim != 2 or gate.shape != frame.shape or not np.isfinite(frame).all()
            or not np.isfinite(gate).all() or (gate < 0).any() or (gate > 1).any()):
        raise ValueError("Finite raw frame and common G in [0,1] required")
    excluded = ndimage.binary_dilation(gate > 0,
                                       iterations=CONFIG["background_exclusion_px"])
    selected = ~excluded
    candidate_pixels = int(selected.sum())
    fallback = candidate_pixels < CONFIG["minimum_background_pixels"]
    if fallback:
        selected = np.ones(frame.shape, dtype=bool)
    values = _smooth(frame)[selected]
    median, sigma = float(np.median(values)), _mad(values)
    available = bool(np.isfinite(sigma) and sigma > 0)
    return {"median": median, "sigma": sigma if available else None,
            "available": available, "reason": None if available else "zero_observed_scale",
            "method": "raw_whole_frame_fallback" if fallback else "raw_outside_G_dilated6",
            "candidate_background_pixels": candidate_pixels,
            "used_pixels": int(selected.sum()), "fallback": fallback}


def _validate_evidence(evidence):
    if not isinstance(evidence, dict) or set(evidence) != {"model", "gate", "calibration_inputs"}:
        raise ValueError("Bind exact model, G profile, and actual calibration input files")
    for name in ("model", "gate"):
        if not isinstance(evidence[name], dict) or not _sha(evidence[name].get("sha256")):
            raise ValueError("Missing frozen " + name + " SHA")
    files = evidence["calibration_inputs"]
    if not isinstance(files, dict) or not files:
        raise ValueError("Actual calibration file hashes required")
    for name, record in files.items():
        if not isinstance(name, str) or not isinstance(record, dict) or not _sha(record.get("sha256")):
            raise ValueError("Invalid calibration input record")


def validate_alpha(receipt, calibration_fingerprint, *, gate_enabled):
    """Validate portable receipt identity; the caller verifies bound file bytes."""
    if not _sha(calibration_fingerprint) or not isinstance(receipt, dict) or type(gate_enabled) is not bool:
        raise ValueError("Explicit registered CAL fingerprint and complete alpha receipt required")
    payload = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    if (receipt.get("schema") != SCHEMA or receipt.get("status") != "fitted"
            or receipt.get("receipt_sha256") != canonical_sha(payload)
            or receipt.get("source_sha256") != source_sha() or receipt.get("config") != CONFIG
            or receipt.get("calibration_fingerprint") != calibration_fingerprint
            or receipt.get("gate_enabled") is not gate_enabled
            or receipt.get("samples") != 300 or receipt.get("frames_total") != 900):
        raise ValueError("Alpha receipt/source/config/CAL binding mismatch")
    _validate_evidence(receipt.get("evidence"))
    entries = receipt.get("frame_records", [])
    if len(entries) != 900 or [(x.get("case_index"), x.get("frame_index")) for x in entries] != [
            (i, t) for i in range(300) for t in range(3)]:
        raise ValueError("Alpha receipt must account for all ordered CAL frames")
    ratios = [x["ratio"] for x in entries if x.get("ratio") is not None]
    if (not ratios or receipt.get("ratios_used") != len(ratios)
            or not all(np.isfinite(r) and r >= 0 for r in ratios)
            or not np.isfinite(receipt.get("alpha", np.nan)) or receipt["alpha"] <= 0
            or receipt["alpha"] != float(np.median(ratios))):
        raise ValueError("Invalid alpha or changed ratio accounting")
    return float(receipt["alpha"])


def signal_context(raw_triplet, flow_frames, gate, *, mode, alpha_receipt=None,
                   calibration_fingerprint=None, gate_enabled=None):
    """Normalize observed flow inputs without changing any model input array.

    raw/rawG distinguish ungated/once-gated RAW. denoised expects its completed
    DN outputs and explicit matched gate_enabled. No clean/Q/wind/SNR argument.
    """
    raw, gate = _inputs(raw_triplet, gate)
    frames = np.asarray(flow_frames)
    if frames.shape != raw.shape or not np.isfinite(frames).all():
        raise ValueError("Complete finite actual flow-input triplet required")
    if mode in ("raw", "rawG"):
        expected_gate = mode == "rawG"
        if gate_enabled is not None and gate_enabled is not expected_gate:
            raise ValueError("RAW confidence centre must match the actual gate branch")
        gate_enabled = expected_gate
        if alpha_receipt is not None:
            raise ValueError("RAW gating does not use fitted denoiser attenuation")
        alpha = 1.
    elif mode == "denoised":
        alpha = validate_alpha(alpha_receipt, calibration_fingerprint, gate_enabled=gate_enabled)
    else:
        raise ValueError("Declare raw, rawG or denoised confidence path explicitly")
    valid = gate >= CONFIG["valid_gate_min"]
    smooth_gate = _smooth(gate)
    z = np.full(raw.shape, np.nan, dtype=np.float64)
    backgrounds = []
    for t in range(3):
        bg = background_statistics(raw[t], gate)
        if bg["available"]:
            centre = bg["median"] * smooth_gate if mode == "rawG" else bg["median"] if mode == "raw" else 0.
            z[t] = (_smooth(frames[t]) - centre) / (alpha * bg["sigma"])
        backgrounds.append(bg)
    return {"z": z, "valid": valid, "backgrounds": backgrounds, "mode": mode,
            "alpha": alpha, "gate_enabled": gate_enabled, "config": dict(CONFIG), "source_sha256": source_sha(),
            "alpha_receipt_sha256": None if alpha_receipt is None else alpha_receipt["receipt_sha256"]}


def selection_mask(context, pair, fw, bw, texture, level="strict", *, global_fallback=False):
    """Same FB/texture tests as frozen V3, restricted to declared valid area."""
    if pair not in (0, 1):
        raise ValueError("Only the two chronological observation pairs exist")
    z = context["z"][pair]
    valid = np.asarray(context["valid"], dtype=bool) & np.isfinite(z)
    fw, bw = np.asarray(fw), np.asarray(bw)
    if fw.shape != (2, *z.shape) or bw.shape != fw.shape:
        raise ValueError("Actual forward/backward fields must match model inputs")
    k, use_fb, fb_abs, fb_rel, minimum = v3.LEVELS[level]
    mask = valid & (z > k)
    if use_fb:
        mask &= forward_backward_error(fw, bw) < fb_abs + fb_rel * np.hypot(fw[0], fw[1])
        if texture is not None:
            texture = np.asarray(texture)
            if texture.shape != z.shape:
                raise ValueError("Actual texture shape mismatch")
            mask &= texture > .05
    if global_fallback and level == "always" and mask.sum() < minimum and valid.any():
        # New valid domain is explicit; retain original 98th-percentile rule.
        mask = valid & (z >= np.quantile(z[valid], .98))
    return mask


def reliable_mask(context, pair, fw, bw, texture, level="strict"):
    return selection_mask(context, pair, fw, bw, texture, level)


def pair_flow_vector(context, pair, fw, bw, texture, level="strict", agg="wmedian"):
    """Return (u_px,v_px,n) or None using unchanged median/wmedian formulas."""
    if agg not in v3.AGGREGATORS:
        raise ValueError("Original median/wmedian aggregators only")
    mask = selection_mask(context, pair, fw, bw, texture, level, global_fallback=True)
    n = int(mask.sum())
    if n < v3.LEVELS[level][4]:
        return None
    u, v = np.asarray(fw)[0][mask].astype(np.float64), np.asarray(fw)[1][mask].astype(np.float64)
    if agg == "median":
        return float(np.median(u)), float(np.median(v)), n
    weights = np.clip(context["z"][pair][mask], 1e-6, None)
    return v3._weighted_median(u, weights), v3._weighted_median(v, weights), n


def velocity_variants(context, fields, times_s, gsd_m):
    """Reaggregate captured actual fields once, without any model invocation."""
    if (len(times_s) != 3 or not np.isfinite(times_s).all()
            or not all(times_s[i + 1] > times_s[i] for i in range(2))
            or not np.isfinite(gsd_m) or gsd_m <= 0
            or np.shape(fields.get("frames")) != np.shape(context["z"])):
        raise ValueError("Captured triplet and known chronological geometry required")
    values = {}
    for agg in v3.AGGREGATORS:
        for level in v3.LEVELS:
            vectors, counts = [], []
            for pair in range(2):
                vector = pair_flow_vector(context, pair, fields[f"forward_{pair}"],
                                          fields[f"backward_{pair}"], fields.get(f"texture_forward_{pair}"), level, agg)
                if vector is not None:
                    vectors.append(flow_to_velocity(vector[0], vector[1], gsd_m,
                                                    times_s[pair + 1] - times_s[pair]))
                    counts.append(vector[2])
            values[f"{agg}|{level}"] = (None if not vectors else [
                float(np.sum(np.asarray(counts, dtype=np.float64) * np.asarray(vectors)[:, axis]) / np.sum(counts))
                for axis in (0, 1)])
    return values


def fit_denoised_alpha(calibration_cases, *, calibration_fingerprint, evidence, gate_enabled):
    """CAL-only scale fit. Exactly 300 ordered cases and all 900 frames count.

    Each iterator entry has index/raw/denoised/clean/gate. Values are already
    generated fixed observations and fixed completed DN outputs; no model is
    trained or selected here. Returns a receipt; never writes or replaces files.
    """
    if not _sha(calibration_fingerprint) or type(gate_enabled) is not bool:
        raise ValueError("Actual registered CAL_RB fingerprint required")
    _validate_evidence(evidence)
    entries = []
    count = 0
    for count, case in enumerate(calibration_cases, 1):
        if count > 300 or case.get("index") != count - 1:
            raise ValueError("Exactly ordered full CAL_RB300 required")
        raw, gate = _inputs(case["raw"], case["gate"])
        denoised, clean = np.asarray(case["denoised"]), np.asarray(case["clean"])
        if denoised.shape != raw.shape or clean.shape != raw.shape or not np.isfinite(denoised).all() or not np.isfinite(clean).all():
            raise ValueError("Actual finite fixed DN and full clean CAL triplets required")
        valid = gate >= CONFIG["valid_gate_min"]
        for t in range(3):
            bg = background_statistics(raw[t], gate)
            target = clean[t] * gate if gate_enabled else clean[t]
            residual_sigma = _mad(_smooth(denoised[t] - target)[valid]) if valid.any() else None
            reason = "no_valid_G_pixels" if not valid.any() else bg["reason"]
            ratio = residual_sigma / bg["sigma"] if reason is None else None
            entries.append({"case_index": count - 1, "frame_index": t, "background": bg,
                            "residual_sigma": residual_sigma, "ratio": ratio, "unavailable_reason": reason})
    if count != 300:
        raise ValueError("Partial calibration is forbidden")
    ratios = [x["ratio"] for x in entries if x["ratio"] is not None]
    alpha = float(np.median(ratios)) if ratios else None
    if alpha is None or not np.isfinite(alpha) or alpha <= 0:
        raise ValueError("No positive finite denoised attenuation scale; do not invent a floor")
    receipt = {"schema": SCHEMA, "status": "fitted", "scope": "CAL-only project confidence scale; no probability guarantee",
               "config": dict(CONFIG), "source_sha256": source_sha(), "calibration_fingerprint": calibration_fingerprint,
               "samples": 300, "frames_total": 900, "ratios_used": len(ratios), "ratios_unavailable": 900 - len(ratios),
               "gate_enabled": gate_enabled,
               "alpha": alpha, "evidence": evidence, "frame_records": entries,
               "fit_definition": "median_frame MAD(smoothed(DN-target) on G>=0.5)/raw_background_smoothed_sigma; target=C*G if gate_enabled else C"}
    receipt["receipt_sha256"] = canonical_sha(receipt)
    validate_alpha(receipt, calibration_fingerprint, gate_enabled=gate_enabled)
    return receipt
