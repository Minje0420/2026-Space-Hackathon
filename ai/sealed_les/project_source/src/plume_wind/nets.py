"""Small learned helpers for version 3 (torch).

task 'seg'     : 3 noisy frames -> 3 plume-mask logit maps
                (arch unet | aspp | paper_cnn_aspp | paper_inception_unet | paper_segformer)
task 'denoise' : 3 noisy frames -> the noise in them (output = input - prediction, so an untrained model changes little)
task 'vel'     : 2 noisy frames -> one displacement (u, v) for the whole plume, in units of 16 px
task 'regress' : 3 noisy frames + wind direction + source position -> log of the normalized
                 line density D, where emission = speed * 3600 * K * gsd * scale * D.
                 The speed is multiplied outside, so the network never sees the answer's main factor.

All common inputs are divided by 'scale' = 99.9th percentile of |noisy frames|.
The optional author models additionally normalize each frame independently.
"""
from __future__ import annotations

import math
import json
import os
from pathlib import Path
import sys
import tempfile

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from .synth import PPM_M_TO_KG_M2

PROJECT = Path(__file__).resolve().parents[2]
if str(PROJECT / "scripts") not in sys.path:
    sys.path.insert(0, str(PROJECT / "scripts"))
from verify_v3_inputs import canonical_sha, file_record, file_sha, verify_inputs  # noqa: E402

TASKS = ("seg", "denoise", "regress", "vel")
VEL_UNIT_PX = 16.0  # the velocity network outputs displacement / 16 px
PAPER_SEG_ARCHS = ("paper_cnn_aspp", "paper_inception_unet", "paper_segformer")
YANG_ROOT = "src/plume_wind/vendor/yang2026/"


def paper_dependency_paths(arch="unet", seg_loss="bce"):
    """Actual optional source/config/dependency files to preserve with a run.

    Unused author train/dataset/builder files remain attributed in the project;
    source snapshots bind the modules actually called, original ENH config,
    exact author requirements and the project optional requirements declaration.
    """
    if arch not in PAPER_SEG_ARCHS and seg_loss != "tversky":
        return ()
    paths = ["src/plume_wind/vendor/__init__.py", YANG_ROOT + "__init__.py",
             YANG_ROOT + "UPSTREAM_PROVENANCE.json", YANG_ROOT + "requirements.txt", "requirements-yang2026.txt", "requirements-server.txt"]
    if arch in PAPER_SEG_ARCHS:
        name = arch.removeprefix("paper_")
        paths += [YANG_ROOT + "models/__init__.py", YANG_ROOT + f"models/{name}.py",
                  YANG_ROOT + f"configs/enh/{name}.yaml"]
    if seg_loss == "tversky":
        paths += [YANG_ROOT + "losses/__init__.py", YANG_ROOT + "losses/tversky.py"]
    return tuple(paths)


def verify_paper_vendor(arch="unet", seg_loss="bce"):
    """Reject edited author modules/configs, instead of merely recording new hashes."""
    manifest = json.loads((PROJECT / YANG_ROOT / "UPSTREAM_PROVENANCE.json").read_text(encoding="utf-8"))
    if manifest.get("commit") != "fdb487b8f1ed5b31f628a56f01d0e8cfb7b5312a":
        raise ValueError("unsupported Yang author-code commit")
    for name in paper_dependency_paths(arch, seg_loss):
        if name.startswith(YANG_ROOT):
            relative = name.removeprefix(YANG_ROOT)
            if relative in manifest["files"]:
                expected = manifest["files"][relative]
                if file_record(PROJECT / name) != {key: expected[key] for key in ("sha256", "bytes")}:
                    raise ValueError(f"Yang author source/config changed: {relative}")
    return manifest


