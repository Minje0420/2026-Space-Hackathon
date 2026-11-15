"""Artificial CPU flow fields for a new aggregation hypothesis, no model/data."""
import copy
from pathlib import Path
import sys

import numpy as np
import pytest

from plume_wind import v3 as physics
from plume_wind import velocity_quantiles as quantiles

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import v3_velocity as velocity


@pytest.fixture
def controlled_signal(monkeypatch):
    # Explicit observed z-scores let fixtures isolate the pinned mask rules.
    monkeypatch.setattr(physics, "_smoothed_signal", lambda frame: np.asarray(frame, dtype=np.float64))


def _constant_flow(shape, u, v):
    return np.broadcast_to(np.asarray([u, v], dtype=np.float32)[:, None, None], (2, *shape)).copy()


def test_upper_projection_quantile_preserves_direction_and_raises_low_median_magnitude(controlled_signal):
    frame = np.zeros((16, 16))
    frame[3:13, 3:13] = 10  #100 equally weighted observed plume pixels
    fw = _constant_flow(frame.shape, 0.25, 0)
    coordinates = np.argwhere(frame > 3)
    fast = coordinates[60:]
    fw[0, fast[:, 0], fast[:, 1]] = 2.0
    base = physics.pair_flow_vector(frame, fw, -fw, None, "signal", "median")
    assert base == pytest.approx((0.25, 0, 100))
    for aggregate in ("median", "wmedian"):
        for q in (0.75, 0.90):
            value = quantiles.quantile_pair_vector(frame, fw, -fw, None, "signal", aggregate, q)
            assert value == pytest.approx((2.0, 0, 100))
    # A majority of exactly stationary pixels leaves no median direction; the
    # hypothesis must abstain rather than obtain a direction from physical truth.
    fw[0, coordinates[:60, 0], coordinates[:60, 1]] = 0
    assert quantiles.quantile_pair_vector(frame, fw, -fw, None, "signal", "median", 0.90) is None


def test_observed_masks_fb_texture_minimum_and_always_fallback_match_pinned_rules(controlled_signal):
    frame = np.zeros((16, 16))
    frame[4:12, 4:12] = 10
    fw = _constant_flow(frame.shape, 1, 0)
    for level in physics.LEVELS:
        for texture, bw in ((None, -fw), (np.zeros(frame.shape), -fw), (None, fw)):
            base = physics.pair_flow_vector(frame, fw, bw, texture, level, "median")
            result = quantiles.quantile_pair_vector(frame, fw, bw, texture, level, "median", 0.75)
            if base is None:
                assert result is None
            else:
                assert result == pytest.approx(base)
                assert int(quantiles.selection_mask(frame, fw, bw, texture, level).sum()) == base[2]
    sparse = np.zeros((16, 16))
    sparse[5, 5:10] = 10
    assert quantiles.quantile_pair_vector(sparse, fw, -fw, None, "signal", "median", 0.75) is None
    assert quantiles.quantile_pair_vector(sparse, fw, -fw, None, "always", "median", 0.75)[2] == 5
    blank = np.zeros((16, 16))
    assert quantiles.quantile_pair_vector(blank, fw, -fw, None, "always", "median", 0.75)[2] == 256
    assert quantiles.quantile_pair_vector(blank, fw, -fw, None, "strict", "median", 0.75) is None


@pytest.mark.parametrize("u,v", [(-2.0, 1.0), (2.0, -1.0), (0.0, -3.0)])
def test_projection_uses_estimated_signed_direction_instead_of_axis_magnitude(controlled_signal, u, v):
    frame = np.full((16, 16), 10.0)
    fw = _constant_flow(frame.shape, u, v)
    for base in physics.AGGREGATORS:
        assert quantiles.quantile_pair_vector(frame, fw, -fw, None, "signal", base, 0.90) == pytest.approx((u, v, 256))


@pytest.mark.parametrize("value", [0.0, float("nan"), float("inf")])
def test_zero_or_nonfinite_direction_abstains_without_dropping_variants(controlled_signal, value):
    frames = np.full((3, 16, 16), 10.0)
    def flow(a, b):
        return _constant_flow(a.shape, value, value), None
    results = quantiles.velocity_quantile_variants(frames, [0, 1, 2], 1.0, flow)
    assert set(results) == set(quantiles.quantile_variant_rules()) and len(results) == 16
    assert all(value is None for value in results.values())


def test_binning_geometry_native_units_and_one_forward_backward_inference_per_pair():
    frame = np.zeros((64, 64), dtype=np.float32)
    frame[16:48, 16:48] = 100
    frames = np.stack([frame + i for i in range(3)])
    calls, filters = [], []
    def flow(a, b):
        calls.append(a.shape)
        sign = 1 if b[0, 0] > a[0, 0] else -1
        return _constant_flow(a.shape, 2 * sign, sign), None
    def filter_once(binned):
        filters.append(binned.shape)
        return binned
    values = quantiles.velocity_quantile_variants(frames, [0, 10, 20], 5.0, flow, "to20m", filter_once)
    assert calls == [(16, 16)] * 4 and filters == [(3, 16, 16)]
    for value in values.values():
        assert value == pytest.approx([4.0, -2.0])  #2binned px*20m/10s; image down is north-negative


