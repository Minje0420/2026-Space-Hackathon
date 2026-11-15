"""Server-only artificial fixtures for input, calibration and final-output guards."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import v3_grid as grid
import v3_merge as merge
import v3_report as report
import v3_velocity as velocity


def fake_binding():
    return {"split": "val", "samples": 150, "eval_fingerprint": "f" * 64,
            "split_fingerprint": "s" * 64, "sample_order_sha256": "o" * 64}


def fake_table(binding=None):
    binding = binding or fake_binding()
    profile = {"method": "fixture", "variant_rules": {"median|strict": {"fixture": True}}}
    return {"schema": velocity.TABLE_SCHEMA, "status": "complete", "tag": "fixture", "noise_scale": 1.0,
            "samples": binding["samples"], "split": binding["split"],
            "hypothesis": False, "input_binding": binding, "profile": profile,
            "profile_sha256": velocity.digest_json(profile),
            "variants": {"median|strict": [None] * binding["samples"]}}


def test_exact_key_missing_or_truncated_is_an_error():
    key = "e05|median|strict|none|thresh|fb0|ime_cal"
    with pytest.raises(ValueError):
        grid.require_exact_dump({}, key, 250)
    with pytest.raises(ValueError):
        grid.require_exact_dump({key: np.zeros(249)}, key, 250)
    with pytest.raises(ValueError):
        grid.require_exact_dump({key: np.zeros(250), "other": np.zeros(250)}, key, 250)
    grid.require_exact_dump({key: np.full(250, np.nan)}, key, 250)  # all failures is still a valid full result


@pytest.mark.parametrize("key", ["missing", "a|b|c|d|e|fb0", "a|b|c|none|thresh|fb7|ime",
                                "a|b|c|none|thresh|fb0|unknown", "a|b|c|none|thresh|fb0|learned:rg"])
def test_invalid_only_keys_fail_before_evaluation(key):
    with pytest.raises(ValueError):
        grid.parse_only(key)


def test_calibrated_key_requires_matching_cal300_entry():
    document = grid._empty_calibration("f" * 64)
    with pytest.raises(ValueError, match="missing"):
        grid.calibrated_entry(document, "key", 1.0, "method", required=True)
    document["scopes"]["noise1"] = {"key": {"fit_split": "cal300", "factor": 1.2,
                                                "method_binding_sha256": "method"}}
    assert grid.calibrated_entry(document, "key", 1.0, "method", required=True)["factor"] == 1.2
    with pytest.raises(ValueError, match="stale"):
        grid.calibrated_entry(document, "key", 1.0, "different", required=True)
    with pytest.raises(ValueError, match="missing"):
        grid.calibrated_entry(document, "key", 0.7, "method", required=True)


def test_calibration_merge_preserves_other_keys_scopes_and_history(tmp_path):
    path = tmp_path / "calibration.json"
    binding = {"split": "cal300", "samples": 300, "eval_fingerprint": "f" * 64,
               "sample_order_sha256": "c" * 64}
    def entry(factor, method):
        return {"factor": factor, "fit_split": "cal300", "cal300_order_sha256": "c" * 64,
                "method_binding_sha256": method, "updated_utc": "fixture"}
    first = grid.merge_calibration(path, 1.0, {"first": entry(1.1, "a")}, binding)
    second = grid.merge_calibration(path, 1.0, {"second": entry(0.9, "b")}, binding)
    assert first["version"] == 1 and second["version"] == 2
    assert set(second["scopes"]["noise1"]) == {"first", "second"}
    same = grid.merge_calibration(path, 1.0, {"first": entry(1.1, "a")}, binding)
    assert same["version"] == 2
    third = grid.merge_calibration(path, 0.7, {"first": entry(1.0, "c")}, binding)
    assert third["scopes"]["noise1"] == second["scopes"]["noise1"]
    assert set(third["scopes"]) == {"noise1", "noise0.7"}
    assert len(list((tmp_path / "calibration_history").glob("*.json"))) == 2
    assert json.loads(path.read_text())["version"] == 3
    with pytest.raises(ValueError):
        grid.merge_calibration(path, 1.0, {"bad": entry(1.0, "z")}, {**binding, "split": "val600", "samples": 600})
    with pytest.raises(ValueError):
        grid.merge_calibration(path, 1.0, {"bad": {**entry(1.0, "z"), "fit_split": "val600"}}, binding)


def test_binding_is_full_and_ordered():
    meta = [{"index": i} for i in range(150)]
    verification = {"counts": {"val": 150}, "split_fingerprints": {"val": "split"}, "eval_fingerprint": "eval"}
    first = velocity.input_binding("val", meta, verification)
    swapped = velocity.input_binding("val", meta[::-1], verification)
    assert first["sample_order_sha256"] != swapped["sample_order_sha256"]
    with pytest.raises(ValueError):
        velocity.input_binding("val", meta[:-1], verification)


def test_table_rejects_partial_order_noise_or_profile_mismatch():
    binding = fake_binding()
    table = fake_table(binding)
    velocity.validate_table(table, binding, "fixture")
    with pytest.raises(ValueError):
        velocity.validate_table(table, {**binding, "sample_order_sha256": "different"}, "fixture")
    with pytest.raises(ValueError):
        velocity.validate_table(table, binding, "fixture", 0.7)
    table["variants"]["median|strict"].pop()
    with pytest.raises(ValueError):
        velocity.validate_table(table, binding, "fixture")
    table = fake_table(binding)
    table["profile"]["method"] = "changed"
    with pytest.raises(ValueError):
        velocity.validate_table(table, binding, "fixture")


def test_merge_never_truncates_and_preserves_missing():
    a = {"median|strict": [None, [2.0, 4.0], None]}
    b = {"median|strict": [[6.0, 8.0], [6.0, 8.0], None]}
    assert merge.merge_columns(a, b)["median|strict"] == [[6.0, 8.0], [2.0, 4.0], None]
    assert merge.merge_columns(a, b, True)["median|strict"] == [[6.0, 8.0], [4.0, 6.0], None]
    with pytest.raises(ValueError):
        merge.merge_columns(a, {"median|strict": b["median|strict"][:-1]})
    with pytest.raises(ValueError):
        merge.merge_columns(a, {"different": b["median|strict"]})


def test_profile_reuse_is_identical_or_rejected(tmp_path):
    profile = {"method": "fixture", "weights": "first"}
    first = velocity.register_profile("fixture", 1.0, profile, project=tmp_path)
    assert velocity.register_profile("fixture", 1.0, profile, project=tmp_path) == first
    with pytest.raises(ValueError):
        velocity.register_profile("fixture", 1.0, {**profile, "weights": "second"}, project=tmp_path)
    velocity.register_profile("fixture", 0.7, {**profile, "noise": 0.7}, project=tmp_path)


def test_report_deduplicates_exact_keys_and_rejects_conflicts():
    record = {"key": "e05|median|strict|none|thresh|fb0|ime", "subsets": {"fixture": 1},
              "method_binding_sha256": "a", "calibration_entry_sha256": None}
    rows, duplicates = report.unique_records([{"records": [record]}, {"records": [dict(record)]}])
    assert len(rows) == 1 and duplicates == 1
    with pytest.raises(ValueError):
        report.unique_records([{"records": [record]}, {"records": [{**record, "method_binding_sha256": "b"}]}])


def test_nonfinal_single_result_filename_is_reported_but_final_metadata_is_rejected(tmp_path, monkeypatch):
    metadata = [{"index": i, "gsd_m": 10.0, "snr": 4.0} for i in range(150)]
    data = tmp_path / "data" / "v2"
    data.mkdir(parents=True)
    (data / "val_seq.meta.jsonl").write_text("\n".join(json.dumps(item) for item in metadata) + "\n")
    verification = {"counts": {"val": 150}, "split_fingerprints": {"val": "split"}, "eval_fingerprint": "eval"}
    binding = velocity.input_binding("val", metadata, verification)
    directory = tmp_path / "outputs" / "v3" / "results" / "val" / "sanity_fixture"
    directory.mkdir(parents=True)
    path = directory / "fixture__final.json"  # --only has this filename even when --final was not used
    subsets = {name: {"n": 150, "reported": 1, "success": {str(int(round(t * 100))): 1 for t in grid.physics.THRESHOLDS},
                      "median_abs_rel_error_reported": 0.0, "wrong_over_50pct": 0} for name in grid.physics.SUBSETS}
    document = {"schema": grid.RESULT_SCHEMA, "status": "complete", "split": "val", "final": False,
                "noise_scale": 1.0, "hypothesis": False, "input_binding": binding,
                "subset_n": {name: 150 for name in subsets},
                "records": [{"key": "fixture|median|strict|none|thresh|fb0|ime", "subsets": subsets,
                             "method_binding_sha256": "method", "calibration_entry_sha256": None}]}
    manifest = {"status": "complete", "input_binding": binding, "noise_scale": 1.0, "hypothesis": False}
    def publish():
        path.write_text(json.dumps(document))
        manifest["files"] = {path.name: velocity.sha256_file(path)}
        (directory / "run_manifest.json").write_text(json.dumps(manifest))
    publish()
    monkeypatch.setattr(report, "ROOT", tmp_path)
    monkeypatch.setattr(report, "verify_fixed", lambda: verification)
    monkeypatch.setattr(sys, "argv", ["v3_report.py", "--split", "val", "--results-dir", str(directory), "--top", "1"])
    report.main()
    summary_path = tmp_path / "outputs" / "v3" / "report" / "val" / "summary.json"
    assert json.loads(summary_path.read_text())["combinations"] == 1
    original_summary = summary_path.read_bytes()
    for final, split in ((True, "val"), (False, "test")):
        document.update(final=final, split=split)
        publish()
        with pytest.raises(ValueError, match="final TEST"):
            report.main()
        assert summary_path.read_bytes() == original_summary


def test_final_velocity_hypothesis_rejected_before_inputs(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["v3_velocity.py", "--tag", "fixture", "--method", "lk", "--split", "test",
                                     "--final", "--noise-scale", "0.7"])
    monkeypatch.setattr(velocity, "verify_fixed", lambda: pytest.fail("must reject before input access"))
    with pytest.raises(SystemExit):
        velocity.main()


def test_grid_requires_explicit_tags_before_inputs(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["v3_grid.py", "--split", "val600"])
    monkeypatch.setattr(grid, "verify_fixed", lambda: pytest.fail("must reject before input access"))
    with pytest.raises(SystemExit):
        grid.main()


def test_final_oracle_rejected_before_inputs(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["v3_grid.py", "--split", "test", "--final", "--only",
                                     "oracle|truth|truth|none|thresh|fb0|ime"])
    monkeypatch.setattr(grid, "verify_fixed", lambda: pytest.fail("must reject before input access"))
    with pytest.raises(SystemExit):
        grid.main()
