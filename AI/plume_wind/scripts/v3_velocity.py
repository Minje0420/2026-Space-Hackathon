"""Create a complete, immutable, input-bound velocity table (server only)."""
from __future__ import annotations

import argparse
import ast
import contextlib
import datetime
import hashlib
import inspect
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path

for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_name] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np

from plume_wind.data import load_config, sha256_file
from plume_wind.geometry import flow_to_velocity
from plume_wind.pipeline import lk_flow_fn
from plume_wind.v2 import SeqSplit
from plume_wind import v3 as physics
from plume_wind.v3 import AGGREGATORS, FILTERS, LEVELS, apply_filter, bin_factor, bin_frames, velocity_variants

COUNTS = {"val": 150, "test": 250, "val600": 600, "cal300": 300}
TABLE_SCHEMA = "plume_wind_v3_velocity_v1"


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def digest_json(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def noise_suffix(scale):
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("noise scale must be finite and positive")
    return "" if scale == 1.0 else f"_noise{scale:g}"


def noise_scope(scale):
    noise_suffix(scale)
    return f"noise{scale:g}"


def safe_tag(tag):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", tag) or tag == "oracle":
        raise ValueError("use a non-oracle alphanumeric/dot/underscore/hyphen tag")
    return tag


@contextlib.contextmanager
def file_lock(path, nonblocking=False):
    import fcntl
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        flags = fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0)
        try:
            fcntl.flock(handle.fileno(), flags)
        except BlockingIOError as exc:
            raise RuntimeError(f"another writer owns {path}") from exc
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, sort_keys=True, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def verify_fixed(project=ROOT):
    from verify_v3_inputs import verify_inputs
    result = verify_inputs(Path(project), freeze=False)
    if result.get("status") != "verified" or not result.get("eval_fingerprint"):
        raise RuntimeError("fixed evaluation input verification failed")
    return result


def input_binding(split, meta, verification):
    if split not in COUNTS or len(meta) != COUNTS[split]:
        raise ValueError(f"full {split} requires {COUNTS.get(split)} ordered samples, got {len(meta)}")
    if verification.get("counts", {}).get(split) != COUNTS[split]:
        raise ValueError("fixed verifier count differs")
    split_fp = verification.get("split_fingerprints", {}).get(split)
    if not split_fp:
        raise ValueError("fixed verifier omitted split fingerprint")
    return {"split": split, "samples": len(meta), "eval_fingerprint": verification["eval_fingerprint"],
            "split_fingerprint": split_fp, "sample_order_sha256": digest_json(meta)}


def require_fixed_data_dir(path):
    if Path(path).resolve() != (ROOT / "data" / "v2").resolve():
        raise ValueError("evaluation must use the project's frozen data/v2")


def assert_weights_unchanged(weights):
    for path, expected in weights.items():
        if sha256_file(path) != expected:
            raise RuntimeError(f"checkpoint changed during inference: {path}")


