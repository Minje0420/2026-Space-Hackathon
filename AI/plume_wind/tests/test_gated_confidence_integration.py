"""Artificial CPU plumbing/provenance fixtures, never actual LES performance."""
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT / "src"), str(PROJECT / "scripts")]
import les_pipeline as runner
import fit_les_gated_confidence as fitter
import verify_les_inputs
from plume_wind import gated_confidence as gc, pipeline_estimation as estimation


@pytest.mark.parametrize("method", ["none", "velnet"])
def test_noop_direct_velocity_or_stripe_confidence_rejected(method):
    with pytest.raises(ValueError, match="pixel flow"):
        runner.confidence_option({"method": method, "confidence": {"policy": runner.CONFIDENCE_POLICY}}, "gated")


def test_raw_and_dn_alpha_configuration_cannot_silently_cross():
    with pytest.raises(ValueError, match="RAW"):
        runner.confidence_option({"method": "lk", "confidence": {"policy": runner.CONFIDENCE_POLICY, "alpha_receipt": "x"}}, "gated")
    with pytest.raises(ValueError, match="preexisting"):
        runner.confidence_option({"method": "raft", "denoiser": "x", "confidence": {"policy": runner.CONFIDENCE_POLICY}}, "gated")
    assert runner.confidence_option({"method": "lk"}, "gated") is None


def construct_toy(tmp_path, monkeypatch, mode="gated"):
    project = tmp_path / "artificial_project"
    (project / "src/plume_wind").mkdir(parents=True)
    for name in ("v3.py", "gated_confidence.py"):
        (project / "src/plume_wind" / name).write_bytes((PROJECT / "src/plume_wind" / name).read_bytes())
    spec = {"schema": runner.SPEC_SCHEMA, "tag": "toy_confidence", "mode": mode,
            "flow": {"method": "lk", "confidence": {"policy": runner.CONFIDENCE_POLICY}}}
    path = project / "spec.json"
    path.write_text(json.dumps(spec))
    class Pipeline:
        model = None
        held = {}
        profile_sha256 = "2" * 64
        profile = {"gate_enabled": mode != "ungated", "detection_enabled": True, "diagnostic_only": False}
        def __init__(self, **kwargs): pass
        def verify(self): pass
        def observe(self, *_args, **_kwargs): raise AssertionError('This fixture calls only the captured flow provider')
    calls = []
    def flow(a, b):
        calls.append((a.copy(), b.copy()))
        fields = np.zeros((2, *a.shape), np.float32)
        fields[0] = 1 if len(calls) % 2 else -1
        return fields, None
    monkeypatch.setattr(runner, "PlumeInputPipeline", Pipeline)
    monkeypatch.setattr(runner, "CORE_SOURCES", ("src/plume_wind/v3.py",))
    monkeypatch.setattr(runner, "load_config", lambda p: {"emission": {}})
    monkeypatch.setattr(runner.velocity, "load_bundle", lambda *a: {"held": {}, "model": None, "checkpoint": None, "flow_fn": flow})
    state = runner.construct(path, project=project)
    return project, state, calls


def observations():
    raw = np.random.default_rng(7).normal(20, 2, (3, 48, 48)).astype(np.float32)
    raw[:, 18:30, 18:30] += 100
    gate = np.zeros((48, 48), np.float32)
    gate[12:36, 12:36] = .25
    gate[16:32, 16:32] = 1
    return raw, gate


def test_one_captured_prediction_shared_by_global_and_sectional(tmp_path, monkeypatch):
    _, state, calls = construct_toy(tmp_path, monkeypatch)
    raw, gate = observations()
    seen_contexts, mass_frames = [], []
    original_reliable = gc.reliable_mask
    def reliable(context, *a, **kw):
        seen_contexts.append(id(context))
        mask = original_reliable(context, *a, **kw)
        assert not mask[gate < .5].any()
        return mask
    monkeypatch.setattr(gc, "reliable_mask", reliable)
    monkeypatch.setattr(estimation.localflux, "pair_emissions", lambda *a, **kw: {k: 1. for k in estimation.localflux.LOCAL_ESTIMATORS})
    def emissions(frames, *a):
        mass_frames.append(frames.copy())
        return {0: {k: 1. for k in estimation.physics.ESTIMATORS}, 1: {k: 1. for k in estimation.physics.ESTIMATORS}}
    monkeypatch.setattr(estimation.physics, "sequence_emissions_both", emissions)
    observed = {"frames": raw * gate, "gate": gate, "gate_enabled": True, "detected": True,
                "area": np.repeat((gate > 0)[None], 3, axis=0), "later_models_must_skip": False}
    known = {"source_rc": (24, 18), "gsd_m": 5., "frame_times_s": [0., 5., 10.]}
    result = estimation.estimate_case(observed, known, state["providers"], {}, original_raw=raw)
    assert len(calls) == 4  # forward/backward of two pairs, never duplicated by S.
    assert seen_contexts and set(seen_contexts) == {id(result["confidence_context"])}
    assert np.array_equal(calls[0][0], raw[0] * gate)
    assert mass_frames and all(np.array_equal(x, raw * gate) for x in mass_frames)
    assert np.any(mass_frames[0][:, gate == .25] != 0)  # mass support remains G>0.


