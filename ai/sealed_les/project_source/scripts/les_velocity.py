"""Bound LES velocity tables and actual reusable predicted pixel fields.

Uses the unchanged V3 numerical inference/aggregation helpers. No pixel EPE is
computed: LES forward labels are approximate and backward truth does not exist.
Future weak-LES RAFT provider: plume_wind.les_raft.load_les_raft(path, device,
project=ROOT) -> (model, config, checkpoint), with strict completion verification,
_protocol_verified, _checkpoint_sha256 and _completion_sha256. Missing providers
fail closed; they never fall back to nominal wind or fabricated pixel flow.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import sys
import tempfile

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_name] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import numpy as np

import les_runtime as runtime
import v3_velocity as legacy
from plume_wind import v3 as physics
from plume_wind.data import load_config, sha256_file
from plume_wind.geometry import flow_to_velocity
from plume_wind.v3 import FILTERS, bin_factor, bin_frames, velocity_variants

TABLE_SCHEMA = "plume_wind_les_velocity_v1"
CACHE_SCHEMA = "plume_wind_les_predicted_fields_v1"
REGISTRY_SCHEMA = "plume_wind_les_velocity_profiles_v1"
FROZEN_PRIOR_MPS = 5.404911472971572
PRIOR_META_SHA = "0ad5bed91408cde6a37ba4d3254569ff8b960508afa93aeab7f364840d8a37b5"
PRIOR_SOURCE_SHA = "4efeb6a129490fdd4810c34dad6451c059d2bb0b1487deec8481bf415d336297"
PRIOR_SEAL_SHA = "3be3170ed5c4c2b5ffc44c87bbac73382f0dc2ae31bf9e61770f8e1a30841f62"
PRIOR_TABLE_SHA = "e92bd060df492f886bab96ab391b0b1400b3e88eb91c57e624f60554ed8a735c"


def _tag(tag, method=None):
    if tag == "oracle" and method == "oracle":
        return tag
    return legacy.safe_tag(tag)


def _relative(project, path):
    p = Path(path).resolve()
    if not p.is_relative_to(Path(project).resolve()):
        raise ValueError("velocity artifacts/dependencies must remain inside this project")
    return p.relative_to(Path(project).resolve()).as_posix()


def _ordinary_child(project, relative):
    p = Path(relative)
    if p.is_absolute() or ".." in p.parts or "\\" in relative:
        raise ValueError("unsafe cached artifact path")
    raw = Path(project) / p
    if raw.is_symlink() or not raw.is_file() or not raw.resolve().is_relative_to(Path(project).resolve()):
        raise ValueError("missing/nonregular cached artifact")
    return raw


def apply_speed_policy(values, gsd_m, policy="none"):
    """Only predicted east/north, known sensor GSD and the frozen old prior enter."""
    if policy not in ("none", "v3_prior1_fine") or not math.isfinite(gsd_m) or gsd_m <= 0:
        raise ValueError("invalid fixed speed policy/known GSD")
    out = {}
    for key, vector in values.items():
        if vector is None:
            out[key] = None
            continue
        if len(vector) != 2 or not all(math.isfinite(float(v)) for v in vector):
            raise ValueError("estimated wind must be a finite east/north pair or None")
        east, north = map(float, vector)
        speed = math.hypot(east, north)
        if policy == "v3_prior1_fine" and 0 < speed < 1.0 and gsd_m < 10.0:
            factor = FROZEN_PRIOR_MPS / speed
            out[key] = [east * factor, north * factor]
        else:
            out[key] = list(vector)
    return out


def speed_policy_binding(policy, project=ROOT, proof=None):
    if policy == "none":
        if proof:
            raise ValueError("a speed-policy proof is only used for the declared old prior")
        return {"name": "none"}, {}
    if policy != "v3_prior1_fine":
        raise ValueError("unknown speed policy")
    project = Path(project).resolve()
    seal = Path(proof).resolve() if proof else project / "verification/final_once/LES_TRANSITION_PLAN.json"
    if sha256_file(seal) != PRIOR_SEAL_SHA:
        raise ValueError("old speed prior needs the exact sealed V3 transition proof")
    plan = runtime.read_json(seal)
    dependencies = {
        "data/v2/aux_train_000.meta.jsonl": PRIOR_META_SHA,
        "verification/final_once/v3_speed_regularize_server.py": PRIOR_SOURCE_SHA,
        "outputs/v3/velocity/cal300/e06_dn_prior1_fine.json": PRIOR_TABLE_SHA,
    }
    held = {str(seal): runtime.file_record(seal)}
    for relative, expected in dependencies.items():
        path = _ordinary_child(project, relative)
        if plan.get("holds", {}).get(relative) != expected or sha256_file(path) != expected:
            raise ValueError("frozen V3 speed-prior dependency differs")
        held[str(path)] = runtime.file_record(path)
    old = runtime.read_json(project / "outputs/v3/velocity/cal300/e06_dn_prior1_fine.json")
    training = old.get("profile", {}).get("training_prior", {})
    if (training.get("count") != 8000 or training.get("metadata", {}).get("sha256") != PRIOR_META_SHA
            or not math.isclose(float(training.get("speed_median_mps", math.nan)), FROZEN_PRIOR_MPS, rel_tol=0, abs_tol=2e-15)
            or old.get("profile", {}).get("control_source_sha256") != PRIOR_SOURCE_SHA):
        raise ValueError("sealed old prior metadata differs; never refit it on LES")
    rule = {"name": policy, "replacement_mps": FROZEN_PRIOR_MPS, "replace_if": "0 < estimated speed < 1 and known GSD < 10",
            "direction_None_zero": "unchanged", "origin": "frozen old AUX000 training-only prior; not LES physics",
            "old_metadata_sha256": PRIOR_META_SHA, "old_source_sha256": PRIOR_SOURCE_SHA,
            "sealed_transition_sha256": PRIOR_SEAL_SHA, "old_cal_table_sha256": PRIOR_TABLE_SHA}
    return rule, held


class FlowCapture:
    """Observe the existing helper's four calls without changing its return values."""
    def __init__(self, flow_fn):
        self.flow_fn, self.calls = flow_fn, []

    def __call__(self, a, b):
        field, texture = self.flow_fn(a, b)
        self.calls.append((np.asarray(a).copy(), np.asarray(b).copy(), np.asarray(field).copy(),
                           None if texture is None else np.asarray(texture).copy()))
        return field, texture

    def arrays(self):
        if len(self.calls) != 4:
            raise ValueError("one native triplet requires exactly two forward and two backward predictions")
        if not np.array_equal(self.calls[0][1], self.calls[2][0], equal_nan=True):
            raise ValueError("cached pairs do not share the same actual middle input frame")
        out = {"frames": np.stack([self.calls[0][0], self.calls[0][1], self.calls[2][1]])}
        for pair in range(2):
            forward, backward = self.calls[2 * pair], self.calls[2 * pair + 1]
            if not (np.array_equal(forward[0], backward[1], equal_nan=True)
                    and np.array_equal(forward[1], backward[0], equal_nan=True)):
                raise ValueError("cached backward fields do not come from the reverse input pair")
            h, w = forward[0].shape
            if forward[2].shape != (2, h, w) or backward[2].shape != (2, h, w):
                raise ValueError("predicted fields must retain native-to-this-pair pixel units and shape")
            out[f"forward_{pair}"] = forward[2]
            out[f"backward_{pair}"] = backward[2]
            for name, call in (("texture_forward", forward), ("texture_backward", backward)):
                if call[3] is not None:
                    if call[3].shape != (h, w):
                        raise ValueError("texture map shape differs from actual model input")
                    out[f"{name}_{pair}"] = call[3]
        return out


