"""Whole-population emission grid, with frozen inputs and versioned cal300 correction."""
from __future__ import annotations

import os
for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_name] = "1"

import argparse
import csv
import inspect
import json
import math
import sys
import tempfile
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from plume_wind.data import load_config, sha256_file
from plume_wind.v2 import SeqSplit
from plume_wind import v3 as physics
from plume_wind.v3 import (EMISSION_FILTERS, ESTIMATORS, apply_filter, attach_to_source, calibration_factor,
                           sequence_emissions_both, subset_masks, success_record, threshold_mask, truth_mask)
from v3_velocity import (COUNTS, append_test_ledger, assert_weights_unchanged, atomic_json, classical_filter_code,
                         digest_json, file_lock, input_binding, noise_scope, noise_suffix, now,
                         require_fixed_data_dir, require_registered_profile, safe_tag, validate_table, verify_fixed)

CAL_SCHEMA = "plume_wind_v3_calibration_v1"
RESULT_SCHEMA = "plume_wind_v3_grid_v1"
GSD_CAL_SCHEMA = "plume_wind_v3_gsd_scalar_v1"
G = {}
SEGF_INPUT_SOURCE = "emission_filtered_repeat_single_v1"


def _named(spec):
    kind, rest = spec.split(":", 1)
    name, path = rest.split("=", 1)
    safe_tag(name)
    if not path:
        raise ValueError("empty checkpoint path")
    return f"{kind}:{name}", path


def _init(tmp, meta, ecfg, filters, masks, regressors, noisy_path, loader_provider=None):
    G.update(tmp=tmp, meta=meta, ecfg=ecfg, filters=filters, masks=masks, regressors=regressors,
             noisy_path=noisy_path, cache={}, models={}, loader_provider=loader_provider)


def _load(name):
    if name not in G["cache"]:
        G["cache"][name] = np.load(Path(G["tmp"]) / f"{name}.npy", mmap_mode="r")
    return G["cache"][name]


def _work(task):
    tag, variant, vel = task
    meta, ecfg, n = G["meta"], G["ecfg"], len(G["meta"])
    out = {}
    for fi, fname in enumerate(G["filters"]):
        frames = _load(f"frames_{fi}")
        for mi, mname in enumerate(G["masks"]):
            masks = _load(f"mask_{fi}_{mi}")
            columns = [{key: np.full(n, math.nan) for key in ESTIMATORS} for _ in range(2)]
            for i in range(n):
                if vel[i] is None:
                    continue
                item = meta[i]
                pair = sequence_emissions_both(frames[i], masks[i], (item["source_row"], item["source_col"]),
                                               vel[i][0], vel[i][1], item["gsd_m"], ecfg)
                for fb in (0, 1):
                    for estimator in ESTIMATORS:
                        columns[fb][estimator][i] = pair[fb][estimator]
            for fb in (0, 1):
                for estimator in ESTIMATORS:
                    out[f"{fname}|{mname}|fb{fb}|{estimator}"] = columns[fb][estimator].tolist()
    if G["regressors"]:
        import torch
        from plume_wind.nets import apply_regress, load_aux
        torch.set_num_threads(1)
        noisy = np.load(G["noisy_path"], mmap_mode="r")
        for name, path, expected_sha in G["regressors"]:
            if path not in G["models"]:
                provider = G.get("loader_provider")
                if provider is None:
                    model, ck = load_aux(path, "cpu")
                else:
                    supplied = provider(path, "cpu")
                    if not isinstance(supplied, tuple) or len(supplied) != 3:
                        raise ValueError("explicit auxiliary provider must return model, checkpoint, record")
                    model, ck, _ = supplied
                    if ck.get("_protocol_verified") is not True:
                        raise ValueError("auxiliary provider returned an unverified production protocol")
                if ck["task"] != "regress" or ck.get("_checkpoint_sha256") != expected_sha:
                    raise ValueError("regressor checkpoint/proof differs")
                G["models"][path] = model
            column = np.full(n, math.nan)
            for i in range(n):
                if vel[i] is not None:
                    item = meta[i]
                    column[i] = apply_regress(G["models"][path], np.asarray(noisy[i]),
                                              (item["source_row"], item["source_col"]),
                                              vel[i][0], vel[i][1], item["gsd_m"])
            out[f"none|-|fb0|{name}"] = column.tolist()
    return tag, variant, out


def _empty_calibration(eval_fingerprint):
    return {"schema": CAL_SCHEMA, "version": 0, "eval_fingerprint": eval_fingerprint, "scopes": {}}