class PaperFrameSegmenter(nn.Module):
    """One unchanged author 1-channel ENH model, shared across three frames.

    The author CNN-ASPP AND Inception U-Net return probabilities. Their values
    are converted to finite logits for the common project interface. SegFormer
    supplies raw logits; only its author resize helper is applied. This wrapper
    uses no clean image, mask, wind or emission metadata during inference.
    """

    def __init__(self, arch):
        super().__init__()
        if arch not in PAPER_SEG_ARCHS:
            raise ValueError("unknown Yang segmentation architecture")
        verify_paper_vendor(arch)
        self.arch = arch
        self.returns_probabilities = arch != "paper_segformer"
        if arch == "paper_cnn_aspp":
            from .vendor.yang2026.models.cnn_aspp import CNN_ASPP
            # Exactly configs/enh/cnn_aspp.yaml, including ASPP LeakyReLU.
            self.author_settings = {"in_channels": 1, "dropout_rate": 0.5, "atrous_rates": [3, 6, 12, 18],
                                    "activation": "leakyrelu", "negative_slope": 0.01}
            self.author = CNN_ASPP(**self.author_settings)
            self.pad_multiple = 1
        elif arch == "paper_inception_unet":
            from .vendor.yang2026.models.inception_unet import InceptionUNetStandard
            self.author_settings = {"n_channels": 1, "n_classes": 1}
            self.author = InceptionUNetStandard(**self.author_settings)
            self.pad_multiple = 16
        else:
            from importlib.metadata import PackageNotFoundError, version
            try:
                installed = version("transformers")
            except PackageNotFoundError as exc:
                raise ImportError("paper_segformer requires optional transformers==4.55.0; keep the existing torch/numpy/scipy environment") from exc
            if installed != "4.55.0":
                raise ImportError(f"paper_segformer requires the author pin transformers==4.55.0, found {installed}")
            from .vendor.yang2026.models.segformer import build_segformer
            # Original ENH YAML specifies no segformer_config overrides.
            self.author_settings = {"in_channels": 1, "num_labels": 1, "config_overrides": None}
            self.author = build_segformer(**self.author_settings)
            self.pad_multiple = 32

    def training_spec(self):
        info = {"author_commit": "fdb487b8f1ed5b31f628a56f01d0e8cfb7b5312a", "arch": self.arch,
                "author_model_settings": self.author_settings, "shared_frames": 3, "per_frame_channels": 1,
                "normalization": "framewise_minmax_after_common_scale_eps1e-8", "author_output": "probability" if self.returns_probabilities else "logits",
                "project_output": "three_logits", "probability_logit_epsilon": "torch.finfo(dtype).eps",
                "runtime_versions": {"torch": str(torch.__version__), "numpy": np.__version__},
                "padding": {"multiple": self.pad_multiple, "mode": "replicate", "crop_back": True},
                "width_option": "fixed author channels; width32 is a compatibility marker, not author width"}
        if self.arch == "paper_segformer":
            info["transformers_version"] = "4.55.0"
            info["actual_segformer_config"] = self.author.config.to_dict()
        return info

    @staticmethod
    def normalize_frames(x):
        low, high = x.amin(dim=(-2, -1), keepdim=True), x.amax(dim=(-2, -1), keepdim=True)
        return (x - low) / (high - low + 1e-8)

    def forward(self, x):
        if x.ndim != 4 or x.shape[1] != 3 or min(x.shape[0], *x.shape[-2:]) < 1:
            raise ValueError("paper segmentation input must be B x 3 x H x W")
        batch, frames, height, width = x.shape
        flat = self.normalize_frames(x).reshape(batch * frames, 1, height, width)
        ph = max(self.pad_multiple, math.ceil(height / self.pad_multiple) * self.pad_multiple) - height
        pw = max(self.pad_multiple, math.ceil(width / self.pad_multiple) * self.pad_multiple) - width
        if ph or pw:
            flat = F.pad(flat, (0, pw, 0, ph), mode="replicate")
        if self.returns_probabilities:
            probabilities = self.author(flat)
            epsilon = torch.finfo(probabilities.dtype).eps
            logits = torch.logit(probabilities.clamp(epsilon, 1 - epsilon))
        else:
            from .vendor.yang2026.models.segformer import resize_logits
            logits = resize_logits(self.author(flat).logits, flat.shape[-2:])
        if logits.shape != (batch * frames, 1, flat.shape[-2], flat.shape[-1]):
            raise ValueError("author segmentation output does not match one-channel spatial logits")
        return logits[..., :height, :width].reshape(batch, frames, height, width).contiguous()


def _block(i, o):
    return nn.Sequential(nn.Conv2d(i, o, 3, padding=1), nn.GroupNorm(8, o), nn.SiLU(), nn.Conv2d(o, o, 3, padding=1), nn.GroupNorm(8, o), nn.SiLU())