def infer_flow_case(frames, times, gsd, flow_fn, *, bin_rule="none", flow_filter=None, aggregation="original", capture=True):
    collector = FlowCapture(flow_fn) if capture else None
    method = velocity_variants
    if aggregation == "quantiles":
        from plume_wind.velocity_quantiles import velocity_quantile_variants
        method = velocity_quantile_variants
    elif aggregation != "original":
        raise ValueError("unknown flow aggregation")
    values = method(frames, times, gsd, collector if collector else flow_fn, bin_rule, flow_filter)
    return values, collector.arrays() if collector else None


def infer_global_case(frames, times, gsd, model, device, rules, *, bin_rule="none", flow_filter=None, apply_velocity=None):
    if apply_velocity is None:
        from plume_wind.nets import apply_vel
        apply_velocity = apply_vel
    k = bin_factor(bin_rule, gsd)
    f = bin_frames(frames, k)
    if flow_filter is not None:
        f = np.asarray(flow_filter(f), dtype=np.float32)
    pairs = [flow_to_velocity(*apply_velocity(model, f[a], f[a + 1], device), gsd * k, times[a + 1] - times[a]) for a in range(2)]
    vector = [float(np.mean([v[0] for v in pairs])), float(np.mean([v[1] for v in pairs]))]
    if not all(math.isfinite(v) for v in vector):
        vector = None
    return {key: vector for key in rules}, None


