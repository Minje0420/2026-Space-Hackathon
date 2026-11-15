"""Artificial source/adapter/loss guards; scientific performance is server-only.

The SegFormer integration tests are optional when transformers is unavailable.
The paper-model deployment wave must install its pinned dependency and run
these tests without optional-model skips before claiming all three are usable.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json

import pytest

torch = pytest.importorskip("torch")
import torch.nn.functional as F

from plume_wind.nets import (PAPER_SEG_ARCHS, PROJECT, PaperFrameSegmenter, apply_seg, build,
                             paper_dependency_paths, verify_paper_vendor)


@pytest.fixture(scope="module")
def trainer():
    spec = importlib.util.spec_from_file_location("paper_seg_train_fixture", PROJECT / "train_aux.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def optional_segformer(arch):
    if arch == "paper_segformer":
        pytest.importorskip("transformers", reason="optional author model requires transformers==4.55.0")


def test_author_files_retain_exact_git_blob_and_sha():
    root = PROJECT / "src/plume_wind/vendor/yang2026"
    manifest = json.loads((root / "UPSTREAM_PROVENANCE.json").read_text(encoding="utf-8"))
    assert manifest["commit"] == "fdb487b8f1ed5b31f628a56f01d0e8cfb7b5312a"
    assert manifest["upstream_files_modified"] is False
    for relative, expected in manifest["files"].items():
        content = (root / relative).read_bytes()
        assert len(content) == expected["bytes"]
        assert hashlib.sha256(content).hexdigest() == expected["sha256"]
        assert hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest() == expected["git_blob_sha"]


@pytest.mark.parametrize("arch", PAPER_SEG_ARCHS)
def test_seg_architectures_are_rejected_for_nonseg_tasks(arch, trainer):
    with pytest.raises(ValueError, match="task seg"):
        trainer.validate_segmentation_options("vel", arch, "bce")
    with pytest.raises(ValueError, match="task seg"):
        build("denoise", arch)
    with pytest.raises(ValueError, match="channels are fixed"):
        trainer.validate_segmentation_options("seg", arch, "bce", width=16)


def test_seg_loss_options_are_explicit_and_default_bce_is_unchanged(trainer):
    logits = torch.tensor([-2.0, 0.2, 1.1], requires_grad=True)
    targets = torch.tensor([0.0, 1.0, 1.0])
    assert torch.equal(trainer.segmentation_loss(logits, targets), F.binary_cross_entropy_with_logits(logits, targets))
    with pytest.raises(ValueError, match="only valid for task seg"):
        trainer.validate_segmentation_options("regress", "unet", "tversky")
    with pytest.raises(ValueError, match="seg-loss"):
        trainer.segmentation_loss(logits, targets, "unsupported")


def test_exact_tversky_weights_and_gradient_do_not_double_sigmoid(trainer):
    probabilities = torch.tensor([0.1, 0.25, 0.8, 0.9])
    targets = torch.tensor([1.0, 0.0, 1.0, 0.0])
    logits = torch.logit(probabilities).requires_grad_()
    tp = (probabilities * targets).sum()
    fp = (probabilities * (1 - targets)).sum()
    fn = ((1 - probabilities) * targets).sum()
    expected = 1 - (tp + 1e-7) / (tp + 0.3 * fn + 0.7 * fp + 1e-7)
    loss = trainer.segmentation_loss(logits, targets, "tversky")
    assert torch.allclose(loss, expected, atol=1e-7, rtol=1e-6)
    loss.backward()
    assert torch.isfinite(logits.grad).all()
    assert (logits.grad[targets == 1] < 0).all()
    assert (logits.grad[targets == 0] > 0).all()


@pytest.mark.parametrize("arch", ("paper_cnn_aspp", "paper_inception_unet"))
def test_probability_adapter_matches_author_probabilities(arch):
    model = build("seg", arch).eval()
    inputs = torch.linspace(-1, 2, 3 * 32 * 48).reshape(1, 3, 32, 48)
    flat = model.normalize_frames(inputs).reshape(3, 1, 32, 48)
    with torch.no_grad():
        author_probability = model.author(flat).reshape_as(inputs)
        recovered = model(inputs).sigmoid()
    assert torch.allclose(recovered, author_probability, atol=2e-6, rtol=1e-5)
    assert not torch.allclose(recovered, author_probability.sigmoid(), atol=1e-3, rtol=1e-3)


@pytest.mark.parametrize("arch", PAPER_SEG_ARCHS)
def test_paper_models_support_shared_128_frames_and_odd_spatial_shapes(arch):
    optional_segformer(arch)
    model = build("seg", arch).eval()
    assert isinstance(model, PaperFrameSegmenter)
    assert len(list(model.children())) == 1  # one author network, shared across time
    inputs = torch.randn(1, 3, 128, 128)
    with torch.no_grad():
        result = model(inputs)
        permuted = model(inputs[:, [2, 0, 1]])
        odd = model(torch.randn(1, 3, 35, 37))
    assert result.shape == inputs.shape and torch.isfinite(result).all()
    assert torch.allclose(permuted, result[:, [2, 0, 1]], atol=2e-5, rtol=1e-4)
    assert odd.shape == (1, 3, 35, 37) and torch.isfinite(odd).all()
    spec = model.training_spec()
    assert spec["per_frame_channels"] == 1 and spec["shared_frames"] == 3
    if arch == "paper_segformer":
        assert spec["author_model_settings"]["config_overrides"] is None
        assert spec["actual_segformer_config"]["num_channels"] == 1
        assert spec["transformers_version"] == "4.55.0"


@pytest.mark.parametrize("arch", PAPER_SEG_ARCHS)
def test_paper_models_have_finite_training_gradients(arch, trainer):
    optional_segformer(arch)
    model = build("seg", arch).train()
    inputs = torch.randn(1, 3, 32, 32)
    target = (inputs > 0).float()
    loss = trainer.segmentation_loss(model(inputs), target, "tversky")
    loss.backward()
    grads = [parameter.grad for parameter in model.parameters() if parameter.grad is not None]
    assert torch.isfinite(loss) and grads
    assert all(torch.isfinite(grad).all() for grad in grads)
    assert any(grad.abs().sum() > 0 for grad in grads)


def test_framewise_minmax_uses_only_the_corresponding_frame():
    x = torch.tensor([[[[1., 3.]], [[10., 30.]], [[-3., -1.]]]])
    assert torch.allclose(PaperFrameSegmenter.normalize_frames(x), torch.tensor([[[[0., 1.]], [[0., 1.]], [[0., 1.]]]]))
    flat = torch.ones(2, 3, 8, 8)
    assert torch.equal(PaperFrameSegmenter.normalize_frames(flat), torch.zeros_like(flat))


def test_apply_seg_keeps_logit_threshold_shape_and_two_frame_contract():
    model = build("seg", "paper_cnn_aspp").eval()
    model.author = torch.nn.Identity()  # artificial probabilities, including endpoints0/1
    frames = torch.arange(2 * 35 * 38, dtype=torch.float32).reshape(2, 35, 38).numpy()
    actual = apply_seg(model, frames)
    low = frames.min(axis=(-2, -1), keepdims=True)
    high = frames.max(axis=(-2, -1), keepdims=True)
    expected = (frames - low) / (high - low) > 0.5
    assert actual.shape == (2, 35, 38)
    assert (actual == expected).all()


def test_vendor_integrity_guard_rejects_an_edited_author_module(tmp_path, monkeypatch):
    import plume_wind.nets as nets
    prefix = "src/plume_wind/vendor/yang2026/"
    paths = paper_dependency_paths("paper_cnn_aspp", "bce")
    for relative in paths:
        source = PROJECT / relative
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
    changed = tmp_path / prefix / "models/cnn_aspp.py"
    changed.write_bytes(changed.read_bytes() + b"\n# artificial corruption\n")
    monkeypatch.setattr(nets, "PROJECT", tmp_path)
    with pytest.raises(ValueError, match="author source/config changed"):
        verify_paper_vendor("paper_cnn_aspp", "bce")


def test_optional_sources_and_requirements_are_bound_per_actual_architecture():
    paths = set(paper_dependency_paths("paper_inception_unet", "tversky"))
    prefix = "src/plume_wind/vendor/yang2026/"
    assert prefix + "models/inception_unet.py" in paths
    assert prefix + "models/cnn_aspp.py" not in paths
    assert prefix + "models/segformer.py" not in paths
    assert prefix + "configs/enh/inception_unet.yaml" in paths
    assert prefix + "losses/tversky.py" in paths
    assert {"requirements-yang2026.txt", "requirements-server.txt", prefix + "requirements.txt"} <= paths
    assert paper_dependency_paths("unet", "bce") == ()
    verify_paper_vendor("paper_inception_unet", "tversky")


def test_segformer_dependency_is_lazy_and_pin_is_enforced(monkeypatch):
    import importlib.metadata
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "0.0.0")
    # CNN does not inspect/import transformers; only SegFormer requires it.
    assert build("seg", "paper_cnn_aspp").arch == "paper_cnn_aspp"
    with pytest.raises(ImportError, match="transformers==4.55.0"):
        build("seg", "paper_segformer")