class UNet(nn.Module):
    def __init__(self, in_ch, out_ch, width=32):
        super().__init__()
        w = width
        self.d1, self.d2, self.d3, self.mid = _block(in_ch, w), _block(w, 2 * w), _block(2 * w, 4 * w), _block(4 * w, 8 * w)
        self.u3, self.u2, self.u1 = _block(12 * w, 4 * w), _block(6 * w, 2 * w), _block(3 * w, w)
        self.head = nn.Conv2d(w, out_ch, 1)

    def forward(self, x):
        a = self.d1(x)
        b = self.d2(F.avg_pool2d(a, 2))
        c = self.d3(F.avg_pool2d(b, 2))
        m = self.mid(F.avg_pool2d(c, 2))
        up = lambda t, ref: F.interpolate(t, size=ref.shape[-2:], mode="bilinear", align_corners=False)
        c = self.u3(torch.cat([up(m, c), c], 1))
        b = self.u2(torch.cat([up(c, b), b], 1))
        a = self.u1(torch.cat([up(b, a), a], 1))
        return self.head(a)


class ASPPNet(nn.Module):
    """Convolution stem + parallel dilated convolutions + image pooling (the CNN-ASPP idea of Yang et al. 2026)."""

    def __init__(self, in_ch, out_ch, width=32):
        super().__init__()
        w = width
        self.stem = nn.Sequential(_block(in_ch, w), nn.AvgPool2d(2), _block(w, 2 * w))
        self.branches = nn.ModuleList([nn.Sequential(nn.Conv2d(2 * w, w, 3, padding=d, dilation=d), nn.GroupNorm(8, w), nn.SiLU()) for d in (1, 3, 6, 12)])
        self.pool = nn.Sequential(nn.AdaptiveAvgPool2d(1), nn.Conv2d(2 * w, w, 1), nn.SiLU())
        self.fuse = _block(5 * w, 2 * w)
        self.head = nn.Conv2d(2 * w, out_ch, 1)

    def forward(self, x):
        s = self.stem(x)
        parts = [b(s) for b in self.branches] + [self.pool(s).expand(-1, -1, *s.shape[-2:])]
        y = self.head(self.fuse(torch.cat(parts, 1)))
        return F.interpolate(y, size=x.shape[-2:], mode="bilinear", align_corners=False)


class Regressor(nn.Module):
    def __init__(self, in_ch=6, width=32, out_dim=1):
        super().__init__()
        w = width
        self.out_dim = out_dim
        layers, c = [], in_ch
        for o in (w, 2 * w, 4 * w, 8 * w):
            layers += [_block(c, o), nn.AvgPool2d(2)]
            c = o
        self.enc = nn.Sequential(*layers)
        self.head = nn.Sequential(nn.Linear(2 * c, 4 * w), nn.SiLU(), nn.Linear(4 * w, out_dim))

    def forward(self, x):
        f = self.enc(x)
        y = self.head(torch.cat([f.mean((2, 3)), f.amax((2, 3))], 1))
        return y[:, 0] if self.out_dim == 1 else y


