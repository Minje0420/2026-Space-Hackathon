"""CPU fake-factory fixtures for an opt-in input policy; no model or images."""
import copy
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import v3_velocity as velocity


def test_checkpoint_default_is_the_exact_original_factory_return():
    cfg = {"raft": {"input_upsample": 2}, "other": {"value": 17}}
    model, sentinel = object(), object()
    calls = []
    def factory(actual_model, actual_cfg, device):
        calls.append((actual_model, actual_cfg, device))
        return sentinel
    assert velocity.raft_input_flow_fn(model, cfg, "cpu", factory=factory) is sentinel
    assert len(calls) == 1 and calls[0][0] is model and calls[0][1] is cfg and calls[0][2] == "cpu"


def test_min128_selects_integer_scale_caches_factory_and_preserves_native_flow_units():
    cfg = {"raft": {"input_upsample": 2, "iterations": 12}, "other": {"value": 17}}
    original = copy.deepcopy(cfg)
    model, marker = object(), object()
    calls = []
    native_u, native_v = 3.0, -1.5
    def factory(actual_model, actual_cfg, device):
        scale = actual_cfg["raft"]["input_upsample"]
        calls.append((scale, actual_cfg))
        assert actual_model is model and device == "cpu" and actual_cfg is not cfg
        def pinned_flow(a, b):
            assert min(a.shape) * scale >= 128
            # Fake the pinned factory's model-grid estimate and native-grid undo.
            estimate_on_model_grid = np.array([native_u, native_v], dtype=np.float32) * scale
            native = estimate_on_model_grid / scale
            return np.broadcast_to(native[:, None, None], (2, *a.shape)).copy(), marker
        return pinned_flow
    flow = velocity.raft_input_flow_fn(model, cfg, "cpu", "min128", factory=factory)
    for height, width in ((128, 128), (64, 64), (32, 32), (16, 16), (31, 70), (32, 32), (17, 64)):
        a, b = np.zeros((height, width)), np.ones((height, width))
        result, trust = flow(a, b)
        assert result.shape == (2, height, width) and trust is marker
        np.testing.assert_allclose(result[0], native_u)
        np.testing.assert_allclose(result[1], native_v)
    assert [scale for scale, _ in calls] == [2, 4, 8, 5]
    assert len({id(config) for _, config in calls}) == 4
    assert cfg == original


def test_min128_respects_a_larger_checkpoint_scale_and_freezes_its_config():
    cfg = {"raft": {"input_upsample": 4}}
    calls = []
    def factory(model, config, device):
        calls.append(config["raft"]["input_upsample"])
        return lambda a, b: (np.zeros((2, *a.shape)), None)
    flow = velocity.raft_input_flow_fn(object(), cfg, policy="min128", factory=factory)
    cfg["raft"]["input_upsample"] = 99
    for size in (128, 32, 16):
        flow(np.zeros((size, size)), np.zeros((size, size)))
    assert calls == [4, 8]


@pytest.mark.parametrize("scale", [0, -1, 1.5, True])
def test_min128_rejects_noninteger_or_nonpositive_checkpoint_scale(scale):
    with pytest.raises(ValueError, match="positive integer"):
        velocity.raft_input_flow_fn(None, {"raft": {"input_upsample": scale}}, policy="min128", factory=lambda *a: None)


@pytest.mark.parametrize("shapes", [((0, 16), (0, 16)), ((16, 16), (16, 17)), ((2, 16, 16), (2, 16, 16))])
def test_min128_rejects_invalid_pair_dimensions(shapes):
    flow = velocity.raft_input_flow_fn(None, {"raft": {"input_upsample": 2}}, policy="min128", factory=lambda *a: None)
    with pytest.raises(ValueError, match="matching nonempty2D"):
        flow(np.zeros(shapes[0]), np.zeros(shapes[1]))


@pytest.mark.parametrize("method", ["raft", "hybrid"])
def test_default_runtime_hash_matches_the_archived_profile_payload(method):
    # Frozen pre-policy payload is the compatibility oracle: adding a default
    # resize key/helper to runtime bindings would invalidate existing tags.
    functions = [velocity.velocity_variants, velocity.physics.pair_flow_vector, velocity.physics._smoothed_signal,
                 velocity.physics._weighted_median, velocity.bin_factor, velocity.bin_frames, velocity.flow_to_velocity]
    files = ["confidence.py", "geometry.py", "raft_model.py", "v2.py"]
    if method == "hybrid":
        files += ["pipeline.py", "flow_classic.py"]
    archived_payload = {"functions": velocity._function_sources(functions),
                        "modules": {name: velocity.sha256_file(ROOT / "src/plume_wind" / name) for name in files},
                        "classical_filter": "identity"}
    expected = velocity.digest_json(archived_payload)
    assert velocity.velocity_code(method, "none") == expected
    assert velocity.velocity_code(method, "none", raft_resize="checkpoint") == expected
    assert velocity.velocity_code(method, "none", raft_resize="min128") != expected


def test_nondefault_runtime_hash_binds_the_actual_adaptation_helper(monkeypatch):
    before = velocity.velocity_code("raft", "none", raft_resize="min128")
    def changed_helper(*args, **kwargs):
        return None
    monkeypatch.setattr(velocity, "raft_input_flow_fn", changed_helper)
    assert velocity.velocity_code("raft", "none", raft_resize="min128") != before


@pytest.mark.parametrize("method", ["lk", "velnet"])
def test_nondefault_policy_rejects_other_methods_before_input_or_model_access(method, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["v3_velocity.py", "--tag", "unused", "--method", method, "--raft-resize", "min128"])
    monkeypatch.setattr(velocity, "verify_fixed", lambda: pytest.fail("must reject before input access"))
    with pytest.raises(SystemExit, match="only valid for raft/hybrid"):
        velocity.main()
    with pytest.raises(ValueError, match="only valid for raft/hybrid"):
        velocity.velocity_code(method, "none", raft_resize="min128")


def test_changed_resize_policy_requires_a_new_profile_tag(tmp_path):
    default = {"method": "raft", "velocity_code_sha256": velocity.velocity_code("raft", "none")}
    prior = velocity.register_profile("reference", 1.0, default, project=tmp_path)
    assert prior == velocity.digest_json(default) and "raft_resize" not in default
    adapted = {**default, "raft_resize": "min128", "velocity_code_sha256": velocity.velocity_code("raft", "none", raft_resize="min128")}
    with pytest.raises(ValueError, match="choose a new tag"):
        velocity.register_profile("reference", 1.0, adapted, project=tmp_path)
    assert velocity.register_profile("reference_min128", 1.0, adapted, project=tmp_path) != prior
