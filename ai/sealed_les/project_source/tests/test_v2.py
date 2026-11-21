import json

import numpy as np
import pytest
from scipy import ndimage

from plume_wind.data import load_config, sha256_file
from plume_wind.pipeline import lk_flow_fn
from plume_wind.synth import simulate_sample
from plume_wind.v2 import (PROBES, SeqSplit, evaluate_pairs, fractal_texture, load_probe, make_probe, noise_v2,
                           random_flow, sample_params_v2, simulate_v2, warp_pair)
from conftest import ROOT


@pytest.fixture(scope="module")
def cfg2():
    return load_config(ROOT / "configs" / "v2.json")


@pytest.fixture(scope="module")
def v2_dir():
    d = ROOT / "data" / "v2"
    if not (d / "eval_manifest.json").exists():
        pytest.skip("v2 evaluation data missing")
    return d


def test_backward_truth_is_inverse_of_forward(base_params):
    s = simulate_sample(base_params, 5)
    fw, bw = s["flow"][0], s["flow_bw"][0]
    ok = np.isfinite(bw[0]) & (s["clean"][1] > 0.3 * s["clean"][1].max())
    assert ok.sum() > 50
    # mean backward displacement is minus the mean forward displacement
    valid_fw = s["clean"][0] > 0.3 * s["clean"][0].max()
    assert np.median(bw[0][ok]) == pytest.approx(-np.median(fw[0][valid_fw]), abs=0.3)
    assert np.median(bw[1][ok]) == pytest.approx(-np.median(fw[1][valid_fw]), abs=0.3)
    assert np.isnan(s["flow_bw"]).any()  # freshly released mass has no earlier position


def test_displacement_cap_and_ranges(cfg2):
    rng = np.random.default_rng(0)
    for _ in range(200):
        p = sample_params_v2(cfg2, rng)
        for dt in (p["dt1_s"], p["dt2_s"]):
            assert p["wind_speed_mps"] * dt / p["gsd_m"] <= cfg2["sampling"]["max_displacement_px"] + 1e-9
        assert p["gsd_m"] in cfg2["sampling"]["gsd_m"]


def test_noise_sigma_matches_requested_snr(cfg2):
    out = simulate_v2(cfg2, np.random.SeedSequence(3))
    noisy, sigma = noise_v2(out["clean"], cfg2, np.random.default_rng(1), snr=5.0)
    assert sigma == pytest.approx(float(np.percentile(out["clean"], 99.9)) / 5.0)
    background = out["clean"][0] == 0
    assert noisy[0][background].std() == pytest.approx(sigma, rel=0.35)


def test_warp_pair_truth_is_exact_for_translation():
    rng = np.random.default_rng(2)
    img = fractal_texture((96, 96), rng, [2.0, 3.0])
    g = np.zeros((2, 96, 96)); g[0] = 3.0; g[1] = -2.0
    second, flow, inside = warp_pair(img, g)
    assert np.allclose(flow[0], 3.0) and np.allclose(flow[1], -2.0)
    expected = ndimage.shift(img.astype(float), (-2.0, 3.0), order=3, mode="constant")
    assert np.abs(second - expected)[8:-8, 8:-8].max() < 1e-3 * 1000
    assert not inside[:, -1].all()


def test_random_flow_direction_is_not_tied_to_image(cfg2):
    rng = np.random.default_rng(4)
    angles = [np.degrees(np.arctan2(*random_flow((32, 32), rng, 20.0).mean(axis=(1, 2))[::-1])) for _ in range(60)]
    assert np.ptp(angles) > 250  # covers the circle


@pytest.mark.parametrize("kind", PROBES)
def test_probe_shapes(cfg2, kind):
    base = simulate_v2(cfg2, np.random.SeedSequence(8))["clean"][0]
    a, b, flow, valid = make_probe(kind, base, cfg2, np.random.default_rng(9))
    assert a.shape == b.shape == valid.shape == (128, 128) and flow.shape == (2, 128, 128) and np.isfinite(flow).all()
    if kind == "identity":
        assert not flow.any() and not np.array_equal(a, b)


