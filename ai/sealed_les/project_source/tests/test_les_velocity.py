"""CPU artificial inference/protocol fixtures; no real model/event evaluation."""
import copy
import json
from pathlib import Path
import sys

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import les_velocity as velocity
from plume_wind.v3 import apply_filter, velocity_variants
from plume_wind.velocity_quantiles import velocity_quantile_variants


def images(size=32):
    rows, cols = np.mgrid[:size, :size]
    plume = np.exp(-((rows - size / 2)**2 + (cols - size / 2)**2) / (2 * 4.0**2)) * 30
    return np.stack([plume + i for i in range(3)]).astype(np.float32)


class MockFlow:
    def __init__(self):
        self.calls = []

    def __call__(self, a, b):
        forward = float(b.mean()) > float(a.mean())
        self.calls.append((a.copy(), b.copy()))
        field = np.zeros((2,) + a.shape, dtype=np.float32 if forward else np.float64)
        field[0], field[1] = (2.0, -1.0) if forward else (-2.0, 1.0)
        return field, np.ones(a.shape, dtype=np.float64)


@pytest.mark.parametrize("aggregation", ["original", "quantiles"])
@pytest.mark.parametrize("bin_rule", ["none", "to10m"])
def test_actual_four_predictions_reused_without_numerical_change(aggregation, bin_rule):
    frames, times = images(), [0.0, 10.0, 30.0]
    method = velocity_variants if aggregation == "original" else velocity_quantile_variants
    a, b = MockFlow(), MockFlow()
    filt = lambda f: apply_filter("gauss1", f)
    expected = method(frames, times, 5.0, a, bin_rule, filt)
    values, fields = velocity.infer_flow_case(frames, times, 5.0, b, bin_rule=bin_rule,
                                             flow_filter=filt, aggregation=aggregation)
    assert len(a.calls) == len(b.calls) == 4
    assert values == expected
    assert len(values) == (8 if aggregation == "original" else 16)
    assert fields["forward_0"].dtype == np.float32
    assert fields["backward_0"].dtype == np.float64
    assert fields["texture_forward_0"].dtype == np.float64
    assert np.array_equal(fields["frames"][0], b.calls[0][0])
    assert np.array_equal(fields["frames"][1], b.calls[0][1])
    assert np.array_equal(fields["frames"][2], b.calls[2][1])
    assert np.all(fields["forward_1"][0] == 2.0)


def test_global_velocity_has_no_fabricated_pixel_field():
    calls = []
    def apply_model(model, a, b, device):
        calls.append((a.shape, b.shape))
        return 2.0, -1.0
    rules = velocity.variant_rules("original")
    values, fields = velocity.infer_global_case(images(), [0.0, 10.0, 30.0], 10.0, object(), "cpu", rules,
                                                apply_velocity=apply_model)
    assert len(calls) == 2 and fields is None
    assert all(v == pytest.approx([1.5, 0.75]) for v in values.values())


def test_frozen_prior_uses_only_observed_speed_and_known_gsd():
    values = {"missing": None, "zero": [0.0, 0.0], "weak": [0.3, -0.4], "boundary": [1.0, 0.0], "fast": [2.0, 3.0]}
    got = velocity.apply_speed_policy(values, 5.0, "v3_prior1_fine")
    assert got["missing"] is None and got["zero"] == values["zero"]
    assert got["boundary"] == values["boundary"] and got["fast"] == values["fast"]
    assert got["weak"] == pytest.approx([0.6 * velocity.FROZEN_PRIOR_MPS, -0.8 * velocity.FROZEN_PRIOR_MPS])
    assert velocity.apply_speed_policy(values, 10.0, "v3_prior1_fine") == values
    assert velocity.apply_speed_policy(values, 5.0, "none") == values


def test_frozen_prior_requires_sealed_source_proof_not_refitting(tmp_path):
    proof = tmp_path / "unsealed.json"
    proof.write_text('{"status":"pretend"}')
    with pytest.raises(ValueError, match="exact sealed"):
        velocity.speed_policy_binding("v3_prior1_fine", tmp_path, proof)


