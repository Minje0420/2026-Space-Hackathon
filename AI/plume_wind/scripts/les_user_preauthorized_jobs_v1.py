"""Actual C/D training causality under the user's parallel full-recipe decision.

This does not select a model or weaken a model/cache loader. It proves original
executed arguments and completed jobs without inventing a pre-training winner
lock. The unchanged full-chain verifier supplies its existing model/data checks.
Run on the producer server; returned copies use the original producer paths in
ledger events, while portable evidence references remain relative to project.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
BASE_SHA = "f0a72cfa990b364cafd8cf0e4c89c89d54bd69a9c70e27cd90248b83f12d8361"
C_AUTHORITY_SHA = "c6c62a605457e2929f99d20f67a1d9eee12e5d931276f03efb55e23ebea2beb8"
ENTRY_SHA = "4971df1fc06b709115e6e8537413e7ca2c78684bf20aa6db88f1509568860d98"
HELPER_SHA = "b7de8ff976c668ce9ca61cb85cde02c102c39af445754c87f803a7bce5c66c82"
PARITY_SHA = "501585c74c5cd0449dd302dd1af2d8e3826499f794d467501830095e41d496dd"
C_TRAINER = "scripts/train_les_pipeline_aux.py"
D_TRAINER = "scripts/train_les_raft_gated_stageD_v1.py"
ENTRY = "scripts/les_immutable_verifier_entry_v1.py"


def need(ok, message):
    if not ok:
        raise ValueError(message)


def stamp(value):
    result = dt.datetime.fromisoformat(value)
    need(result.tzinfo is not None, "Actual timezone-aware event time required")
    return result


def base(project):
    path = Path(project) / "scripts/les_replica_chain.py"
    need(hashlib.sha256(path.read_bytes()).hexdigest() == BASE_SHA,
         "Original full-chain implementation changed")
    spec = importlib.util.spec_from_file_location("_original_full_chain_job_policy_v1", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def completed_job(events, job_id):
    by_type = {}
    for row in events:
        if row.get("job_id") == job_id:
            by_type.setdefault(row["event"], []).append(row)
    names = ("ADMIT", "START", "PROCESS_START", "PROCESS_END", "END")
    need(all(len(by_type.get(name, [])) == 1 for name in names),
         "One actual completed ADMIT/START/process/END sequence is required: " + job_id)
    rows = {name: by_type[name][0] for name in names}
    need(rows["ADMIT"].get("kind") == "training"
         and rows["PROCESS_END"].get("returncode") == 0
         and rows["END"].get("command_returncode") == 0
         and rows["END"].get("reason") == "ml_command_complete",
         "An interrupted or failed job cannot prove completed training")
    times = [stamp(rows[name]["utc"]) for name in names]
    need(times == sorted(times), "Training event chronology differs")
    return rows


def _sha_value(value):
    return value.get("sha256") if isinstance(value, dict) else value


def input_bound(admission, original_path, digest):
    need(_sha_value(admission.get("input_files", {}).get(str(original_path))) == digest,
         "Required evidence was not bound before actual ADMIT: " + str(original_path))


def inner_training_argv(rows, producer_project, trainer, source_record,
                        *, wrapped_evidence=None, project=ROOT, held=None):
    """Decode the actual registered wrapper; never substitute a claimed argv."""
    original = PurePosixPath(producer_project)
    argv = rows["PROCESS_START"].get("expected_exec_argv", [])
    need(len(argv) >= 4 and argv[1:3] == ["-B", "-u"],
         "The registered Python training execution is absent")
    expected = str(original / trainer)
    ad = rows["ADMIT"]
    need(ad.get("source_files", {}).get(expected) == source_record["sha256"],
         "Actual admission did not bind the original scientific trainer")
    if argv[3] == expected:
        need(wrapped_evidence is None, "An ordinary job must not borrow a wrapper receipt")
        return argv, {"entry": "original", "original_scientific_argv": argv}
    need(argv[3] == str(original / ENTRY), "Unsupported hidden training wrapper")
    need(ad.get("source_files", {}).get(str(original / ENTRY)) == ENTRY_SHA
         and ad.get("source_files", {}).get(str(original.parent / "control/readonly_input_verification_v1.py")) == HELPER_SHA,
         "The actual validated immutable-input entry/helper must be admitted sources")
    need("--" in argv[4:], "Explicit original target argument boundary required")
    separator = argv.index("--", 4)
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--target", required=True)
    parser.add_argument("--target-sha256", required=True)
    parser.add_argument("--verification-receipt", required=True)
    parser.add_argument("--raw-byte-manifest")
    parser.add_argument("--raw-byte-sha256")
    options = parser.parse_args(argv[4:separator])
    need(options.target == expected and options.target_sha256 == source_record["sha256"],
         "The immutable entry targeted a different trainer")
    need(wrapped_evidence is not None, "A wrapped training needs its actual completed verifier receipt")
    helper = base(project)
    held = {} if held is None else held
    receipt = helper.read(helper.check(wrapped_evidence["verifier_END"], project, held))
    need(receipt.get("status") == "verified" and receipt.get("aliases_restored") is True
         and not receipt.get("invalidations") and receipt.get("verification_error") is None
         and receipt.get("body_error") is None
         and receipt.get("numerical_model_or_score_results_cached") is False
         and receipt.get("original_END_checks")
         and all(row.get("status") == "original_END_equal_to_original_START"
                 for row in receipt["original_END_checks"]),
         "The actual training verifier did not close with unchanged original inputs")
    need(wrapped_evidence["original_verification_receipt_path"] == options.verification_receipt,
         "Portable verifier evidence belongs to another actual receipt namespace")
    parity = wrapped_evidence["parity"]
    need(parity["sha256"] == PARITY_SHA, "Only the actual full CAL300 parity acceptance is admitted")
    helper.check(parity, project, held)
    input_bound(ad, wrapped_evidence["original_parity_path"], PARITY_SHA)
    result = [*argv[:3], expected, *argv[separator + 1:]]
    return result, {"entry": "validated_immutable_input_wrapper", "actual_exec_argv": argv,
                    "original_scientific_argv": result, "evidence": wrapped_evidence}


def _detector_and_caches(p, rows, seal_ref, publication, producer_project, project):
    helper = base(project)
    seal = helper.read(helper.inside(project, seal_ref["path"]))
    need(stamp(rows["ADMIT"]["utc"]) >= stamp(seal["frozen_utc"]),
         "Training predates its own detector freeze")
    original = PurePosixPath(producer_project)
    for reference in (seal_ref, publication["primary_detector_seal"], publication["primary_class_choice"]):
        input_bound(rows["ADMIT"], original / reference["path"], reference["sha256"])
    for cache in [*p["training_caches"], p["calibration_cache"]]:
        input_bound(rows["ADMIT"], original / cache["path"] / "manifest.json", cache["manifest_sha256"])


def verify_c_job(p, seed, seal_ref, publication, events, *, authority_ref,
                 authority_original_path, wrapped_evidence=None, project=ROOT, held=None):
    """C6 preauthorizes all nine recipes before choice; it is not a winner lock."""
    helper = base(project)
    held = {} if held is None else held
    authority = helper.read(helper.check(authority_ref, project, held))
    need(authority_ref["sha256"] == C_AUTHORITY_SHA
         and authority.get("schema") == "plume_wind_USER_PREAUTHORIZED_FULL_RECIPE_v1"
         and authority.get("approved") is True and seed in authority["seeds"]
         and authority.get("selection_lock_required_before_this_unselected_training") is False
         and authority.get("old_f0a_selection_causality_claimed") is False,
         "The actual user-preauthorized unselected full recipe is required")
    need(f"{p['task']}:{p['recipe']}" in authority["configured_slots"], "Unpreauthorized C recipe")
    rows = completed_job(events, p["job_id"])
    input_bound(rows["ADMIT"], authority_original_path, C_AUTHORITY_SHA)
    need(stamp(authority["created_utc"]) <= stamp(rows["ADMIT"]["utc"]),
         "Do not invent a pre-ADMIT authority after training")
    trainer = p["effective_protocol"]["source_files"][C_TRAINER]
    helper.check({"path": C_TRAINER, **trainer}, project, held)
    argv, execution = inner_training_argv(rows, publication["producer_project"], C_TRAINER,
                                          trainer, wrapped_evidence=wrapped_evidence, project=project, held=held)
    need(helper._training_arguments(argv, project) == p["args"], "Actual C arguments differ from model provenance")
    _detector_and_caches(p, rows, seal_ref, publication, publication["producer_project"], project)
    return {"job_id": p["job_id"], "ADMIT": rows["ADMIT"]["event_sha256"],
            "END": rows["END"]["event_sha256"], "execution": execution,
            "causality": "full_recipe_pre_authorized_before_training; winner_chosen_before_protected_evaluation",
            "authority": authority_ref, "authority_original_path": authority_original_path,
            "pre_training_winner_lock_claimed": False}


def verify_d_job(p, job_id, seed, seal_ref, publication, events, *, primary_job_id,
                 primary_request_ref, primary_request_original_path,
                 wrapped_evidence=None, project=ROOT, held=None):
    """D uses the actual completed primary recipe, not a postdated authority."""
    helper = base(project)
    held = {} if held is None else held
    primary_request = helper.read(helper.check(primary_request_ref, project, held))
    first = completed_job(events, primary_job_id)
    own = completed_job(events, job_id)
    need(stamp(first["END"]["utc"]) < stamp(own["ADMIT"]["utc"]),
         "The primary D recipe was not completed before reproduction")
    need(first["ADMIT"].get("request_sha256") == primary_request_ref["sha256"]
         and primary_request.get("job_id") == primary_job_id,
         "A borrowed primary D request cannot establish recipe causality")
    input_bound(own["ADMIT"], primary_request_original_path, primary_request_ref["sha256"])
    trainer = p["source_files"][D_TRAINER]
    helper.check({"path": D_TRAINER, **trainer}, project, held)
    argv, execution = inner_training_argv(own, publication["producer_project"], D_TRAINER,
                                          trainer, wrapped_evidence=wrapped_evidence, project=project, held=held)
    import train_les_raft_gated_stageD_v1 as dtrainer
    actual = vars(dtrainer.parser().parse_args(argv[4:])); actual.pop("resume", None)
    need(actual == p["args"] and actual["seed"] == seed, "D actual execution/provenance/seed differ")
    reference_argv = primary_request["argv"]
    need(reference_argv[3] == str(PurePosixPath(publication["producer_project"]) / D_TRAINER),
         "Primary D recipe used another scientific trainer")
    reference_args = vars(dtrainer.parser().parse_args(reference_argv[4:])); reference_args.pop("resume", None)
    modifiers = {"name", "seed", "train_cache"}
    need({k: v for k, v in actual.items() if k not in modifiers}
         == {k: v for k, v in reference_args.items() if k not in modifiers},
         "D reproduction changed the completed primary scientific recipe")
    gate = p["gated_input_protocol"]
    need(gate["branch"] == "gated" and gate["pipeline_profile"]["detector"]["seal"] == seal_ref
         and gate["cache_reference"]["input"]["name"] == "aux_train_001"
         and gate["cache_reference"]["input"]["role"] == "train"
         and gate["CAL_gate_augmentation"] is False
         and gate["real_plume_training"] is False,
         "D reproduction used a different detector/role/gate recipe")
    seal = helper.read(helper.inside(project, seal_ref["path"]))
    need(stamp(own["ADMIT"]["utc"]) >= stamp(seal["frozen_utc"]), "D predates its own M1 freeze")
    original = PurePosixPath(publication["producer_project"])
    input_bound(own["ADMIT"], original / seal_ref["path"], seal_ref["sha256"])
    cache = gate["cache_reference"]
    input_bound(own["ADMIT"], original / cache["path"] / "manifest.json", cache["manifest_sha256"])
    return {"job_id": job_id, "ADMIT": own["ADMIT"]["event_sha256"], "END": own["END"]["event_sha256"],
            "execution": execution, "primary_completed_job": primary_job_id,
            "primary_request": primary_request_ref,
            "causality": "actual_completed_primary_D_recipe_precedes_own_ADMIT",
            "post_launch_document_claimed_as_pre_admission_authority": False,
            "pre_training_winner_lock_claimed": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    helper = base(ROOT)
    request = helper.read(Path(args.request))
    held = {}
    provenance = helper.read(helper.check(request["provenance"], ROOT, held))
    publication = helper.read(helper.check(request["detector_publication"], ROOT, held))
    helper.check(request["detector_seal"], ROOT, held)
    events = helper.ledger_events(request["ledger_prefix"], ROOT, held,
                                  producer_project=publication["producer_project"], require_live=True)
    common = dict(p=provenance, seed=request["seed"], seal_ref=request["detector_seal"],
                  publication=publication, events=events,
                  wrapped_evidence=request.get("wrapped_execution"), project=ROOT, held=held)
    if request["kind"] == "C":
        job = verify_c_job(**common, authority_ref=request["full_recipe_authority"],
                           authority_original_path=request["authority_original_path"])
    elif request["kind"] == "D":
        job = verify_d_job(**common, job_id=request["job_id"],
                           primary_job_id=request["primary_job_id"],
                           primary_request_ref=request["primary_request"],
                           primary_request_original_path=request["primary_request_original_path"])
    else:
        raise ValueError("Only the declared C or gated D training evidence is supported")
    helper.verify_holds(held, ROOT)
    output = Path(args.output).resolve()
    need(output.is_relative_to(ROOT / "verification"), "Fresh project verification output required")
    output.parent.mkdir(parents=True, exist_ok=True)
    result = {"schema": "plume_wind_actual_prechoice_job_causality_v1",
              "status": "verified_job_execution_and_causality_not_full_chain",
              "job": job, "request": request, "held": held,
              "adapter_source": helper.reference(Path(__file__).resolve(), ROOT),
              "base_source": helper.reference(ROOT / "scripts/les_replica_chain.py", ROOT),
              "model_cache_and_final_chain_validation_still_required": True,
              "inference_or_scoring_executed": False,
              "physical_card_budget_not_recomputed_from_job_durations": True}
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, sort_keys=True, indent=2)
        stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
    print(json.dumps({"status": result["status"], "output": str(output),
                      **helper.record(output)}))


if __name__ == "__main__":
    main()
