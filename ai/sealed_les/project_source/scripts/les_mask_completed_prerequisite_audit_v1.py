"""Issue the mask prerequisite receipt from already completed original audits.

Metadata only: no model loading, arrays, inference, scoring or winner selection.
The normal C16 report already ran each original full-wave validator once.
This receipt checks those exact completed receipts and the actual training order.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
RUN = PROJECT.parent
CONTROL = RUN / "control"
UID = "48705daf7345b53cce6b1c245b12bb8b56efb4e846c1181ddfa3e832080fbf0f"
ADDENDUM = "b229b5fb8af30bed266690bc77272e7547c92a87fbe4022654a9cad1d4d137e5"
SCORER = "e0531642ad62547b222aef4bea621ebddc139d3913e0de4061363553b1d44382"
DEST = PROJECT / "verification/mask_completed_prerequisites_actual_v1"
SEAL = PROJECT / "outputs/les/detector/selection_seal.json"
EXPECTED_SEAL = "1e365aedf4cf42373a396deacff61c5cac17135c4ab244a3d05979fa71b8d1b7"
checked: dict[Path, dict] = {}


def need(ok, message):
    if not ok:
        raise ValueError(message)


def read(path, expected=None):
    path = Path(path)
    need(path.is_file() and not path.is_symlink(), "Ordinary completed evidence required: " + str(path))
    need(path.resolve().is_relative_to(RUN.resolve()), "Evidence outside this run")
    body = path.read_bytes()
    ref = {"path": str(path), "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body)}
    if expected is not None:
        need(ref["sha256"] == expected, "Frozen evidence changed: " + str(path))
    if path in checked:
        need(checked[path] == ref, "Evidence changed during audit: " + str(path))
    checked[path] = ref
    return json.loads(body)


def bound(ref, base=RUN):
    path = Path(ref["path"])
    if not path.is_absolute():
        path = base / path
    value = read(path, ref["sha256"])
    need(checked[path]["bytes"] == ref["bytes"], "Evidence byte count changed")
    return value


def write_new(path, body):
    with path.open("xb") as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(path, 0o444)
    return {"path": path.relative_to(PROJECT).as_posix(),
            "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body)}


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def main():
    need(not DEST.exists(), "Preserve an existing audit; this controller never overwrites it")
    seal = read(SEAL, EXPECTED_SEAL)
    need(seal["status"] == "frozen" and seal["protocol_uid"] == UID
         and seal["gate_policy"]["mode"] == "fixed_step", "Wrong fixed M1 seal")
    frozen = dt.datetime.fromisoformat(seal["frozen_utc"])
    for ref in [seal["calibration_report"], *seal["validation_reports"]]:
        bound(ref, PROJECT)

    m0 = read(CONTROL / "M0_AB_BACKGROUND_GAP_VERIFIED_v1.json",
              "c060488f2ebd937723124f27dd2f0f2afac3ae2ddfa94da66060238ad01a5577")
    need(m0["status"] == "complete" and m0["samples"] == 600
         and m0["calibration_refit"] is False and len(m0["comparisons"]) == 12,
         "M0 full original comparison is incomplete")
    m2 = read(CONTROL / "M2_STATE_V2_ALL21_WAVES_SUMMARY.json",
              "3a6074c5dc621205219097299b2c30f6c03a4febd38a0cca1d62d3beb25e5ae0")
    need(m2["status"] == "verified_readonly_diagnostic" and len(m2["all_21_leaf_waves"]) == 21
         and m2["protected_calls"] == 0 and m2["source_data_models_banks_selection_unchanged"] is True,
         "M2 original diagnostic audit is incomplete")
    for key in ("CPU12_prior_audit", "CPU12_prior_best_items", "GPU9_audit"):
        bound(m2[key])
    val = read(CONTROL / "M1_VALIDATION_FIXED_GATE_SUMMARY_v1.json",
               "d4de8eba3253f62e77f2dc6cd66145bd25c70c692b6e2e9893ea9cd21ae84f1f")
    need(val["actual_profile_or_gate_retuning_on_VAL"] is False,
         "Validation may not tune the frozen gate")
    canonical_val = [v for v in val["models"] if v["method_class"] == "finetune_real_stat_three"]
    need(len(canonical_val) == 1 and canonical_val[0]["positive_n"] == 600
         and canonical_val[0]["empty_n"] == 300, "Canonical M1 positive/empty scope differs")
    bound(val["core_complete"])
    bound(val["wrapper_RUN_VERIFIED"])
    pairing = read(CONTROL / "M1_PLAIN_RB_PAIRING_CLARIFICATION_v1.json",
                   "ef46431a86cd07c0783c3b1257469236f531652949bc6893291bc2cfd4c592fb")
    baseline = read(CONTROL / "FIXED_BASELINE_PIPELINE_BRIDGES_COMPLETE_v1.json",
                    "be58a3b552057b19b69f5b549949786b624428155c5575afa79aa500936b2f0c")
    need(baseline["all_plain_Q_arrays_and_CSV_exact"] is True
         and baseline["valid_profile_case_passes"] == 2700 and len(baseline["rows"]) == 3,
         "Three complete fixed baseline bridges required")
    for row in baseline["rows"]:
        need(row["fit_calls"] == 0 and row["empty_all"]["n"] == 300,
             "A baseline was fitted or omitted empty cases")
        bound(row["END"])
        bound(row["empty_original_validation"])

    normal = read(CONTROL / "C16_CANONICAL_COMPLETION_actual_v2/ALL16_NORMAL_END.json",
                  "02e69ef4d7ebc2d6b5401fd216576b59daf35aa5533f2124b1725c0b35988e7c")
    need(normal["profile_count"] == 16 and normal["waves"] == 176
         and normal["CSV_count"] == 184800 and normal["full_profile_cases"] == 62400,
         "C16 all16 completion scope differs")
    complete = read(CONTROL / "C16_complete_primary_report_actual_v1/COMPLETE.json")
    need(complete["status"] == "complete_C16_family_original_report" and complete["profiles"] == 16
         and complete["waves"] == 176 and complete["methods"] == 184800
         and complete["original_each_wave_validated_once"] is True
         and complete["original_report_main_and_aggregation_unchanged"] is True,
         "Original whole C16 wave validation/aggregation must have finished")
    summary = bound(complete["report"])
    need(checked[Path(complete["report"]["path"])]["sha256"] ==
         "18de6e1ef8bb64bd06be7ebe07a1feabdf952f840e8ea7df67abc3e5d8436d7c",
         "Wrong original C16 family report")
    need(complete["original_sources"]["src/plume_wind/v3.py"]["sha256"] == SCORER,
         "Original scorer identity differs")
    validated = {}
    for ref in complete["worker_receipts"]:
        worker = bound(ref)
        need(worker["status"] == "all_assigned_original_load_wave_verified", "Failed C16 validator")
        bound(worker["INPUT_END"])
        for row in worker["outputs"]:
            need(row["directory"] not in validated, "Duplicate original C16 wave")
            manifest = bound(row["source"], PROJECT)
            need(manifest["status"] == "complete" and manifest["input_binding"] == row["input_binding"]
                 and row["input_binding"]["role"] in ("cal", "val"), "C16 role/input mismatch")
            validated[row["directory"]] = row
    need(len(validated) == 176, "All176 original validators must be complete")

    profiles = {}
    for logical, ref in normal["profiles"].items():
        item = bound(ref)
        need(item["status"] == "normal_profile_complete" and len(item["waves"]) == 11,
             "Non-normal profile cannot establish mask readiness")
        # The canonical profile is explicitly named by the original CAL manifest.
        root = PROJECT / "outputs/les/results/m3_cgrid_primary7_v1" / ("m3_s7_" + logical)
        manifest = read(root / "les_cal_rb/run_manifest.json")
        profile_doc = bound(manifest["profile"], PROJECT)
        profile = profile_doc["profile"]
        ip = profile["input_pipeline"]
        need(ip["detection_enabled"] is True and ip["detector"]["seal"]["sha256"] == EXPECTED_SEAL,
             "Ablations do not share the same frozen detector")
        need(ip["gate_enabled"] is logical.startswith("gated_"), "Early gate branch differs")
        need(profile["calibration_domain"] == "les_cal_rb", "Wrong scalar calibration population")
        profiles[logical] = {"gate_enabled": ip["gate_enabled"],
                             "detector_seal_sha256": ip["detector"]["seal"]["sha256"],
                             "profile_sha256": profile_doc["profile_sha256"],
                             "sectional": profile["sectional"],
                             "gate_ablation": profile["gate_ablation"]}
    need(len(profiles) == 16 and sum(v["sectional"] for v in profiles.values()) >= 8,
         "Required whole-plume/sectional grid is absent")

    # Verify actual pretraining M1 binding and observed ledger order for all C18.
    provenances = {}
    for path in sorted((PROJECT / "outputs/les/pipeline_aux").glob("m3_primary7_full12_v1_s7_*/train.provenance.json")):
        prov = read(path)
        need(prov["seed"] == 7 and prov["protocol_uid"] == UID and prov["test_only"] is False,
             "Wrong primary training domain")
        need(prov["pipeline_profile"]["detector"]["seal"]["sha256"] == EXPECTED_SEAL,
             "A primary helper used another detector")
        need(prov["branch"] != "gated" or prov["imperfect_training_gates"] is True,
             "Gated downstream training omitted imperfect gates")
        need(all("aux_train" in name for name in prov["training_files"]),
             "Non-TRAIN file entered downstream training")
        comp = read(path.parent / "completion.json")
        need(comp["status"] == "complete", "Unfinished primary helper")
        provenances[prov["job_id"]] = prov
    need(len(provenances) == 18, "The complete primary C18 training grid is required")
    events = {name: {} for name in provenances}
    with (CONTROL / "LES_GPU_LEDGER.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            if row.get("job_id") in events and row.get("event") in ("ADMIT", "START", "END"):
                name = row["job_id"]
                need(row["event"] not in events[name], "Ambiguous repeated original training event")
                events[name][row["event"]] = row
    timing = []
    for name, rows in events.items():
        need(set(rows) == {"ADMIT", "START", "END"}, "Missing actual primary training causal events")
        admit, start, end = (rows[x] for x in ("ADMIT", "START", "END"))
        need(dt.datetime.fromisoformat(admit["utc"]) >= frozen
             and dt.datetime.fromisoformat(start["utc"]) >= frozen,
             "Downstream training started before canonical M1 freeze")
        need(admit["input_files"].get(str(SEAL)) == EXPECTED_SEAL,
             "Canonical M1 seal was not held at original training admission")
        need(end["command_returncode"] == 0 and end["reason"] == "ml_command_complete",
             "Primary training lacked a normal original backend END")
        timing.append({"job_id": name, "events": {k: {f: row[f] for f in
                       ("event", "event_sha256", "seq", "utc")} for k, row in rows.items()},
                       "canonical_seal_held_before_training": True})

    # Evidence copies retain exact original bytes; they are not replacement audits.
    DEST.mkdir(parents=True)
    copies = {}
    for index, (path, ref) in enumerate(sorted(checked.items(), key=lambda row: str(row[0]))):
        body = path.read_bytes()
        need(hashlib.sha256(body).hexdigest() == ref["sha256"] and len(body) == ref["bytes"],
             "Metadata changed before receipt END: " + str(path))
        copy = write_new(DEST / (f"evidence_{index:03d}_" + path.name), body)
        copies[path] = copy
    detail = write_new(DEST / "CHECKED_DETAILS.json", encoded({
        "original_wave_validations_reused": 176, "new_wave_validation_calls": 0,
        "new_scoring_calls": 0, "new_model_loads_or_forwards": 0,
        "array_payload_reads_or_rehashes": 0, "profiles": profiles, "C18_actual_timing": timing,
        "original_to_exact_evidence_copies": [{"original": checked[p], "copy": q} for p, q in copies.items()]}))
    requirements = {
        "M0_gap": [copies[CONTROL / "M0_AB_BACKGROUND_GAP_VERIFIED_v1.json"]],
        "M2_oracle_gate": [copies[CONTROL / "M2_STATE_V2_ALL21_WAVES_SUMMARY.json"]],
        "M3_gated_training": [detail, copies[CONTROL / "C16_complete_primary_report_actual_v1/COMPLETE.json"]],
        "M4_gate_background_matrix": [detail, copies[CONTROL / "M1_PLAIN_RB_PAIRING_CLARIFICATION_v1.json"],
                                      copies[CONTROL / "C16_complete_primary_report_actual_v1/COMPLETE.json"]],
        "M5_gated_sectional": [detail, copies[CONTROL / "C16_complete_primary_report_actual_v1/COMPLETE.json"]],
        "empty_false_alarms": [copies[CONTROL / "M1_VALIDATION_FIXED_GATE_SUMMARY_v1.json"],
                                copies[CONTROL / "FIXED_BASELINE_PIPELINE_BRIDGES_COMPLETE_v1.json"]]}
    source = Path(__file__)
    body = source.read_bytes()
    doc = {"schema": "plume_wind_les_mask_final_readiness_v1", "status": "complete",
           "created_utc": dt.datetime.now(dt.timezone.utc).isoformat(), "protocol_uid": UID,
           "addendum_sha256": ADDENDUM, "test_only": False, "detector_seal_sha256": EXPECTED_SEAL,
           "controller_source": {"path": source.relative_to(PROJECT).as_posix(),
                                 "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body)},
           "requirements": {k: {"checks_complete": True, "status": "complete", "evidence": v}
                            for k, v in requirements.items()},
           "downstream_training_after_detector_freeze": True, "gate_on_off_share_detector_rejection": True,
           "fixed_baseline_bypasses_detector_and_gate": True, "no_validation_gate_tuning": True,
           "global_selection_or_protected_authorization_issued": False,
           "boundary": "Completed M0/M1/M2/C16 original audit receipts, fixed profile/input identities and actual C18 causal ledger records; no new scoring or inference. The final selected scopes and protected admission are separate."}
    ref = write_new(DEST / "MASK_READINESS.json", encoded(doc))
    print(json.dumps({"status": "complete", "reference": ref, "original_validated_waves": 176,
                      "profiles": 16, "actual_C18_causal_trainings": 18}))


if __name__ == "__main__":
    main()