def args_for(split="les_val", **changes):
    args = velocity.parser().parse_args(["--tag", "fixture", "--method", "lk", "--split", split])
    for key, value in changes.items():
        setattr(args, key, value)
    velocity.validate_args(args)
    return args


def bundle():
    return {"checkpoint": None, "filter_checkpoint": None, "model": None, "denoiser": None,
            "flow_fn": None, "vel_model": None, "flow_filter": None, "held": {}}


def test_profile_is_split_independent_and_tag_is_immutable(tmp_path, monkeypatch):
    monkeypatch.setattr(velocity, "source_binding", lambda *a: {"source": "artificial"})
    a = velocity.build_profile(args_for("les_cal"), {"test": True}, bundle(), "fixtureUID", {"name": "none"})
    b = velocity.build_profile(args_for("les_val"), {"test": True}, bundle(), "fixtureUID", {"name": "none"})
    assert a == b and "split_fingerprint" not in json.dumps(a)
    first = velocity.register_profile("example", a, tmp_path)
    assert velocity.register_profile("example", b, tmp_path) == first
    b["bin"] = "to10m"
    with pytest.raises(ValueError, match="different frozen"):
        velocity.register_profile("example", b, tmp_path)
    with pytest.raises(ValueError, match="already be registered"):
        velocity.register_profile("new_final_tag", a, tmp_path, final=True)


def make_table(project, *, method="lk", split="les_val"):
    n = velocity.runtime.COUNTS[split]
    tag = "oracle" if method == "oracle" else "fixture"
    binding = {"split": split, "samples": n, "protocol_uid": "artificial-fixture-UID", "split_fingerprint": "a" * 64,
               "sample_order_sha256": "b" * 64}
    profile = {"protocol_uid": binding["protocol_uid"], "method": method, "diagnostic_only": method == "oracle",
               "variant_rules": velocity.variant_rules("original"), "source": {}}
    signature = velocity.register_profile(tag, profile, project)
    table = {"schema": velocity.TABLE_SCHEMA, "status": "complete", "tag": tag, "split": split, "samples": n,
             "input_binding": binding, "profile": profile, "profile_sha256": signature, "test_only": False,
             "noise_scale": 1.0, "hypothesis": False, "diagnostic_only": method == "oracle", "final": False,
             "has_pixel_fields": False, "flow_cache": None, "variants": {key: [None] * n for key in profile["variant_rules"]}}
    return table, binding, tag


def test_complete_population_and_order_are_required(tmp_path):
    table, binding, tag = make_table(tmp_path)
    velocity.validate_table(table, binding, tag, tmp_path)
    wrong = copy.deepcopy(table)
    next(iter(wrong["variants"].values())).pop()
    with pytest.raises(ValueError, match="truncates"):
        velocity.validate_table(wrong, binding, tag, tmp_path)
    wrong = copy.deepcopy(table)
    wrong["input_binding"]["sample_order_sha256"] = "changed"
    with pytest.raises(ValueError, match="binding"):
        velocity.validate_table(wrong, binding, tag, tmp_path)


def test_oracle_is_not_final_eligible_and_gf5_has_no_true_wind(tmp_path):
    table, binding, tag = make_table(tmp_path, method="oracle")
    with pytest.raises(ValueError, match="diagnostic"):
        velocity.validate_table(table, binding, tag, tmp_path)
    velocity.validate_table(table, binding, tag, tmp_path, allow_diagnostic=True)
    table["final"] = True
    with pytest.raises(ValueError, match="diagnostic"):
        velocity.validate_table(table, binding, tag, tmp_path, allow_diagnostic=True)
    with pytest.raises(ValueError, match="no ground-truth"):
        velocity.oracle_case({"source_kind": "external_simulation", "velocity_truth": "nominal"})
    with pytest.raises(ValueError):
        args_for("gf5", method="oracle", tag="oracle", final=True)


def test_no_partial_cli_or_fake_global_flow_option():
    with pytest.raises(SystemExit):
        velocity.parser().parse_args(["--tag", "x", "--method", "lk", "--split", "les_val", "--limit", "4"])
    with pytest.raises(ValueError, match="no pixel"):
        args_for(method="velnet", checkpoint="not_loaded.pt", save_flow=True)


