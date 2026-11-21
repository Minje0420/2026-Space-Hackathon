"""Create paired validation-role fixed-interval sensitivity sets, outside the main run.

Only explicit copied val inputs are read. No registry, main lock, selection, calibration,
or protected evaluation entry point is invoked. Arrays remain on the server. Every set
is frozen before scoring. NumPy arrays use memory mapping; shared truth arrays avoid
duplicating identical clean/flow data for the seven noise variants.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import sys
import time

for _thread_key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_thread_key] = "1"
os.environ["CUDA_VISIBLE_DEVICES"] = ""

INTERVALS = (2, 4, 6, 8, 12, 16, 20, 24, 30, 40, 50)
BASES = {"target": "les_tval_rb_n025", "general": "les_val_rb"}
SCOPE = "simulation; validation-role sensitivity only; no selection or protected test"
_ROOT = None
_RUNS = None


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def json_write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8", newline="\n") as f:
        json.dump(value, f, indent=2, sort_keys=True, allow_nan=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())


def inside(root, path):
    path = Path(path).resolve()
    if not path.is_relative_to(root.resolve()):
        raise RuntimeError(f"input/output escapes experiment root: {path}")
    return path


def init_worker(root, run_ids):
    global _ROOT, _RUNS
    import numpy as np
    root = Path(root).resolve()
    sys.path.insert(0, str(root / "project/src"))
    from plume_wind.les import Run
    _ROOT, _RUNS = root, {}
    for rid in run_ids:
        path = inside(root, root / "input/les_runs" / rid)
        info = json.loads((path / "run.json").read_text(encoding="utf8"))
        if info["role"] != "val" or info["run_id"] != rid:
            raise RuntimeError("non-val or mismatched explicit run input")
        run = Run(path)
        if run.dt != 2.0:
            raise RuntimeError("fixed interval protocol requires 2s stored output")
        _RUNS[rid] = run


def render_scene(row, indices, run, *, rendered=None, operator=None):
    """Literal clean/flow/pair-truth path from les.draw_sequence, without sampling."""
    import numpy as np
    from scipy import ndimage
    from plume_wind.les import _coords, _rotation, _pixel_operator, render, RESAMPLING
    from plume_wind.synth import PPM_M_TO_KG_M2
    if row.get("les_role") != "val" or row["les_resampling"] != RESAMPLING:
        raise RuntimeError("unapproved role or resampling")
    size, gsd = int(row["size"]), float(row["gsd_m"])
    rot = _rotation(run, float(row["wind_toward_deg"]))
    coords = _coords(run, rot, gsd, size, (row["source_row"], row["source_col"]))
    k = gsd / run.dx
    if operator is None:
        operator = _pixel_operator(run.column.shape[1:], coords, k, rot)
    if rendered is None:
        rendered = {}

    def at(t):
        if t not in rendered:
            rendered[t] = render(run, t, coords, rot, k, operator)
        return rendered[t]

    # The as-run LES release is a scalar constant. Recompute frame emissions from
    # unchanged release scaling instead of copying emission_mean_kgph as truth.
    release_scale = float(row["emission_kgph"]) / (3600.0 * run.q)
    frame_emissions = [run.q * release_scale * 3600.0 for _ in indices]
    emission_mean = float(np.mean(frame_emissions))
    scale = float(row["emission_kgph"]) / 3600.0 / run.q / PPM_M_TO_KG_M2
    clean = np.zeros((3, size, size), dtype=np.float32)
    flow = np.zeros((2, 2, size, size), dtype=np.float32)
    velocity = []
    for j, t in enumerate(indices):
        m, fe, fn = at(t)
        clean[j] = ndimage.gaussian_filter(m * scale, float(row["psf_sigma_px"]), mode="constant")
        if j < 2:
            dt = (indices[j + 1] - t) * run.dt
            ok = m > m.max() * 1e-4
            flow[j, 0][ok] = (fe[ok] / m[ok]) * dt / gsd
            flow[j, 1][ok] = -(fn[ok] / m[ok]) * dt / gsd
            ve, vn = [], []
            for tt in range(t, indices[j + 1] + 1):
                mm, ee, nn = at(tt)
                tot = float(mm.sum(dtype=np.float64))
                if tot > 0:
                    ve.append(float(ee.sum(dtype=np.float64)) / tot)
                    vn.append(float(nn.sum(dtype=np.float64)) / tot)
            velocity.append([float(np.mean(ve)), float(np.mean(vn))] if ve else [float("nan"), float("nan")])
    if not np.isfinite(clean).all() or not np.isfinite(velocity).all():
        raise RuntimeError("new derived sequence has invalid truth; do not silently filter")
    return clean, flow.astype(np.float16), velocity, emission_mean, frame_emissions


def one_scene(job):
    import numpy as np
    from plume_wind.les import _coords, _rotation, _pixel_operator
    family, row = job
    run = _RUNS[row["les_run_id"]]
    start, gsd, size = int(row["les_output_index"][0]), float(row["gsd_m"]), int(row["size"])
    rot = _rotation(run, float(row["wind_toward_deg"]))
    coords = _coords(run, rot, gsd, size, (row["source_row"], row["source_col"]))
    operator = _pixel_operator(run.column.shape[1:], coords, gsd / run.dx, rot)
    rendered = {}
    output = []
    for interval in INTERVALS:
        k = interval // 2
        idx = [start, start + k, start + 2 * k]
        clean, flow, velocity, emission, frame_emissions = render_scene(row, idx, run, rendered=rendered, operator=operator)
        meta = copy.deepcopy(row)
        meta.update({"base_split": BASES[family], "base_index": int(row["index"]),
                     "interval_s": interval, "total_span_s": 2 * interval,
                     "fits_71_4_s": 2 * interval <= 71.4, "fits_88_7_s": 2 * interval <= 88.7,
                     "dt1_s": float(interval), "dt2_s": float(interval),
                     "frame_times_s": [0.0, float(interval), float(2 * interval)],
                     "les_output_index": idx, "plume_velocity_east_north_mps": velocity,
                     "emission_kgph": emission, "emission_mean_kgph": emission,
                     "emission_frame_kgph": frame_emissions,
                     "emission_truth_rule": "mean constant LES release at selected frames times unchanged base emission scaling",
                     "true_displacement_px_per_pair": [float(math.hypot(*v) * interval / gsd) for v in velocity],
                     "true_displacement_px_mean": float(np.mean([math.hypot(*v) * interval / gsd for v in velocity])),
                     "displacement_cap_applied": False, "experiment_scope": SCOPE,
                     "trained_interval_extrapolation": interval < 8})
        output.append((interval, clean, flow, meta))
    return family, int(row["index"]), output


def load_crop(root, row):
    import numpy as np
    from plume_wind.backgrounds import array_sha
    bg = row["background"]
    index = int(bg["crop_index"])
    folder = root / "project/data/backgrounds/val_crops"
    candidates = [folder / f"{index}.npy", folder / f"crop_{index}.npy"]
    crop_map = root / "project/data/backgrounds/crop_map.json"
    if crop_map.is_file():
        entry = json.loads(crop_map.read_text(encoding="utf8"))[str(index)]
        if entry.get("row", {}).get("role", "val") != "val":
            raise RuntimeError("non-val copied crop prohibited")
        candidates.insert(0, inside(root, root / "project" / entry["path"]))
    for path in candidates:
        if path.is_file():
            crop = np.load(inside(root, path), allow_pickle=False)
            if array_sha(crop) != bg["crop_sha256"]:
                raise RuntimeError("copied VAL crop hash mismatch")
            return crop
    raise FileNotFoundError(f"missing explicit val crop {index}; tried {candidates}")


def make_noise(clean, row, crop, proof, sigma):
    import numpy as np
    from plume_wind.backgrounds import compose_background
    entropy = row["background"]["seed_entropy"]
    noise_seed = np.random.SeedSequence(entropy).spawn(3)[1]
    return compose_background(clean, crop, np.random.default_rng(noise_seed), mode="scaled", noise_sigma=sigma, noise_proof=proof)


def check_original(root, family, rows, proof, cases):
    import numpy as np
    base = root / "project/data/les" / (BASES[family] + "_seq.npz")
    chosen = []
    # Include available pixel sizes before adding further examples.
    for gsd in sorted({float(r["gsd_m"]) for r in rows}):
        chosen.append(next(r for r in rows if float(r["gsd_m"]) == gsd))
    for row in rows:
        if len(chosen) >= max(cases, len({float(r["gsd_m"]) for r in rows})):
            break
        if row not in chosen:
            chosen.append(row)
    with np.load(base, allow_pickle=False) as archive:
        # Decompress only necessary fields one at a time, never any protected set.
        original_clean, original_noisy = archive["clean"], archive["noisy"]
        results = []
        for row in chosen:
            run = _RUNS[row["les_run_id"]]
            clean, flow, velocity, emission, _ = render_scene(row, row["les_output_index"], run)
            noisy, mix = make_noise(clean, row, load_crop(root, row), proof, float(row["background"]["requested_noise_sigma_ppm_m"]))
            idx = int(row["index"])
            clean_equal = np.array_equal(clean, original_clean[idx])
            noise_equal = np.array_equal(noisy, original_noisy[idx])
            velocity_delta = float(np.max(np.abs(np.asarray(velocity) - np.asarray(row["plume_velocity_east_north_mps"]))))
            evidence = {"family": family, "base_index": idx, "gsd_m": row["gsd_m"],
                        "clean_byte_equal": clean_equal, "noisy_byte_equal": noise_equal,
                        "clean_max_abs_diff": float(np.max(np.abs(clean - original_clean[idx]))),
                        "noisy_max_abs_diff": float(np.max(np.abs(noisy - original_noisy[idx]))),
                        "velocity_max_abs_diff": velocity_delta,
                        "emission_abs_diff": abs(emission - row["emission_mean_kgph"])}
            results.append(evidence)
            if not clean_equal or not noise_equal or velocity_delta > 1e-12 or evidence["emission_abs_diff"] > 1e-10:
                raise RuntimeError("base-scene exact reconstruction failed: " + json.dumps(evidence))
    return results


def set_specs(family):
    if family == "general":
        return [("A", "base", None)]
    return [("A", f"n{sigma:03d}", sigma) for sigma in (25, 50, 100, 200)] + [("B", f"r{sigma:03d}", sigma) for sigma in (50, 200)]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--noise-proof")
    ap.add_argument("--base-check-cases", type=int, default=5)
    args = ap.parse_args()
    if not 1 <= args.workers <= 8 or args.base_check_cases < 1:
        ap.error("use 1..8 workers and positive original reproduction checks")
    root = Path(args.root).resolve()
    if root.name != "20261116_plume_wind_dt_interval":
        raise RuntimeError("destination must be the dedicated interval experiment folder")
    sys.path.insert(0, str(root / "project/src"))
    import numpy as np
    from plume_wind.backgrounds import validate_noise_proof
    started = time.time()
    out = root / "sets"
    out.mkdir(exist_ok=False)
    json_write(out / "START.json", {"utc_unix": started, "pid": os.getpid(), "workers": args.workers, "scope": SCOPE})
    proof_path = inside(root, Path(args.noise_proof) if args.noise_proof else root / "project/data/backgrounds/noise_decomposition.json")
    proof = json.loads(proof_path.read_text(encoding="utf8"))
    validate_noise_proof(proof)
    rows_by_family = {}
    input_paths = {proof_path}
    for family, base in BASES.items():
        path = root / "project/data/les" / (base + "_seq.meta.jsonl")
        rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
        expected = 300 if family == "target" else 600
        if len(rows) != expected or [r["index"] for r in rows] != list(range(expected)):
            raise RuntimeError("base scene population/order mismatch")
        if any(r["les_role"] != "val" or r["background"]["role"] != "val" for r in rows):
            raise RuntimeError("non-val input prohibited")
        rows_by_family[family] = rows
        input_paths.update([path, path.with_name(base + "_seq.npz")])
        for row in rows:
            crop = root / "project/data/backgrounds/val_crops" / f"{int(row['background']['crop_index'])}.npy"
            input_paths.add(crop)
    run_ids = sorted({r["les_run_id"] for rows in rows_by_family.values() for r in rows})
    for rid in run_ids:
        directory = inside(root, root / "input/les_runs" / rid)
        info = json.loads((directory / "run.json").read_text(encoding="utf8"))
        if info["role"] != "val":
            raise RuntimeError("test-role run read prohibited")
        input_paths.update(directory / n for n in ("run.json", "column.npy", "flux_x.npy", "flux_y.npy"))
    input_paths.update(root / "project" / p for p in ("src/plume_wind/les.py", "src/plume_wind/backgrounds.py", "src/plume_wind/synth.py", "src/plume_wind/geometry.py"))
    input_paths.add(Path(__file__).resolve())
    crop_map_path = root / "project/data/backgrounds/crop_map.json"
    if crop_map_path.is_file():
        input_paths.add(crop_map_path)
    input_hashes = {str(inside(root, p).relative_to(root)): sha(p) for p in sorted(input_paths)}
    json_write(out / "INPUT_HASHES_BEFORE.json", input_hashes)
    init_worker(str(root), run_ids)
    reproduction = []
    for family, rows in rows_by_family.items():
        reproduction += check_original(root, family, rows, proof, args.base_check_cases)
    json_write(out / "BASE_RECONSTRUCTION_CHECK.json", {"scope": SCOPE, "pass": True, "cases": reproduction})
    kept_by_family, dropped = {}, []
    for family, rows in rows_by_family.items():
        kept = []
        for row in rows:
            frames = _RUNS[row["les_run_id"]].frames
            if int(row["les_output_index"][0]) + 50 >= frames:
                dropped.append({"base_split": BASES[family], "base_index": row["index"], "les_run_id": row["les_run_id"],
                                "first_stored_index": row["les_output_index"][0], "frames": frames,
                                "required_last_index": int(row["les_output_index"][0]) + 50,
                                "reason": "50s pairs exceed available stored frames; dropped at every level"})
            else:
                kept.append(row)
        kept_by_family[family] = kept
    json_write(out / "DROPPED_SCENES.json", {"scope": SCOPE, "dropped": dropped,
               "kept": {f: len(r) for f, r in kept_by_family.items()}})
    import csv
    with (out / "dropped_scenes.csv").open("x", newline="", encoding="utf8") as f:
        fields = ["base_split", "base_index", "les_run_id", "first_stored_index", "frames", "required_last_index", "reason"]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(dropped)

    all_sets = []
    for family, kept in kept_by_family.items():
        n = len(kept)
        shared = out / "shared" / family
        shared.mkdir(parents=True)
        shared_maps = {}
        set_maps = {}
        streams = {}
        base_to_dense = {int(r["index"]): i for i, r in enumerate(kept)}
        for interval in INTERVALS:
            data = {}
            for key, dtype, shape in (("clean", "float32", (n, 3, 128, 128)),):
                p = shared / f"i{interval:02d}_{key}.npy"
                data[key] = np.lib.format.open_memmap(p, mode="w+", dtype=dtype, shape=shape)
            shared_maps[interval] = data
            for arm, level, sigma_ref in set_specs(family):
                name = f"les_dt{arm}_{'tval_rb' if family == 'target' else 'val_rb'}_{level}_i{interval:02d}"
                folder = out / name
                folder.mkdir()
                set_maps[(interval, arm, level)] = np.lib.format.open_memmap(folder / "noisy.npy", mode="w+", dtype="float32", shape=(n, 3, 128, 128))
                streams[(interval, arm, level)] = (folder / "metadata.jsonl").open("x", encoding="utf8", newline="\n")
                manifest = {"name": name, "arm": arm, "noise_level": level, "sigma_ref": sigma_ref,
                            "interval_s": interval, "total_span_s": 2 * interval, "samples": n,
                            "scope": SCOPE, "base_split": BASES[family], "family": family,
                            "metadata": str((folder / "metadata.jsonl").relative_to(root)),
                            "arrays": {key: str((shared / f"i{interval:02d}_{key}.npy").relative_to(root)) for key in ("clean",)},
                            "noise_rule": "sigma_ref*sqrt(20/interval); assumed sensor law" if arm == "B" else "fixed target absolute sigma or fixed original general sigma"}
                manifest["arrays"]["noisy"] = str((folder / "noisy.npy").relative_to(root))
                json_write(folder / "SET.json", manifest)
                all_sets.append(manifest)
        # imap preserves base order, making the metadata and arrays stable.
        with mp.get_context("spawn").Pool(args.workers, initializer=init_worker, initargs=(str(root), run_ids)) as pool:
            for family_out, base_index, output in pool.imap(one_scene, [(family, row) for row in kept], chunksize=1):
                dense = base_to_dense[base_index]
                base_row = kept[dense]
                crop = load_crop(root, base_row)
                for interval, clean, flow, meta in output:
                    shared_maps[interval]["clean"][dense] = clean
                    for arm, level, sigma_ref in set_specs(family):
                        sigma = float(base_row["background"]["requested_noise_sigma_ppm_m"]) if family == "general" else float(sigma_ref)
                        if arm == "B":
                            sigma *= math.sqrt(20.0 / interval)
                        noisy, evidence = make_noise(clean, base_row, crop, proof, sigma)
                        key = (interval, arm, level)
                        set_maps[key][dense] = noisy
                        row = copy.deepcopy(meta)
                        row.update({"index": dense, "arm": arm, "noise_level": level, "sigma_ref_ppm_m": sigma_ref,
                                    "noise_sigma_ppm_m": evidence["realized_robust_sigma_ppm_m"],
                                    "snr": float(np.percentile(clean, 99.9)) / evidence["realized_robust_sigma_ppm_m"]})
                        row["background"] = {**base_row["background"], **evidence}
                        row["noise_coupled_sensor_assumption"] = arm == "B"
                        streams[key].write(json.dumps(row, sort_keys=True, allow_nan=False) + "\n")
                if dense % 10 == 0:
                    print(json.dumps({"phase": "render", "family": family, "done": dense + 1, "total": n, "elapsed_s": time.time() - started}), flush=True)
        for stream in streams.values():
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
        for maps in shared_maps.values():
            for array in maps.values():
                array.flush()
        for array in set_maps.values():
            array.flush()
        shared_maps.clear()
        set_maps.clear()

    # Verify unit-draw pairing analytically and from actual stored noise frames.
    pairing = []
    by_name = {(m["family"], m["arm"], m["noise_level"], m["interval_s"]): m for m in all_sets}
    for sigma_ref in (50, 200):
        for interval in INTERVALS:
            a = by_name[("target", "A", f"n{sigma_ref:03d}", interval)]
            b = by_name[("target", "B", f"r{sigma_ref:03d}", interval)]
            clean = np.load(root / a["arrays"]["clean"], mmap_mode="r")
            na = np.load(root / a["arrays"]["noisy"], mmap_mode="r")
            nb = np.load(root / b["arrays"]["noisy"], mmap_mode="r")
            factor = math.sqrt(20 / interval)
            max_residual = 0.0
            # Float32 addition quantizes clean+noise; bound its expected roundoff.
            for i in range(len(clean)):
                expected = clean[i].astype(np.float64) + (na[i].astype(np.float64) - clean[i]) * factor
                residual = float(np.max(np.abs(nb[i] - expected)))
                bound = 8 * np.finfo(np.float32).eps * max(1.0, float(np.max(np.abs(clean[i]))), float(np.max(np.abs(na[i]))), float(np.max(np.abs(nb[i])))) * max(1.0, factor)
                if residual > bound:
                    raise RuntimeError("A/B scaled unit-draw pairing check failed")
                max_residual = max(max_residual, residual)
            pairing.append({"sigma_ref": sigma_ref, "interval_s": interval, "factor": factor, "max_float32_pairing_residual": max_residual, "pass": True})
    json_write(out / "NOISE_PAIRING_CHECK.json", {"scope": SCOPE, "comparisons": pairing})
    for rel, expected in input_hashes.items():
        if sha(root / rel) != expected:
            raise RuntimeError("frozen existing copied input changed: " + rel)
    json_write(out / "INPUT_HASHES_AFTER.json", input_hashes)
    output_paths = sorted(p for p in out.rglob("*") if p.is_file())
    hashes = {str(p.relative_to(root)): {"sha256": sha(p), "bytes": p.stat().st_size} for p in output_paths}
    json_write(out / "FROZEN_HASHES.json", {"scope": SCOPE, "files": hashes, "frozen_before_any_scoring": True})
    for m in all_sets:
        folder = out / m["name"]
        paths = [m["metadata"], *m["arrays"].values(), str((folder / "SET.json").relative_to(root))]
        json_write(folder / "FROZEN_HASHES.json", {"scope": SCOPE, "files": {rel: hashes[rel] for rel in paths}, "frozen_before_any_scoring": True})
    json_write(out / "ALL_SETS.json", {"scope": SCOPE, "intervals_s": INTERVALS, "sets": all_sets,
               "total_sets": len(all_sets), "counts": {f: len(rows) for f, rows in kept_by_family.items()},
               "elapsed_s": time.time() - started, "frozen_hashes_sha256": sha(out / "FROZEN_HASHES.json")})
    print(json.dumps({"status": "complete", "sets": len(all_sets), "elapsed_s": time.time() - started}), flush=True)


if __name__ == "__main__":
    main()
