"""Analytic tensor/selection fixtures; no physical LES/model performance claims."""
from pathlib import Path

import pytest
import torch

from plume_wind import les_nets, nets


def test_state_checksum_binds_names_shapes_dtypes_and_values():
    state = {"float": torch.tensor([1.0, 2.0]), "counter": torch.tensor(3, dtype=torch.int64)}
    original = les_nets.state_sha256(state)
    assert les_nets.state_sha256(dict(reversed(list(state.items())))) == original
    changed = {**state, "float": state["float"].clone()}
    changed["float"][0] += 1
    assert les_nets.state_sha256(changed) != original
    assert les_nets.state_sha256({**state, "float": state["float"].double()}) != original


def test_selection_uses_first_strict_calibration_optimum_and_declared_stop():
    history = [{"optimizer_steps": i + 1, "val_metric": v, "train_loss": 1.0} for i, v in enumerate([0.4, 0.4, 0.4])]
    best, step, reason = les_nets.history_selection(history, "denoise", 100, 2)
    assert best["optimizer_steps"] == 1 and step == 3 and reason == "calibration_patience"
    with pytest.raises(ValueError, match="ignored"):
        les_nets.history_selection(history + [{"optimizer_steps": 4, "val_metric": 0.4, "train_loss": 1}], "denoise", 100, 2)
    with pytest.raises(ValueError, match="partial"):
        les_nets.history_selection(history, "denoise", 100, 0)
    best, step, reason = les_nets.history_selection(history, "seg", 3, 0)
    assert best["optimizer_steps"] == 1 and reason == "budget"


def test_selection_rejects_duplicate_steps_and_nonfinite_metrics():
    row = {"optimizer_steps": 1, "val_metric": 1.0, "train_loss": 1.0}
    with pytest.raises(ValueError, match="order"):
        les_nets.history_selection([row, row], "vel", 2, 0)
    with pytest.raises(ValueError, match="nonfinite"):
        les_nets.history_selection([{**row, "val_metric": float("nan")}], "vel", 1, 0)


def test_original_four_model_and_apply_implementations_are_preserved():
    # Identity ensures the new proof layer cannot accidentally substitute new
    # preprocessing/output math. Actual gradients are exercised by trainer tests.
    assert les_nets.build is nets.build
    for name in ("apply_vel", "apply_seg", "apply_denoise", "apply_regress"):
        assert getattr(les_nets, name) is getattr(nets, name)


def test_new_production_loader_has_no_fixture_or_partial_bypass(tmp_path):
    with pytest.raises(ValueError, match="evidence"):
        les_nets.load_les_aux(tmp_path / "best.pt", project=tmp_path)
    with pytest.raises(ValueError, match="best.pt"):
        les_nets.load_les_aux(tmp_path / "last.pt", project=tmp_path)
    with pytest.raises(TypeError):
        les_nets.load_les_aux(tmp_path / "best.pt", project=tmp_path, require_complete=False)


def test_bound_model_evidence_cannot_escape_project(tmp_path):
    with pytest.raises(ValueError, match="escapes"):
        les_nets.bound_path(tmp_path, "../outside.pt")