def test_missing_original_raw_fails_before_any_flow_call(tmp_path, monkeypatch):
    _, state, calls = construct_toy(tmp_path, monkeypatch)
    raw, gate = observations()
    observed = {"frames": raw * gate, "gate": gate, "later_models_must_skip": False}
    with pytest.raises(ValueError, match="original"):
        estimation.estimate_case(observed, {"source_rc": (1, 1), "gsd_m": 5., "frame_times_s": [0., 1., 2.]}, state["providers"], {})
    assert not calls


def test_optional_absent_keeps_identical_legacy_output(tmp_path, monkeypatch):
    _, state, calls = construct_toy(tmp_path, monkeypatch)
    raw, gate = observations()
    observed = {"frames": raw * gate, "gate": gate, "gate_enabled": True, "detected": True,
                "area": np.repeat((gate > 0)[None], 3, axis=0), "later_models_must_skip": False}
    providers = dict(state["providers"], sectional=False)
    providers.pop("velocity_context")
    # No mass output is needed to check all exact captured fields/velocities.
    providers["mass_denoisers"] = {}
    known = {"source_rc": (1, 1), "gsd_m": 5., "frame_times_s": [0., 1., 2.]}
    first = estimation.estimate_case(observed, known, providers, {})
    second = estimation.estimate_case(observed, known, dict(providers, velocity_context=None), {}, original_raw=raw * 99)
    assert set(first) == set(second) and "confidence_context" not in first
    assert first["velocities"] == second["velocities"]
    for key in first["fields"]:
        assert np.array_equal(first["fields"][key], second["fields"][key])


def test_ungated_callback_receives_original_frames(tmp_path, monkeypatch):
    _, state, calls = construct_toy(tmp_path, monkeypatch, "ungated")
    raw, gate = observations()
    values, fields, context = state["providers"]["velocity_context"](raw, raw, gate, [0., 1., 2.], 5.)
    assert context["mode"] == "raw" and context["gate_enabled"] is False
    assert len(calls) == 4 and np.array_equal(calls[0][0], raw[0])
    assert set(values) == set(runner.velocity.variant_rules("original"))


@pytest.mark.parametrize("split", ["les_val_rb", "les_test_rb", "gf5", "les_tval_rb_n025"])
def test_fitter_rejects_noncal_before_loading_any_model(tmp_path, monkeypatch, split):
    monkeypatch.setattr(fitter.runner, "construct", lambda *a, **k: pytest.fail("model load before split guard"))
    with pytest.raises(ValueError, match="les_cal_rb300"):
        fitter.fit(SimpleNamespace(split=split, device="cpu", output=str(tmp_path / "x"), spec="unused"), tmp_path)


def test_receipt_publication_is_atomic_and_never_overwrites(tmp_path):
    path = tmp_path / "alpha.json"
    fitter.atomic_new_json(path, {"artificial": True})
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        fitter.atomic_new_json(path, {"changed": True})
    assert path.read_bytes() == before
    assert not list(tmp_path.glob(".alpha_pending_*"))


def toy_calibration(project):
    raw, gate = observations()
    clean = np.zeros_like(raw)
    clean[:, 18:30, 18:30] = 100
    residual = np.random.default_rng(42).normal(0, .1, raw.shape)
    dn = clean * gate + residual * (gate > 0)
    files = {}
    for name in runner.ALPHA_CAL_FILES:
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"artificial fixture; not a LES run or actual registered array")
        files[name] = runner.record(path)
    def cases():
        for i in range(300):
            yield {"index": i, "raw": raw, "clean": clean, "gate": gate, "denoised": dn}
    return raw, gate, clean, dn, files, cases


