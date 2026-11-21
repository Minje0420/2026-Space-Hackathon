"""Synthetic scalar-calibration fixtures; no trained model or real data used."""
from __future__ import annotations

import copy
import csv
import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import v3_grid as grid
import v3_report as report

GSDS = [2.5, 5.0, 10.0, 25.0, 32.5]


def population(n=300):
    meta = [{"index": i, "gsd_m": GSDS[(i * 5) // n], "snr": 5.0,
             "emission_mean_kgph": 100.0, "source_row": 0, "source_col": 0} for i in range(n)]
    factors = np.asarray([2.0, 0.5, 1.0, 4.0, 0.25])
    truth = np.full(n, 100.0)
    estimates = np.asarray([100.0 / factors[(i * 5) // n] for i in range(n)])
    return meta, truth, estimates


def binding(meta, split="cal300"):
    return {"split": split, "samples": len(meta), "eval_fingerprint": "frozen", "split_fingerprint": split,
            "sample_order_sha256": grid.digest_json(meta)}


def spec():
    return grid.gsd_group_spec({"sampling": {"gsd_m": GSDS}}, "config-sha")


def fitted():
    meta, truth, estimates = population()
    return grid.fit_gsd_calibration(estimates, truth, meta, binding(meta), "gsd-method", spec())


def test_known_group_ratios_are_recovered_without_global_bias():
    meta, truth, estimates = population()
    bank = fitted()
    assert [row["factor"] for row in bank["groups"]] == pytest.approx([2, 0.5, 1, 4, 0.25])
    assert [row["positive_cases"] for row in bank["groups"]] == [60] * 5
    assert not any(row["used_global_fallback"] for row in bank["groups"])
    assert np.allclose(grid.apply_gsd_calibration(estimates, meta, bank), truth)
    grid.validate_gsd_entry(bank, "gsd-method", spec())


@pytest.mark.parametrize("positive_cases,expected", [(19, 1.0), (20, 2.0)])
def test_under20_uses_predefined_global_fallback(positive_cases, expected):
    meta, truth, _ = population()
    estimates = np.full(300, 100.0)
    estimates[:60] = np.nan
    estimates[:positive_cases] = 50.0
    bank = grid.fit_gsd_calibration(estimates, truth, meta, binding(meta), "method", spec())
    assert bank["global_factor"] == pytest.approx(1)
    assert bank["groups"][0]["factor"] == pytest.approx(expected)
    assert bank["groups"][0]["used_global_fallback"] is (positive_cases < 20)
    corrected = grid.apply_gsd_calibration(estimates, meta, bank)
    assert np.array_equal(np.isnan(corrected), np.isnan(estimates))


def test_global_under20_is_identity_and_unknown_gsd_uses_global():
    meta, truth, _ = population()
    estimates = np.full(300, np.nan)
    estimates[:19] = 50
    bank = grid.fit_gsd_calibration(estimates, truth, meta, binding(meta), "method", spec())
    assert bank["global_factor"] == 1
    assert all(row["factor"] == 1 for row in bank["groups"])
    other = [{"gsd_m": 7.5}, {"gsd_m": 2.5}, {"gsd_m": None}]
    output = grid.apply_gsd_calibration(np.asarray([4., 8., np.nan]), other, fitted())
    assert output[0] == pytest.approx(4 * fitted()["global_factor"])
    assert output[1] == pytest.approx(16)
    assert np.isnan(output[2])


def test_snr_values_do_not_change_any_fitted_factor():
    meta, truth, estimates = population()
    changed = [{**row, "snr": 1000 - i} for i, row in enumerate(meta)]
    first = grid.fit_gsd_calibration(estimates, truth, meta, binding(meta), "method", spec())
    second = grid.fit_gsd_calibration(estimates, truth, changed, binding(changed), "method", spec())
    assert first["groups"] == second["groups"]
    assert first["global_factor"] == second["global_factor"]
    assert first["input_binding"] != second["input_binding"]  # audit metadata remains honestly bound


def test_partial_other_split_and_wrong_order_cannot_fit():
    meta, truth, estimates = population()
    for bad_binding in ({**binding(meta), "split": "val600"}, {**binding(meta), "samples": 299}):
        with pytest.raises(ValueError, match="full cal300"):
            grid.fit_gsd_calibration(estimates, truth, meta, bad_binding, "method", spec())
    with pytest.raises(ValueError, match="full cal300"):
        grid.fit_gsd_calibration(estimates[:-1], truth[:-1], meta[:-1], binding(meta), "method", spec())
    with pytest.raises(ValueError, match="bound full cal300 order"):
        grid.fit_gsd_calibration(estimates, truth, meta[::-1], binding(meta), "method", spec())


def test_committed_gsd_bank_preserves_global_scopes_and_history(tmp_path):
    path = tmp_path / "calibration.json"
    meta, _, _ = population()
    bound = binding(meta)
    global_entry = {"factor": 1.2, "fit_split": "cal300", "cal300_order_sha256": bound["sample_order_sha256"],
                    "method_binding_sha256": "raw-method", "updated_utc": "fixture"}
    original = grid.merge_calibration(path, 1, {"raw-key": global_entry}, bound)
    old_scopes = copy.deepcopy(original["scopes"])
    bank = fitted()
    merged = grid.merge_gsd_calibration(path, 1, {"raw-key": bank}, bound)
    assert merged["scopes"] == old_scopes
    assert merged["version"] == 2 and merged["gsd_version"] == 1
    loaded = grid.gsd_calibrated_entry(merged, "raw-key", 1, "gsd-method", spec(), required=True)
    assert loaded["bank_version"] == 1
    repeated = grid.merge_gsd_calibration(path, 1, {"raw-key": {**bank, "updated_utc": "different"}}, bound)
    assert repeated["version"] == 2 and repeated["gsd_version"] == 1
    changed = {**bank, "method_binding_sha256": "new-method"}
    update = grid.merge_gsd_calibration(path, 0.7, {"other": changed}, bound)
    assert update["scopes"] == old_scopes and update["gsd_version"] == 2
    assert update["gsd_scopes"]["noise1"]["raw-key"] == loaded
    assert len(list((tmp_path / "calibration_history").glob("*.json"))) == 2


def test_stale_incomplete_or_uncommitted_banks_are_rejected():
    bank = fitted()
    with pytest.raises(ValueError, match="stale/mismatched"):
        grid.validate_gsd_entry(bank, "wrong-method", spec())
    bad = copy.deepcopy(bank)
    bad["groups"][0]["samples"] -= 1
    with pytest.raises(ValueError):
        grid.validate_gsd_entry(bad, "gsd-method", spec())
    document = {"eval_fingerprint": "frozen", "gsd_scopes": {"noise1": {"key": bank}}}
    with pytest.raises(ValueError, match="committed factor-bank version"):
        grid.gsd_calibrated_entry(document, "key", 1, "gsd-method", spec())
    with pytest.raises(ValueError, match="missing GSD"):
        grid.gsd_calibrated_entry(document, "absent", 1, "gsd-method", spec(), required=True)


def test_gcal_key_is_distinct_parseable_and_reported_as_a_method():
    key = "fixture|median|strict|none|-|fb0|learned:rg"
    assert grid.parse_only(key + "_gcal")[-1] == "learned:rg_gcal"
    assert grid.uncalibrated_key(key + "_gcal") == key
    assert grid.uncalibrated_key(key + "_cal") == key
    assert not report.is_bound(key + "_gcal")
    assert report.is_bound("oracle|truth|truth|none|thresh|fb0|ime_gcal")
    assert report.is_bound("fixture|median|strict|none|oracle|fb0|ime_gcal")
    assert grid.gsd_method_binding("raw", spec(), "runtime") != "raw"
    assert grid.gsd_method_binding("raw", spec(), "runtime") != grid.gsd_method_binding("raw", spec(), "changed")
    with pytest.raises(ValueError):
        grid.parse_only("fixture|median|strict|none|thresh|fb0|ime_cal_gcal")


def test_selected_regressor_gcal_main_keeps_all_validation_cases(tmp_path, monkeypatch):
    """Artificial fullcal300fit and150validation path; no model is executed."""
    cfg = {"sampling": {"gsd_m": GSDS}, "emission": {}}
    config = tmp_path / "configs/v2.json"
    config.parent.mkdir()
    config.write_text(json.dumps(cfg))
    expected_config = grid.sha256_file(config)
    class FixtureSplit:
        def __init__(self, root, split):
            self.meta, self.truth, self.estimates = population(300 if split == "cal300" else 150)
            self.clean = self.noisy = np.zeros((len(self.meta), 3, 2, 2), dtype=np.float32)
        def __len__(self):
            return len(self.meta)
    class FixturePool:
        def __init__(self, workers, initializer, initargs):
            self.meta = initargs[1]
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def imap_unordered(self, fn, tasks):
            _, _, estimates = population(len(self.meta))
            if len(self.meta) == 150:
                estimates[0] = np.nan  # missing estimate remains a full-population failure
            for tag, variant, _ in tasks:
                yield tag, variant, {"none|-|fb0|learned:rg": estimates.tolist()}
    for split in ("cal300", "val"):
        table = {"profile": {"variant_rules": {"median|strict": {"rule": "fixture"}}},
                 "profile_sha256": "same-profile", "variants": {"median|strict": [None] * (300 if split == "cal300" else 150)}}
        target = tmp_path / f"outputs/v3/velocity/{split}/fixture.json"
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps(table))
    monkeypatch.setattr(grid, "ROOT", tmp_path)
    monkeypatch.setattr(grid, "SeqSplit", FixtureSplit)
    monkeypatch.setattr(grid, "Pool", FixturePool)
    monkeypatch.setattr(grid, "require_fixed_data_dir", lambda *_: None)
    monkeypatch.setattr(grid, "verify_fixed", lambda: {"eval_fingerprint": "frozen", "fixed_files": {"configs/v2.json": {"sha256": expected_config}}})
    monkeypatch.setattr(grid, "input_binding", lambda split, meta, verification: binding(meta, split))
    monkeypatch.setattr(grid, "validate_table", lambda obj, *_: obj)
    monkeypatch.setattr(grid, "require_registered_profile", lambda *_: None)
    monkeypatch.setattr(grid, "load_config", lambda *_: cfg)
    monkeypatch.setattr(grid, "emission_runtime", lambda: "physics")
    monkeypatch.setattr(grid, "_load_aux", lambda *args: (None, {"sha256": "checkpoint", "completion_sha256": "proof", "runtime_sha256": "runtime"}))
    raw = "fixture|median|strict|none|-|fb0|learned:rg"
    monkeypatch.setattr(sys, "argv", ["v3_grid.py", "--split", "cal300", "--only", raw, "--regressors", "rg=fixture.pt",
                                     "--workers", "1", "--gsd-calibration", "--write-calibration"])
    grid.main()
    monkeypatch.setattr(sys, "argv", ["v3_grid.py", "--split", "val", "--only", raw + "_gcal",
                                     "--regressors", "rg=fixture.pt", "--workers", "1"])
    grid.main()
    directory = tmp_path / "outputs/v3/results/val/single" / __import__("hashlib").sha256((raw + "_gcal").encode()).hexdigest()
    result = json.loads((directory / "fixture__final.json").read_text())
    assert len(result["records"]) == 1
    record = result["records"][0]
    assert record["key"] == raw + "_gcal" and record["calibration_factor"] is None
    assert record["calibration_bank_version"] == 1
    assert record["subsets"]["all"]["n"] == 150
    assert record["subsets"]["all"]["reported"] == record["subsets"]["all"]["success"]["20"] == 149
    with (directory / "final_per_sample.csv").open(newline="") as f:
        assert len(list(csv.DictReader(f))) == 150