def oracle_case(meta):
    if meta.get("velocity_truth") == "nominal" or meta.get("source_kind") == "external_simulation":
        raise ValueError("GF5 supplies no ground-truth velocity")
    v = np.asarray(meta["plume_velocity_east_north_mps"], dtype=np.float64)
    if v.shape != (2, 2) or not np.isfinite(v).all():
        raise ValueError("diagnostic velocity needs both actual scene transport intervals")
    vector = v.mean(axis=0).tolist()
    return {key: vector for key in legacy.variant_rules()}, None


def _hold_model(path, held, *, legacy_handoff=False):
    path = Path(path).resolve()
    held[str(path)] = runtime.file_record(path)
    if legacy_handoff:
        proof = ROOT / "legacy_v2_evidence/V2_HANDOFF_BEFORE_V3.json"
        held[str(proof)] = runtime.file_record(proof)
        return
    for name in ("completion.json", "train.status.json", "train.provenance.json", "history.json",
                 "best_val_report.json", "effective_config.json", "last.pt", "initial_state.pt"):
        sibling = path.parent / name
        if sibling.exists():
            held[str(sibling)] = runtime.file_record(sibling)
    provenance = path.parent / "train.provenance.json"
    if provenance.exists():
        for rel in runtime.read_json(provenance).get("source_files", {}):
            snapshot = path.parent / "source_snapshot" / rel
            if snapshot.exists():
                held[str(snapshot)] = runtime.file_record(snapshot)