def load_calibration(path, eval_fingerprint):
    if not Path(path).exists():
        return _empty_calibration(eval_fingerprint)
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    if document.get("schema") != CAL_SCHEMA or document.get("eval_fingerprint") != eval_fingerprint:
        raise ValueError("calibration is unbound or uses different fixed inputs")
    if not isinstance(document.get("scopes"), dict):
        raise ValueError("invalid calibration scopes")
    return document


def calibrated_entry(document, key, scale, method_sha, required=False):
    entry = document.get("scopes", {}).get(noise_scope(scale), {}).get(key)
    if entry is None:
        if required:
            raise ValueError(f"missing cal300 coefficient for exact combination {key}")
        return None
    if (entry.get("fit_split") != "cal300" or entry.get("method_binding_sha256") != method_sha
            or not math.isfinite(float(entry.get("factor", math.nan))) or float(entry["factor"]) <= 0):
        raise ValueError(f"stale/mismatched calibration coefficient for {key}; fit cal300 with the same profile")
    return entry


def merge_calibration(path, scale, additions, binding):
    if binding["split"] != "cal300" or binding["samples"] != COUNTS["cal300"]:
        raise ValueError("only the entire cal300 population can fit coefficients")
    path = Path(path)
    with file_lock(str(path) + ".lock"):
        document = load_calibration(path, binding["eval_fingerprint"])
        prior = json.loads(json.dumps(document))
        target = document["scopes"].setdefault(noise_scope(scale), {})
        changed = False
        for key, entry in additions.items():
            if (entry.get("fit_split") != "cal300" or entry.get("cal300_order_sha256") != binding["sample_order_sha256"]
                    or not math.isfinite(float(entry.get("factor", math.nan))) or float(entry["factor"]) <= 0):
                raise ValueError("calibration entry is not a finite full-cal300 fit")
            identity = {k: v for k, v in entry.items() if k != "updated_utc"}
            old = target.get(key)
            if old is None or {k: v for k, v in old.items() if k != "updated_utc"} != identity:
                target[key] = entry
                changed = True
        if changed:
            if path.exists():
                history = path.parent / "calibration_history" / f"version_{prior['version']:06d}_{sha256_file(path)}.json"
                if history.exists() and json.loads(history.read_text(encoding="utf-8")) != prior:
                    raise ValueError("calibration history hash collision")
                if not history.exists():
                    atomic_json(history, prior)
            document["version"] += 1
            document["updated_utc"] = now()
            atomic_json(path, document)
        return document


def gsd_group_spec(config, config_sha256):
    """Five predefined observable sensor groups, taken from frozen v2 config."""
    groups = config["sampling"]["gsd_m"]
    if (len(groups) != 5 or any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in groups)
            or sorted(groups) != groups or len(set(groups)) != 5):
        raise ValueError("GSD correction requires five sorted unique positive frozen sensor groups")
    return {"schema": GSD_CAL_SCHEMA, "groups_m": list(groups), "minimum_positive_calibration_cases": 20,
            "group_match": "exact_numeric_gsd", "unknown_or_under20": "global_factor",
            "global_under20": "identity", "observable": "gsd_m", "config_sha256": config_sha256}


def _gsd_membership(meta, value):
    return np.asarray([item.get("gsd_m") == value for item in meta], dtype=bool)


def fit_gsd_calibration(estimates, truth, meta, binding, signature, spec):
    """Fit only the entire fixed cal300; never condition on true SNR."""
    estimates, truth = np.asarray(estimates, dtype=np.float64), np.asarray(truth, dtype=np.float64)
    if (binding.get("split") != "cal300" or binding.get("samples") != 300 or len(meta) != 300
            or estimates.shape != (300,) or truth.shape != (300,)):
        raise ValueError("GSD correction fits only full cal300 with all300 ordered cases")
    if digest_json(meta) != binding.get("sample_order_sha256"):
        raise ValueError("GSD fitting metadata differs from the bound full cal300 order")
    if not np.isfinite(truth).all() or (truth <= 0).any():
        raise ValueError("GSD correction needs positive finite cal300 reference emissions")
    positive = np.isfinite(estimates) & (estimates > 0)
    global_factor = calibration_factor(estimates, truth)
    groups, known = [], np.zeros(300, dtype=bool)
    for value in spec["groups_m"]:
        member = _gsd_membership(meta, value)
        known |= member
        valid = member & positive
        count = int(valid.sum())
        groups.append({"gsd_m": value, "samples": int(member.sum()), "positive_cases": count,
                       "factor": calibration_factor(estimates[valid], truth[valid]) if count >= 20 else global_factor,
                       "used_global_fallback": count < 20})
    return {"schema": GSD_CAL_SCHEMA, "fit_split": "cal300", "input_binding": binding,
            "cal300_order_sha256": binding["sample_order_sha256"], "method_binding_sha256": signature,
            "spec": spec, "samples": 300, "positive_cases": int(positive.sum()), "global_factor": global_factor,
            "groups": groups, "unknown_group_samples": int((~known).sum()),
            "unknown_group_positive_cases": int((positive & ~known).sum()), "updated_utc": now()}


