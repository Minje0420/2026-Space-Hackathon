"""Sequences from large-eddy simulation output: conversion, truth and separation of roles."""
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from plume_wind.geometry import bearing_unit
from plume_wind.les import Run, allowed_gsd, check_run, draw_sequence, load_runs, make_sequence
from plume_wind.synth import PPM_M_TO_KG_M2
from plume_wind.v2 import SeqSplit

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "configs" / "v2.json").read_text(encoding="utf-8"))


def fake_run(root, name, role, speed=4.0, angle_deg=0.0, dx=5.0, nx=400, ny=200, frames=70, dt=2.0, q=0.01):
    """A steady Gaussian plume carried at a uniform speed: the exact flux through any downwind line is q."""
    d = root / name
    d.mkdir(parents=True)
    a = math.radians(angle_deg)
    e, n = math.cos(a), math.sin(a)
    sx, sy = (0.15 * nx * dx, 0.5 * ny * dx) if angle_deg == 0 else (0.2 * nx * dx, 0.2 * ny * dx)
    y, x = np.mgrid[0:ny, 0:nx]
    px, py = (x + 0.5) * dx - sx, (y + 0.5) * dx - sy
    along, across = px * e + py * n, -px * n + py * e
    sigma = 12.0 + 0.08 * np.clip(along, 0, None)
    col = np.where(along > 0, q / speed / (math.sqrt(2 * math.pi) * sigma) * np.exp(-0.5 * (across / sigma) ** 2), 0.0)
    column = np.repeat(col[None].astype(np.float32), frames, axis=0)
    np.save(d / "column.npy", column)
    np.save(d / "flux_x.npy", column * np.float32(speed * e))
    np.save(d / "flux_y.npy", column * np.float32(speed * n))
    (d / "run.json").write_text(json.dumps({"run_id": name, "dx_m": dx, "dt_out_s": dt, "source_x_m": sx, "source_y_m": sy, "emission_kgps": q,
                                            "wind_forcing_mps": speed, "stability": "neutral", "seed": sum(map(ord, name)), "role": role,
                                            "model": "fake", "test_only": True}), encoding="utf-8")
    return d


def test_run_checks_pass_on_exact_plume(tmp_path):
    c = check_run(Run(fake_run(tmp_path, "a", "train")))
    assert c["pass"], c
    assert all(abs(v - 1) < 0.03 for v in c["flux_over_emission_by_distance_fraction"].values())
    assert c["bulk_speed_mps"] == pytest.approx(4.0, rel=1e-3)


def test_allowed_pixel_sizes(tmp_path):
    run = Run(fake_run(tmp_path, "a", "train"))  # 5 m cells, 1700 m downwind of the source
    assert allowed_gsd(run, [2.5, 5.0, 10.0, 25.0, 32.5], 128) == [5.0, 10.0]


@pytest.mark.parametrize("angle", [0.0, 35.0])
def test_sequence_truth(tmp_path, angle):
    run = Run(fake_run(tmp_path, "a", "train", speed=5.0, angle_deg=angle, nx=400, ny=400 if angle else 200))
    rng = np.random.default_rng(3)
    seen = 0
    for _ in range(12):
        out = draw_sequence(run, CFG, rng)
        if out is None:
            continue
        seen += 1
        m = out["meta"]
        want = 5.0 * bearing_unit(m["wind_toward_deg"])
        for v in m["plume_velocity_east_north_mps"]:  # the plume was turned to the drawn bearing
            assert v == pytest.approx(list(want), abs=0.05)
        # flux through a line across the plume, from the stored frame and the stored velocity, gives the emission rate
        frame = out["clean"][0].astype(np.float64) * PPM_M_TO_KG_M2
        rows, cols = np.mgrid[0:m["size"], 0:m["size"]]
        e_hat, n_hat = bearing_unit(m["wind_toward_deg"])
        along = ((cols - m["source_col"]) * e_hat - (rows - m["source_row"]) * n_hat) * m["gsd_m"]
        band = (along > 8 * m["gsd_m"]) & (along <= 28 * m["gsd_m"])
        q_kgph = frame[band].sum() * m["gsd_m"] ** 2 / (20 * m["gsd_m"]) * 5.0 * 3600
        assert q_kgph == pytest.approx(m["emission_kgph"], rel=0.05)
        # per-pixel flow agrees with the bulk velocity where the plume is
        mask = out["clean"][0] > 0.3 * out["clean"][0].max()
        assert np.median(out["flow"][0, 0][mask]) == pytest.approx(want[0] * m["dt1_s"] / m["gsd_m"], abs=0.05)
        assert np.median(out["flow"][0, 1][mask]) == pytest.approx(-want[1] * m["dt1_s"] / m["gsd_m"], abs=0.05)
        assert m["source_kind"] == "les_synthetic" and np.isnan(out["flow_bw"]).all()
    assert seen >= 6