def test_eval_manifest_and_contents(v2_dir, cfg2):
    manifest = json.loads((v2_dir / "eval_manifest.json").read_text(encoding="utf-8"))
    for name, digest in manifest["files"].items():
        assert sha256_file(v2_dir / name) == digest
    val, test = SeqSplit(v2_dir, "val"), SeqSplit(v2_dir, "test")
    assert len(val) == cfg2["eval_counts"]["val_seq"] and len(test) == cfg2["eval_counts"]["test_seq"]
    keys = {(m["wind_speed_mps"], m["emission_kgph"]) for m in val.meta}
    assert not keys & {(m["wind_speed_mps"], m["emission_kgph"]) for m in test.meta}
    assert np.isfinite(val.noisy).all()
    for kind in PROBES:
        i1, i2, flow, valid = load_probe(v2_dir, "val", kind)
        assert len(i1) == cfg2["eval_counts"]["probe_each"] and valid.any()


def test_pair_evaluation_runs_with_lk(v2_dir, cfg2):
    seq = SeqSplit(v2_dir, "val")
    pairs = [p for _, p in zip(range(4), seq.pairs("forward"))] + [p for _, p in zip(range(2), seq.pairs("backward"))]
    rows = evaluate_pairs(lk_flow_fn(cfg2), pairs, cfg2["confidence"])
    assert rows and all(np.isfinite(r["epe_px"]) for r in rows) and "fb_pass_coverage" in rows[0]


def test_frozen_sections_cannot_be_overridden(cfg2):
    import importlib.util
    spec = importlib.util.spec_from_file_location("train_v2", ROOT / "train_v2.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    with pytest.raises(SystemExit):
        mod.apply_overrides(json.loads(json.dumps(cfg2)), ["gates.identity_median_px_max=9"])
    with pytest.raises(SystemExit):
        mod.apply_overrides(json.loads(json.dumps(cfg2)), ["confidence.fb_abs_px=5"])
    assert mod.apply_overrides(json.loads(json.dumps(cfg2)), ["train.lr=0.0001"]) == {"train.lr": 0.0001}


def test_lk_refine_corrects_small_error_and_keeps_flat_regions():
    from plume_wind.flow_classic import lk_refine
    rng = np.random.default_rng(6)
    img = fractal_texture((96, 96), rng, [2.0, 3.0]).astype(float)
    second = ndimage.shift(img, (1.0, 6.0), order=3, mode="nearest")  # content moves +6 columns, +1 row
    init = np.zeros((2, 96, 96), dtype=np.float32); init[0] = 5.3; init[1] = 0.4
    flow, texture = lk_refine(img, second, init, noise_sigma=1.0)
    strong = texture > 50
    assert strong.sum() > 100
    assert np.median(flow[0][strong]) == pytest.approx(6.0, abs=0.2) and np.median(flow[1][strong]) == pytest.approx(1.0, abs=0.2)
    flat = np.zeros((64, 64)); noisy_a = flat + rng.standard_normal((64, 64)); noisy_b = flat + rng.standard_normal((64, 64))
    start = np.full((2, 64, 64), 3.0, dtype=np.float32)
    kept, _ = lk_refine(noisy_a, noisy_b, start)
    assert np.mean(np.abs(kept - 3.0) < 1e-6) > 0.9  # no pattern -> start value kept


@pytest.mark.parametrize("mode", ["refine", "agree", "refine_agree"])
def test_hybrid_modes_with_a_stub_learned_model(cfg2, mode):
    from plume_wind.v2 import hybrid_flow_fn
    rng = np.random.default_rng(7)
    img = fractal_texture((96, 96), rng, [2.0, 3.0]).astype(np.float32)
    second = ndimage.shift(img.astype(float), (0.0, 4.0), order=3, mode="nearest").astype(np.float32)

    def learned(i1, i2):  # a "model" that is 0.6 px short
        f = np.zeros((2,) + i1.shape, dtype=np.float32); f[0] = 3.4
        return f, None

    flow, trust = hybrid_flow_fn(learned, cfg2, mode)(img, second)
    core = img > 300
    assert abs(float(np.median(flow[0][core])) - 4.0) < 0.6  # never worse than the learned start
    if mode != "refine":
        assert trust is not None and trust.shape == img.shape and set(np.unique(trust)) <= {0.0, 1e6}