def validate_gsd_entry(entry, signature, spec):
    binding = entry.get("input_binding", {})
    if (entry.get("schema") != GSD_CAL_SCHEMA or entry.get("fit_split") != "cal300" or entry.get("samples") != 300
            or binding.get("split") != "cal300" or binding.get("samples") != 300
            or entry.get("cal300_order_sha256") != binding.get("sample_order_sha256")
            or entry.get("method_binding_sha256") != signature or entry.get("spec") != spec):
        raise ValueError("stale/mismatched or partial GSD cal300 correction")
    count, global_factor = entry.get("positive_cases"), entry.get("global_factor")
    if (type(count) is not int or not 0 <= count <= 300 or type(global_factor) not in (int, float)
            or not math.isfinite(global_factor) or global_factor <= 0 or (count < 20 and global_factor != 1.0)):
        raise ValueError("invalid GSD global fallback/count")
    groups = entry.get("groups", [])
    if [row.get("gsd_m") for row in groups] != spec["groups_m"]:
        raise ValueError("GSD factor groups differ from frozen configuration")
    for row in groups:
        total, valid, factor = row.get("samples"), row.get("positive_cases"), row.get("factor")
        if (type(total) is not int or type(valid) is not int or not 0 <= valid <= total <= 300
                or type(factor) not in (int, float) or not math.isfinite(factor) or factor <= 0
                or row.get("used_global_fallback") is not (valid < 20)
                or (valid < 20 and factor != global_factor)):
            raise ValueError("invalid GSD group factor/count/fallback")
    unknown, unknown_positive = entry.get("unknown_group_samples"), entry.get("unknown_group_positive_cases")
    if (type(unknown) is not int or type(unknown_positive) is not int or not 0 <= unknown_positive <= unknown <= 300
            or sum(row["samples"] for row in groups) + unknown != 300
            or sum(row["positive_cases"] for row in groups) + unknown_positive != count):
        raise ValueError("GSD bank does not account for the entire cal300 population")
    return entry


def gsd_calibration_runtime():
    return digest_json({fn.__name__: inspect.getsource(fn) for fn in
                        (gsd_group_spec, _gsd_membership, calibration_factor, fit_gsd_calibration,
                         validate_gsd_entry, apply_gsd_calibration)})


def gsd_method_binding(raw_signature, spec, runtime):
    return digest_json({"raw_method_binding_sha256": raw_signature, "correction": GSD_CAL_SCHEMA,
                        "spec": spec, "correction_runtime_sha256": runtime})


def gsd_calibrated_entry(document, key, scale, signature, spec, required=False):
    entry = document.get("gsd_scopes", {}).get(noise_scope(scale), {}).get(key)
    if entry is None:
        if required:
            raise ValueError(f"missing GSD cal300 coefficient bank for exact combination {key}")
        return None
    validate_gsd_entry(entry, signature, spec)
    bank_version = entry.get("bank_version")
    if type(bank_version) is not int or not 0 < bank_version <= document.get("gsd_version", 0):
        raise ValueError("GSD entry lacks a committed factor-bank version")
    if entry["input_binding"].get("eval_fingerprint") != document["eval_fingerprint"]:
        raise ValueError("GSD calibration uses different fixed evaluation inputs")
    return entry


def apply_gsd_calibration(estimates, meta, entry):
    estimates = np.asarray(estimates, dtype=np.float64)
    if estimates.shape != (len(meta),):
        raise ValueError("GSD correction must preserve the complete ordered population")
    factors = np.full(len(meta), entry["global_factor"], dtype=np.float64)
    for row in entry["groups"]:
        factors[_gsd_membership(meta, row["gsd_m"])] = row["factor"]
    # NaN/missing estimates remain missing; no subset is removed for scoring.
    return estimates * factors


