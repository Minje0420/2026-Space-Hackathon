"""Artificial filtered-seg input/binding guards. No real checkpoints/data used."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import v3_grid as grid


def fake_seg_module(monkeypatch, calls):
    def segment(model, frames, device):
        assert model == "seg"
        calls.append(np.array(frames, copy=True))
        return np.asarray(frames) > 0.5
    module = SimpleNamespace(apply_seg=segment, apply_denoise=lambda model, frames, device: np.asarray(frames) + 100)
    monkeypatch.setitem(sys.modules, "plume_wind.nets", module)
    return module


def test_mask_aliases_are_distinct_and_other_kinds_remain_rejected():
    actual = grid._definitions(["seg:mask=first.pt", "segf:mask=first.pt", "thresh"], "mask")
    assert list(actual) == ["seg:mask", "segf:mask", "thresh"]
    with pytest.raises(ValueError, match="invalid mask checkpoint kind"):
        grid._definitions(["learned:mask=first.pt"], "mask")
    with pytest.raises(ValueError, match="invalid filter checkpoint kind"):
        grid._definitions(["segf:mask=first.pt"], "filter")
    with pytest.raises(ValueError, match="duplicate mask alias"):
        grid._definitions(["segf:mask=first.pt", "segf:mask=second.pt"], "mask")


@pytest.mark.parametrize("count", (1, 2, 3))
def test_seg_filtered_infers_observed_filter_output_and_repeats_single(monkeypatch, count):
    calls = []
    fake_seg_module(monkeypatch, calls)
    frames = np.arange(count * 4 * 5, dtype=np.float32).reshape(count, 4, 5) / 10
    original = frames.copy()
    actual = grid.filtered_seg_masks("seg", frames, "cpu")
    assert np.array_equal(frames, original)
    assert len(calls) == 1
    expected_input = np.repeat(frames, 3, axis=0) if count == 1 else frames
    assert np.array_equal(calls[0], expected_input)
    assert np.array_equal(actual, frames > 0.5)
    assert actual.shape == frames.shape and actual.dtype == np.bool_


def test_bad_filtered_sequences_and_bad_seg_outputs_are_rejected(monkeypatch):
    calls = []
    module = fake_seg_module(monkeypatch, calls)
    for shape in ((4, 2, 2), (0, 2, 2), (3, 0, 2), (2, 2)):
        with pytest.raises(ValueError, match="segf expects"):
            grid.filtered_seg_masks("seg", np.zeros(shape, dtype=np.float32))
    module.apply_seg = lambda model, frames, device: np.zeros((1, 2, 2), dtype=bool)
    with pytest.raises(ValueError, match="matching boolean masks"):
        grid.filtered_seg_masks("seg", np.zeros((1, 2, 2), dtype=np.float32))
    module.apply_seg = lambda model, frames, device: np.zeros_like(frames, dtype=np.float32)
    with pytest.raises(ValueError, match="matching boolean masks"):
        grid.filtered_seg_masks("seg", np.zeros((3, 2, 2), dtype=np.float32))


def test_filtered_input_and_helper_source_are_bound_without_changing_old_methods(monkeypatch):
    table = {"profile_sha256": "profile", "profile": {"variant_rules": {"median|strict": {"rule": "fixture"}}}}
    old_record = {"sha256": "checkpoint", "completion_sha256": "proof", "runtime_sha256": "model-runtime"}
    old_key = "fixture|median|strict|none|seg:mask|fb0|ime"
    new_key = "fixture|median|strict|none|segf:mask|fb0|ime"
    auxiliary = {"seg:mask": old_record}
    old_binding = grid.combination_binding(old_key, table, {}, "physics", auxiliary, 1)
    new_record = grid.filtered_seg_auxiliary(old_record)
    assert old_record == {"sha256": "checkpoint", "completion_sha256": "proof", "runtime_sha256": "model-runtime"}
    assert new_record["input_source"] == "emission_filtered_repeat_single_v1"
    auxiliary["segf:mask"] = new_record
    assert grid.combination_binding(old_key, table, {}, "physics", auxiliary, 1) == old_binding
    first = grid.combination_binding(new_key, table, {}, "physics", auxiliary, 1)
    assert first != old_binding
    def changed_helper(*args):
        raise AssertionError("source-only fixture; never invoked")
    monkeypatch.setattr(grid, "filtered_seg_masks", changed_helper)
    changed = grid.filtered_seg_auxiliary(old_record)
    assert changed["input_preprocessing_sha256"] != new_record["input_preprocessing_sha256"]
    assert grid.combination_binding(new_key, table, {}, "physics", {"segf:mask": changed}, 1) != first
    assert grid.combination_binding(old_key, table, {}, "physics", auxiliary, 1) == old_binding


@pytest.mark.parametrize("enable_filtered", (False, True))
def test_grid_invokes_new_seg_only_for_each_current_filter_when_opted_in(tmp_path, monkeypatch, enable_filtered):
    """Tiny artificial main wiring fixture; strict production inputs are mocked.

    All velocities abstain, so no emission computation is needed. This checks
    the actual preprocessing loop rather than reimplementing that loop here.
    """
    calls, loads = [], []
    fake_seg_module(monkeypatch, calls)
    noisy = np.arange(2 * 3 * 4 * 5, dtype=np.float32).reshape(2, 3, 4, 5) / 20
    metadata = [{"index": i, "source_row": 1, "source_col": 1, "gsd_m": 10, "snr": 5,
                 "emission_mean_kgph": 100} for i in range(2)]
    class TinySplit:
        clean = np.zeros_like(noisy)
        def __init__(self, *_):
            self.noisy, self.meta = noisy, metadata
        def __len__(self):
            return len(metadata)
    class InlinePool:
        def __init__(self, workers, initializer, initargs):
            initializer(*initargs)
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def imap_unordered(self, fn, tasks):
            return map(fn, tasks)
    binding = {"split": "val", "samples": 2, "eval_fingerprint": "frozen", "sample_order_sha256": "fixture"}
    table = {"profile": {"variant_rules": {"median|strict": {"rule": "fixture"}}},
             "profile_sha256": "profile", "variants": {"median|strict": [None, None]}}
    velocity = tmp_path / "outputs/v3/velocity/val/fixture.json"
    velocity.parent.mkdir(parents=True)
    velocity.write_text(json.dumps(table))
    def load_aux(path, task, device, weights):
        loads.append(task)
        return task, {"sha256": "checkpoint", "completion_sha256": "completion", "runtime_sha256": "runtime"}
    monkeypatch.setattr(grid, "ROOT", tmp_path)
    monkeypatch.setattr(grid, "SeqSplit", TinySplit)
    monkeypatch.setattr(grid, "Pool", InlinePool)
    monkeypatch.setattr(grid, "require_fixed_data_dir", lambda *_: None)
    monkeypatch.setattr(grid, "verify_fixed", lambda: {"eval_fingerprint": "frozen"})
    monkeypatch.setattr(grid, "input_binding", lambda *_: binding)
    monkeypatch.setattr(grid, "validate_table", lambda obj, *_: obj)
    monkeypatch.setattr(grid, "require_registered_profile", lambda *_: None)
    monkeypatch.setattr(grid, "load_config", lambda *_: {"emission": {"near_source_px": 1}})
    monkeypatch.setattr(grid, "emission_runtime", lambda: "physics")
    monkeypatch.setattr(grid, "attach_to_source", lambda mask, *_: mask)
    monkeypatch.setattr(grid, "_load_aux", load_aux)
    masks = "seg:mask=fixture.pt" + (",segf:mask=fixture.pt" if enable_filtered else "")
    monkeypatch.setattr(sys, "argv", ["v3_grid.py", "--split", "val", "--tags", "fixture", "--workers", "1",
                                     "--emis-filters", "none,learned:dn=fixture.pt,tmean", "--masks", masks])
    grid.main()
    assert loads == (["denoise", "seg", "seg"] if enable_filtered else ["denoise", "seg"])
    assert len(calls) == len(noisy) * (4 if enable_filtered else 1)
    for i in range(len(noisy)):
        assert np.array_equal(calls[i], noisy[i])  # old seg always sees original noisy
    if enable_filtered:
        per_filter = [noisy, noisy + 100, np.repeat(noisy.mean(axis=1, keepdims=True), 3, axis=1)]
        for fi, expected in enumerate(per_filter):
            for i in range(len(noisy)):
                assert np.allclose(calls[len(noisy) * (fi + 1) + i], expected[i], rtol=1e-6, atol=1e-7)
    result = json.loads((tmp_path / "outputs/v3/results/val/fixture.json").read_text())
    assert "input_source" not in result["aux"]["seg:mask"]
    if enable_filtered:
        assert result["aux"]["segf:mask"]["input_source"] == grid.SEGF_INPUT_SOURCE
        assert any("|segf:mask|" in record["key"] for record in result["records"])
    else:
        assert set(result["aux"]) == {"learned:dn", "seg:mask"}
