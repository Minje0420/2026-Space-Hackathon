"""RAFT (Teed & Deng 2020) through the official torchvision implementation.

torch is imported lazily so the classical path, data preparation and their tests run without it.
"""
from __future__ import annotations

import numpy as np

from .data import Split, augment_pair


def normalize_pair(i1: np.ndarray, i2: np.ndarray, percentile: float):
    """Scale both frames by one robust amplitude and clip to [-1, 1] (RAFT's input range)."""
    scale = float(np.percentile(np.abs(np.stack([i1, i2])), percentile))
    scale = max(scale, 1e-6)
    return np.clip(i1 / scale, -1.0, 1.0).astype(np.float32), np.clip(i2 / scale, -1.0, 1.0).astype(np.float32)


def build_raft(variant: str = "raft_small", pretrained: bool = True):
    from torchvision.models import optical_flow as of

    if variant == "raft_small":
        return of.raft_small(weights=of.Raft_Small_Weights.DEFAULT if pretrained else None)
    if variant == "raft_large":
        return of.raft_large(weights=of.Raft_Large_Weights.DEFAULT if pretrained else None)
    raise ValueError(f"unknown RAFT variant {variant}")


def to_input(i1n, i2n, upsample: int):
    """[H,W] normalized arrays -> two [1,3,H*s,W*s] tensors."""
    import torch
    import torch.nn.functional as F

    t = torch.from_numpy(np.stack([i1n, i2n]))[:, None]
    if upsample > 1:
        t = F.interpolate(t, scale_factor=upsample, mode="bilinear", align_corners=False)
    t = t.repeat(1, 3, 1, 1)
    return t[0:1], t[1:2]


class PairDataset:
    """torch-style dataset of frame pairs. Each sample contributes pairs (0,1) and (1,2).

    train=True: fresh noise every draw and dihedral augmentation.
    train=False: the fixed evaluation noise stored with the split.
    Flow targets are the apparent truth scaled to the upsampled input grid.
    """

    def __init__(self, split: Split, cfg: dict, train: bool, limit=None, seed: int = 0):
        self.split, self.cfg, self.train = split, cfg, train
        self.n = len(split) if limit is None else min(limit, len(split))
        self.seed = seed
        self.epoch = 0

    def __len__(self):
        return 2 * self.n

    def __getitem__(self, idx):
        import torch
        import torch.nn.functional as F

        i, pair = divmod(int(idx), 2)
        raft = self.cfg["raft"]
        if self.train:
            rng = np.random.default_rng([self.seed, self.epoch, idx])
            frames = self.split.noisy_frames(i, seed=int(rng.integers(0, 2 ** 31 - 1)))
        else:
            frames = self.split.noisy_frames(i)
        flow = self.split.truth_flow(i, pair)
        valid = self.split.truth_valid(i, pair, self.cfg["truth"]["valid_floor_ppm_m"])
        valid &= np.hypot(flow[0], flow[1]) < self.cfg["train"]["max_flow_px"]
        i1, i2 = normalize_pair(frames[pair], frames[pair + 1], raft["scale_percentile"])
        if self.train:
            i1, i2, flow, valid = augment_pair(i1, i2, flow, valid, int(rng.integers(0, 8)))
        s = int(raft["input_upsample"])
        a, b = to_input(i1, i2, s)
        f = torch.from_numpy(np.ascontiguousarray(flow))[None]
        m = torch.from_numpy(valid.astype(np.float32))[None, None]
        if s > 1:
            f = F.interpolate(f, scale_factor=s, mode="bilinear", align_corners=False) * s
            m = (F.interpolate(m, scale_factor=s, mode="nearest") > 0.5).float()
        return a[0], b[0], f[0], m[0, 0]


def sequence_loss(predictions, target, valid, gamma: float):
    """RAFT sequence loss: exponentially weighted L1 over the refinement iterations, valid pixels only."""
    n = len(predictions)
    denom = valid.sum().clamp(min=1.0)
    loss = 0.0
    for k, pred in enumerate(predictions):
        l1 = (pred - target).abs().sum(dim=1)
        loss = loss + gamma ** (n - k - 1) * (l1 * valid).sum() / denom
    return loss


def endpoint_error(pred, target, valid):
    """(sum of EPE over valid pixels, number of valid pixels) as python floats."""
    epe = ((pred - target) ** 2).sum(dim=1).sqrt()
    return float((epe * valid).sum()), float(valid.sum())


def raft_flow_fn(model, cfg: dict, device: str = "cpu"):
    """Wrap a RAFT model as a FlowFn: native-resolution [2,H,W] flow in px, no texture map."""
    import torch
    import torch.nn.functional as F

    raft = cfg["raft"]
    s = int(raft["input_upsample"])
    model.eval()

    def fn(i1, i2):
        a, b = normalize_pair(np.asarray(i1, dtype=np.float32), np.asarray(i2, dtype=np.float32), raft["scale_percentile"])
        ta, tb = to_input(a, b, s)
        with torch.no_grad():
            pred = model(ta.to(device), tb.to(device), num_flow_updates=int(raft["iterations"]))[-1]
            if s > 1:
                pred = F.avg_pool2d(pred, s) / s
        return pred[0].float().cpu().numpy(), None
    return fn


def load_checkpoint(path, device: str = "cpu"):
    """Return (model, cfg, checkpoint dict). Refuses checkpoints that never took an optimizer step."""
    import torch

    ck = torch.load(path, map_location=device, weights_only=False)
    if int(ck.get("optimizer_steps", 0)) <= 0:
        raise ValueError("checkpoint has zero optimizer steps; it is not a trained model")
    cfg = ck["config"]
    model = build_raft(cfg["raft"]["variant"], pretrained=False)
    model.load_state_dict(ck["model"])
    model.to(device)
    return model, cfg, ck