def merge_gsd_calibration(path, scale, additions, binding):
    if binding.get("split") != "cal300" or binding.get("samples") != 300:
        raise ValueError("only full cal300 can fit a GSD factor bank")
    path = Path(path)
    with file_lock(str(path) + ".lock"):
        document = load_calibration(path, binding["eval_fingerprint"])
        prior = json.loads(json.dumps(document))
        target = document.setdefault("gsd_scopes", {}).setdefault(noise_scope(scale), {})
        next_version = document.get("gsd_version", 0) + 1
        changed = False
        for key, entry in additions.items():
            validate_gsd_entry(entry, entry["method_binding_sha256"], entry["spec"])
            if entry["input_binding"] != binding:
                raise ValueError("GSD entry differs from its full ordered cal300 input binding")
            old = target.get(key)
            identity = {k: v for k, v in entry.items() if k not in ("updated_utc", "bank_version")}
            if old is None or {k: v for k, v in old.items() if k not in ("updated_utc", "bank_version")} != identity:
                target[key], changed = {**entry, "bank_version": next_version}, True
        if changed:
            if path.exists():
                history = path.parent / "calibration_history" / f"version_{prior['version']:06d}_{sha256_file(path)}.json"
                if history.exists() and json.loads(history.read_text(encoding="utf-8")) != prior:
                    raise ValueError("GSD calibration history hash collision")
                if not history.exists():
                    atomic_json(history, prior)
            document["version"] += 1
            document["gsd_version"] = next_version
            document["updated_utc"] = now()
            atomic_json(path, document)
        return document


def correction_kind(key):
    if key.endswith("_gcal"):
        return "gsd"
    return "global" if key.endswith("_cal") else None


def uncalibrated_key(key):
    kind = correction_kind(key)
    return key[:-5] if kind == "gsd" else key[:-4] if kind == "global" else key


def parse_only(value, estimators=ESTIMATORS):
    if value is None:
        return None
    parts = value.split("|")
    if len(parts) != 7 or any(not part for part in parts) or parts[5] not in ("fb0", "fb1"):
        raise ValueError("--only must be one exact seven-field combination key")
    estimator = uncalibrated_key(parts[6])
    if estimator not in estimators and not estimator.startswith("learned:"):
        raise ValueError("unknown --only estimator")
    if estimator.startswith("learned:") and parts[3:6] != ["none", "-", "fb0"]:
        raise ValueError("regressor keys use none|-|fb0")
    if parts[0] == "oracle" and parts[1:3] != ["truth", "truth"]:
        raise ValueError("oracle velocity uses truth|truth")
    return parts


def require_exact_dump(dumps, only, n):
    if only is not None and (set(dumps) != {only} or np.asarray(dumps[only]).shape != (n,)):
        raise ValueError("requested exact combination produced no result, multiple results, or incomplete population")


def _definitions(specs, category):
    definitions = {}
    for spec in specs:
        if ":" in spec:
            name, path = _named(spec)
            expected_kinds = ("seg", "segf") if category == "mask" else ("learned",)
            if name.split(":", 1)[0] not in expected_kinds:
                raise ValueError(f"invalid {category} checkpoint kind")
        else:
            name = spec
            allowed = ("thresh", "oracle") if category == "mask" else EMISSION_FILTERS
            if name not in allowed:
                raise ValueError(f"unknown {category} {name}")
        if name in definitions:
            raise ValueError(f"duplicate {category} alias {name}")
        definitions[name] = spec
    return definitions


def filtered_seg_masks(model, filtered_frames, device="cpu"):
    """Infer from the current emission-filter output, never original/clean data.

    A temporal-mean filter has one observed frame. Repeat that one frame three
    times before the unchanged apply_seg API, then retain its first mask.
    Two/three-frame filtered sequences use apply_seg's existing frame handling.
    """
    frames = np.asarray(filtered_frames, dtype=np.float32)
    if frames.ndim != 3 or frames.shape[0] not in (1, 2, 3) or min(frames.shape[-2:]) < 1:
        raise ValueError("segf expects one, two or three filtered H x W frames")
    from plume_wind.nets import apply_seg
    observed = np.repeat(frames, 3, axis=0) if frames.shape[0] == 1 else frames
    masks = np.asarray(apply_seg(model, observed, device))
    if masks.shape != observed.shape or masks.dtype != np.bool_:
        raise ValueError("segf requires matching boolean masks from the unchanged apply_seg API")
    return masks[:len(frames)]


def filtered_seg_auxiliary(record):
    """Add semantics only to new segf aliases; keep original seg proofs intact."""
    return {**record, "input_source": SEGF_INPUT_SOURCE,
            "input_preprocessing_sha256": digest_json({"filtered_seg_masks": inspect.getsource(filtered_seg_masks)})}