def load_bundle(args, cfg):
    held, model, vel_model, flow_fn = {}, None, None, None
    record, completion = None, None
    if args.method == "lk":
        from plume_wind.pipeline import lk_flow_fn
        flow_fn = lk_flow_fn(cfg)
    elif args.method == "velnet":
        before = runtime.file_record(args.checkpoint)
        model, ck, record = runtime.load_any_aux(args.checkpoint, args.device)
        if ck.get("task") != "vel" or record.get("sha256") != before["sha256"]:
            raise ValueError("global velocity model must have the completed vel task")
        vel_model = model
        _hold_model(args.checkpoint, held)
        if held[str(Path(args.checkpoint).resolve())] != before:
            raise RuntimeError("global velocity checkpoint changed while loading")
    elif args.method in ("raft", "hybrid"):
        path = Path(args.checkpoint).resolve()
        before = runtime.file_record(path)
        candidate = path.parent / "completion.json"
        is_les = candidate.exists() and runtime.read_json(candidate).get("schema") == "plume_wind_les_raft_completion_v1"
        if is_les:
            try:
                from plume_wind.les_raft import load_les_raft
            except ImportError as exc:
                raise ValueError("weak-LES RAFT strict provider is not installed; no fallback is allowed") from exc
            model, ck_cfg, ck = load_les_raft(path, args.device, project=ROOT)
            if not ck.get("_protocol_verified") or ck.get("_checkpoint_sha256") != before["sha256"]:
                raise ValueError("weak-LES RAFT completion/checkpoint proof differs")
            completion = {"kind": "les_weak_forward_flow", "completion_sha256": ck["_completion_sha256"],
                          "forward_truth": "approximate", "backward_truth": "none", "pixel_epe_claim": False}
        else:
            from plume_wind.raft_model import load_checkpoint
            completion = legacy.require_raft_complete(path, before["sha256"])
            model, ck_cfg, ck = load_checkpoint(path, args.device)
        cfg["raft"] = copy.deepcopy(ck_cfg["raft"])
        flow_fn = legacy.raft_input_flow_fn(model, cfg, args.device, args.raft_resize)
        if args.method == "hybrid":
            from plume_wind.v2 import hybrid_flow_fn
            flow_fn = hybrid_flow_fn(flow_fn, cfg, args.hybrid_mode)
        _hold_model(path, held, legacy_handoff=completion.get("kind") == "verified_legacy_handoff")
        if held[str(path)] != before:
            raise RuntimeError("RAFT checkpoint changed while loading")
        record = {"path": _relative(ROOT, path), "sha256": before["sha256"], "completion": completion}
    denoiser, filter_fn, filter_record = None, None, None
    if args.flow_filter.startswith("learned:"):
        from plume_wind.nets import apply_denoise
        path = args.flow_filter.split(":", 1)[1]
        before = runtime.file_record(path)
        denoiser, ck, filter_record = runtime.load_any_aux(path, args.device)
        if ck.get("task") != "denoise" or filter_record.get("sha256") != before["sha256"]:
            raise ValueError("flow-input model must have the completed denoise task")
        _hold_model(path, held)
        if held[str(Path(path).resolve())] != before:
            raise RuntimeError("denoiser checkpoint changed while loading")
        filter_fn = lambda frames: apply_denoise(denoiser, frames, args.device)
    elif args.flow_filter != "none":
        filter_fn = lambda frames: physics.apply_filter(args.flow_filter, frames)
    return {"flow_fn": flow_fn, "vel_model": vel_model, "model": model, "denoiser": denoiser,
            "flow_filter": filter_fn, "checkpoint": record, "filter_checkpoint": filter_record, "held": held}


def variant_rules(aggregation):
    if aggregation == "original":
        return legacy.variant_rules()
    from plume_wind.velocity_quantiles import quantile_variant_rules
    return quantile_variant_rules()


def source_binding(args, bundle):
    if args.method == "oracle":
        old_code = legacy.digest_json(inspect.getsource(oracle_case))
    else:
        old_code = legacy.velocity_code(args.method, args.flow_filter, bundle["model"], bundle["denoiser"],
                                        args.raft_resize, args.velocity_aggregate)
    return {"unchanged_v3_code_sha256": old_code,
            "les_functions_sha256": legacy.digest_json({f.__name__: inspect.getsource(f) for f in
                (infer_flow_case, infer_global_case, oracle_case, apply_speed_policy, load_bundle, FlowCapture)}),
            "physics_source_sha256": sha256_file(ROOT / "src/plume_wind/v3.py")}


def build_profile(args, cfg, bundle, protocol_uid, speed_rule):
    return {"schema": "plume_wind_les_velocity_profile_v1", "protocol_uid": protocol_uid,
            "method": args.method, "checkpoint": bundle["checkpoint"], "flow_filter": "learned" if args.flow_filter.startswith("learned:") else args.flow_filter,
            "filter_checkpoint": bundle["filter_checkpoint"], "bin": args.bin, "config": cfg,
            "hybrid_mode": args.hybrid_mode if args.method == "hybrid" else None,
            "raft_resize": args.raft_resize, "velocity_aggregate": args.velocity_aggregate,
            "speed_policy": speed_rule, "noise_scale": 1.0,
            "diagnostic_only": args.method == "oracle", "source": source_binding(args, bundle),
            "variant_rules": variant_rules(args.velocity_aggregate)}


def register_profile(tag, profile, project=ROOT, *, final=False):
    _tag(tag, profile["method"])
    path = Path(project) / "outputs/les/velocity/tag_registry.json"
    signature = legacy.digest_json(profile)
    with legacy.file_lock(str(path) + ".lock"):
        registry = runtime.read_json(path) if path.exists() else {"schema": REGISTRY_SCHEMA, "profiles": {}}
        if registry.get("schema") != REGISTRY_SCHEMA:
            raise ValueError("velocity profile registry schema differs")
        old = registry["profiles"].get(tag)
        if old is not None and old.get("profile_sha256") != signature:
            raise ValueError("tag already denotes different frozen model/settings/source")
        if old is None:
            if final:
                raise ValueError("final velocity profile must already be registered during method selection")
            registry["profiles"][tag] = {"profile_sha256": signature, "profile": profile, "registered_utc": runtime.now()}
            legacy.atomic_json(path, registry)
    return signature


