"""Artificial fixtures for physical-run admission and incremental LES freezing.

These fixtures never certify an actual LES run. Numerical cases are analytic,
and every generated registry is marked test_only and rejected by production.
"""
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from verify_les_inputs import PROTOCOL_UID, ProtocolError, _role, verify_inputs
from plume_wind.les import Run, _sample, accepted_runs, canonical_sha, draw_sequence, file_sha, load_runs, run_binding
from test_les import fake_run


def _check_fixtures(runs):
    subprocess.run([sys.executable, str(ROOT / "scripts/les_check.py"), "--runs-dir", str(runs),
                    "--allow-test-fixtures"], check=True, capture_output=True, text=True)


def _dataset(project, name, *, offset=0.0, seed=None, run_id=None, meta_role=None, test_only=True, n=2):
    role = _role(name)
    run_id = run_id or f"run_{role}"
    seed = {"cal": 10, "val": 20, "test": 30, "train": 40}.get(role, 50) if seed is None else seed
    base = {"cal": 1, "val": 2, "test": 3, "train": 4}.get(role, 5)
    folder = project / "data/les"
    folder.mkdir(parents=True, exist_ok=True)
    stem = name if role == "train" else name + "_seq"
    clean = np.full((n, 3, 128, 128), base + offset, dtype=np.float32)
    clean[:, :, 0, 0] += np.arange(n, dtype=np.float32)[:, None]
    payload = {"clean": clean, "flow": np.zeros((n, 2, 2, 128, 128), dtype=np.float16)}
    if role != "train":
        payload.update(noisy=clean.copy(), flow_bw=np.full((n, 2, 2, 128, 128), np.nan, dtype=np.float16))
    np.savez_compressed(folder / f"{stem}.npz", **payload)
    noise = float(name.rsplit("n", 1)[-1]) if name.startswith(("les_tval_", "les_ttest_")) else 1.0
    meta = [{"index": i, "les_run_id": run_id, "les_role": meta_role or role, "source_kind": "les_synthetic",
             "emission_mean_kgph": 150.0, "emission_kgph": 150.0, "gsd_m": 10.0, "frame_times_s": [0, 10, 20],
             "les_output_index": [i, i + 5, i + 10], "source_row": 64.0, "source_col": 10.0,
             "noise_mode": "absolute_ppm_m", "noise_sigma_ppm_m": noise, "clutter_sigma_ppm_m": 0.0,
             "snr": 100.0 / noise} for i in range(n)]
    meta_path = folder / f"{stem}.meta.jsonl"
    meta_path.write_text("".join(json.dumps(row) + "\n" for row in meta), encoding="utf-8")
    files = {k: {"sha256": canonical_sha([run_id, k]), "bytes": 4} for k in ("run.json", "column.npy", "flux_x.npy", "flux_y.npy")}
    run = {"schema": "plume_wind_les_run_acceptance_v1", "role": role, "seed": seed, "test_only": test_only,
           "run_id": run_id, "model": "fake", "model_commit": None, "files": files,
           "fingerprint": canonical_sha(files), "check_sha256": "a" * 64}
    receipt = {"schema": "plume_wind_les_generation_v1", "status": "complete", "protocol_uid": PROTOCOL_UID,
        "name": name, "samples": n, "role": role, "test_only": test_only, "runs": {run_id: run},
        "source_files": {"src/plume_wind/les.py": "b" * 64}, "config_sha256": "c" * 64,
        "files": {p.name: file_sha(p) for p in (folder / f"{stem}.npz", meta_path)}}
    dest = folder / "generation" / f"{name}.json"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(receipt), encoding="utf-8")
    return folder / f"{stem}.npz", dest


def _register(project, *names):
    return verify_inputs(project, register=list(names), allow_test_fixtures=True)


def test_mock_run_is_ineligible_for_physical_production(tmp_path):
    run = Run(fake_run(tmp_path, "mock", "train"))
    with pytest.raises(ValueError, match="artificial"):
        run_binding(run)
    assert run_binding(run, test_only=True)["test_only"] is True


def test_checks_bind_both_flux_arrays(tmp_path):
    runs = tmp_path / "runs"
    path = fake_run(runs, "mock", "val")
    _check_fixtures(runs)
    _, binding = accepted_runs(runs, "val", test_only=True)
    assert {"column.npy", "flux_x.npy", "flux_y.npy"} <= binding["mock"]["files"].keys()
    flux = np.load(path / "flux_x.npy")
    flux[0, 0, 0] += 1
    np.save(path / "flux_x.npy", flux)
    with pytest.raises(ValueError, match="stale"):
        accepted_runs(runs, "val", test_only=True)