def _load_aux(path, task, device, weights):
    import torch
    torch.set_num_threads(1)
    from plume_wind.nets import load_aux
    path = str(Path(path).resolve())
    expected = sha256_file(path)
    model, checkpoint = load_aux(path, device)
    if checkpoint["task"] != task or checkpoint.get("_checkpoint_sha256") != expected:
        raise ValueError(f"wrong/incomplete {task} model")
    weights[path] = expected
    from plume_wind import nets
    apply = {"seg": nets.apply_seg, "denoise": nets.apply_denoise, "regress": nets.apply_regress}[task]
    runtime = digest_json({"class": inspect.getsource(type(model)), "apply": inspect.getsource(apply),
                           "block": inspect.getsource(nets._block), "scale": inspect.getsource(nets.frame_scale),
                           "triplet": inspect.getsource(nets._triplet), "padding": inspect.getsource(nets._padded),
                           "regress_inputs": inspect.getsource(nets.regress_inputs) if task == "regress" else None,
                           "mass_constant": physics.PPM_M_TO_KG_M2})
    return model, {"sha256": expected, "completion_sha256": checkpoint["_completion_sha256"], "runtime_sha256": runtime}


def emission_runtime():
    return digest_json({function.__name__: inspect.getsource(function) for function in
                        (physics.frame_emissions, sequence_emissions_both, threshold_mask, attach_to_source, truth_mask)})


def combination_binding(key, table_info, ecfg, runtime, auxiliary, scale):
    parts = key.split("|")
    variant = "|".join(parts[1:3])
    relevant = {name: auxiliary[name] for name in (parts[3], parts[4], parts[6]) if name in auxiliary}
    payload = {"key": key, "velocity_profile_sha256": table_info["profile_sha256"],
               "variant_rule": table_info["profile"]["variant_rules"][variant], "noise_scale": scale,
               "auxiliary": relevant}
    if not parts[6].startswith("learned:"):
        payload.update(emission_config=ecfg, emission_runtime_sha256=runtime,
                       mass_constant=physics.PPM_M_TO_KG_M2,
                       filter_code=None if parts[3].startswith("learned:") else classical_filter_code(parts[3]))
    return digest_json(payload)


def oracle_velocity(meta):
    return [np.mean(np.array(item["plume_velocity_east_north_mps"]), axis=0).tolist() for item in meta]