class FlowCacheWriter:
    def __init__(self, project, split, tag, binding, profile_sha, *, test_only=False, source=None):
        self.project, self.binding, self.profile_sha = Path(project).resolve(), binding, profile_sha
        self.tag, self.test_only, self.rows = tag, test_only, []
        self.source = source or {}
        self.final = self.project / "outputs/les/velocity" / split / (tag + ".fields")
        self.stage = self.final.with_name(tag + ".fields.pending")
        if self.final.exists() or self.stage.exists():
            raise FileExistsError("pixel-field cache already exists/has an incomplete attempt; preserve evidence")
        self.stage.mkdir(parents=True, exist_ok=False)

    def write(self, index, arrays, *, gsd, times, bin_rule):
        if index != len(self.rows) or arrays is None:
            raise ValueError("pixel fields must cover every ordered case with actual predictions")
        if not {"frames", "forward_0", "backward_0", "forward_1", "backward_1"} <= set(arrays):
            raise ValueError("actual two-pair fields are incomplete")
        path = self.stage / f"{index:06d}.npz"
        with path.open("xb") as fh:
            np.savez_compressed(fh, **arrays); fh.flush(); os.fsync(fh.fileno())
        k = bin_factor(bin_rule, gsd)
        self.rows.append({"index": index, "file": path.name, **runtime.file_record(path),
            "native_gsd_m": float(gsd), "effective_gsd_m": float(gsd * k), "bin_factor": k,
            "native_crop_shape": [128 // k * k, 128 // k * k], "frame_times_s": list(times),
            "source_rc_transform": "(native_source_rc + 0.5)/bin_factor - 0.5",
            "arrays": {name: {"shape": list(value.shape), "dtype": value.dtype.str,
                       "array_sha256": hashlib.sha256(value.tobytes(order="C")).hexdigest()} for name, value in arrays.items()}})

    def finish(self):
        if not self.stage.is_dir() or self.final.exists():
            raise FileExistsError("pixel-field cache has already been published or its attempt changed")
        if len(self.rows) != self.binding["samples"] or [r["index"] for r in self.rows] != list(range(self.binding["samples"])):
            raise ValueError("pixel-field cache cannot publish a partial population")
        manifest = {"schema": CACHE_SCHEMA, "status": "complete", "samples": len(self.rows), "tag": self.tag,
            "test_only": self.test_only, "input_binding": self.binding, "profile_sha256": self.profile_sha,
            "pairs_per_case": 2, "predicted_fields_only": True, "pixel_ground_truth_used": False,
            "source_binding": self.source,
            "global_speed_policy_applied_to_pixel_fields": False, "cases": self.rows}
        legacy.atomic_json(self.stage / "manifest.json", manifest)
        os.rename(self.stage, self.final)
        path = self.final / "manifest.json"
        return {"schema": CACHE_SCHEMA, "manifest_path": _relative(self.project, path), **runtime.file_record(path)}


def validate_flow_cache(table, project=ROOT, *, verify_arrays=False, allow_test_fixtures=False):
    descriptor = table.get("flow_cache")
    if not table.get("has_pixel_fields") or not isinstance(descriptor, dict):
        raise ValueError("this global/oracle method has no actual per-pixel flow fields")
    path = _ordinary_child(project, descriptor["manifest_path"])
    if runtime.file_record(path) != {k: descriptor[k] for k in ("sha256", "bytes")}:
        raise ValueError("pixel-field manifest hash changed")
    manifest = runtime.read_json(path)
    if (manifest.get("schema") != CACHE_SCHEMA or manifest.get("status") != "complete"
            or manifest.get("input_binding") != table["input_binding"] or manifest.get("samples") != table["samples"]
            or manifest.get("profile_sha256") != table["profile_sha256"] or manifest.get("tag") != table["tag"]
            or manifest.get("pairs_per_case") != 2 or manifest.get("pixel_ground_truth_used") is not False
            or manifest.get("source_binding") != table.get("profile", {}).get("source", {})):
        raise ValueError("pixel cache split/profile/order/physical provenance differs")
    if manifest.get("test_only") and not allow_test_fixtures:
        raise ValueError("artificial pixel cache cannot enter production")
    rows = manifest.get("cases", [])
    if len(rows) != table["samples"] or [r.get("index") for r in rows] != list(range(table["samples"])):
        raise ValueError("pixel cache truncates/reorders cases")
    for row in rows:
        relative = Path(row.get("file", ""))
        if relative.name != str(relative) or str(relative) != f"{row['index']:06d}.npz":
            raise ValueError("unsafe/unordered per-case cache path")
        case = path.parent / relative
        if verify_arrays and runtime.file_record(case) != {k: row[k] for k in ("sha256", "bytes")}:
            raise ValueError("predicted pixel-field bytes changed")
    return manifest


def load_flow_case(table, index, project=ROOT, *, allow_test_fixtures=False):
    manifest = validate_flow_cache(table, project, allow_test_fixtures=allow_test_fixtures)
    if not 0 <= index < table["samples"]:
        raise IndexError(index)
    row = manifest["cases"][index]
    folder = _ordinary_child(project, table["flow_cache"]["manifest_path"]).parent
    path = folder / row["file"]
    if runtime.file_record(path) != {k: row[k] for k in ("sha256", "bytes")}:
        raise ValueError("predicted field case changed")
    with np.load(path, allow_pickle=False) as z:
        if set(z.files) != set(row["arrays"]):
            raise ValueError("pixel-field array schema changed")
        arrays = {key: z[key] for key in z.files}
    for key, array in arrays.items():
        expected = row["arrays"][key]
        if (list(array.shape) != expected["shape"] or array.dtype.str != expected["dtype"]
                or hashlib.sha256(array.tobytes(order="C")).hexdigest() != expected["array_sha256"]):
            raise ValueError("pixel field shape/dtype/payload differs")
    return arrays, row


def validate_table(table, binding, tag, project=ROOT, *, allow_diagnostic=False):
    if (table.get("schema") != TABLE_SCHEMA or table.get("status") != "complete" or table.get("tag") != tag
            or table.get("input_binding") != binding or table.get("samples") != binding["samples"]
            or table.get("split") != binding["split"] or binding["samples"] != runtime.COUNTS.get(binding["split"])):
        raise ValueError("velocity table split/full N/input/order binding differs")
    if table.get("test_only") or table.get("noise_scale") != 1.0 or table.get("hypothesis") is not False:
        raise ValueError("production velocity tables require unmodified registered inputs")
    profile = table.get("profile", {})
    if legacy.digest_json(profile) != table.get("profile_sha256") or profile.get("protocol_uid") != binding["protocol_uid"]:
        raise ValueError("velocity profile hash/protocol differs")
    diagnostic = profile.get("method") == "oracle"
    if (table.get("diagnostic_only") is not diagnostic or profile.get("diagnostic_only") is not diagnostic
            or diagnostic and (not allow_diagnostic or table.get("final") or table["split"] == "gf5")):
        raise ValueError("oracle/nominal velocity is diagnostic only and ineligible for final/GF5")
    columns, rules = table.get("variants", {}), profile.get("variant_rules", {})
    if not columns or set(columns) != set(rules):
        raise ValueError("velocity variants differ from the frozen profile")
    for values in columns.values():
        if len(values) != binding["samples"]:
            raise ValueError("velocity column truncates full population")
        if any(v is not None and (len(v) != 2 or not all(math.isfinite(float(x)) for x in v)) for v in values):
            raise ValueError("velocity estimates must be finite east/north pairs or None")
    registry = runtime.read_json(Path(project) / "outputs/les/velocity/tag_registry.json")
    registered = registry.get("profiles", {}).get(tag, {})
    if registered.get("profile_sha256") != table["profile_sha256"] or registered.get("profile") != profile:
        raise ValueError("velocity tag has no matching immutable profile registration")
    if table.get("has_pixel_fields"):
        if profile["method"] not in ("lk", "raft", "hybrid"):
            raise ValueError("a global/oracle prediction cannot pretend to be per-pixel flow")
        validate_flow_cache(table, project)
    elif table.get("flow_cache") is not None:
        raise ValueError("fake/nonexistent pixel-field cache")
    return table


def final_signature(tag, binding, profile_sha, save_flow):
    return {"protocol_uid": binding["protocol_uid"], "stage": "velocity", "split": binding["split"],
            "tag": tag, "input_binding": binding, "profile_sha256": profile_sha, "save_flow": bool(save_flow)}


def atomic_new_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".les_velocity_", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(value, fh, sort_keys=True, allow_nan=False)
            fh.write("\n"); fh.flush(); os.fsync(fh.fileno())
        os.link(temp, path)  # atomic no-replace publication, including racing writers
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--method", choices=["lk", "raft", "hybrid", "velnet", "oracle"], required=True)
    ap.add_argument("--checkpoint")
    ap.add_argument("--flow-filter", default="none")
    ap.add_argument("--bin", choices=["none", "to10m", "to20m"], default="none")
    ap.add_argument("--hybrid-mode", choices=["refine", "agree", "refine_agree"], default="agree")
    ap.add_argument("--raft-resize", choices=["checkpoint", "min128"], default="checkpoint")
    ap.add_argument("--velocity-aggregate", choices=["original", "quantiles"], default="original")
    ap.add_argument("--speed-policy", choices=["none", "v3_prior1_fine"], default="none")
    ap.add_argument("--speed-policy-proof")
    ap.add_argument("--split", choices=list(runtime.COUNTS), required=True)
    ap.add_argument("--config", default=str(ROOT / "configs/v2.json"))
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--operation-id")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--save-flow", dest="save_flow", action="store_true")
    group.add_argument("--no-save-flow", dest="save_flow", action="store_false")
    ap.set_defaults(save_flow=None)
    return ap