def test_run_seeds_cannot_cross_roles(tmp_path):
    a = fake_run(tmp_path, "a", "train")
    b = fake_run(tmp_path, "b", "test")
    info = json.loads((b / "run.json").read_text())
    info["seed"] = json.loads((a / "run.json").read_text())["seed"]
    (b / "run.json").write_text(json.dumps(info))
    with pytest.raises(ValueError, match="seed"):
        load_runs(tmp_path)


def test_production_requires_actual_fill_not_forcing(tmp_path):
    path = fake_run(tmp_path, "not_a_real_les", "train", dx=2.5, nx=400)
    info = json.loads((path / "run.json").read_text())
    info.pop("test_only")
    (path / "input.ini").write_text("fixture, not a real solver")
    (path / "solver.log").write_text("fixture, not solver evidence")
    info.update(model="MicroHH", model_commit="a" * 40, tier="fine", grid={"nx": 400, "ny": 200, "nz": 64},
        domain_height_m=800, turbulence_spinup_s=3600, tracer_release_s=3600, stored_start_s=3601, stored_end_s=4801,
        source_extent_m=5, input_files={"input.ini": file_sha(path / "input.ini")},
        solver_provenance={"schema": "plume_wind_les_solver_provenance_v1", "completed": True, "turbulence_resolving": True,
            "solver_executable_sha256": "b" * 64, "conversion_source_sha256": "c" * 64,
            "solver_log": "solver.log", "solver_log_sha256": file_sha(path / "solver.log"), "tracer_boundary": "outflow",
            "flux_definition": "integral_mass_concentration_times_instantaneous_velocity"})
    (path / "run.json").write_text(json.dumps(info))
    with pytest.raises(ValueError, match="fill"):
        run_binding(Run(path))


@pytest.mark.parametrize("k", [1.0, 2.5, 3.25])
@pytest.mark.parametrize("angle", [0.0, 37.0])
def test_fractional_rotated_pixel_means_preserve_constant_and_ramp(k, angle):
    yy, xx = np.mgrid[:80, :80]
    coords = np.stack([30.3 + np.arange(4)[:, None] + np.zeros((4, 5)),
                       30.7 + np.arange(5)[None] + np.zeros((4, 5))])
    a = math.radians(angle)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    assert np.allclose(_sample(np.ones((80, 80), np.float32), coords, k, rot), 1.0, atol=1e-6)
    got = _sample((0.3 * xx + 0.7 * yy + 2).astype(np.float32), coords, k, rot)
    assert np.allclose(got, 0.3 * coords[1] + 0.7 * coords[0] + 2, atol=1e-5)


@pytest.mark.parametrize("k", [2.5, 3.25])
@pytest.mark.parametrize("angle", [0.0, 37.0])
def test_fractional_rotated_gaussian_mass_error_under_point_two_percent(k, angle):
    yy, xx = np.mgrid[:160, :160]
    field = np.exp(-((yy - 79.5)**2 + (xx - 79.5)**2) / (2 * 7.0**2)).astype(np.float32)
    rows, cols = np.mgrid[:40, :40].astype(np.float64)
    a = math.radians(angle)
    rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    east, north = (cols - 19.5) * k, -(rows - 19.5) * k
    coords = np.stack([79.5 + rot[0, 1] * east + rot[1, 1] * north,
                       79.5 + rot[0, 0] * east + rot[1, 0] * north])
    got = _sample(field, coords, k, rot).sum(dtype=np.float64) * k * k
    assert abs(got / field.sum(dtype=np.float64) - 1) < 0.002