def _write_csv(path, meta, truth, estimates):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix=".samples.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["index", "gsd_m", "snr", "emission_true_kgph", "emission_estimate_kgph", "relative_error"])
            for i, item in enumerate(meta):
                writer.writerow([i, item["gsd_m"], item["snr"], truth[i], estimates[i], (estimates[i] - truth[i]) / truth[i]])
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=list(COUNTS), default="val600")
    ap.add_argument("--tags", help="required explicit comma-separated completed velocity tags; oracle is an upper bound")
    ap.add_argument("--emis-filters", default=",".join(EMISSION_FILTERS))
    ap.add_argument("--masks", default="thresh,oracle",
                    help="thresh, oracle, seg:alias=checkpoint (original noisy), or segf:alias=checkpoint (current emission filter)")
    ap.add_argument("--regressors", default="")
    ap.add_argument("--noise-scale", type=float, default=1.0)
    ap.add_argument("--write-calibration", action="store_true")
    ap.add_argument("--gsd-calibration", action="store_true",
                    help="opt in to a separate _gcal correction fitted only on full cal300 by fixed observable GSD groups")
    ap.add_argument("--only")
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--output-dir", help="fresh result wave directory under outputs/v3/results")
    ap.add_argument("--config", default=str(ROOT / "configs" / "v2.json"))
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "v2"))
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, help="rejected: full fixed populations only")
    ap.add_argument("--device", default="cpu", help="learned preprocessing only; keep cpu when GPUs are occupied")
    args = ap.parse_args()
    only = parse_only(args.only)
    gsd_requested = args.gsd_calibration or bool(only and correction_kind(args.only) == "gsd")
    if args.limit is not None or args.workers < 1:
        raise SystemExit("fixed evaluation requires full N and positive workers")
    if args.split == "test" and not (args.final and only):
        raise SystemExit("TEST requires --final and one exact --only key")
    if args.final and (args.split != "test" or args.noise_scale != 1.0 or not only):
        raise SystemExit("final requires test, original noise, and exactly one key")
    if args.final and (only[0] == "oracle" or only[4] == "oracle"):
        raise SystemExit("oracle information cannot be a final method")
    if args.write_calibration and (args.split != "cal300" or (only and correction_kind(args.only) is not None)):
        raise SystemExit("fit uncalibrated methods on full cal300 only")
    tags = args.tags.split(",") if args.tags else ([only[0]] if only else [])
    if not tags or len(tags) != len(set(tags)) or (only and tags != [only[0]]):
        raise SystemExit("give unique explicit --tags, matching --only when present")
    for tag in tags:
        if tag != "oracle":
            safe_tag(tag)
    require_fixed_data_dir(args.data_dir)
    verification = verify_fixed()
    split = SeqSplit(args.data_dir, args.split)
    binding = input_binding(args.split, split.meta, verification)
    n, meta = len(split), split.meta
    clean = split.clean.astype(np.float32)
    noisy = split.noisy.astype(np.float32)
    if args.noise_scale != 1.0:
        noisy = clean + args.noise_scale * (noisy - clean)
    noise_suffix(args.noise_scale)
    truth = np.array([item["emission_mean_kgph"] for item in meta])
    subsets = subset_masks(meta)
    cfg = load_config(args.config)
    ecfg, runtime = cfg["emission"], emission_runtime()
    gsd_spec, gsd_runtime = None, None
    if gsd_requested:
        frozen_config = ROOT / "configs/v2.json"
        expected_config = verification["fixed_files"]["configs/v2.json"]["sha256"]
        if sha256_file(frozen_config) != expected_config:
            raise ValueError("GSD groups must come from the frozen canonical v2 configuration")
        gsd_spec = gsd_group_spec(load_config(frozen_config), expected_config)
        gsd_runtime = gsd_calibration_runtime()
    filters = _definitions(args.emis_filters.split(","), "filter")
    masks = _definitions(args.masks.split(","), "mask")
    regressors = {}
    for spec in filter(None, args.regressors.split(",")):
        name, path = spec.split("=", 1)
        name = "learned:" + safe_tag(name)
        if name in regressors:
            raise ValueError("duplicate regressor alias")
        regressors[name] = path
    if only:
        if uncalibrated_key(only[6]).startswith("learned:"):
            requested = uncalibrated_key(only[6])
            if requested not in regressors:
                raise ValueError("--only regressor needs --regressors name=checkpoint")
            regressors = {requested: regressors[requested]}
            filters, masks = {}, {}
        else:
            if only[3] not in filters or only[4] not in masks:
                raise ValueError("--only filter/mask needs its exact registered definition")
            filters, masks, regressors = {only[3]: filters[only[3]]}, {only[4]: masks[only[4]]}, {}
    directory = ROOT / "outputs" / "v3" / "velocity" / (args.split + noise_suffix(args.noise_scale))
    tasks, table_info, table_hashes = [], {}, {}
    for tag in tags:
        if tag == "oracle":
            profile = {"method": "oracle", "rule": inspect.getsource(oracle_velocity),
                       "variant_rules": {"truth|truth": {"rule": "stored true pair velocities, arithmetic mean"}}}
            table_info[tag] = {"tag": tag, "profile": profile, "profile_sha256": digest_json(profile), "upper_bound": True}
            tasks.append((tag, "truth|truth", oracle_velocity(meta)))
        else:
            path = directory / f"{tag}.json"
            table_hashes[str(path)] = sha256_file(path)
            table = validate_table(json.loads(path.read_text(encoding="utf-8")), binding, tag, args.noise_scale)
            require_registered_profile(table)
            table_info[tag] = {key: value for key, value in table.items() if key != "variants"}
            wanted = "|".join(only[1:3]) if only else None
            if wanted and wanted not in table["variants"]:
                raise ValueError("requested velocity variant does not exist")
            tasks += [(tag, variant, column) for variant, column in table["variants"].items()
                      if wanted is None or wanted == variant]
    if not tasks:
        raise ValueError("no exact complete velocity tasks")
    if only and (len(tasks) != 1 or tasks[0][1] != "|".join(only[1:3])):
        raise ValueError("requested velocity variant does not exist")
    calibration_path = ROOT / "outputs" / "v3" / "calibration.json"
    calibration = load_calibration(calibration_path, binding["eval_fingerprint"])
    raw_only = uncalibrated_key(args.only) if only else None
    if only and correction_kind(args.only) == "global":
        if raw_only not in calibration.get("scopes", {}).get(noise_scope(args.noise_scale), {}):
            raise ValueError("selected calibrated combination has no coefficient")
    if only and correction_kind(args.only) == "gsd":
        if raw_only not in calibration.get("gsd_scopes", {}).get(noise_scope(args.noise_scale), {}):
            raise ValueError("selected GSD-calibrated combination has no coefficient bank")
    output_base = ROOT / "outputs" / "v3" / "results"
    default = output_base / (args.split + noise_suffix(args.noise_scale))
    if only:
        default = default / ("final" if args.final else "single") / __import__("hashlib").sha256(args.only.encode()).hexdigest()
    out = Path(args.output_dir).resolve() if args.output_dir else default.resolve()
    if not out.is_relative_to(output_base.resolve()):
        raise ValueError("--output-dir must be under this project's outputs/v3/results")
    with file_lock(out / ".grid.lock", nonblocking=True):
        if any(out.glob("*.json")) or (out / "final_per_sample.csv").exists():
            raise ValueError("result namespace is already used; choose a fresh --output-dir")
        weights, models, auxiliary = {}, {}, {}
        for name, spec in filters.items():
            if spec.startswith("learned:"):
                _, path = _named(spec)
                models[name], auxiliary[name] = _load_aux(path, "denoise", args.device, weights)
        for name, spec in masks.items():
            if spec.startswith(("seg:", "segf:")):
                _, path = _named(spec)
                models[name], auxiliary[name] = _load_aux(path, "seg", args.device, weights)
                if spec.startswith("segf:"):
                    auxiliary[name] = filtered_seg_auxiliary(auxiliary[name])
        reg_tasks = []
        for name, path in regressors.items():
            model, record = _load_aux(path, "regress", "cpu", weights)
            if name in auxiliary and auxiliary[name] != record:
                raise ValueError("auxiliary alias has conflicting meaning")
            auxiliary[name] = record
            reg_tasks.append((name, str(Path(path).resolve()), record["sha256"]))
            del model
        if only and correction_kind(args.only) == "global":
            signature = combination_binding(raw_only, table_info[only[0]], ecfg, runtime, auxiliary, args.noise_scale)
            calibrated_entry(calibration, raw_only, args.noise_scale, signature, required=True)
        if only and correction_kind(args.only) == "gsd":
            signature = combination_binding(raw_only, table_info[only[0]], ecfg, runtime, auxiliary, args.noise_scale)
            gsd_signature = gsd_method_binding(signature, gsd_spec, gsd_runtime)
            gsd_calibrated_entry(calibration, raw_only, args.noise_scale, gsd_signature, gsd_spec, required=True)
        with tempfile.TemporaryDirectory() as temporary:
            np.save(Path(temporary) / "noisy.npy", noisy)
            filter_names = list(filters)
            for fi, (name, spec) in enumerate(filters.items()):
                if spec.startswith("learned:"):
                    from plume_wind.nets import apply_denoise
                    frames = np.stack([apply_denoise(models[name], noisy[i], args.device) for i in range(n)])
                else:
                    frames = np.stack([apply_filter(spec, noisy[i]) for i in range(n)])
                np.save(Path(temporary) / f"frames_{fi}.npy", frames.astype(np.float32))
            frame_sets = [np.load(Path(temporary) / f"frames_{fi}.npy", mmap_mode="r") for fi in range(len(filters))]
            mask_names = list(masks)
            for mi, (name, spec) in enumerate(masks.items()):
                base = None
                if spec == "oracle":
                    base = np.stack([[truth_mask(frame) for frame in clean[i]] for i in range(n)])
                elif spec.startswith("seg:"):
                    from plume_wind.nets import apply_seg
                    base = np.stack([apply_seg(models[name], noisy[i], args.device) for i in range(n)])
                for fi, frames in enumerate(frame_sets):
                    current_base = (np.stack([filtered_seg_masks(models[name], frames[i], args.device) for i in range(n)])
                                    if spec.startswith("segf:") else base)
                    attached = np.zeros(frames.shape, dtype=bool)
                    for i in range(n):
                        source = (meta[i]["source_row"], meta[i]["source_col"])
                        for t in range(frames.shape[1]):
                            attached[i, t] = (threshold_mask(frames[i, t], source, ecfg) if current_base is None else
                                              attach_to_source(current_base[i].any(axis=0) if frames.shape[1] == 1 else current_base[i, t],
                                                               source, ecfg["near_source_px"]))
                    np.save(Path(temporary) / f"mask_{fi}_{mi}.npy", attached)
            del frame_sets
            with Pool(args.workers, initializer=_init,
                      initargs=(temporary, meta, ecfg, filter_names, mask_names, reg_tasks,
                                str(Path(temporary) / "noisy.npy"))) as pool:
                done = []
                for count, result in enumerate(pool.imap_unordered(_work, tasks), 1):
                    done.append(result)
                    print(f"grid {count}/{len(tasks)}", flush=True)
        assert_weights_unchanged(weights)
        if any(sha256_file(path) != expected for path, expected in table_hashes.items()):
            raise RuntimeError("velocity inputs changed during grid")
        if verify_fixed()["eval_fingerprint"] != binding["eval_fingerprint"] or emission_runtime() != runtime:
            raise RuntimeError("fixed inputs or emission method source changed during grid")
        if gsd_requested and gsd_calibration_runtime() != gsd_runtime:
            raise RuntimeError("GSD calibration method source changed during grid")
        additions, gsd_additions, by_tag, dumps = {}, {}, {}, {}
        for tag, variant, columns in sorted(done, key=lambda item: (item[0], item[1])):
            for suffix, values in columns.items():
                key = f"{tag}|{variant}|{suffix}"
                if only and key != raw_only:
                    continue
                estimates = np.asarray(values, dtype=np.float64)
                if estimates.shape != (n,):
                    raise ValueError("estimator truncated the full population")
                signature = combination_binding(key, table_info[tag], ecfg, runtime, auxiliary, args.noise_scale)
                gsd_signature = gsd_method_binding(signature, gsd_spec, gsd_runtime) if gsd_requested else None
                if args.write_calibration:
                    additions[key] = {"factor": calibration_factor(estimates, truth), "fit_split": "cal300",
                                      "cal300_order_sha256": binding["sample_order_sha256"],
                                      "method_binding_sha256": signature, "updated_utc": now()}
                    if gsd_requested:
                        gsd_additions[key] = fit_gsd_calibration(estimates, truth, meta, binding, gsd_signature, gsd_spec)
                entry = None if args.write_calibration else calibrated_entry(
                    calibration, key, args.noise_scale, signature, required=(args.only == key + "_cal"))
                variants = [(key, estimates, None)]
                if entry is not None:
                    variants.append((key + "_cal", estimates * entry["factor"], entry))
                gsd_entry = (None if args.write_calibration or not gsd_requested else
                             gsd_calibrated_entry(calibration, key, args.noise_scale, gsd_signature, gsd_spec,
                                                  required=(args.only == key + "_gcal")))
                if gsd_entry is not None:
                    variants.append((key + "_gcal", apply_gsd_calibration(estimates, meta, gsd_entry), gsd_entry))
                for scored_key, scored, correction in variants:
                    if only and scored_key != args.only:
                        continue
                    is_gsd = correction is not None and correction.get("schema") == GSD_CAL_SCHEMA
                    record = {"key": scored_key, "subsets": success_record(scored, truth, subsets),
                              "method_binding_sha256": gsd_signature if is_gsd else signature,
                              "calibration_entry_sha256": digest_json(correction) if correction else None,
                              "calibration_factor": correction["factor"] if correction and not is_gsd else None}
                    if is_gsd:
                        record.update(calibration_kind=GSD_CAL_SCHEMA, calibration_group_factors=correction["groups"],
                                      calibration_global_fallback_factor=correction["global_factor"],
                                      calibration_bank_version=correction["bank_version"])
                    by_tag.setdefault(tag, []).append(record)
                    if only:
                        dumps[scored_key] = scored
        require_exact_dump(dumps, args.only, n)
        if not by_tag or (only and sum(len(records) for records in by_tag.values()) != 1):
            raise ValueError("no valid exact combination results")
        if args.write_calibration:
            if not additions:
                raise ValueError("no full cal300 coefficient fits")
            calibration = merge_calibration(calibration_path, args.noise_scale, additions, binding)
            if gsd_requested:
                if not gsd_additions:
                    raise ValueError("no full cal300 GSD coefficient banks fitted")
                calibration = merge_gsd_calibration(calibration_path, args.noise_scale, gsd_additions, binding)
        info = {"schema": RESULT_SCHEMA, "status": "complete", "split": args.split, "samples": n,
                "noise_scale": args.noise_scale, "hypothesis": args.noise_scale != 1.0, "source_kind": "synthetic",
                "utc": now(), "input_binding": binding, "subset_n": {name: int(mask.sum()) for name, mask in subsets.items()},
                "aux": auxiliary, "script_sha256": sha256_file(__file__), "emission_runtime_sha256": runtime,
                "calibration_version": calibration["version"], "calibration_snapshot_sha256": digest_json(calibration),
                "only": args.only, "final": args.final}
        if gsd_requested:
            info["gsd_calibration"] = {"spec": gsd_spec, "runtime_sha256": gsd_runtime, "bank_namespace": "gsd_scopes",
                                       "bank_version": calibration.get("gsd_version", 0)}
        files = {}
        for tag, records in by_tag.items():
            path = out / f"{tag}{'__final' if only else ''}.json"
            atomic_json(path, {**info, "velocity": table_info[tag], "records": records})
            files[path.name] = sha256_file(path)
        if only:
            _write_csv(out / "final_per_sample.csv", meta, truth, dumps[args.only])
            files["final_per_sample.csv"] = sha256_file(out / "final_per_sample.csv")
        manifest = {**info, "files": files, "combinations": sum(len(records) for records in by_tag.values())}
        atomic_json(out / "run_manifest.json", manifest)
        if args.split == "test":
            append_test_ledger({**info, "stage": "emission", "key": args.only, "output_dir": str(out),
                                "run_manifest_sha256": sha256_file(out / "run_manifest.json")})
        print(json.dumps({"status": "complete", "combinations": manifest["combinations"], "output_dir": str(out)}))


if __name__ == "__main__":
    main()