def test_alpha_loading_holds_actual_file_and_exact_model_G_calibration(tmp_path, monkeypatch):
    project = tmp_path / "fixture_project"
    raw, gate, clean, dn, files, cases = toy_calibration(project)
    receipt = gc.fit_denoised_alpha(cases(), calibration_fingerprint="a" * 64, gate_enabled=True,
        evidence={"model": {"sha256": "1" * 64}, "gate": {"sha256": "2" * 64}, "calibration_inputs": files})
    receipt["binding"] = {"protocol_uid": "artificial", "split": "les_cal_rb", "gate_profile_sha256": "2" * 64,
                          "flow_denoiser_sha256": "1" * 64, "flow_denoiser_completion_sha256": "4" * 64}
    receipt["dependency_files"] = files
    receipt["receipt_sha256"] = gc.canonical_sha({k: v for k, v in receipt.items() if k != "receipt_sha256"})
    path = project / "alpha.json"
    path.write_text(json.dumps(receipt))
    verified = {"protocol_uid": "artificial", "split_fingerprints": {"les_cal_rb": "a" * 64}, "fixed_files": files}
    monkeypatch.setattr(verify_les_inputs, "verify_inputs", lambda *a, **kw: verified)
    pipeline = SimpleNamespace(profile={"gate_enabled": True}, profile_sha256="2" * 64)
    model = {"sha256": "1" * 64, "completion_sha256": "4" * 64}
    held = {}
    info, loaded = runner.load_confidence({"alpha_receipt": "alpha.json"}, pipeline, model, held, project)
    assert info["alpha"] == receipt["alpha"] and loaded == receipt
    assert held[str(path)] == runner.record(path)
    with pytest.raises(ValueError, match="DN"):
        runner.load_confidence({"alpha_receipt": "alpha.json"}, pipeline, {**model, "sha256": "5" * 64}, {}, project)
    with pytest.raises(ValueError, match="binding"):
        runner.load_confidence({"alpha_receipt": "alpha.json"}, SimpleNamespace(profile={"gate_enabled": False}, profile_sha256="2" * 64), model, {}, project)
    (project / runner.ALPHA_CAL_FILES[0]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="dependencies"):
        runner.load_confidence({"alpha_receipt": "alpha.json"}, pipeline, model, {}, project)


def test_full_cal_fitting_cli_plumbing_uses_900_observed_frames_without_Q_or_wind(tmp_path, monkeypatch):
    project = tmp_path / "artificial_project"
    raw, gate, clean, dn, files, _ = toy_calibration(project)
    script = project / "scripts/fit_les_gated_confidence.py"
    script.parent.mkdir(parents=True)
    script.write_bytes(Path(fitter.__file__).read_bytes())
    class Pipeline:
        mode = "gated"
        profile = {"gate_enabled": True}
        profile_sha256 = "2" * 64
        def observe(self, noisy, source, **kwargs):
            assert np.array_equal(noisy, raw)
            assert "clean" not in kwargs
            return {"frames": noisy * gate, "gate": gate}
        def verify(self): pass
    class Split:
        binding = {"role": "cal", "protocol_uid": "artificial", "split_fingerprint": "a" * 64}
        verification = {"fixed_files": files}
        held = {str(project / name): rec for name, rec in files.items()}
        meta = [{"source_row": 24, "source_col": 18} for _ in range(300)]
        def __init__(self, *args): self.clean = np.repeat(clean[None], 300, axis=0)
        def __len__(self): return 300
        def noisy_frames(self, index): return raw
        def verify_held(self): pass
    state = {"pipeline": Pipeline(), "providers": {"flow_denoiser": object()}, "held": {},
             "profile": {"protocol_uid": "artificial", "models": {"flow_denoiser": {
                 "sha256": "1" * 64, "completion_sha256": "4" * 64, "path": "artificial.pt"}}}}
    monkeypatch.setattr(fitter.runner, "construct", lambda *a, **kw: state)
    monkeypatch.setattr(fitter.runtime, "FrozenSplit", Split)
    calls = []
    def predict(*a, **kw):
        calls.append(True)
        return dn
    monkeypatch.setattr(fitter, "denoise_after_detection", predict)
    output = project / "outputs/les/confidence/artificial.json"
    receipt = fitter.fit(SimpleNamespace(split="les_cal_rb", device="cpu", output=str(output), spec="artificial"), project)
    assert len(calls) == 300 and receipt["frames_total"] == receipt["ratios_used"] == 900
    assert receipt["binding"]["flow_denoiser_sha256"] == "1" * 64
    assert receipt["evidence"]["calibration_inputs"] == files
    assert output.exists()
    with pytest.raises(ValueError, match="Preserve"):
        fitter.fit(SimpleNamespace(split="les_cal_rb", device="cpu", output=str(output), spec="artificial"), project)