def test_roles_are_never_mixed(tmp_path):
    fake_run(tmp_path, "a", "train")
    fake_run(tmp_path, "b", "test")
    assert [r.info["run_id"] for r in load_runs(tmp_path, "test")] == ["b"]
    with pytest.raises(ValueError):
        make_sequence(load_runs(tmp_path), CFG, np.random.SeedSequence(1))


def test_prepare_les_end_to_end(tmp_path):
    runs = tmp_path / "runs"
    fake_run(runs, "v1", "val")
    fake_run(runs, "t1", "train", speed=6.0)
    subprocess.run([sys.executable, str(ROOT / "scripts/les_check.py"), "--runs-dir", str(runs), "--allow-test-fixtures"], check=True)
    fixture = tmp_path / "fixture_project"
    out = fixture / "data/les"
    cmd = [sys.executable, str(ROOT / "scripts" / "prepare_les.py"), "--runs-dir", str(runs), "--fixture-project", str(fixture),
           "--allow-test-fixtures", "--workers", "1"]
    subprocess.run(cmd + ["--split", "les_val", "--count", "4"], check=True)
    subprocess.run(cmd + ["--train", "5"], check=True)
    split = SeqSplit(out, "les_val")
    assert len(split) == 4 and split.noisy.shape == (4, 3, 128, 128)
    assert {m["les_run_id"] for m in split.meta} == {"v1"} and all(m["snr"] > 0 for m in split.meta)
    with np.load(out / "aux_train_000.npz") as z:
        assert z["clean"].shape == (5, 3, 128, 128)
    assert subprocess.run(cmd + ["--split", "les_val", "--count", "4"]).returncode != 0  # fixed data is never regenerated
    manifest = json.loads((out / "les_fixed_manifest.json").read_text(encoding="utf-8"))
    assert set(manifest["entries"]["les_val"]["runs"]) == {"v1"} and set(manifest["entries"]["aux_train_000"]["runs"]) == {"t1"}


def test_target_regime_uses_absolute_noise(tmp_path):
    runs = tmp_path / "runs"
    fake_run(runs, "v1", "val")
    subprocess.run([sys.executable, str(ROOT / "scripts/les_check.py"), "--runs-dir", str(runs), "--allow-test-fixtures"], check=True)
    fixture = tmp_path / "fixture_project"
    out = fixture / "data/les"
    cmd = [sys.executable, str(ROOT / "scripts" / "prepare_les.py"), "--runs-dir", str(runs), "--fixture-project", str(fixture),
           "--allow-test-fixtures", "--workers", "1", "--target", "tval", "--count", "5"]
    subprocess.run(cmd + ["--noise-ppm-m", "50"], check=True)
    subprocess.run(cmd + ["--noise-ppm-m", "200"], check=True)
    a, b = SeqSplit(out, "les_tval_n050"), SeqSplit(out, "les_tval_n200")
    assert np.array_equal(a.clean, b.clean)  # same scenes at every noise level
    for m, k in zip(a.meta, b.meta):
        assert 100 <= m["emission_kgph"] <= 200 and m["noise_mode"] == "absolute_ppm_m"
        assert m["noise_sigma_ppm_m"] == pytest.approx(50) and k["noise_sigma_ppm_m"] == pytest.approx(200)
        assert m["snr"] == pytest.approx(4 * k["snr"])