class CorrRegressor(nn.Module):
    """Image-only global displacement model; this is a project architecture.

    Shared learned features and explicit correlation borrow the matching idea
    from PWC-Net (https://arxiv.org/abs/1709.02371) and RAFT
    (https://arxiv.org/abs/2003.12039). This model does not reproduce either
    paper: it has no pyramid warping or recurrent dense-flow update. It reduces
    stride-4 all-pairs matches with learned foreground attention to one global
    target-minus-source displacement and adds a bounded subpixel residual.
    Attention sees input image features only, never masks or physical truth.
    The output is B x 2 [u right, v down] / VEL_UNIT_PX, like Regressor.
    """

    def __init__(self, width=32):
        super().__init__()
        if width < 8 or width % 8:
            raise ValueError("correlation width must be a positive multiple of 8")
        w = width
        self.encoder = nn.Sequential(
            nn.Conv2d(1, w, 3, stride=2, padding=1), nn.GroupNorm(8, w), nn.SiLU(), _block(w, w),
            nn.Conv2d(w, 2 * w, 3, stride=2, padding=1), nn.GroupNorm(8, 2 * w), nn.SiLU(), _block(2 * w, 2 * w),
        )
        self.attention = nn.Sequential(nn.Conv2d(2 * w, w, 1), nn.SiLU(), nn.Conv2d(w, 1, 1))
        self.residual = nn.Sequential(nn.Linear(8 * w + 2, 4 * w), nn.SiLU(), nn.Linear(4 * w, 2))
        nn.init.zeros_(self.residual[-1].weight)
        nn.init.zeros_(self.residual[-1].bias)

    @staticmethod
    def correlation_displacement(features_a, features_b, attention_logits, spacing_px=4.0, temperature=20.0):
        """Soft all-pairs matching with positive displacement toward frame B.

        Feature-grid coordinates are converted to native pixels with the known
        encoder stride. Both softmax operations remain differentiable; tests
        can probe geometry directly with artificial features without claiming
        that an untrained image encoder already estimates real motion.
        """
        if features_a.ndim != 4 or features_a.shape != features_b.shape:
            raise ValueError("correlation features must have the same B x C x H x W shape")
        batch, channels, height, width = features_a.shape
        if min(batch, channels, height, width) < 1 or attention_logits.shape != (batch, 1, height, width):
            raise ValueError("correlation attention must have shape B x 1 x H x W")
        if not math.isfinite(spacing_px) or spacing_px <= 0 or not math.isfinite(temperature) or temperature <= 0:
            raise ValueError("correlation spacing and temperature must be finite and positive")
        a = F.normalize(features_a.flatten(2), dim=1, eps=1e-6)
        b = F.normalize(features_b.flatten(2), dim=1, eps=1e-6)
        cost_volume = torch.bmm(a.transpose(1, 2), b)  # B x source positions x target positions
        matches = (cost_volume * temperature).softmax(dim=-1)
        rows, cols = torch.meshgrid(
            torch.arange(height, dtype=features_a.dtype, device=features_a.device),
            torch.arange(width, dtype=features_a.dtype, device=features_a.device), indexing="ij",
        )
        coordinates = torch.stack((cols, rows), dim=-1).reshape(-1, 2) * spacing_px
        expected_target = torch.matmul(matches, coordinates)
        displacement = expected_target - coordinates.unsqueeze(0)
        foreground = attention_logits.flatten(2).softmax(dim=-1).transpose(1, 2)
        return (foreground * displacement).sum(dim=1)

    def forward(self, x):
        if x.ndim != 4 or x.shape[1] != 2 or min(x.shape[-2:]) < 4:
            raise ValueError("correlation velocity input must have shape B x 2 x H x W with H,W >= 4")
        both = self.encoder(torch.cat((x[:, :1], x[:, 1:2]), dim=0))
        a, b = both.chunk(2, dim=0)
        coarse_px = self.correlation_displacement(a, b, self.attention(a))
        pooled = torch.cat((a.mean((2, 3)), a.amax((2, 3)), b.mean((2, 3)), b.amax((2, 3)),
                            coarse_px / VEL_UNIT_PX), dim=1)
        residual_px = 0.5 * torch.tanh(self.residual(pooled))
        return (coarse_px + residual_px) / VEL_UNIT_PX


def build(task: str, arch: str = "unet", width: int = 32) -> nn.Module:
    if arch in PAPER_SEG_ARCHS:
        if task != "seg" or width != 32:
            raise ValueError("paper architectures require task seg and the width32 compatibility marker; author channels are fixed")
        return PaperFrameSegmenter(arch)
    if arch == "corr":
        if task != "vel":
            raise ValueError("corr architecture is only valid for task vel")
        return CorrRegressor(width)
    if task == "regress":
        return Regressor(6, width)
    if task == "vel":
        return Regressor(2, width, out_dim=2)
    if task not in ("seg", "denoise"):
        raise ValueError(task)
    if arch == "aspp":
        return ASPPNet(3, 3, width)
    return UNet(3, 3, width)