@pytest.mark.parametrize("bearing", [0.0, 90.0])
def test_north_up_les_south_down_image_and_full_interval_velocity(tmp_path, bearing):
    """Time-varying velocity proves truth is not first-frame/forcing fallback."""
    from plume_wind.geometry import bearing_unit
    path = fake_run(tmp_path, "geometry_mock", "train", speed=4.0)
    column = np.load(path / "column.npy")
    mass_factor = 1.0 + 0.03 * np.arange(column.shape[0], dtype=np.float32)
    u = 2.0 + 0.1 * np.arange(column.shape[0], dtype=np.float32)
    column *= mass_factor[:, None, None]
    np.save(path / "column.npy", column)
    np.save(path / "flux_x.npy", column * u[:, None, None])
    np.save(path / "flux_y.npy", np.zeros_like(column))
    cfg = json.loads((ROOT / "configs/v2.json").read_text())

    class FixedDraw:
        def choice(self, choices):
            return 5.0

        def uniform(self, low, high):
            return bearing if low == 0 and high == 360 else low

        def integers(self, low, high):
            return 0

    out = draw_sequence(Run(path), cfg, FixedDraw())
    assert out is not None
    m = out["meta"]
    e, n = bearing_unit(bearing)
    for pair, (t0, t1) in enumerate(zip(m["les_output_index"], m["les_output_index"][1:])):
        expected_speed = float(u[t0:t1 + 1].mean(dtype=np.float64))
        assert m["plume_velocity_east_north_mps"][pair] == pytest.approx([e * expected_speed, n * expected_speed], abs=1e-5)
        assert expected_speed != pytest.approx(float(u[t0]), abs=1e-3)
        mask = out["clean"][pair] > 0.3 * out["clean"][pair].max()
        dt = m[f"dt{pair + 1}_s"]
        assert np.median(out["flow"][pair, 0][mask]) == pytest.approx(e * u[t0] * dt / 5.0, abs=1e-5)
        assert np.median(out["flow"][pair, 1][mask]) == pytest.approx(-n * u[t0] * dt / 5.0, abs=1e-5)
    assert np.isnan(out["flow_bw"]).all()


def test_incremental_registration_keeps_cal_val_fingerprints(tmp_path):
    _dataset(tmp_path, "les_cal")
    _dataset(tmp_path, "les_val")
    before = _register(tmp_path, "les_cal", "les_val")
    _dataset(tmp_path, "les_test")
    during = verify_inputs(tmp_path, allow_test_fixtures=True)
    assert "data/les/les_test_seq.npz" in during["unregistered_files"]
    assert during["split_fingerprints"] == before["split_fingerprints"]
    after = _register(tmp_path, "les_test")
    assert after["protocol_uid"] == before["protocol_uid"]
    for name in ("les_cal", "les_val"):
        assert before["split_fingerprints"][name] == after["split_fingerprints"][name]
    with pytest.raises(ProtocolError, match="artificial|fixture"):
        verify_inputs(tmp_path)


def test_frozen_bytes_cannot_be_rebased_by_registration(tmp_path):
    path, _ = _dataset(tmp_path, "les_cal")
    _register(tmp_path, "les_cal")
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(ProtocolError, match="frozen"):
        _register(tmp_path, "les_cal")


def test_target_noise_quartet_has_identical_scene_fingerprint(tmp_path):
    names = [f"les_tval_n{noise:03d}" for noise in (25, 50, 100, 200)]
    for name in names:
        _dataset(tmp_path, name)
    verified = _register(tmp_path, *names)
    assert len({verified["scene_fingerprints"][k] for k in names}) == 1


def test_target_pairing_rejects_changed_clean_scene(tmp_path):
    _dataset(tmp_path, "les_tval_n025")
    _register(tmp_path, "les_tval_n025")
    _dataset(tmp_path, "les_tval_n050", offset=0.1)
    with pytest.raises(ProtocolError, match="identical clean scenes"):
        _register(tmp_path, "les_tval_n050")


def test_cross_role_seed_and_metadata_leaks_fail(tmp_path):
    _dataset(tmp_path, "les_cal")
    _register(tmp_path, "les_cal")
    _dataset(tmp_path, "aux_train_000", seed=10)
    with pytest.raises(ProtocolError, match="seed"):
        _register(tmp_path, "aux_train_000")


def test_wrong_role_training_metadata_fails(tmp_path):
    _dataset(tmp_path, "aux_train_000", meta_role="val")
    with pytest.raises(ProtocolError, match="provenance"):
        _register(tmp_path, "aux_train_000")


def test_production_smoke_count_and_mock_receipts_rejected(tmp_path):
    _dataset(tmp_path, "les_cal", test_only=False)
    with pytest.raises(ProtocolError, match="all 300"):
        verify_inputs(tmp_path, register=["les_cal"])
    cmd = [sys.executable, str(ROOT / "scripts/prepare_les.py"), "--runs-dir", str(tmp_path / "absent"),
           "--split", "les_val", "--count", "4"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    assert result.returncode != 0 and "--count" in result.stderr


def test_publication_never_overwrites_and_removes_own_staging_alias(tmp_path):
    from prepare_les import publish_no_replace
    staged, final = tmp_path / "pending", tmp_path / "canonical"
    staged.write_bytes(b"original")
    publish_no_replace(staged, final)
    assert not staged.exists() and final.read_bytes() == b"original"
    staged.write_bytes(b"replacement")
    with pytest.raises(FileExistsError):
        publish_no_replace(staged, final)
    assert staged.read_bytes() == b"replacement" and final.read_bytes() == b"original"