def require_raft_complete(path, expected_sha):
    path = Path(path).resolve()
    proof = ROOT / "legacy_v2_evidence" / "V2_HANDOFF_BEFORE_V3.json"
    if proof.exists():
        document = json.loads(proof.read_text(encoding="utf-8"))
        for run in document.get("runs", []):
            if run.get("checkpoint_sha256") == expected_sha:
                requested = int(run.get("requested_steps", 0))
                if requested <= 0 or int(run.get("completed_optimizer_steps", -1)) != requested:
                    raise ValueError("legacy RAFT budget is incomplete")
                if not 0 < int(run.get("selected_checkpoint_step", 0)) <= requested:
                    raise ValueError("legacy selected checkpoint step is invalid")
                if (ROOT / run["checkpoint"]).resolve() != path:
                    raise ValueError("legacy checkpoint path differs from handoff")
                return {"kind": "verified_legacy_handoff", "handoff_sha256": sha256_file(proof), "run": run["name"]}
    status_path = path.parent / "train.status.json"
    completion_path = path.parent / "completion.json"
    if not status_path.exists() or not completion_path.exists():
        raise ValueError("new RAFT needs complete cal300-selection status and completion proof")
    status = json.loads(status_path.read_text(encoding="utf-8"))
    completion = json.loads(completion_path.read_text(encoding="utf-8"))
    folder = path.parent
    provenance = json.loads((folder / "train.provenance.json").read_text(encoding="utf-8"))
    history = json.loads((folder / "history.json").read_text(encoding="utf-8"))
    report = json.loads((folder / "best_val_report.json").read_text(encoding="utf-8"))
    config = json.loads((folder / "effective_config.json").read_text(encoding="utf-8"))
    frozen = json.loads((ROOT / "data/v2/v3_fixed_eval_manifest.json").read_text(encoding="utf-8"))
    metric = "median_sequence_mean_forward_relative_epe"
    total, selected = completion.get("total_steps_completed", 0), completion.get("selected_checkpoint_step", 0)
    if (completion.get("schema") != "plume_wind_v3_raft_completion_v1" or completion.get("status") != "complete"
            or completion.get("smoke") is not False or completion.get("selection_split") != "cal300"
            or completion.get("selection_count") != 300 or completion.get("selection_metric") != metric
            or not isinstance(total, int) or not isinstance(selected, int) or not 0 < selected <= total
            or status.get("status") != "complete" or status.get("smoke") is not False or status.get("steps") != total
            or status.get("optimizer_steps") != total or status.get("selected_checkpoint_step") != selected
            or status.get("selection_split") != "cal300" or status.get("selection_count") != 300
            or status.get("selection_metric") != metric or not history or history[-1].get("optimizer_steps") != total):
        raise ValueError("new RAFT must complete its budget and select on full cal300 forward flow")
    artifacts = {"checkpoint_sha256": "best.pt", "last_checkpoint_sha256": "last.pt", "history_sha256": "history.json",
                 "selection_report_sha256": "best_val_report.json", "provenance_sha256": "train.provenance.json",
                 "train_status_sha256": "train.status.json", "initial_state_artifact_sha256": "initial_state.pt",
                 "effective_config_sha256": "effective_config.json"}
    if path.name != "best.pt" or completion.get("checkpoint_sha256") != expected_sha or any(
            completion.get(key) != sha256_file(folder / name) for key, name in artifacts.items()):
        raise ValueError("new RAFT completion artifact hashes differ")
    if (completion.get("eval_fingerprint") != frozen.get("eval_fingerprint")
            or provenance.get("schema") != "plume_wind_v3_raft_provenance_v1"
            or provenance.get("effective_config") != config or provenance.get("seed") != config.get("train", {}).get("seed")
            or provenance.get("initial_state_artifact_sha256") != completion["initial_state_artifact_sha256"]
            or provenance.get("initializer", {}).get("state_sha256") != completion.get("initial_state_sha256")):
        raise ValueError("new RAFT input/initializer/config provenance differs")
    for key, payload in (("protocol_fingerprint", "effective_protocol"), ("source_fingerprint", "source_files"),
                         ("training_fingerprint", "training_files")):
        if completion.get(key) != provenance.get(key) or provenance.get(key) != digest_json(provenance.get(payload)):
            raise ValueError("new RAFT source/cohort/protocol fingerprint differs")
    if provenance.get("eval_fingerprint") != frozen.get("eval_fingerprint"):
        raise ValueError("new RAFT evaluation fingerprint differs")
    protocol = provenance.get("effective_protocol", {})
    required_sources = {"train_v2.py", "src/plume_wind/data.py", "src/plume_wind/v2.py", "src/plume_wind/synth.py",
                        "src/plume_wind/raft_model.py", "scripts/verify_v3_inputs.py", "configs/v2.json"}
    if (not provenance.get("training_files") or not required_sources.issubset(provenance.get("source_files", {}))
            or protocol.get("source_files") != provenance["source_files"] or protocol.get("training_files") != provenance["training_files"]
            or protocol.get("selection", {}).get("split") != "cal300" or protocol["selection"].get("count") != 300
            or protocol["selection"].get("metric") != metric
            or protocol["selection"].get("cal300_fingerprint") != frozen.get("split_fingerprints", {}).get("cal300")):
        raise ValueError("new RAFT actual source/cohort/cal300 protocol is incomplete")
    chosen = [row for row in history if row.get("optimizer_steps") == selected]
    backward = report.get("backward_diagnostic", {})
    if (len(chosen) != 1 or report.get("samples") != 300 or report.get("split") != "cal300" or report.get("metric") != metric
            or report.get("pairs_evaluated") != 600 or report.get("optimizer_steps") != selected
            or report.get("selection_score") != chosen[0].get("selection_score")
            or not math.isfinite(float(report.get("selection_score", math.nan)))
            or report.get("eval_fingerprint") != frozen["eval_fingerprint"]
            or report.get("protocol_fingerprint") != completion["protocol_fingerprint"]
            or backward.get("total_pairs") != 600 or not isinstance(backward.get("covered_pairs"), int)
            or not isinstance(backward.get("empty_pairs"), int) or backward["covered_pairs"] + backward["empty_pairs"] != 600
            or len(backward.get("empty_pair_indices", [])) != backward["empty_pairs"]):
        raise ValueError("new RAFT selected report or backward diagnostic differs")
    for relative, record in provenance["source_files"].items():
        snapshot = (folder / "source_snapshot" / relative).resolve()
        if not snapshot.is_relative_to((folder / "source_snapshot").resolve()) or sha256_file(snapshot) != record.get("sha256"):
            raise ValueError("new RAFT archived source differs")
    return {"kind": "completed_cal300_raft", "completion_sha256": sha256_file(completion_path),
            "selection_metric": metric, "selected_checkpoint_step": selected,
            "protocol_fingerprint": completion["protocol_fingerprint"], "eval_fingerprint": completion["eval_fingerprint"]}