def test_pair_velocities_keep_the_original_valid_pixel_count_weights(controlled_signal):
    frames = np.zeros((3, 16, 16), dtype=np.float32)
    for index, count in enumerate((20, 40, 60)):
        frames[index].flat[32:32 + count] = 10
        frames[index, 0, 0] = index
    calls = []
    def flow(a, b):
        source, target = int(a[0, 0]), int(b[0, 0])
        calls.append((source, target))
        speed = (1.0 if min(source, target) == 0 else 3.0) * (1 if target > source else -1)
        return _constant_flow(a.shape, speed, 0), None
    values = quantiles.velocity_quantile_variants(frames, [0, 1, 2], 1.0, flow)
    assert calls == [(0, 1), (1, 0), (1, 2), (2, 1)]
    for base in physics.AGGREGATORS:
        for q in ("q75", "q90"):
            assert values[f"{base}_{q}|signal"] == pytest.approx([7 / 3, 0])


def test_every_variant_retains_full_population_including_abstentions(controlled_signal):
    columns = {key: [] for key in quantiles.quantile_variant_rules()}
    frames = np.full((3, 16, 16), 10.0)
    for magnitude in (1.0, 0.0, 2.0):
        values = quantiles.velocity_quantile_variants(frames, [0, 1, 2], 1.0,
                    lambda a, b: (_constant_flow(a.shape, magnitude, 0), None))
        for key, value in values.items():
            columns[key].append(value)
    assert len(columns) == 16 and all(len(column) == 3 and column[1] is None for column in columns.values())
    binding = {"split": "val600", "samples": 3, "eval_fingerprint": "a" * 64}
    profile = {"variant_rules": quantiles.quantile_variant_rules()}
    table = {"schema": velocity.TABLE_SCHEMA, "status": "complete", "tag": "q_fixture", "split": "val600",
             "samples": 3, "input_binding": binding, "noise_scale": 1.0, "hypothesis": False,
             "profile": profile, "profile_sha256": velocity.digest_json(profile), "variants": columns}
    velocity.validate_table(table, binding, "q_fixture")
    columns[next(iter(columns))].pop(1)
    with pytest.raises(ValueError, match="truncates"):
        velocity.validate_table(table, binding, "q_fixture")


def test_default_rules_and_runtime_hashes_remain_unchanged_and_min128_composes(monkeypatch):
    original_rules = copy.deepcopy(velocity.variant_rules())
    assert len(original_rules) == 8 and len(quantiles.quantile_variant_rules()) == 16
    assert velocity.variant_rules() == original_rules
    for method in ("lk", "raft", "hybrid"):
        old = velocity.velocity_code(method, "none")
        assert velocity.velocity_code(method, "none", velocity_aggregate="original") == old
        assert velocity.velocity_code(method, "none", velocity_aggregate="quantiles") != old
    combined = velocity.velocity_code("raft", "none", raft_resize="min128", velocity_aggregate="quantiles")
    assert combined != velocity.velocity_code("raft", "none", raft_resize="min128")
    before = velocity.velocity_code("raft", "none", velocity_aggregate="quantiles")
    original_sha = velocity.sha256_file
    monkeypatch.setattr(velocity, "sha256_file", lambda path: "b" * 64 if Path(path).name == "velocity_quantiles.py" else original_sha(path))
    assert velocity.velocity_code("raft", "none", velocity_aggregate="quantiles") != before


def test_quantile_policy_rejects_velnet_before_model_or_evaluation_access(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["v3_velocity.py", "--tag", "unused", "--method", "velnet", "--velocity-aggregate", "quantiles"])
    monkeypatch.setattr(velocity, "verify_fixed", lambda: pytest.fail("must reject before evaluation access"))
    with pytest.raises(SystemExit, match="only valid for lk/raft/hybrid"):
        velocity.main()
    with pytest.raises(ValueError, match="only valid for lk/raft/hybrid"):
        velocity.velocity_code("velnet", "none", velocity_aggregate="quantiles")


def test_quantile_policy_cannot_reuse_an_original_profile_tag(tmp_path):
    original = {"method": "raft", "variant_rules": velocity.variant_rules(), "velocity_code_sha256": velocity.velocity_code("raft", "none")}
    signature = velocity.register_profile("old", 1.0, original, project=tmp_path)
    changed = {**original, "variant_rules": quantiles.quantile_variant_rules(), "velocity_aggregate": "quantiles",
               "velocity_code_sha256": velocity.velocity_code("raft", "none", velocity_aggregate="quantiles")}
    with pytest.raises(ValueError, match="choose a new tag"):
        velocity.register_profile("old", 1.0, changed, project=tmp_path)
    assert velocity.register_profile("new_quantiles", 1.0, changed, project=tmp_path) != signature