def validate_args(args):
    _tag(args.tag, args.method)
    runtime.require_split_policy(args.split, final=args.final)
    pixels = args.method in ("lk", "raft", "hybrid")
    if args.save_flow is None:
        args.save_flow = pixels
    if args.save_flow and not pixels:
        raise ValueError("global velocity/oracle has no pixel fields to save")
    if (args.method in ("raft", "hybrid", "velnet")) != bool(args.checkpoint):
        raise ValueError("checkpoint is required exactly for learned velocity/optical-flow methods")
    if args.flow_filter not in FILTERS and not args.flow_filter.startswith("learned:"):
        raise ValueError("unknown flow-input filter")
    if args.raft_resize != "checkpoint" and args.method not in ("raft", "hybrid"):
        raise ValueError("RAFT resize policy applies only to RAFT/hybrid")
    if args.velocity_aggregate != "original" and not pixels:
        raise ValueError("quantile variants need actual per-pixel flow")
    if args.method == "oracle" and (args.final or args.split == "gf5" or args.flow_filter != "none" or args.bin != "none" or args.speed_policy != "none"):
        raise ValueError("oracle is a validation diagnostic only; GF5 has no true velocity")
    if args.operation_id and not args.final:
        raise ValueError("operation-id is only for a sealed final attempt")


