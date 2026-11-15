"""CPU artificial fixtures for the next velocity ablation; no production data.

These check the loss weighting, correlation coordinate convention and trainable
path. They do not claim an untrained encoder is an accurate motion estimator.
"""
from pathlib import Path
import sys

import numpy as np
import pytest

torch = pytest.importorskip("torch")
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from train_aux import validate_velocity_options, velocity_loss
from plume_wind.nets import CorrRegressor, Regressor, VEL_UNIT_PX, apply_vel, build, load_aux, save_checkpoint


def test_absolute_velocity_loss_is_the_original_call():
    prediction = torch.tensor([[0.25, -0.5], [2.0, 0.0]], requires_grad=True)
    target = torch.tensor([[0.2, -0.3], [-0.5, 0.1]])
    assert torch.equal(velocity_loss(prediction, target), F.smooth_l1_loss(prediction, target))


def test_relative_loss_weights_fractional_error_instead_of_displacement_scale():
    target = torch.tensor([[2.0, 0.0], [20.0, 0.0]], dtype=torch.float64) / VEL_UNIT_PX
    prediction = 1.2 * target
    losses = [velocity_loss(prediction[i:i + 1], target[i:i + 1], "relative") for i in range(2)]
    assert float(losses[0]) == pytest.approx(float(losses[1]), rel=1e-12)
    absolute = [velocity_loss(prediction[i:i + 1], target[i:i + 1]) for i in range(2)]
    assert float(absolute[1]) > float(absolute[0]) * 50


def test_relative_loss_one_pixel_floor_bounds_stationary_weight_and_gradient():
    target = torch.tensor([[0.0, 0.0], [0.5, 0.0]], dtype=torch.float64) / VEL_UNIT_PX
    prediction = (target + torch.tensor([[1.0, 0.0], [1.0, 0.0]], dtype=torch.float64) / VEL_UNIT_PX).requires_grad_()
    loss = velocity_loss(prediction, target, "relative")
    assert float(loss) == pytest.approx(0.25)
    loss.backward()
    assert torch.isfinite(prediction.grad).all()
    assert torch.count_nonzero(prediction.grad) == 2


def test_relative_loss_uses_vector_norm_and_pixel_units():
    target = torch.tensor([[3.0, 4.0]], dtype=torch.float64) / VEL_UNIT_PX
    prediction = target + torch.tensor([[1.0, 0.0]], dtype=torch.float64) / VEL_UNIT_PX
    assert float(velocity_loss(prediction, target, "relative")) == pytest.approx(0.01)
    # A larger explicit pixel floor changes weighting by its squared ratio.
    assert float(velocity_loss(prediction, target, "relative", floor_px=10.0)) == pytest.approx(0.0025)


@pytest.mark.parametrize("floor", [0.0, -1.0, float("nan"), float("inf"), -float("inf")])
def test_velocity_floor_must_be_finite_positive(floor):
    with pytest.raises(ValueError, match="finite and positive"):
        validate_velocity_options("vel", "corr", "relative", floor)


@pytest.mark.parametrize("task", ["seg", "denoise", "regress"])
def test_velocity_options_cannot_silently_apply_to_another_task(task):
    validate_velocity_options(task, "unet", "absolute", 1.0)
    for arch, loss, floor in (("corr", "absolute", 1.0), ("unet", "relative", 1.0), ("unet", "absolute", 2.0)):
        with pytest.raises(ValueError, match="only valid for task vel"):
            validate_velocity_options(task, arch, loss, floor)
    with pytest.raises(ValueError, match="only valid for task vel"):
        build(task, "corr", width=8)


def test_relative_loss_rejects_accidental_scalar_or_broadcast_target():
    with pytest.raises(ValueError, match="B x 2"):
        velocity_loss(torch.zeros(2, 2), torch.zeros(2, 1), "relative")
    with pytest.raises(ValueError, match="B x 2"):
        velocity_loss(torch.zeros(2), torch.zeros(2), "relative")


def _one_hot_features(height=3, width=4):
    n = height * width
    return torch.eye(n, dtype=torch.float64).transpose(0, 1).reshape(1, n, height, width)


def _attention_at(row, col, height=3, width=4):
    logits = torch.full((1, 1, height, width), -80.0, dtype=torch.float64)
    logits[0, 0, row, col] = 80.0
    return logits