def _function_sources(functions):
    return {function.__module__ + "." + function.__name__: inspect.getsource(function) for function in functions}


def classical_filter_code(name):
    if name == "none":
        return "identity"
    function = ast.parse(inspect.getsource(apply_filter)).body[0]
    prefix = [ast.dump(node, include_attributes=False) for node in function.body if isinstance(node, ast.Assign)]
    for node in function.body:
        test = node.test if isinstance(node, ast.If) else None
        if (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "name"
                and len(test.comparators) == 1 and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value == name):
            helper = _function_sources([physics._bilateral, physics.robust_sigma]) if name == "bilateral" else {}
            return digest_json({"prefix": prefix, "branch": ast.dump(node, include_attributes=False), "helpers": helper})
    raise ValueError("unknown classical filter implementation")


def raft_input_flow_fn(model, cfg, device="cpu", policy="checkpoint", factory=None):
    """Optional project input adaptation; not a RAFT paper reproduction.

    Checkpoint mode is the unchanged pinned factory. Min128 only chooses its
    integer input_upsample from the actual filtered/binned pair dimensions;
    normalization, inference, padding and native-flow undo remain in that
    factory. It prevents small binned images occupying a replicated corner of
    the minimum128 input. No truth, GSD, timing or wind enters this wrapper.
    """
    if factory is None:
        from plume_wind.v2 import raft_flow_fn_v2
        factory = raft_flow_fn_v2
    if policy == "checkpoint":
        return factory(model, cfg, device)
    if policy != "min128":
        raise ValueError("unknown RAFT resize policy")
    import copy
    base = copy.deepcopy(cfg)
    checkpoint_scale = base["raft"]["input_upsample"]
    if isinstance(checkpoint_scale, bool) or not isinstance(checkpoint_scale, int) or checkpoint_scale < 1:
        raise ValueError("checkpoint input_upsample must be a positive integer")
    cached = {}
    def flow(a, b):
        a, b = np.asarray(a), np.asarray(b)
        if a.ndim != 2 or a.shape != b.shape or min(a.shape) < 1:
            raise ValueError("adaptive RAFT resize needs matching nonempty2D image pairs")
        scale = max(checkpoint_scale, math.ceil(128 / min(a.shape)))
        if scale not in cached:
            adapted = copy.deepcopy(base)
            adapted["raft"]["input_upsample"] = scale
            cached[scale] = factory(model, adapted, device)
        return cached[scale](a, b)
    return flow