def test_cache_keeps_actual_arrays_dtype_order_and_detects_change(tmp_path):
    _, arrays = velocity.infer_flow_case(images(16), [0, 10, 20], 10.0, MockFlow())
    binding = {"split": "artificial_only", "samples": 2, "split_fingerprint": "fixture"}
    writer = velocity.FlowCacheWriter(tmp_path, binding["split"], "mock", binding, "a" * 64, test_only=True)
    writer.write(0, arrays, gsd=10.0, times=[0, 10, 20], bin_rule="none")
    with pytest.raises(ValueError, match="partial"):
        writer.finish()
    writer.write(1, arrays, gsd=10.0, times=[0, 10, 20], bin_rule="none")
    descriptor = writer.finish()
    table = {"tag": "mock", "samples": 2, "profile_sha256": "a" * 64, "input_binding": binding,
             "has_pixel_fields": True, "flow_cache": descriptor, "profile": {"source": {}}}
    with pytest.raises(ValueError, match="artificial"):
        velocity.validate_flow_cache(table, tmp_path)
    velocity.validate_flow_cache(table, tmp_path, verify_arrays=True, allow_test_fixtures=True)
    loaded, row = velocity.load_flow_case(table, 1, tmp_path, allow_test_fixtures=True)
    for key in arrays:
        assert loaded[key].dtype == arrays[key].dtype and np.array_equal(loaded[key], arrays[key])
    assert row["index"] == 1
    case = tmp_path / Path(descriptor["manifest_path"]).parent / "000001.npz"
    with case.open("ab") as fh:
        fh.write(b"changed")
    with pytest.raises(ValueError, match="bytes changed"):
        velocity.validate_flow_cache(table, tmp_path, verify_arrays=True, allow_test_fixtures=True)


def test_final_journal_is_called_before_any_case_prediction(tmp_path, monkeypatch):
    trace = []
    cfg_path = tmp_path / "config.json"
    cfg = {"artificial_fixture": True}
    cfg_path.write_text(json.dumps(cfg))
    arguments = ["--tag", "fixture", "--method", "lk", "--split", "les_test", "--final", "--no-save-flow", "--config", str(cfg_path)]
    args = velocity.parser().parse_args(arguments)
    velocity.validate_args(args)
    fake_binding = {"split": "les_test", "samples": 250, "protocol_uid": "artificial-fixture-only"}
    class FakeSplit:
        binding = fake_binding
        def __init__(self, *a):
            trace.append("input_binding_loaded")
        def noisy_frames(self, index):
            trace.append("PREDICTION_INPUT_READ")
            raise AssertionError("no inference may occur before final admission")
    monkeypatch.setattr(velocity, "ROOT", tmp_path)
    monkeypatch.setattr(velocity.runtime, "FrozenSplit", FakeSplit)
    monkeypatch.setattr(velocity.runtime, "assert_scoring_unchanged", lambda *a: None)
    monkeypatch.setattr(velocity, "load_bundle", lambda *a: bundle())
    monkeypatch.setattr(velocity, "source_binding", lambda *a: {"source": "artificial"})
    profile = velocity.build_profile(args, cfg, bundle(), fake_binding["protocol_uid"], {"name": "none"})
    velocity.register_profile("fixture", profile, tmp_path)
    class AdmissionDenied(Exception):
        pass
    def deny_before_prediction(*a, **k):
        trace.append("journal_before_predict")
        raise AdmissionDenied("artificial admission denial")
    monkeypatch.setattr(velocity.runtime, "begin_final", deny_before_prediction)
    with pytest.raises(AdmissionDenied):
        velocity.main(arguments)
    assert trace == ["input_binding_loaded", "journal_before_predict"]
    assert not (tmp_path / "outputs/les/velocity/les_test/fixture.json").exists()


def test_atomic_table_publication_cannot_replace_existing_file(tmp_path):
    path = tmp_path / "table.json"
    velocity.atomic_new_json(path, {"version": 1})
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        velocity.atomic_new_json(path, {"version": 2})
    assert path.read_bytes() == before