@pytest.mark.parametrize("dy,dx", [(0, 1), (1, 0), (1, 1), (-1, -1)])
def test_all_pairs_cost_volume_displacement_sign_spacing_and_reverse(dy, dx):
    a = _one_hot_features()
    b = torch.roll(a, shifts=(dy, dx), dims=(-2, -1))
    source_row, source_col = 1, 1
    forward = CorrRegressor.correlation_displacement(a, b, _attention_at(source_row, source_col), temperature=80.0)
    assert forward.shape == (1, 2)
    torch.testing.assert_close(forward, torch.tensor([[4.0 * dx, 4.0 * dy]], dtype=a.dtype), atol=1e-9, rtol=0)
    backward = CorrRegressor.correlation_displacement(b, a, _attention_at(source_row + dy, source_col + dx), temperature=80.0)
    torch.testing.assert_close(backward, -forward, atol=1e-9, rtol=0)


def test_cost_volume_identity_and_differentiable_features_and_attention():
    identity = _one_hot_features()
    zero = CorrRegressor.correlation_displacement(identity, identity, _attention_at(1, 1), temperature=80.0)
    torch.testing.assert_close(zero, torch.zeros_like(zero), atol=1e-9, rtol=0)
    generator = torch.Generator().manual_seed(21)
    a = torch.randn(2, 8, 3, 4, generator=generator, requires_grad=True)
    b = torch.randn(2, 8, 3, 4, generator=generator, requires_grad=True)
    attention = torch.randn(2, 1, 3, 4, generator=generator, requires_grad=True)
    displacement = CorrRegressor.correlation_displacement(a, b, attention)
    displacement.square().mean().backward()
    for tensor in (a, b, attention):
        assert tensor.grad is not None and torch.isfinite(tensor.grad).all()
        assert torch.count_nonzero(tensor.grad) > 0


def test_corr_forward_shape_image_only_gradient_and_bounded_residual():
    torch.manual_seed(32)
    model = build("vel", "corr", width=8)
    assert isinstance(model, CorrRegressor)
    images = torch.randn(2, 2, 16, 20, requires_grad=True)
    prediction = model(images)
    assert prediction.shape == (2, 2) and torch.isfinite(prediction).all()
    loss = velocity_loss(prediction, torch.tensor([[0.2, -0.1], [-0.15, 0.05]]), "relative")
    loss.backward()
    assert torch.isfinite(images.grad).all() and torch.count_nonzero(images.grad) > 0
    for module in (model.encoder, model.attention):
        grads = [p.grad for p in module.parameters()]
        assert all(g is not None and torch.isfinite(g).all() for g in grads)
        assert any(torch.count_nonzero(g) > 0 for g in grads)
    # Changing only the residual head cannot add more than half a native pixel.
    with torch.no_grad():
        before = model(images.detach())
        model.residual[-1].bias.copy_(torch.tensor([100.0, -100.0]))
        after = model(images.detach())
    torch.testing.assert_close((after - before) * VEL_UNIT_PX, torch.tensor([[0.5, -0.5], [0.5, -0.5]]), atol=1e-5, rtol=0)


@pytest.mark.parametrize("shape", [(2, 3, 16, 16), (2, 2, 3, 16), (2, 16, 16)])
def test_corr_rejects_input_that_is_not_an_image_pair(shape):
    with pytest.raises(ValueError, match="B x 2"):
        CorrRegressor(width=8)(torch.zeros(shape))


def test_existing_velocity_architectures_and_corr_serialization_contract(tmp_path):
    assert isinstance(build("vel", "unet", width=8), Regressor)
    assert isinstance(build("vel", "aspp", width=8), Regressor)
    torch.manual_seed(41)
    model = CorrRegressor(width=8).eval()
    path = tmp_path / "artificial_corr.pt"
    save_checkpoint(path, model, "vel", "corr", 8, 1, 0.5)
    loaded, checkpoint = load_aux(path, require_complete=False)
    assert checkpoint["arch"] == "corr" and isinstance(loaded, CorrRegressor)
    pair = np.random.default_rng(45).normal(size=(2, 16, 20)).astype(np.float32)
    first = apply_vel(model, pair[0], pair[1])
    second = apply_vel(loaded, pair[0], pair[1])
    assert len(first) == 2 and np.isfinite(first).all()
    np.testing.assert_allclose(first, second, rtol=1e-6, atol=1e-6)