def velocity_code(method, flow_filter, model=None, denoiser=None, raft_resize="checkpoint", velocity_aggregate="original"):
    if raft_resize != "checkpoint" and (method not in ("raft", "hybrid") or raft_resize != "min128"):
        raise ValueError("nondefault RAFT resize is only valid for raft/hybrid")
    if velocity_aggregate != "original" and (method not in ("lk", "raft", "hybrid") or velocity_aggregate != "quantiles"):
        raise ValueError("quantile aggregation is only valid for lk/raft/hybrid")
    functions = [velocity_variants, physics.pair_flow_vector, physics._smoothed_signal,
                 physics._weighted_median, bin_factor, bin_frames, flow_to_velocity]
    files = ["confidence.py", "geometry.py"]
    if method in ("raft", "hybrid"):
        files += ["raft_model.py", "v2.py"]
    if method in ("lk", "hybrid"):
        files += ["pipeline.py", "flow_classic.py"]
    code = {"functions": _function_sources(functions),
            "modules": {name: sha256_file(ROOT / "src" / "plume_wind" / name) for name in files}}
    code["classical_filter"] = None if flow_filter.startswith("learned:") else classical_filter_code(flow_filter)
    if method == "velnet" or flow_filter.startswith("learned:"):
        from plume_wind import nets
        code["aux_helpers"] = _function_sources([nets.frame_scale, nets._triplet, nets._padded,
                                                   nets.apply_vel, nets.apply_denoise, nets._block])
        if model is not None:
            code["model_class"] = inspect.getsource(type(model))
        if denoiser is not None:
            code["denoiser_class"] = inspect.getsource(type(denoiser))
    if raft_resize != "checkpoint":
        code["raft_resize"] = {"policy": raft_resize, "helper": inspect.getsource(raft_input_flow_fn)}
    if velocity_aggregate != "original":
        code["velocity_aggregate"] = {"policy": velocity_aggregate,
                                      "module_sha256": sha256_file(ROOT / "src/plume_wind/velocity_quantiles.py")}
    return digest_json(code)


def variant_rules():
    return {f"{agg}|{level}": {"aggregation": agg, "level": level, "rule": list(rule)}
            for agg in AGGREGATORS for level, rule in LEVELS.items()}


def register_profile(tag, scale, profile, project=ROOT):
    path = Path(project) / "outputs" / "v3" / "velocity" / "tag_registry.json"
    key = noise_scope(scale) + ":" + safe_tag(tag)
    signature = digest_json(profile)
    with file_lock(str(path) + ".lock"):
        registry = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
            "schema": "plume_wind_v3_velocity_profiles_v1", "profiles": {}}
        prior = registry["profiles"].get(key)
        if prior is not None and prior.get("profile_sha256") != signature:
            raise ValueError(f"tag {tag} already denotes different weights/settings; choose a new tag")
        if prior is None:
            registry["profiles"][key] = {"profile_sha256": signature, "profile": profile, "registered_utc": now()}
            atomic_json(path, registry)
    return signature


def validate_table(table, binding, tag, scale=1.0):
    if table.get("schema") != TABLE_SCHEMA or table.get("status") != "complete":
        raise ValueError(f"velocity table {tag} is not a complete bound table")
    if (table.get("tag") != tag or table.get("input_binding") != binding
            or table.get("samples") != binding["samples"] or table.get("split") != binding["split"]):
        raise ValueError(f"velocity table {tag} split/N/order/input fingerprint differs")
    if table.get("noise_scale") != scale or bool(table.get("hypothesis")) != (scale != 1.0):
        raise ValueError(f"velocity table {tag} noise scenario differs")
    if digest_json(table.get("profile")) != table.get("profile_sha256"):
        raise ValueError("velocity profile hash mismatch")
    columns = table.get("variants", {})
    rules = table["profile"].get("variant_rules", {})
    if not columns or set(columns) != set(rules):
        raise ValueError("velocity variants differ from bound profile")
    for column in columns.values():
        if len(column) != binding["samples"]:
            raise ValueError("velocity variant truncates full population")
        for value in column:
            if value is not None and (len(value) != 2 or not all(math.isfinite(float(x)) for x in value)):
                raise ValueError("velocity entries must be finite east/north pairs or None")
    return table


def require_registered_profile(table):
    path = ROOT / "outputs" / "v3" / "velocity" / "tag_registry.json"
    registry = json.loads(path.read_text(encoding="utf-8"))
    key = noise_scope(table["noise_scale"]) + ":" + table["tag"]
    if registry.get("profiles", {}).get(key, {}).get("profile_sha256") != table["profile_sha256"]:
        raise ValueError("velocity table has no matching immutable tag registration")


