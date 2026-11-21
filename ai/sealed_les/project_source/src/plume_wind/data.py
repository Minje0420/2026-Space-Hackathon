"""Synthetic dataset: parameter sampling, shard files, fixed evaluation noise."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np

from .synth import add_noise, simulate_sample, valid_mask

SPLIT_ORDER = ["train", "val", "test", "stress_weak_signal", "stress_fast_flow", "stress_parallax"]
EVAL_SPLITS = SPLIT_ORDER[1:]


def load_config(path) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def generation_hash(cfg: dict) -> str:
    """Hash of the config sections that determine the generated data (not the estimator settings)."""
    part = {k: cfg[k] for k in ("base_seed", "grid", "simulation", "sampling", "splits")}
    return hashlib.sha256(json.dumps(part, sort_keys=True).encode("utf-8")).hexdigest()


def sample_params(cfg: dict, split: str, rng: np.random.Generator) -> dict:
    """Draw the physical and sensor parameters of one sample for a split."""
    s = dict(cfg["sampling"]["main"])
    s.update(cfg["sampling"].get(split, {}))
    p = dict(cfg["simulation"])
    p["size"] = int(cfg["grid"]["size"])
    p["gsd_m"] = float(rng.choice(s["gsd_m"]))
    p["wind_speed_mps"] = float(rng.uniform(*s["wind_speed_mps"]))
    p["wind_toward_deg"] = float(rng.uniform(0.0, 360.0))
    p["dt1_s"] = float(rng.uniform(*s["dt_s"]))
    p["dt2_s"] = float(rng.uniform(*s["dt_s"]))
    lo, hi = s["emission_kgph_log"]
    p["emission_kgph"] = float(math.exp(rng.uniform(math.log(lo), math.log(hi))))
    p["turbulence_intensity"] = float(rng.uniform(*s["turbulence_intensity"]))
    p["diffusivity_m2ps"] = float(rng.uniform(*s["diffusivity_m2ps"]))
    p["puff_amplitude"] = float(rng.uniform(*s["puff_amplitude"]))
    p["noise_sigma_ppm_m"] = float(rng.choice(s["noise_sigma_ppm_m"]))
    p["clutter_sigma_ppm_m"] = float(rng.choice(s["clutter_sigma_ppm_m"]))
    p["plume_height_m"] = float(rng.uniform(*s["plume_height_m"]))
    p["view_angles_deg"] = [float(a) for a in s["view_angles_deg"]]
    p["track_bearing_deg"] = float(rng.uniform(0.0, 360.0))
    p["noise_seed"] = int(rng.integers(0, 2 ** 31 - 1))
    return p


def sample_seed(cfg: dict, split: str, index: int) -> np.random.SeedSequence:
    return np.random.SeedSequence([int(cfg["base_seed"]), SPLIT_ORDER.index(split), int(index)])


def generate_one(args):
    """Worker: (cfg, split, index) -> (index, clean float16, flow float16, meta)."""
    cfg, split, index = args
    param_seq, sim_seq = sample_seed(cfg, split, index).spawn(2)
    params = sample_params(cfg, split, np.random.default_rng(param_seq))
    out = simulate_sample(params, sim_seq)
    meta = out["meta"]
    meta.update({"split": split, "index": int(index)})
    return index, out["clean"].astype(np.float16), out["flow"].astype(np.float16), meta


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Split:
    """One split held in memory. clean [N,3,H,W] ppm*m, flow [N,2,2,H,W] px (apparent)."""

    def __init__(self, root, name: str):
        root = Path(root)
        with np.load(root / f"{name}.npz") as z:
            self.clean = z["clean"]
            self.flow = z["flow"]
        with open(root / f"{name}.meta.jsonl", encoding="utf-8") as fh:
            self.meta = [json.loads(line) for line in fh if line.strip()]
        if len(self.meta) != len(self.clean):
            raise ValueError(f"{name}: {len(self.meta)} meta rows for {len(self.clean)} samples")
        self.name = name
        self._fixed_noisy = None
        canonical = root / "canonical_eval"
        # A declared canonical overlay is mandatory: never silently regenerate.
        if name in EVAL_SPLITS and canonical.exists():
            policy = json.loads((canonical / "manifest.json").read_text(encoding="utf-8"))
            if policy.get("schema") != "canonical_evaluation_inputs_v1":
                raise ValueError("Unknown canonical evaluation input schema")
            generation = json.loads((root / "manifest.json").read_text(encoding="utf-8"))["generation_sha256"]
            if policy["generation_sha256"] != generation:
                raise ValueError("Canonical inputs belong to a different generated cohort")
            entry = policy["splits"][name]
            frozen = (canonical / entry["file"]).resolve()
            if not frozen.is_relative_to(canonical.resolve()) or sha256_file(frozen) != entry["sha256"]:
                raise ValueError("Canonical evaluation archive missing/changed")
            original_hashes = root / f"{name}.noise_sha256.json"
            if sha256_file(original_hashes) != entry["expected_noise_hash_file_sha256"]:
                raise ValueError("Original fixed-noise hashes changed")
            with np.load(frozen, allow_pickle=False) as archive:
                self._fixed_noisy = archive["noisy"]
            if self._fixed_noisy.dtype != np.float32 or self._fixed_noisy.shape != self.clean.shape or not np.isfinite(self._fixed_noisy).all():
                raise ValueError("Canonical evaluation dtype/shape/values invalid")
            expected = json.loads(original_hashes.read_text(encoding="utf-8"))
            if len(expected) != len(self) or entry["samples"] != len(self) or any(hashlib.sha256(np.ascontiguousarray(self._fixed_noisy[i]).tobytes()).hexdigest() != value for i, value in enumerate(expected)):
                raise ValueError("Canonical inputs do not match original evaluation bytes")

    def __len__(self):
        return len(self.meta)

    def clean_frames(self, i: int) -> np.ndarray:
        return self.clean[i].astype(np.float32)

    def noisy_frames(self, i: int, seed=None) -> np.ndarray:
        """Fixed noise by default (seed stored in meta); pass a seed for training augmentation."""
        if seed is None and self.name in EVAL_SPLITS and self._fixed_noisy is not None:
            return self._fixed_noisy[i].copy()
        m = self.meta[i]
        return add_noise(self.clean_frames(i), m["noise_sigma_ppm_m"], m["clutter_sigma_ppm_m"],
                         m["noise_seed"] if seed is None else seed)

    def truth_flow(self, i: int, pair: int) -> np.ndarray:
        return self.flow[i, pair].astype(np.float32)

    def physical_truth_flow(self, i: int, pair: int) -> np.ndarray:
        """Truth with the parallax part removed (equal to truth_flow when there is no parallax)."""
        f = self.truth_flow(i, pair)
        par = self.meta[i]["parallax_px"]
        f[0] -= par[pair + 1][0] - par[pair][0]
        f[1] -= par[pair + 1][1] - par[pair][1]
        return f

    def truth_valid(self, i: int, pair: int, floor_ppm_m: float) -> np.ndarray:
        return valid_mask(self.clean[i, pair].astype(np.float32), self.meta[i]["noise_sigma_ppm_m"], floor_ppm_m)


def noisy_hash(split: Split, i: int) -> str:
    return hashlib.sha256(np.ascontiguousarray(split.noisy_frames(i)).tobytes()).hexdigest()


def augment_pair(i1, i2, flow, valid, code: int):
    """Dihedral augmentation that keeps flow consistent. code in 0..7: bit0 flip columns,
    bit1 flip rows, bit2 transpose. flow is [2,H,W] with (u, v)."""
    u, v = flow[0], flow[1]
    if code & 1:
        i1, i2, u, v, valid = i1[:, ::-1], i2[:, ::-1], -u[:, ::-1], v[:, ::-1], valid[:, ::-1]
    if code & 2:
        i1, i2, u, v, valid = i1[::-1], i2[::-1], u[::-1], -v[::-1], valid[::-1]
    if code & 4:
        i1, i2, u, v, valid = i1.T, i2.T, v.T, u.T, valid.T
    return (np.ascontiguousarray(i1), np.ascontiguousarray(i2), np.ascontiguousarray(np.stack([u, v])),
            np.ascontiguousarray(valid))