def main(argv=None):
    args = parser().parse_args(argv)
    validate_args(args)
    runtime.assert_scoring_unchanged(ROOT)
    split = runtime.FrozenSplit(args.split, ROOT)
    cfg = copy.deepcopy(load_config(args.config))
    config_record = runtime.file_record(args.config)
    speed_rule, held = speed_policy_binding(args.speed_policy, ROOT, args.speed_policy_proof)
    bundle = load_bundle(args, cfg)
    held.update(bundle["held"])
    held[str(Path(args.config).resolve())] = config_record
    for source_path in (__file__, inspect.getsourcefile(runtime), inspect.getsourcefile(legacy)):
        held[str(Path(source_path).resolve())] = runtime.file_record(source_path)
    profile = build_profile(args, cfg, bundle, split.binding["protocol_uid"], speed_rule)
    signature = register_profile(args.tag, profile, ROOT, final=args.final)
    out = ROOT / "outputs/les/velocity" / args.split / (args.tag + ".json")
    with legacy.file_lock(str(out) + ".lock", nonblocking=True):
        if out.exists():
            table = validate_table(runtime.read_json(out), split.binding, args.tag, ROOT, allow_diagnostic=args.method == "oracle")
            if table["profile_sha256"] != signature or args.final or args.save_flow and not table["has_pixel_fields"]:
                raise ValueError("completed velocity output already exists/differs; never overwrite or repeat final inference")
            print(json.dumps({"status": "already_complete", "output": str(out), **runtime.file_record(out)})); return
        marker = None
        if args.final:
            marker = runtime.begin_final(args.operation_id or f"velocity__{args.split}__{args.tag}", args.split,
                                         final_signature(args.tag, split.binding, signature, args.save_flow), project=ROOT)
        runtime.assert_held(held)
        cache = FlowCacheWriter(ROOT, args.split, args.tag, split.binding, signature, source=profile["source"]) if args.save_flow else None
        columns = {key: [] for key in profile["variant_rules"]}
        for i in range(len(split)):
            m = split.meta[i]
            if args.method == "oracle":
                values, fields = oracle_case(m)
            elif bundle["vel_model"] is not None:
                values, fields = infer_global_case(split.noisy_frames(i), m["frame_times_s"], m["gsd_m"], bundle["vel_model"],
                    args.device, profile["variant_rules"], bin_rule=args.bin, flow_filter=bundle["flow_filter"])
            else:
                values, fields = infer_flow_case(split.noisy_frames(i), m["frame_times_s"], m["gsd_m"], bundle["flow_fn"],
                    bin_rule=args.bin, flow_filter=bundle["flow_filter"], aggregation=args.velocity_aggregate, capture=bool(cache))
            values = apply_speed_policy(values, m["gsd_m"], args.speed_policy)
            if set(values) != set(columns):
                raise ValueError("inference changed the declared variant set")
            for key in columns:
                columns[key].append(values[key])
            if cache:
                cache.write(i, fields, gsd=m["gsd_m"], times=m["frame_times_s"], bin_rule=args.bin)
            if (i + 1) % 100 == 0:
                print(f"{args.tag}: {i+1}/{len(split)}", flush=True)
        runtime.assert_held(held)
        split.verify_held()
        runtime.assert_scoring_unchanged(ROOT)
        if source_binding(args, bundle) != profile["source"]:
            raise RuntimeError("velocity numerical source changed during prediction")
        fields_descriptor = cache.finish() if cache else None
        table = {"schema": TABLE_SCHEMA, "status": "complete", "tag": args.tag, "split": args.split,
            "samples": len(split), "input_binding": split.binding, "profile": profile, "profile_sha256": signature,
            "method": args.method, "noise_scale": 1.0, "hypothesis": False, "test_only": False,
            "diagnostic_only": args.method == "oracle", "final": args.final, "has_pixel_fields": bool(cache),
            "flow_cache": fields_descriptor, "variants": columns, "utc": runtime.now(),
            "producer_source_sha256": sha256_file(__file__), "no_pixel_epe_claim": True}
        validate_table(table, split.binding, args.tag, ROOT, allow_diagnostic=args.method == "oracle")
        if cache:
            validate_flow_cache(table, ROOT, verify_arrays=True)
        runtime.assert_held(held)
        split.verify_held()
        if source_binding(args, bundle) != profile["source"]:
            raise RuntimeError("velocity source changed before atomic publication")
        if out.exists():
            raise FileExistsError("velocity table appeared before publication")
        atomic_new_json(out, table)
        if marker:
            evidence = [out] + ([ROOT / fields_descriptor["manifest_path"]] if fields_descriptor else [])
            runtime.end_final(marker, evidence)
        print(json.dumps({"status": "complete", "output": str(out), "samples": len(split), **runtime.file_record(out)}))


if __name__ == "__main__":
    main()
