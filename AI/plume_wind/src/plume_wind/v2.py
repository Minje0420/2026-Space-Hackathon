"""Version 2 data: wider displacement range, sensor-agnostic noise, backward truth, and probes
that break the "guess the direction from the plume shape" shortcut.

Sample types
- plume    : particle simulation pair, used forward or time-reversed (backward truth from the simulator)
- warp     : a plume frame moved by a random smooth flow whose direction is unrelated to the plume axis
- texture  : cloud-like fractal texture inside a random blob, moved by a random smooth flow
- identity : the same scene twice with independent noise; the true flow is zero

Fixed evaluation inputs are stored as arrays (not regenerated from seeds), because noise generation
was not bit-reproducible between Windows and Linux in version 1.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
from scipy import ndimage

from .raft_model import normalize_pair
from .synth import simulate_sample

PROBES = ("warp", "texture", "identity")


# ---------------------------------------------------------------- simulation parameters

def sample_params_v2(cfg: dict, rng: np.random.Generator) -> dict:
    s = cfg["sampling"]
    p = dict(cfg["simulation"])
    p["size"] = int(cfg["grid"]["size"])
    gsd = float(rng.choice(s["gsd_m"]))
    speed = float(rng.uniform(*s["wind_speed_mps"]))
    cap = s["max_displacement_px"] * gsd / speed
    p.update({
        "gsd_m": gsd, "wind_speed_mps": speed, "wind_toward_deg": float(rng.uniform(0, 360)),
        "dt1_s": float(min(rng.uniform(*s["dt_s"]), cap)), "dt2_s": float(min(rng.uniform(*s["dt_s"]), cap)),
        "emission_kgph": float(math.exp(rng.uniform(*np.log(s["emission_kgph_log"])))),
        "turbulence_intensity": float(rng.uniform(*s["turbulence_intensity"])),
        "turbulence_wavelength_m": [s["turbulence_wavelength_px"][0] * gsd, s["turbulence_wavelength_px"][1] * gsd],
        "diffusivity_m2ps": float(rng.uniform(*s["diffusivity_m2ps"])),
        "puff_amplitude": float(rng.uniform(*s["puff_amplitude"])),
        "step_s": float(min(4.0, gsd / speed)),
        "source_sigma_m": float(np.clip(1.5 * gsd, 3.0, 10.0)),
    })
    return p


def simulate_v2(cfg: dict, seed_seq: np.random.SeedSequence) -> dict:
    """Draw parameters until the plume is visible in the scene, then simulate."""
    param_seq, sim_seq = seed_seq.spawn(2)
    rng = np.random.default_rng(param_seq)
    for attempt in range(20):
        out = simulate_sample(sample_params_v2(cfg, rng), np.random.SeedSequence(entropy=sim_seq.entropy, spawn_key=sim_seq.spawn_key + (attempt,)))
        peak = float(np.percentile(out["clean"], 99.9))
        if peak > 0 and int((out["clean"][0] > 0.1 * peak).sum()) >= cfg["sampling"]["min_valid_pixels"]:
            return out
    raise RuntimeError("could not draw a visible plume")


# ---------------------------------------------------------------- noise

def noise_v2(clean: np.ndarray, cfg: dict, rng: np.random.Generator, snr=None):
    """Sensor-agnostic noise scaled to the scene: sigma = peak / SNR, split at random between white,
    spatially correlated and ground-fixed parts, with a small per-frame gain change.
    Returns (noisy float32 [T,H,W], sigma)."""
    n = cfg["noise"]
    frames, h, w = clean.shape
    peak = float(np.percentile(clean, 99.9))
    if snr is None:
        snr = math.exp(rng.uniform(*np.log(n["snr_log"])))
    sigma = peak / snr
    static_share = rng.uniform(0, n["static_share_max"])
    corr_share = rng.uniform(0, 1 - static_share) * rng.uniform(0, 1)
    white_share = 1 - static_share - corr_share

    def correlated():
        f = ndimage.gaussian_filter(rng.standard_normal((h, w)), rng.uniform(*n["correlation_px"]), mode="wrap")
        return f / max(float(f.std()), 1e-9)

    static = correlated() * math.sqrt(static_share)
    out = np.empty(clean.shape, dtype=np.float32)
    for k in range(frames):
        gain = 1 + rng.uniform(-n["gain_jitter"], n["gain_jitter"])
        noise = rng.standard_normal((h, w)) * math.sqrt(white_share) + correlated() * math.sqrt(corr_share) + static
        out[k] = gain * clean[k] + sigma * noise
    return out, float(sigma)


# ---------------------------------------------------------------- warp / texture probes

def random_flow(shape, rng: np.random.Generator, max_px: float) -> np.ndarray:
    """Smooth flow [2,H,W]: a translation of random direction and log-uniform size plus a smooth perturbation."""
    mag = math.exp(rng.uniform(math.log(0.2), math.log(max_px)))
    ang = rng.uniform(0, 2 * math.pi)
    g = np.empty((2,) + tuple(shape), dtype=np.float64)
    amp = rng.uniform(0, 0.25) * mag + rng.uniform(0, 0.5)
    for ch, base in enumerate((mag * math.cos(ang), mag * math.sin(ang))):
        pert = ndimage.gaussian_filter(rng.standard_normal(shape), rng.uniform(12, 30), mode="reflect")
        g[ch] = base + amp * pert / max(float(np.abs(pert).max()), 1e-9)
    return g


def warp_pair(image: np.ndarray, g: np.ndarray):
    """second(x) = image(x - g(x)). Returns (second, forward flow at first-image pixels, in-bounds mask).
    The forward flow u solves u(x) = g(x + u(x)); fixed-point iterations converge because g is smooth."""
    rows, cols = np.meshgrid(np.arange(image.shape[0], dtype=np.float64), np.arange(image.shape[1], dtype=np.float64), indexing="ij")
    second = ndimage.map_coordinates(image.astype(np.float64), [rows - g[1], cols - g[0]], order=3, mode="constant", cval=0.0)
    u = g.copy()
    for _ in range(6):
        u = np.stack([ndimage.map_coordinates(g[ch], [rows + u[1], cols + u[0]], order=1, mode="nearest") for ch in range(2)])
    inside = (rows + u[1] >= 0) & (rows + u[1] <= image.shape[0] - 1) & (cols + u[0] >= 0) & (cols + u[0] <= image.shape[1] - 1)
    return second.astype(np.float32), u.astype(np.float32), inside


def fractal_texture(shape, rng: np.random.Generator, slope_range) -> np.ndarray:
    """Positive cloud-like field with a power-law spectrum inside a soft random blob. Peak is 1000."""
    h, w = shape
    fy = np.fft.fftfreq(h)[:, None]
    fx = np.fft.rfftfreq(w)[None, :]
    k = np.sqrt(fx * fx + fy * fy)
    k[0, 0] = 1.0
    spec = (rng.standard_normal((h, w // 2 + 1)) + 1j * rng.standard_normal((h, w // 2 + 1))) / k ** (rng.uniform(*slope_range) / 2)
    spec[0, 0] = 0
    tex = np.fft.irfft2(spec, s=shape)
    tex = (tex - tex.min()) / max(float(np.ptp(tex)), 1e-9)
    blob = ndimage.gaussian_filter(rng.standard_normal(shape), rng.uniform(8, 20), mode="reflect")
    soft = np.clip((blob - np.quantile(blob, rng.uniform(0.5, 0.85))) / max(float(blob.std()), 1e-9) * 2, 0, 1)
    out = tex * ndimage.gaussian_filter(soft, 1.5)
    return (1000.0 * out / max(float(out.max()), 1e-9)).astype(np.float32)


def make_probe(kind: str, base_clean, cfg: dict, rng: np.random.Generator):
    """One probe pair: (i1 noisy, i2 noisy, flow [2,H,W], valid). base_clean is a clean plume frame."""
    shape = (cfg["grid"]["size"],) * 2
    if kind == "identity":
        first = second = np.asarray(base_clean, dtype=np.float32)
        flow = np.zeros((2,) + shape, dtype=np.float32)
        inside = np.ones(shape, dtype=bool)
    else:
        first = fractal_texture(shape, rng, cfg["probes"]["texture_slope"]) if kind == "texture" else np.asarray(base_clean, dtype=np.float32)
        second, flow, inside = warp_pair(first, random_flow(shape, rng, cfg["probes"]["warp_max_px"]))
    noisy, sigma = noise_v2(np.stack([first, second]), cfg, rng)
    valid = inside & (first >= max(sigma, 1e-6))
    return noisy[0], noisy[1], flow, valid


# ---------------------------------------------------------------- stored evaluation data

class SeqSplit:
    """Fixed evaluation sequences with stored noisy frames. Same interface as data.Split for scoring."""

    def __init__(self, root, name: str):
        root = Path(root)
        with np.load(root / f"{name}_seq.npz") as z:
            self.clean, self.noisy, self.flow, self.flow_bw = z["clean"], z["noisy"], z["flow"], z["flow_bw"]
        with open(root / f"{name}_seq.meta.jsonl", encoding="utf-8") as fh:
            self.meta = [json.loads(line) for line in fh if line.strip()]
        self.name = name

    def __len__(self):
        return len(self.meta)

    def noisy_frames(self, i, seed=None):
        return self.noisy[i].astype(np.float32)

    def truth_flow(self, i, pair):
        return self.flow[i, pair].astype(np.float32)

    physical_truth_flow = truth_flow

    def truth_valid(self, i, pair, floor_ppm_m=0.0):
        return self.clean[i, pair].astype(np.float32) >= max(self.meta[i]["noise_sigma_ppm_m"], floor_ppm_m, 1e-6)

    def pairs(self, direction: str):
        """Yield (i1, i2, flow, valid, tags) for every pair, forward or time-reversed."""
        for i, m in enumerate(self.meta):
            noisy = self.noisy_frames(i)
            for pair in range(2):
                if direction == "forward":
                    flow, valid = self.truth_flow(i, pair), self.truth_valid(i, pair)
                    a, b = noisy[pair], noisy[pair + 1]
                else:
                    flow = self.flow_bw[i, pair].astype(np.float32)
                    valid = np.isfinite(flow[0]) & (self.clean[i, pair + 1].astype(np.float32) >= max(m["noise_sigma_ppm_m"], 1e-6))
                    flow = np.nan_to_num(flow)
                    a, b = noisy[pair + 1], noisy[pair]
                disp = m["wind_speed_mps"] * (m["dt1_s"], m["dt2_s"])[pair] / m["gsd_m"]
                yield a, b, flow, valid, {"snr": m["snr"], "displacement_px": disp}


def load_probe(root, split: str, kind: str):
    with np.load(Path(root) / f"{split}_probe_{kind}.npz") as z:
        return z["i1"].astype(np.float32), z["i2"].astype(np.float32), z["flow"].astype(np.float32), z["valid"]


def probe_pairs(root, split: str, kind: str):
    i1, i2, flow, valid = load_probe(root, split, kind)
    for k in range(len(i1)):
        yield i1[k], i2[k], flow[k], valid[k], {"displacement_px": float(np.hypot(flow[k][0], flow[k][1])[valid[k]].mean()) if valid[k].any() else 0.0}


# ---------------------------------------------------------------- pair-level evaluation and gates

def evaluate_pairs(flow_fn, pairs, fb_cfg=None) -> list:
    """Per-pair endpoint error over valid pixels. With fb_cfg, also the share of valid pixels that
    pass the forward/backward consistency rule used by the pipeline."""
    from .confidence import forward_backward_error

    rows = []
    for a, b, flow, valid, tags in pairs:
        if not valid.any():
            continue
        est, _ = flow_fn(a, b)
        row = dict(tags)
        row["epe_px"] = float(np.hypot(est[0] - flow[0], est[1] - flow[1])[valid].mean())
        row["estimate_magnitude_px"] = float(np.hypot(est[0], est[1])[valid].mean())
        if fb_cfg is not None:
            back, _ = flow_fn(b, a)
            ok = forward_backward_error(est, back) < fb_cfg["fb_abs_px"] + fb_cfg["fb_rel"] * np.hypot(est[0], est[1])
            row["fb_pass_coverage"] = float(ok[valid].mean())
        rows.append(row)
    return rows


def _median(rows, key, cond=lambda r: True):
    v = [r[key] for r in rows if cond(r) and key in r]
    return float(np.median(v)) if v else None


def full_report(flow_fn, root, split: str, cfg: dict, limit=None) -> dict:
    """All gate metrics for one fixed split ('val' or 'test')."""
    seq = SeqSplit(root, split)

    def take(gen):
        out = []
        for k, item in enumerate(gen):
            if limit is not None and k >= limit:
                break
            out.append(item)
        return out

    fw = evaluate_pairs(flow_fn, take(seq.pairs("forward")), cfg["confidence"])
    bw = evaluate_pairs(flow_fn, take(seq.pairs("backward")))
    probes = {k: evaluate_pairs(flow_fn, take(probe_pairs(root, split, k))) for k in PROBES}
    m = {
        "plume_forward_epe_median_px": _median(fw, "epe_px"),
        "plume_backward_epe_median_px": _median(bw, "epe_px"),
        "large_displacement_epe_median_px": _median(fw, "epe_px", lambda r: r["displacement_px"] >= 12),
        "low_snr_epe_median_px": _median(fw, "epe_px", lambda r: r["snr"] < 4),
        "fb_pass_coverage_median": _median(fw, "fb_pass_coverage"),
        "warp_epe_median_px": _median(probes["warp"], "epe_px"),
        "texture_epe_median_px": _median(probes["texture"], "epe_px"),
        "identity_median_px": _median(probes["identity"], "estimate_magnitude_px"),
        "pairs": {"forward": len(fw), "backward": len(bw), **{k: len(v) for k, v in probes.items()}},
    }
    m["backward_to_forward_epe_ratio"] = m["plume_backward_epe_median_px"] / max(m["plume_forward_epe_median_px"], 1e-9)
    m["selection_score"] = float(np.mean([m["plume_forward_epe_median_px"], m["plume_backward_epe_median_px"],
                                          m["warp_epe_median_px"], m["texture_epe_median_px"]]) + m["identity_median_px"])
    g = cfg["gates"]
    checks = {}
    for key, limit_value in g.items():
        if key.endswith("_max"):
            name = key[:-4]
            value = m[name]
            checks[name] = {"value": value, "limit": limit_value, "pass": value is not None and value <= limit_value}
        else:
            name = key[:-4]
            value = m[name]
            checks[name] = {"value": value, "limit": limit_value, "pass": value is not None and value >= limit_value}
    m["gates"] = checks
    m["all_gates_pass"] = all(c["pass"] for c in checks.values())
    return m


# ---------------------------------------------------------------- training data

def load_train_shards(root):
    """Concatenate data/v2/train_*.npz. clean [N,3,H,W], flow / flow_bw [N,2,2,H,W] (float16)."""
    files = sorted(Path(root).glob("train_*.npz"))
    if not files:
        raise FileNotFoundError(f"no train_*.npz in {root}; run scripts/prepare_v2.py --train N")
    parts = [np.load(f) for f in files]
    return (np.concatenate([p["clean"] for p in parts]), np.concatenate([p["flow"] for p in parts]),
            np.concatenate([p["flow_bw"] for p in parts]))


class TrainDatasetV2:
    """Mixed training pairs generated on the fly from stored clean simulations."""

    def __init__(self, root, cfg: dict, length: int, seed: int):
        self.clean, self.flow, self.flow_bw = load_train_shards(root)
        self.cfg, self.length, self.seed = cfg, int(length), int(seed)
        mix = cfg["train_mix"]
        self.kinds = list(mix)
        self.probs = np.array([mix[k] for k in self.kinds], dtype=np.float64)
        self.probs /= self.probs.sum()

    def __len__(self):
        return self.length

    def sample(self, idx: int):
        """numpy sample: (i1, i2, flow, valid) at native resolution, already normalized."""
        from .data import augment_pair

        rng = np.random.default_rng([self.seed, int(idx)])
        cfg = self.cfg
        kind = self.kinds[int(rng.choice(len(self.kinds), p=self.probs))]
        i = int(rng.integers(len(self.clean)))
        pair = int(rng.integers(2))
        if kind == "plume":
            clean = self.clean[i, pair:pair + 2].astype(np.float32)
            noisy, sigma = noise_v2(clean, cfg, rng)
            if rng.random() < 0.5:
                i1, i2, flow = noisy[0], noisy[1], self.flow[i, pair].astype(np.float32)
                valid = clean[0] >= max(sigma, 1e-6)
            else:
                flow = self.flow_bw[i, pair].astype(np.float32)
                valid = np.isfinite(flow[0]) & (clean[1] >= max(sigma, 1e-6))
                i1, i2, flow = noisy[1], noisy[0], np.nan_to_num(flow)
        else:
            i1, i2, flow, valid = make_probe(kind, self.clean[i, pair].astype(np.float32), cfg, rng)
        valid = valid & (np.hypot(flow[0], flow[1]) < cfg["train"]["max_flow_px"])
        a, b = normalize_pair(i1, i2, cfg["raft"]["scale_percentile"])
        jitter = rng.uniform(*cfg["train"]["scale_jitter"])
        a, b = np.clip(a * jitter, -1, 1), np.clip(b * jitter, -1, 1)
        return augment_pair(a, b, flow, valid, int(rng.integers(8)))

    def __getitem__(self, idx):
        import torch
        import torch.nn.functional as F

        from .raft_model import to_input

        a, b, flow, valid = self.sample(idx)
        s = int(self.cfg["raft"]["input_upsample"])
        ta, tb = to_input(a.astype(np.float32), b.astype(np.float32), s)
        f = torch.from_numpy(flow.astype(np.float32))[None]
        m = torch.from_numpy(valid.astype(np.float32))[None, None]
        if s > 1:
            f = F.interpolate(f, scale_factor=s, mode="bilinear", align_corners=False) * s
            m = (F.interpolate(m, scale_factor=s, mode="nearest") > 0.5).float()
        return ta[0], tb[0], f[0], m[0, 0]


def raft_flow_fn_v2(model, cfg: dict, device: str = "cpu"):
    """FlowFn for any image size: normalize, upsample, pad to a multiple of 8, run RAFT, undo."""
    import torch
    import torch.nn.functional as F

    from .raft_model import to_input

    raft = cfg["raft"]
    s = int(raft["input_upsample"])
    model.eval()

    def fn(i1, i2):
        a, b = normalize_pair(np.asarray(i1, dtype=np.float32), np.asarray(i2, dtype=np.float32), raft["scale_percentile"])
        ta, tb = to_input(a, b, s)
        h, w = ta.shape[-2:]
        ph, pw = max(128, ((h + 7) // 8) * 8) - h, max(128, ((w + 7) // 8) * 8) - w
        if ph or pw:
            ta = F.pad(ta, (0, pw, 0, ph), mode="replicate")
            tb = F.pad(tb, (0, pw, 0, ph), mode="replicate")
        with torch.no_grad():
            pred = model(ta.to(device), tb.to(device), num_flow_updates=int(raft["iterations"]))[-1][..., :h, :w]
            if s > 1:
                pred = F.avg_pool2d(pred, s) / s
        return pred[0].float().cpu().numpy(), None
    return fn


# ---------------------------------------------------------------- hybrid: learned model + classical algorithm

HYBRID_MODES = ("refine", "agree", "refine_agree")


def hybrid_flow_fn(learned_fn, cfg: dict, mode: str):
    """Combine the learned estimate with the classical Lucas-Kanade algorithm.

    refine       : learned flow, then full-resolution LK iterations started from it (bounded correction).
    agree        : learned flow and independent pyramid LK; where they agree the result is their mean,
                   elsewhere the learned flow is kept and the pixel is marked untrusted (texture = 0).
    refine_agree : refine, and additionally mark pixels untrusted where independent LK disagrees.

    The second return value is a per-pixel trust map in the form the pipeline expects from a
    'texture' map, so pixels the two methods dispute are excluded by the unchanged confidence rule.
    """
    from .flow_classic import lk_refine
    from .pipeline import lk_flow_fn

    if mode not in HYBRID_MODES:
        raise ValueError(f"unknown hybrid mode {mode}")
    h = cfg["hybrid"]
    independent = lk_flow_fn(cfg)
    big = np.float32(1e6)

    def agreement(a, b):
        return np.hypot(a[0] - b[0], a[1] - b[1]) < h["agree_abs_px"] + h["agree_rel"] * np.hypot(a[0], a[1])

    def fn(i1, i2):
        learned, _ = learned_fn(i1, i2)
        if mode == "refine":
            flow, _ = lk_refine(i1, i2, learned, h["refine_iterations"], h["refine_window_sigma"], texture_min=h["refine_texture_min"])
            return flow, None
        classic, _ = independent(i1, i2)
        if mode == "agree":
            ok = agreement(learned, classic)
            flow = np.where(ok[None], 0.5 * (learned + classic), learned).astype(np.float32)
            return flow, np.where(ok, big, np.float32(0))
        flow, _ = lk_refine(i1, i2, learned, h["refine_iterations"], h["refine_window_sigma"], texture_min=h["refine_texture_min"])
        return flow, np.where(agreement(flow, classic), big, np.float32(0))
    return fn
