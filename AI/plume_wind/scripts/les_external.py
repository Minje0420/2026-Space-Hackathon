"""External check data: the ten public time-resolved plume simulations of Li & Bai (Zenodo 10.5281/zenodo.14651586,
CC BY 4.0; 100 frames each, 5 s apart, 30 m pixels, stated emission rate and wind speed).

  python scripts/les_external.py --source-dir <folder with Simulated_Methane_Plume_Num*.nc> --windows 6

Writes data/external/gf5_seq.npz / .meta.jsonl in the usual sequence format (read with SeqSplit("data/external", "gf5")).
Use only as an outside check, never for training, calibration or selection.

What this data is and is not
- The stated emission rate is the truth for scoring. The files do not say which model made them.
- The plume is still growing in every frame (total mass rises linearly from the first frame), so estimators that
  assume a steady plume are tested outside their assumption. Windows are therefore taken from the last 60 frames.
- No velocity field is given. Metadata carries the stated wind speed along the observed drift direction as a
  nominal velocity ("velocity_truth": "nominal"); do not score velocity against it.
- Ten simulations only: windows from one simulation are not independent samples.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from plume_wind.data import load_config, sha256_file  # noqa: E402
from plume_wind.synth import PPM_M_TO_KG_M2  # noqa: E402
from plume_wind.v2 import noise_v2  # noqa: E402
from verify_les_inputs import PROTOCOL_UID, atomic_json, verify_inputs  # noqa: E402

STREAM = 21
SIZE = 128


def _number(text):
    return float(re.search(r"[-+0-9.eE]+", text.decode() if isinstance(text, bytes) else str(text)).group(0))


def _construct(files, cfg):
    """Keep the original six-window sampling policy; no model sees this step."""
    import h5py
    clean, noisy, metas, sources = [], [], [], {}
    for path in files:
        with h5py.File(path, "r") as f:
            d = f["Plume"]
            a = d[:].astype(np.float32)
            q, wind = _number(d.attrs["Q"]), _number(d.attrs["Wind Speed"])
            gsd, step = _number(d.attrs["Spatial Resolution"]), _number(d.attrs["Temporal Resolution"])
        frames, h, w = a.shape
        if (frames != 100 or min(h, w) < SIZE or not np.isfinite(a).all()
                or any(not math.isfinite(x) or x <= 0 for x in (q, wind, gsd, step))):
            raise ValueError("Invalid source dimensions, units or nonfinite values: " + path.name)
        src = np.unravel_index(int(np.argmax(a.mean(0))), (h, w))
        # drift direction: from the source to the mass centroid of the last frame
        rows, cols = np.mgrid[0:h, 0:w]
        tot = float(a[-1].sum())
        d_row, d_col = float((rows * a[-1]).sum() / tot) - src[0], float((cols * a[-1]).sum() / tot) - src[1]
        norm = math.hypot(d_row, d_col)
        if tot <= 0 or not math.isfinite(norm) or norm <= 0:
            raise ValueError("External source has no defined plume drift direction: " + path.name)
        east, north = wind * d_col / norm, -wind * d_row / norm
        # crop 128 x 128 with the source placed 0.3 * size upwind of the centre, as in the other data
        r0 = int(round(src[0] - (SIZE / 2 - 0.3 * SIZE * d_row / norm)))
        c0 = int(round(src[1] - (SIZE / 2 - 0.3 * SIZE * d_col / norm)))
        r0, c0 = min(max(r0, 0), h - SIZE), min(max(c0, 0), w - SIZE)
        growth = float(np.diff(a.sum(axis=(1, 2))).mean()) * gsd * gsd * PPM_M_TO_KG_M2 / step * 3600.0  # kg/h by our unit constant
        sources[path.name] = sha256_file(path)
        sim = int(re.search(r"Num(\d+)", path.name).group(1))
        for k in range(6):
            rng = np.random.default_rng([int(cfg["base_seed"]), STREAM, sim, k])
            cap = cfg["sampling"]["max_displacement_px"] * gsd / wind
            steps = [max(1, int(round(min(rng.uniform(*cfg["sampling"]["dt_s"]), cap) / step))) for _ in range(2)]
            t0 = int(rng.integers(frames - 60, frames - sum(steps)))
            idx = [t0, t0 + steps[0], t0 + sum(steps)]
            c = a[idx, r0:r0 + SIZE, c0:c0 + SIZE]
            n, sigma = noise_v2(c, cfg, rng)
            times = [0.0, steps[0] * step, sum(steps) * step]
            clean.append(c)
            noisy.append(n.astype(np.float32))
            metas.append({
                "index": len(metas), "size": SIZE, "gsd_m": gsd, "wind_speed_mps": wind, "dt1_s": times[1], "dt2_s": times[2] - times[1],
                "frame_times_s": times, "emission_kgph": q, "emission_mean_kgph": q, "source_row": float(src[0] - r0), "source_col": float(src[1] - c0),
                "plume_velocity_east_north_mps": [[east, north], [east, north]], "velocity_truth": "nominal", "plume_height_m": 0.0,
                "noise_sigma_ppm_m": sigma, "clutter_sigma_ppm_m": 0.0, "snr": float(np.percentile(c, 99.9)) / sigma,
                "source_kind": "external_simulation", "external_file": path.name, "external_frames": idx,
                "mass_growth_kgph_by_our_unit_constant": growth, "plume_still_growing": True,
            })
    zeros = np.zeros((len(metas), 2, 2, SIZE, SIZE), dtype=np.float16)
    return {"clean": np.stack(clean), "noisy": np.stack(noisy), "flow": zeros,
            "flow_bw": np.full_like(zeros, np.nan)}, metas, sources


def generate_external(source_dir, config, *, project=ROOT, expected_sources, test_only=False):
    """Claim once, construct once, publish without replacement and register.

    Artificial protocol fixtures must use an isolated project and are permanently
    marked ineligible for production. A failed generation preserves its claim and
    partial evidence; calling this function again never replaces those bytes.
    """
    project = Path(project).resolve()
    if test_only and (project == ROOT or project.is_relative_to(ROOT / "data")):
        raise ValueError("Artificial fixtures require a separate isolated project")
    names = [f"Simulated_Methane_Plume_Num{i}.nc" for i in range(1, 11)]
    files = [Path(source_dir) / name for name in names]
    if set(expected_sources) != set(names):
        raise ValueError("Exactly the ten previously uploaded source hashes are required")
    actual = {}
    for path in files:
        if path.is_symlink() or not path.is_file():
            raise ValueError("Missing/nonordinary external input: " + str(path))
        actual[path.name] = sha256_file(path)
    if actual != expected_sources:
        raise RuntimeError("External input differs from the uploaded frozen inventory; stop, never refresh hashes")
    out = project / "data/external"
    targets = [out / "gf5_seq.npz", out / "gf5_seq.meta.jsonl", out / "generation/gf5.json", out / "gf5_manifest.json"]
    if any(p.exists() or p.is_symlink() for p in targets):
        raise ValueError("GF5 has complete or partial published bytes; never regenerate")
    if (project / "data/les/les_fixed_manifest.json").exists():
        verify_inputs(project, allow_test_fixtures=test_only)
    control = project / "outputs/les_generation"
    control.mkdir(parents=True, exist_ok=True)
    claim = control / "gf5.claim.json"
    with claim.open("x", encoding="utf-8") as stream:
        json.dump({"status": "claimed", "name": "gf5", "role": "external", "samples": 60,
                   "test_only": test_only, "pid": os.getpid(), "external_source_files": actual}, stream, sort_keys=True)
        stream.flush(); os.fsync(stream.fileno())
    stage = control / "gf5.pending"
    stage.mkdir(exist_ok=False)
    status = control / "gf5.status.json"
    source_files = {rel: sha256_file(ROOT / rel) for rel in
        ("scripts/les_external.py", "scripts/verify_les_inputs.py", "src/plume_wind/v2.py",
         "src/plume_wind/synth.py", "src/plume_wind/data.py")}
    config_sha = sha256_file(config)
    started = time.monotonic()
    try:
        atomic_json(status, {"status": "running", "claim_sha256": sha256_file(claim)})
        payload, metas, sources = _construct(files, load_config(config))
        if (len(metas) != 60 or [m.get("index") for m in metas] != list(range(60))
                or sources != actual):
            raise RuntimeError("The complete ordered external population was not constructed")
        np.savez_compressed(stage / targets[0].name, **payload)
        with (stage / targets[1].name).open("x", encoding="utf-8", newline="\n") as stream:
            for row in metas:
                stream.write(json.dumps(row, sort_keys=True, allow_nan=False) + "\n")
            stream.flush(); os.fsync(stream.fileno())
        if ({p.name: sha256_file(p) for p in files} != actual or sha256_file(config) != config_sha
                or any(sha256_file(ROOT / name) != sha for name, sha in source_files.items())):
            raise RuntimeError("Generation source/config/input changed; preserve evidence and stop")
        file_hashes = {p.name: sha256_file(stage / p.name) for p in targets[:2]}
        receipt = {"schema": "plume_wind_les_generation_v1", "status": "complete", "name": "gf5",
            "protocol_uid": PROTOCOL_UID, "samples": 60, "role": "external", "stream": STREAM,
            "test_only": test_only, "runs": {}, "external_source_files": sources,
            "source_files": source_files, "config_sha256": config_sha, "files": file_hashes}
        atomic_json(stage / targets[2].name, receipt)
        atomic_json(stage / targets[3].name, {"schema": "plume_wind_external",
            "source": "Zenodo 10.5281/zenodo.14651586 (Li & Bai), CC BY 4.0", "source_files": sources,
            "files": file_hashes, "sequences": 60, "generation_receipt_sha256": sha256_file(stage / targets[2].name),
            "use": "reused outside simulation check only; never training, calibration or selection"})
        for target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            pending = stage / target.name
            # The staging and canonical directories share a filesystem. Hard-link
            # publication is atomic and refuses a concurrently created target.
            os.link(pending, target)
            if not os.path.samefile(pending, target):
                raise RuntimeError("External publication identity differs")
            pending.unlink()
        verified = verify_inputs(project, register=["gf5"], allow_test_fixtures=test_only)
        atomic_json(status, {"status": "complete", "samples": 60, "elapsed_s": time.monotonic() - started,
            "protocol_uid": PROTOCOL_UID, "fingerprint": verified["split_fingerprints"]["gf5"],
            "claim_sha256": sha256_file(claim)})
        return receipt
    except BaseException as exc:
        atomic_json(status, {"status": "failed", "error": str(exc), "claim_sha256": sha256_file(claim),
            "policy": "preserve partial evidence; never regenerate or refresh expected hashes"})
        raise


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source-dir", required=True)
    ap.add_argument("--config", default=str(ROOT / "configs/v2.json"))
    ap.add_argument("--output-dir", default=str(ROOT / "data/external"))
    ap.add_argument("--windows", type=int, choices=[6], default=6)
    ap.add_argument("--input-inventory", default=str(ROOT.parent / "control/EXTERNAL_INPUT_INVENTORY.json"))
    args = ap.parse_args()
    if Path(args.output_dir).resolve() != (ROOT / "data/external").resolve():
        raise SystemExit("External results require the canonical project data/external directory")
    inventory = json.loads(Path(args.input_inventory).read_text(encoding="utf-8"))
    if inventory.get("schema") != "plume_wind_les_external_input_inventory_v1":
        raise SystemExit("Missing validated upload inventory")
    expected = {Path(row["relative_path"]).name: row["sha256"] for row in inventory["files"]
                if row["relative_path"].startswith("gf5_li_bai/")}
    result = generate_external(args.source_dir, args.config, expected_sources=expected)
    print(json.dumps({"status": result["status"], "name": "gf5", "samples": result["samples"],
                      "protocol_uid": result["protocol_uid"]}, sort_keys=True))


if __name__ == "__main__":
    main()