def append_test_ledger(info):
    path = ROOT / "outputs" / "v3" / "test_ledger.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(str(path) + ".lock"):
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(info, sort_keys=True, allow_nan=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--method", choices=["lk", "raft", "hybrid", "velnet"], required=True)
    ap.add_argument("--hybrid-mode", choices=["refine", "agree", "refine_agree"], default="agree")
    ap.add_argument("--raft-resize", choices=["checkpoint", "min128"], default="checkpoint")
    ap.add_argument("--velocity-aggregate", choices=["original", "quantiles"], default="original")
    ap.add_argument("--checkpoint")
    ap.add_argument("--bin", choices=["none", "to10m", "to20m"], default="none")
    ap.add_argument("--flow-filter", default="none")
    ap.add_argument("--noise-scale", type=float, default=1.0)
    ap.add_argument("--split", choices=list(COUNTS), default="val600")
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--config", default=str(ROOT / "configs" / "v2.json"))
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "v2"))
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--limit", type=int, help="rejected: evaluation always uses the full split")
    args = ap.parse_args()
    safe_tag(args.tag)
    if args.raft_resize != "checkpoint" and args.method not in ("raft", "hybrid"):
        raise SystemExit("--raft-resize min128 is only valid for raft/hybrid")
    if args.velocity_aggregate != "original" and args.method not in ("lk", "raft", "hybrid"):
        raise SystemExit("--velocity-aggregate quantiles is only valid for lk/raft/hybrid")
    if args.limit is not None:
        raise SystemExit("--limit is forbidden for fixed evaluation")
    if args.split == "test" and not args.final:
        raise SystemExit("TEST requires --final")
    if args.final and (args.split != "test" or args.noise_scale != 1.0):
        raise SystemExit("final evaluation requires test and original noise")
    if args.method != "lk" and not args.checkpoint:
        raise SystemExit("this method requires --checkpoint")
    if args.flow_filter not in FILTERS and not args.flow_filter.startswith("learned:"):
        raise SystemExit("unknown flow filter")
    require_fixed_data_dir(args.data_dir)
    verification = verify_fixed()
    split = SeqSplit(args.data_dir, args.split)
    binding = input_binding(args.split, split.meta, verification)
    cfg = load_config(args.config)
    weights = {}
    completion = None
    vel_model = model = None
    checkpoint_sha = None
    if args.checkpoint:
        checkpoint_sha = sha256_file(args.checkpoint)
        weights[str(Path(args.checkpoint).resolve())] = checkpoint_sha
    if args.method == "lk":
        flow_fn = lk_flow_fn(cfg)
    elif args.method == "velnet":
        from plume_wind.nets import apply_vel, load_aux
        vel_model, ck = load_aux(args.checkpoint, args.device)
        if ck["task"] != "vel" or ck.get("_checkpoint_sha256") != checkpoint_sha:
            raise ValueError("velnet checkpoint/proof differs")
        completion = {"completion_sha256": ck["_completion_sha256"]}
    else:
        from plume_wind.raft_model import load_checkpoint
        from plume_wind.v2 import hybrid_flow_fn
        completion = require_raft_complete(args.checkpoint, checkpoint_sha)
        model, ck_cfg, ck = load_checkpoint(args.checkpoint, args.device)
        cfg["raft"] = ck_cfg["raft"]
        flow_fn = raft_input_flow_fn(model, cfg, args.device, args.raft_resize)
        if args.method == "hybrid":
            flow_fn = hybrid_flow_fn(flow_fn, cfg, args.hybrid_mode)
    flow_filter = denoiser = None
    filter_sha = None
    if args.flow_filter.startswith("learned:"):
        from plume_wind.nets import apply_denoise, load_aux
        filter_path = args.flow_filter.split(":", 1)[1]
        filter_sha = sha256_file(filter_path)
        weights[str(Path(filter_path).resolve())] = filter_sha
        denoiser, dck = load_aux(filter_path, args.device)
        if dck["task"] != "denoise" or dck.get("_checkpoint_sha256") != filter_sha:
            raise ValueError("denoiser checkpoint/proof differs")
        flow_filter = lambda frames: apply_denoise(denoiser, frames, args.device)
    elif args.flow_filter != "none":
        flow_filter = lambda frames: apply_filter(args.flow_filter, frames)
    variants_fn = velocity_variants
    rules = variant_rules()
    if args.velocity_aggregate == "quantiles":
        from plume_wind.velocity_quantiles import quantile_variant_rules, velocity_quantile_variants
        variants_fn, rules = velocity_quantile_variants, quantile_variant_rules()
    code = velocity_code(args.method, args.flow_filter, vel_model or model, denoiser, args.raft_resize, args.velocity_aggregate)
    profile = {"method": args.method, "checkpoint_sha256": checkpoint_sha,
               "flow_filter": "learned" if args.flow_filter.startswith("learned:") else args.flow_filter,
               "flow_filter_sha256": filter_sha, "bin": args.bin, "noise_scale": args.noise_scale,
               "hybrid_mode": args.hybrid_mode if args.method == "hybrid" else None,
               "config": cfg, "velocity_code_sha256": code, "variant_rules": rules}
    if args.raft_resize != "checkpoint":
        profile["raft_resize"] = args.raft_resize
    if args.velocity_aggregate != "original":
        profile["velocity_aggregate"] = args.velocity_aggregate
    signature = register_profile(args.tag, args.noise_scale, profile)
    out = ROOT / "outputs" / "v3" / "velocity" / (args.split + noise_suffix(args.noise_scale)) / f"{args.tag}.json"
    with file_lock(str(out) + ".lock", nonblocking=True):
        if out.exists():
            old = validate_table(json.loads(out.read_text(encoding="utf-8")), binding, args.tag, args.noise_scale)
            if old["profile_sha256"] != signature or args.final:
                raise ValueError("velocity output already exists or differs; final calls are never repeated")
            print(json.dumps({"status": "already_complete", "output": str(out), "sha256": sha256_file(out)}))
            return
        assert_weights_unchanged(weights)
        columns = {}
        for i in range(len(split)):
            meta = split.meta[i]
            frames = split.noisy_frames(i)
            if args.noise_scale != 1.0:
                clean = split.clean[i].astype(np.float32)
                frames = clean + args.noise_scale * (frames - clean)
            if vel_model is not None:
                k = bin_factor(args.bin, meta["gsd_m"])
                frames = bin_frames(frames, k)
                if flow_filter is not None:
                    frames = np.asarray(flow_filter(frames), dtype=np.float32)
                times = meta["frame_times_s"]
                pairs = [flow_to_velocity(*apply_vel(vel_model, frames[a], frames[a + 1], args.device),
                                          meta["gsd_m"] * k, times[a + 1] - times[a])
                         for a in range(len(times) - 1)]
                one = [float(np.mean([x[0] for x in pairs])), float(np.mean([x[1] for x in pairs]))]
                one = one if all(math.isfinite(x) for x in one) else None
                values = {key: one for key in profile["variant_rules"]}
            else:
                values = variants_fn(frames, meta["frame_times_s"], meta["gsd_m"], flow_fn, args.bin, flow_filter)
            for key, value in values.items():
                columns.setdefault(key, []).append(value)
            if (i + 1) % 100 == 0:
                print(f"{args.tag}: {i + 1}/{len(split)}", flush=True)
        assert_weights_unchanged(weights)
        if verify_fixed()["eval_fingerprint"] != binding["eval_fingerprint"]:
            raise RuntimeError("evaluation inputs changed during inference")
        if velocity_code(args.method, args.flow_filter, vel_model or model, denoiser, args.raft_resize, args.velocity_aggregate) != code:
            raise RuntimeError("method source changed during inference")
        info = {"schema": TABLE_SCHEMA, "status": "complete", "tag": args.tag, "split": args.split,
                "method": args.method, "bin": args.bin, "flow_filter": args.flow_filter, "noise_scale": args.noise_scale,
                "hypothesis": args.noise_scale != 1.0, "source_kind": "synthetic", "utc": now(),
                "samples": len(split), "input_binding": binding, "profile": profile, "profile_sha256": signature,
                "checkpoint": args.checkpoint, "checkpoint_sha256": checkpoint_sha, "completion": completion,
                "script_sha256": sha256_file(__file__), "variants": columns}
        if args.raft_resize != "checkpoint":
            info["raft_resize"] = args.raft_resize
        if args.velocity_aggregate != "original":
            info["velocity_aggregate"] = args.velocity_aggregate
        validate_table(info, binding, args.tag, args.noise_scale)
        atomic_json(out, info)
        if args.split == "test":
            append_test_ledger({**{k: value for k, value in info.items() if k != "variants"},
                                "stage": "velocity", "output": str(out), "output_sha256": sha256_file(out)})
        print(json.dumps({"status": "complete", "output": str(out), "samples": len(split), "sha256": sha256_file(out)}))


if __name__ == "__main__":
    main()
