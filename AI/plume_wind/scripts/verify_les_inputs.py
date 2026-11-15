"""Append-only LES dataset registration and read-only verification.

API: verify_inputs(project, required_splits=(), register=False) returns protocol_uid,
split_fingerprints, counts, fixed_files and training_files. There is deliberately no
global fingerprint of future/uncreated evaluation splits. Bind models to protocol_uid,
the les_cal fingerprint and their explicit training-file subset.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from plume_wind.les import canonical_sha, file_sha  # noqa: E402

SCHEMA = "plume_wind_les_fixed_inputs_v1"
GOAL_SHA256 = "6053ec3a47982376c31b98bb90ef473d332a1636d7e70ec76c3ad988696339d4"
PROTOCOL = {"schema": "plume_wind_les_protocol_v1", "goal_sha256": GOAL_SHA256}
PROTOCOL_UID = canonical_sha(PROTOCOL)
COUNTS = {"les_cal": 300, "les_val": 600, "les_test": 250,
          **{f"les_{part}_n{noise:03d}": 300 for part in ("tval", "ttest") for noise in (25, 50, 100, 200)}, "gf5": 60}
ADDENDUM_SHA256 = "b229b5fb8af30bed266690bc77272e7547c92a87fbe4022654a9cad1d4d137e5"
COUNTS.update({f"les_{part}_{suffix}": n for part, n in (("cal", 300), ("val", 600), ("test", 250))
               for suffix in ("rb", "rb_native")})
COUNTS.update({f"les_{part}_empty": 300 for part in ("cal", "val", "test")})
COUNTS.update({f"les_{part}_rb_n{noise:03d}": 300 for part in ("tval", "ttest") for noise in (25, 50, 100, 200)})
COUNTS.update({f"les_{part}_rb_native": 300 for part in ("tval", "ttest")})
TRAIN_PATTERN = r"aux_train_(?:(?:rb|empty)_)?[0-9]{3,}"
NOISE_FIELDS = {"snr", "noise_mode", "noise_sigma_ppm_m", "clutter_sigma_ppm_m"}


def is_empty(name):
    return name in {"les_cal_empty", "les_val_empty", "les_test_empty"} or bool(re.fullmatch(r"aux_train_empty_[0-9]{3,}", name))


def is_background(name):
    return "_rb" in name or is_empty(name)


class ProtocolError(ValueError):
    pass


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".les_", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(value, fh, sort_keys=True, indent=1, allow_nan=False)
            fh.write("\n"); fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if Path(tmp).exists():
            Path(tmp).unlink()


@contextlib.contextmanager
def registry_lock(project):
    directory = Path(project) / "verification"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "les_registry.lock"
    deadline = time.monotonic() + 120
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.write(fd, str(os.getpid()).encode()); os.close(fd)
            break
        except FileExistsError:
            if time.monotonic() > deadline:
                raise ProtocolError("LES registry lock is held; preserve evidence, do not delete another writer's lock")
            time.sleep(0.1)
    try:
        yield
    finally:
        path.unlink()


def _paths(project, name):
    project = Path(project)
    if name == "gf5":
        folder, stem = project / "data/external", "gf5_seq"
    elif name in COUNTS:
        folder, stem = project / "data/les", f"{name}_seq"
    elif re.fullmatch(TRAIN_PATTERN, name):
        folder, stem = project / "data/les", name
    else:
        raise ProtocolError(f"unknown LES dataset name: {name}")
    return folder / f"{stem}.npz", folder / f"{stem}.meta.jsonl", folder / "generation" / f"{name}.json"


def _file(project, path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ProtocolError(f"missing/nonregular registered input: {path}")
    try:
        relative = path.resolve().relative_to(Path(project).resolve()).as_posix()
    except ValueError as exc:
        raise ProtocolError("dataset input lies outside the project") from exc
    return relative, {"sha256": file_sha(path), "bytes": path.stat().st_size}


def _role(name):
    if name.startswith("aux_train_"):
        return "train"
    if name == "les_cal" or name.startswith("les_cal_"):
        return "cal"
    if name == "les_val" or name.startswith(("les_val_", "les_tval_")):
        return "val"
    if name == "les_test" or name.startswith(("les_test_", "les_ttest_")):
        return "test"
    return "external"


def _background_binding(project, name, receipt, meta, payload, *, allow_test_fixtures=False):
    """Bind real texture by full flightline; never refresh a paired plain entry."""
    from plume_wind.backgrounds import verify_catalog, validate_noise_proof
    if receipt.get("addendum_sha256") != ADDENDUM_SHA256:
        raise ProtocolError("real-background cohort lacks the addendum authority")
    catalog = verify_catalog(project)
    bg = receipt.get("background", {})
    role = _role(name)
    if (bg.get("role") != role or bg.get("catalog_sha256") != catalog["catalog_sha256"]
            or bg.get("split_sha256") != catalog["split_sha256"]):
        raise ProtocolError("background catalogue/split/role differs from the generation binding")
    validate_noise_proof(bg.get("noise_decomposition"))
    if bg["noise_decomposition"].get("test_only") is True and not allow_test_fixtures:
        raise ProtocolError("artificial real-noise proof is ineligible")
    expected_mode = "native" if name.endswith("_native") else "scaled"
    if bg.get("amplitude") != expected_mode:
        raise ProtocolError("background amplitude does not match the named cohort")
    flights, asset_roles, crop_roles = {}, {}, {}
    for r, names in catalog["flightlines"].items():
        for flight in names:
            if flight in flights and flights[flight] != r:
                raise ProtocolError("background flightline crosses roles")
            flights[flight] = r
    for asset in catalog["assets"]:
        if flights.get(asset["flightline"]) != asset["role"]:
            raise ProtocolError("background asset flightline/role mismatch")
        h = asset["sha256"]
        if h in asset_roles and asset_roles[h] != asset["role"]:
            raise ProtocolError("identical source asset crosses background roles")
        asset_roles[h] = asset["role"]
    crops = {}
    for crop in catalog["crops"]:
        if crop["id"] in crops or flights.get(crop["flightline"]) != crop["role"]:
            raise ProtocolError("background crop identity/role mismatch")
        h = crop["sha256"]
        if h in crop_roles and crop_roles[h] != crop["role"]:
            raise ProtocolError("identical background crop crosses roles")
        crop_roles[h] = crop["role"]; crops[crop["id"]] = crop
    used = set()
    for row in meta:
        b = row.get("background", {})
        crop = crops.get(b.get("crop_id"))
        if (crop is None or crop["role"] != role or b.get("role") != role
                or b.get("crop_index") != crop["index"] or b.get("crop_sha256") != crop["sha256"]
                or b.get("flightline") != crop["flightline"] or b.get("tile") != crop["tile"]
                or b.get("asset_sha256s") != crop["asset_sha256s"]
                or b.get("amplitude") != expected_mode or b.get("same_background_all_frames") is not True
                or b.get("noise_proof_sha256") != canonical_sha(bg["noise_decomposition"])):
            raise ProtocolError("ordered background sample/crop/noise provenance mismatch")
        used.update(crop["asset_sha256s"].values())
        target = re.fullmatch(r"les_(?:tval|ttest)_rb_n(025|050|100|200)", name)
        if target and (not 100 <= row.get("emission_mean_kgph", -1) <= 200
                       or not np.isclose(b.get("requested_noise_sigma_ppm_m", -1), float(target.group(1)), rtol=1e-7)):
            raise ProtocolError("RB target Q/requested noise differs from the named sensor regime")
    if sorted(used) != bg.get("asset_sha256s"):
        raise ProtocolError("generation did not bind exactly the used background assets")
    paired = receipt.get("paired_plain")
    if is_empty(name):
        if (paired is not None or receipt.get("runs") or np.any(payload["clean"] != 0)
                or any(m.get("emission_mean_kgph") != 0 or m.get("emission_kgph") != 0
                       or m.get("motion_truth") != "absent_no_plume" or m.get("no_plume") is not True
                       or m.get("source_kind") != "real_background_only" or m.get("les_role") != role for m in meta)):
            raise ProtocolError("empty cohorts require Q=0, zero clean frames and explicitly absent motion truth")
        if role != "train":
            ids = [m["background"]["crop_id"] for m in meta]
            half = len(meta) // 2
            if (len(set(ids)) != len(ids) or [m["background"].get("empty_selection") for m in meta]
                    != ["random"] * half + ["strongest_artifact"] * half):
                raise ProtocolError("empty evaluation must retain the disjoint half-random/half-strong population")
    else:
        registry = _read_registry(project)
        if not isinstance(paired, dict) or paired.get("name") not in registry["entries"]:
            raise ProtocolError("real-background positives require an already registered paired plain cohort")
        base = registry["entries"][paired["name"]]
        if _role(name) != "train":
            if name.startswith(("les_tval_", "les_ttest_")):
                part = "tval" if name.startswith("les_tval_") else "ttest"
                expected_base = f"les_{part}_n025" if name.endswith("_native") else f"les_{part}_n{name.rsplit('n', 1)[1]}"
            else:
                expected_base = "les_" + role
            if paired["name"] != expected_base:
                raise ProtocolError("RB cohort was paired to a different frozen sensor population")
        if is_background(paired["name"]) or base["role"] != role or base["samples"] != len(meta):
            raise ProtocolError("paired plain cohort role/population differs")
        pz, pm, _ = _paths(project, paired["name"])
        if paired != {"name": paired["name"], "fingerprint": base["fingerprint"],
                      "npz_sha256": file_sha(pz), "meta_sha256": file_sha(pm)}:
            raise ProtocolError("paired plain bytes/fingerprint differ from the frozen source")
        original_meta = [json.loads(line) for line in pm.read_text(encoding="utf-8").splitlines()]
        omit = NOISE_FIELDS | {"background"}
        if [{k: v for k, v in m.items() if k not in omit} for m in meta] != [
                {k: v for k, v in m.items() if k not in omit} for m in original_meta]:
            raise ProtocolError("paired positive labels/source/GSD/times/order changed")
        with np.load(pz, allow_pickle=False) as original:
            for key in ("clean", "flow", "flow_bw"):
                if key not in original.files:
                    if key in payload:
                        raise ProtocolError("RB cohort invented an unprovided motion target")
                    continue
                a, b = original[key], payload[key]
                if a.dtype != b.dtype or a.shape != b.shape or a.tobytes() != b.tobytes():
                    raise ProtocolError("paired clean/motion truth arrays changed")
        if receipt.get("runs") != base["runs"] or receipt.get("config_sha256") != base["generation_config_sha256"]:
            raise ProtocolError("paired LES physical provenance changed")
    paths = [Path(project) / "data/backgrounds" / x for x in ("background_catalog.json", "background_split.json", "crops.npz")]
    noise_path = Path(project) / "data/backgrounds/noise_decomposition.json"
    if not allow_test_fixtures or noise_path.exists():
        if (file_sha(noise_path) != "5a8c27eb0d46c61d5f9e69f08cb3125677b29e3812e95d71028490eb0a8aebf5"
                or json.loads(noise_path.read_text(encoding="utf-8")) != bg["noise_decomposition"]):
            raise ProtocolError("real-noise decomposition differs from the frozen measured proof")
        paths.append(noise_path)
    paths += [Path(project) / asset["project_path"] for asset in catalog["assets"] if asset["sha256"] in used]
    return {"addendum_sha256": ADDENDUM_SHA256, "background": bg, "paired_plain": paired,
            "empty": is_empty(name), "background_order_sha256": canonical_sha([
                {k: m["background"][k] for k in ("crop_id", "crop_sha256", "seed_entropy")} for m in meta])}, dict(_file(project, p) for p in paths)


def _build_entry(project, name, *, allow_test_fixtures=False):
    npz, meta_path, receipt_path = _paths(project, name)
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        meta = [json.loads(line) for line in meta_path.read_text(encoding="utf-8").splitlines()]
    except (OSError, ValueError) as exc:
        raise ProtocolError(f"missing/invalid generation receipt or metadata: {name}") from exc
    fixture = receipt.get("test_only") is True
    if receipt.get("schema") != "plume_wind_les_generation_v1" or receipt.get("status") != "complete" or receipt.get("protocol_uid") != PROTOCOL_UID:
        raise ProtocolError(f"invalid LES generation completion receipt: {name}")
    if fixture and not allow_test_fixtures:
        raise ProtocolError("artificial dataset cannot be registered for production")
    n = len(meta)
    if not n or any(m.get("index") != i for i, m in enumerate(meta)):
        raise ProtocolError("metadata must contain exactly one row per ordered index")
    if name in COUNTS and n != COUNTS[name] and not fixture:
        raise ProtocolError(f"{name} requires all {COUNTS[name]} samples; got {n}")
    if receipt.get("name") != name or receipt.get("samples") != n or receipt.get("role") != _role(name):
        raise ProtocolError("generation receipt count/name/role mismatch")
    files = dict(_file(project, p) for p in (npz, meta_path, receipt_path))
    for p in (npz, meta_path):
        if receipt.get("files", {}).get(p.name) != file_sha(p):
            raise ProtocolError("generation artifact does not match completion receipt")
    run_bindings = receipt.get("runs", {})
    if name != "gf5" and not is_empty(name):
        if not run_bindings or any(r.get("role") != _role(name) for r in run_bindings.values()):
            raise ProtocolError("generation includes missing/wrong-role run bindings")
        if any(m.get("les_run_id") not in run_bindings or m.get("les_role") != _role(name) or m.get("source_kind") != "les_synthetic" for m in meta):
            raise ProtocolError("metadata run provenance does not match generation receipt")
        for run in run_bindings.values():
            if run.get("test_only") and not allow_test_fixtures:
                raise ProtocolError("mock run found in production receipt")
            if run.get("schema") != "plume_wind_les_run_acceptance_v1" or not run.get("check_sha256"):
                raise ProtocolError("physical run check is missing from the dataset receipt")
            if not all(k in run.get("files", {}) for k in ("run.json", "column.npy", "flux_x.npy", "flux_y.npy")):
                raise ProtocolError("run receipt does not bind all true column/flux fields")
            if run.get("fingerprint") != canonical_sha(run["files"]):
                raise ProtocolError("run source/truth fingerprint mismatch")
            if not fixture and (run.get("test_only") is not False or str(run.get("model", "")).lower() not in ("microhh", "palm", "wrf-les", "wrf_les")
                                or not re.fullmatch(r"[0-9a-fA-F]{7,64}", str(run.get("model_commit", "")))):
                raise ProtocolError("production dataset lacks pinned physical-LES run eligibility")
    elif name == "gf5":
        if len(receipt.get("external_source_files", {})) != 10 or {m.get("source_kind") for m in meta} != {"external_simulation"}:
            raise ProtocolError("GF5 requires ten bound external simulations")
        groups = {}
        for row in meta:
            groups[row.get("external_file")] = groups.get(row.get("external_file"), 0) + 1
        if len(groups) != 10 or set(groups.values()) != {6}:
            raise ProtocolError("GF5 requires exactly six windows from each of ten simulations")
    with np.load(npz, allow_pickle=False) as z:
        required = ({"clean", "flow", "noisy"} if is_background(name) else {"clean", "flow"}) if _role(name) == "train" else {"clean", "noisy", "flow", "flow_bw"}
        if set(z.files) != required:
            raise ProtocolError(f"unexpected array schema for {name}: {z.files}")
        clean = z["clean"]
        if clean.shape != (n, 3, 128, 128) or clean.dtype != np.float32 or not np.isfinite(clean).all():
            raise ProtocolError("clean scenes must be complete finite float32[N,3,128,128]")
        scene_hash = hashlib.sha256(clean.tobytes(order="C")).hexdigest()
        clean_samples = [hashlib.sha256(scene.tobytes(order="C")).hexdigest() for scene in clean]
        if z["flow"].shape != (n, 2, 2, 128, 128) or not (np.isnan(z["flow"]).all() if is_empty(name) else np.isfinite(z["flow"]).all()):
            raise ProtocolError("invalid weak forward-flow shape")
        if "noisy" in required and (z["noisy"].shape != clean.shape or z["noisy"].dtype != np.float32 or not np.isfinite(z["noisy"]).all()):
            raise ProtocolError("invalid complete noisy scenes")
        if "flow_bw" in required and (z["flow_bw"].shape != (n, 2, 2, 128, 128) or not np.isnan(z["flow_bw"]).all()):
            raise ProtocolError("LES/GF5 have no backward truth: every backward value must be NaN")
        background_binding = None
        if is_background(name):
            background_binding, background_files = _background_binding(project, name, receipt, meta, z,
                                                                       allow_test_fixtures=allow_test_fixtures)
            files.update(background_files)
    scene_meta = [{k: v for k, v in m.items() if k not in NOISE_FIELDS} for m in meta]
    scene_fp = canonical_sha({"clean_sha256": scene_hash, "ordered_scene_metadata": scene_meta})
    target = re.fullmatch(r"les_(tval|ttest)_n(025|050|100|200)", name)
    if target:
        sigma = float(target.group(2))
        if any(not 100 <= m.get("emission_mean_kgph", -1) <= 200 or m.get("noise_mode") != "absolute_ppm_m"
               or not np.isclose(m.get("noise_sigma_ppm_m", -1), sigma, rtol=1e-7) for m in meta):
            raise ProtocolError("target Q/noise does not match the frozen target regime")
    entry = {"name": name, "role": _role(name), "samples": n, "test_only": fixture, "files": files,
             "scene_fingerprint": scene_fp, "clean_sample_sha256": clean_samples,
             "runs": run_bindings, "generation_sources": receipt.get("source_files", {}),
             "generation_config_sha256": receipt.get("config_sha256")}
    if background_binding is not None:
        entry.update(background_binding)
    entry["fingerprint"] = canonical_sha(entry)
    return entry


def _audit_entries(entries, *, allow_test_fixtures=False):
    runs, seeds, columns, scenes = {}, {}, {}, {}
    for name, entry in entries.items():
        if entry.get("name") != name or entry.get("role") != _role(name):
            raise ProtocolError("registered split name/role mismatch")
        if name not in COUNTS and not re.fullmatch(TRAIN_PATTERN, name):
            raise ProtocolError("unknown registered dataset name")
        unsigned = {k: v for k, v in entry.items() if k != "fingerprint"}
        if entry.get("fingerprint") != canonical_sha(unsigned):
            raise ProtocolError("registered entry fingerprint mismatch")
        if entry.get("test_only") and not allow_test_fixtures:
            raise ProtocolError("fixture registry is not production input")
        if not entry.get("test_only") and name in COUNTS and entry.get("samples") != COUNTS[name]:
            raise ProtocolError("frozen population count differs from the protocol")
        if len(entry.get("clean_sample_sha256", [])) != entry.get("samples"):
            raise ProtocolError("registered clean scene order/count is incomplete")
        if is_background(name) and (entry.get("addendum_sha256") != ADDENDUM_SHA256
                                   or entry.get("empty") is not is_empty(name)):
            raise ProtocolError("registered real-background authority/type mismatch")
        for digest in (() if is_empty(name) else entry.get("clean_sample_sha256", [])):
            role = entry["role"]
            if role != "external" and digest in scenes and scenes[digest] != role:
                raise ProtocolError("identical clean scene shared between different LES roles")
            if role != "external":
                scenes[digest] = role
        for run_id, run in entry["runs"].items():
            if run.get("run_id") != run_id or run.get("role") != entry["role"]:
                raise ProtocolError("registered run identity/role mismatch")
            if run_id in runs and runs[run_id] != run:
                raise ProtocolError(f"run identity changed after earlier registration: {run_id}")
            runs[run_id] = run
            seed, role = run["seed"], run["role"]
            if seed in seeds and seeds[seed] != role:
                raise ProtocolError("LES seed is shared between different roles")
            seeds[seed] = role
            col = run["files"]["column.npy"]["sha256"]
            if col in columns and columns[col] != role:
                raise ProtocolError("tracer realization is shared between different roles")
            columns[col] = role
    for part in ("tval", "ttest"):
        quartet = [entries[k] for k in entries if k.startswith(f"les_{part}_n")]
        if len({e["scene_fingerprint"] for e in quartet}) > 1:
            raise ProtocolError("target noise levels do not contain identical clean scenes/Q/GSD/times/order")
        if len({canonical_sha([e["generation_sources"], e["generation_config_sha256"], e["runs"]]) for e in quartet}) > 1:
            raise ProtocolError("target scenes were produced from different source/config/run versions")
        rb = [entries[k] for k in entries if k.startswith(f"les_{part}_rb_")]
        if len({canonical_sha(e["clean_sample_sha256"]) for e in rb}) > 1 or len({e["background_order_sha256"] for e in rb}) > 1:
            raise ProtocolError("RB target variants must share clean scenes and ordered background/noise draws")
    return {"runs": len(runs), "run_ids_by_role": {r: sorted(k for k, v in runs.items() if v["role"] == r)
                                                   for r in ("train", "cal", "val", "test")},
            "coverage_by_role": {role: {"count": sum(v["role"] == role for v in runs.values()),
                "tiers": sorted({str(v.get("tier")) for v in runs.values() if v["role"] == role}),
                "stabilities": sorted({str(v.get("stability")) for v in runs.values() if v["role"] == role}),
                "actual_transport_mps": sorted(v["bulk_speed_mps"] for v in runs.values() if v["role"] == role and "bulk_speed_mps" in v)}
                for role in ("train", "cal", "val", "test")},
            "cross_role_seed_overlap": 0, "cross_role_column_overlap": 0, "cross_role_clean_scene_overlap": 0}


def _read_registry(project, *, allow_empty=False):
    path = Path(project) / "data/les/les_fixed_manifest.json"
    if not path.exists() and allow_empty:
        return {"schema": SCHEMA, "protocol": PROTOCOL, "protocol_uid": PROTOCOL_UID, "entries": {}}
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProtocolError("LES registry is absent/invalid; explicit first registration is required") from exc
    if m.get("schema") != SCHEMA or m.get("protocol") != PROTOCOL or m.get("protocol_uid") != PROTOCOL_UID or not isinstance(m.get("entries"), dict):
        raise ProtocolError("LES registry protocol identity mismatch")
    return m


def _verify_files(project, registry):
    for entry in registry["entries"].values():
        for rel, expected in entry["files"].items():
            path = Path(project) / rel
            actual_rel, actual = _file(project, path)
            if actual_rel != rel or actual != expected:
                raise ProtocolError(f"frozen LES input changed: {rel}; expected hashes must never be refreshed")


def _verify_legacy(project):
    # The new namespace never refreshes or replaces the original V3 baseline.
    from verify_v3_inputs import verify_inputs as verify_v3
    try:
        result = verify_v3(project)
    except (OSError, ValueError) as exc:
        raise ProtocolError(f"preserved V3 input verification failed: {exc}") from exc
    if result.get("status") != "verified":
        raise ProtocolError("the original V3 verifier did not validate preserved data/v2")
    return result["eval_fingerprint"]


def verify_inputs(project, required_splits=(), register=False, *, allow_test_fixtures=False, require_registered_pool=False):
    project = Path(project).resolve()
    legacy_fingerprint = None
    if register:
        names = list(register) if register is not True else [name for name in COUNTS if _paths(project, name)[0].exists()]
        if register is True:
            names += [p.stem for p in sorted((project / "data/les").glob("aux_train_*.npz"))]
        with registry_lock(project):
            registry = _read_registry(project, allow_empty=True)
            _verify_files(project, registry)
            _audit_entries(registry["entries"], allow_test_fixtures=allow_test_fixtures)
            for name in names:
                candidate = _build_entry(project, name, allow_test_fixtures=allow_test_fixtures)
                previous = registry["entries"].get(name)
                if previous is not None and previous != candidate:
                    raise ProtocolError(f"refusing to replace frozen LES entry: {name}")
                registry["entries"][name] = candidate
            _audit_entries(registry["entries"], allow_test_fixtures=allow_test_fixtures)
            if not allow_test_fixtures:
                legacy_fingerprint = _verify_legacy(project)
            atomic_json(project / "data/les/les_fixed_manifest.json", registry)
    registry = _read_registry(project)
    _verify_files(project, registry)
    audit = _audit_entries(registry["entries"], allow_test_fixtures=allow_test_fixtures)
    if not allow_test_fixtures and legacy_fingerprint is None:
        legacy_fingerprint = _verify_legacy(project)
    missing = set(required_splits) - registry["entries"].keys()
    if missing:
        raise ProtocolError(f"required LES splits are not yet registered: {sorted(missing)}")
    fixed, training = {}, {}
    for name, entry in registry["entries"].items():
        (training if _role(name) == "train" else fixed).update(entry["files"])
    # Later roles may be publishing concurrently. Unregistered files are never
    # returned as model inputs, but must not invalidate an older bound cohort.
    # New trainer admission may additionally require a fully registered pool.
    known = set(fixed) | set(training)
    unregistered = []
    for folder in (project / "data/les", project / "data/external"):
        for p in folder.glob("*.npz"):
            if p.name.startswith(("les_", "aux_train_", "gf5_")) and p.relative_to(project).as_posix() not in known:
                unregistered.append(p.relative_to(project).as_posix())
    if require_registered_pool and unregistered:
        raise ProtocolError(f"unregistered canonical datasets: {sorted(unregistered)}")
    return {"status": "verified", "schema": SCHEMA, "protocol_uid": PROTOCOL_UID, "protocol": PROTOCOL,
            "split_fingerprints": {k: v["fingerprint"] for k, v in registry["entries"].items() if _role(k) != "train"},
            "scene_fingerprints": {k: v["scene_fingerprint"] for k, v in registry["entries"].items() if _role(k) != "train"},
            "counts": {k: v["samples"] for k, v in registry["entries"].items()},
            "fixed_files": fixed, "training_files": training, "training_fingerprints": {
                k: v["fingerprint"] for k, v in registry["entries"].items() if _role(k) == "train"},
            "run_audit": audit, "legacy_eval_fingerprint": legacy_fingerprint, "unregistered_files": sorted(unregistered),
            "test_only": any(e["test_only"] for e in registry["entries"].values())}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--project", default=str(ROOT))
    ap.add_argument("--register", action="append", default=[])
    ap.add_argument("--require", action="append", default=[])
    args = ap.parse_args()
    try:
        result = verify_inputs(args.project, args.require, args.register)
    except (OSError, ValueError) as exc:
        print(json.dumps({"status": "failed", "error": str(exc)})); raise SystemExit(1)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