def save_checkpoint(path, model, task, arch, width, steps, val_metric, extra=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".pending_", dir=path.parent)
    os.close(fd)
    try:
        torch.save({"task": task, "arch": arch, "width": width, "model": model.state_dict(), "optimizer_steps": int(steps),
                    "val_metric": float(val_metric), **(extra or {})}, temporary)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _json(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"missing/invalid aux completion evidence: {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"invalid aux evidence object: {path}")
    return value


def _bound_path(root, relative):
    p = (Path(root) / relative).resolve()
    if not p.is_relative_to(Path(root).resolve()):
        raise ValueError("aux evidence path escapes the project")
    return p


def _completion_proof(path):
    path = Path(path).resolve()
    folder = path.parent
    try:
        evidence_before = {name: file_sha(folder / name) for name in ("completion.json", "train.status.json", "train.provenance.json", "history.json")}
    except OSError as exc:
        raise ValueError(f"missing/invalid aux completion evidence: {exc}") from exc
    completion = _json(folder / "completion.json")
    status = _json(folder / "train.status.json")
    provenance = _json(folder / "train.provenance.json")
    try:
        if completion.get("schema") != "plume_wind_aux_completion_v1" or completion.get("status") != "complete":
            raise ValueError("aux model has no production completion proof")
        if provenance.get("schema") != "plume_wind_aux_provenance_v1":
            raise ValueError("unknown aux provenance schema")
        for item in (completion, status):
            if item.get("smoke") is not False or item.get("val_split") != "cal300" or item.get("val_count") != 300:
                raise ValueError("production aux requires non-smoke full cal300 selection")
        args = provenance["args"]
        total = completion["total_steps_completed"]
        if type(total) is not int or total <= 0 or status.get("status") != "complete" or status.get("total_steps_completed") != total or status.get("optimizer_steps") != total or args["steps"] != total:
            raise ValueError("aux training did not finish its requested optimizer budget")
        if args.get("val_split") != "cal300" or args.get("val_limit") is not None or provenance.get("smoke") is not False:
            raise ValueError("partial/foreign validation checkpoint cannot be a production model")
        for filename, key in ((path.name, "checkpoint_sha256"), ("history.json", "history_sha256"),
                              ("train.provenance.json", "provenance_sha256"), ("train.status.json", "train_status_sha256")):
            if file_sha(folder / filename) != completion[key]:
                raise ValueError(f"aux completion hash mismatch: {filename}")
        if canonical_sha(provenance["effective_protocol"]) != completion["protocol_fingerprint"] or provenance["protocol_fingerprint"] != completion["protocol_fingerprint"]:
            raise ValueError("aux effective training protocol fingerprint mismatch")
        # Validate the ORIGINAL listed cohort, not the current glob: later TRAIN additions are allowed.
        for relative, expected in {**provenance["training_files"], **provenance["calibration_files"]}.items():
            if file_record(_bound_path(PROJECT, relative)) != expected:
                raise ValueError(f"aux original input changed: {relative}")
        for relative, expected in provenance["source_files"].items():
            if file_record(_bound_path(folder / "source_snapshot", relative)) != expected:
                raise ValueError(f"aux archived training source changed: {relative}")
        if canonical_sha(provenance["training_files"]) != completion["training_fingerprint"] or canonical_sha(provenance["source_files"]) != completion["source_fingerprint"]:
            raise ValueError("aux source/training input fingerprint mismatch")
        verified = verify_inputs(PROJECT)
        if verified["eval_fingerprint"] != completion["eval_fingerprint"] or provenance["eval_fingerprint"] != completion["eval_fingerprint"]:
            raise ValueError("aux model was selected on a different fixed evaluation set")
        history = json.loads((folder / "history.json").read_text(encoding="utf-8"))
        if not history or history[-1]["optimizer_steps"] != total:
            raise ValueError("aux history does not prove complete training")
        steps = [r["optimizer_steps"] for r in history]
        if steps != sorted(set(steps)) or steps[0] <= 0:
            raise ValueError("aux history step order invalid")
        selected = completion["selected_checkpoint_step"]
        if type(selected) is not int or not 0 < selected <= total or selected not in steps:
            raise ValueError("selected aux checkpoint is not a recorded completed-budget candidate")
        if not all(math.isfinite(r["val_metric"]) for r in history):
            raise ValueError("nonfinite auxiliary checkpoint-selection metric")
        best_row = (max if args["task"] == "seg" else min)(history, key=lambda r: r["val_metric"])
        if best_row["optimizer_steps"] != selected:
            raise ValueError("aux selected checkpoint does not follow its cal300 selection rule")
        if any(file_sha(folder / name) != digest for name, digest in evidence_before.items()):
            raise ValueError("aux completion evidence changed while loading")
    except (KeyError, TypeError, OSError, RuntimeError) as exc:
        raise ValueError(f"invalid aux production proof: {exc}") from exc
    return completion, provenance


def load_aux(path, device="cpu", *, require_complete=True):
    """Production loading is strict; False is reserved for artificial serialization fixtures."""
    path = Path(path).resolve()
    before = file_sha(path)
    proof, provenance = _completion_proof(path) if require_complete else (None, None)
    ck = torch.load(path, map_location=device, weights_only=False)
    if int(ck.get("optimizer_steps", 0)) <= 0:
        raise ValueError("checkpoint has zero optimizer steps")
    if file_sha(path) != before:
        raise ValueError("aux checkpoint changed while loading")
    if require_complete:
        if ck.get("smoke") is not False or ck.get("val_split") != "cal300" or ck.get("val_count") != 300:
            raise ValueError("aux checkpoint is partial/smoke or was not selected on cal300")
        if ck["optimizer_steps"] != proof["selected_checkpoint_step"] or ck.get("provenance_sha256") != proof["provenance_sha256"]:
            raise ValueError("aux selected checkpoint/provenance differs from completion proof")
        if ck.get("eval_fingerprint") != proof["eval_fingerprint"] or ck.get("protocol_fingerprint") != proof["protocol_fingerprint"]:
            raise ValueError("aux checkpoint input/protocol binding differs from completion proof")
        for key in ("task", "arch", "width"):
            if ck[key] != provenance["args"][key]:
                raise ValueError(f"aux checkpoint architecture differs from proven run: {key}")
        chosen = next(r for r in json.loads((path.parent / "history.json").read_text(encoding="utf-8")) if r["optimizer_steps"] == ck["optimizer_steps"])
        if ck["val_metric"] != chosen["val_metric"]:
            raise ValueError("aux selected validation metric differs from history")
        ck.update(_protocol_verified=True, _checkpoint_sha256=before, _completion_sha256=file_sha(path.parent / "completion.json"),
                  _completion=proof, eval_fingerprint=proof["eval_fingerprint"], protocol_fingerprint=proof["protocol_fingerprint"])
    model = build(ck["task"], ck["arch"], ck["width"])
    model.load_state_dict(ck["model"])
    return model.to(device).eval(), ck


# ---------------------------------------------------------------- inputs

def frame_scale(noisy: np.ndarray) -> float:
    return max(float(np.percentile(np.abs(noisy), 99.9)), 1e-6)


def regress_inputs(noisy, source_rc, east_mps, north_mps) -> np.ndarray:
    """[6,H,W]: 3 normalized frames, wind unit vector (col, row axes) as constant maps, source blob."""
    t, h, w = noisy.shape
    speed = math.hypot(east_mps, north_mps)
    rows, cols = np.indices((h, w))
    blob = np.exp(-((rows - source_rc[0]) ** 2 + (cols - source_rc[1]) ** 2) / (2 * 3.0 ** 2))
    x = np.empty((6, h, w), dtype=np.float32)
    x[:3] = noisy / frame_scale(noisy)
    x[3], x[4], x[5] = east_mps / speed, -north_mps / speed, blob
    return x


def regress_target(emission_kgph, speed_mps, gsd_m, scale) -> float:
    return math.log(emission_kgph / (speed_mps * 3600.0 * PPM_M_TO_KG_M2 * gsd_m * scale))


def _padded(model, x):
    h, w = x.shape[-2:]
    ph, pw = (-h) % 8, (-w) % 8
    if ph or pw:
        x = F.pad(x, (0, pw, 0, ph), mode="replicate")
    return model(x)[..., :h, :w] if model.__class__ is not Regressor else model(x)


def _triplet(frames):
    f = np.asarray(frames, dtype=np.float32)
    if f.shape[0] == 2:  # two-frame scenes: repeat the last frame
        f = np.concatenate([f, f[-1:]])
    return f[:3]


@torch.no_grad()
def apply_seg(model, noisy, device="cpu") -> np.ndarray:
    f = _triplet(noisy)
    x = torch.from_numpy(f / frame_scale(f))[None].to(device)
    return (_padded(model, x)[0] > 0).cpu().numpy()[: len(noisy)]


@torch.no_grad()
def apply_denoise(model, noisy, device="cpu") -> np.ndarray:
    f = _triplet(noisy)
    s = frame_scale(f)
    x = torch.from_numpy(f / s)[None].to(device)
    return ((x - _padded(model, x))[0].float().cpu().numpy() * s)[: len(noisy)]  # the network predicts the noise


@torch.no_grad()
def apply_regress(model, noisy, source_rc, east_mps, north_mps, gsd_m, device="cpu") -> float:
    speed = math.hypot(east_mps, north_mps)
    if not np.isfinite(speed) or speed <= 0:
        return math.nan
    f = _triplet(noisy)
    x = torch.from_numpy(regress_inputs(f, source_rc, east_mps, north_mps))[None].to(device)
    d = float(torch.exp(_padded(model, x))[0])
    return speed * 3600.0 * PPM_M_TO_KG_M2 * gsd_m * frame_scale(f) * d


@torch.no_grad()
def apply_vel(model, frame_a, frame_b, device="cpu"):
    """One displacement (u, v) in px for the whole plume between two frames. Never abstains."""
    pair = np.stack([frame_a, frame_b]).astype(np.float32)
    x = torch.from_numpy(pair / frame_scale(pair))[None].to(device)
    u, v = (model(x)[0].float().cpu().numpy() * VEL_UNIT_PX).tolist()
    return float(u), float(v)
