"""Subprocess adapters for separately installed numerical replay validators.

Only the bundled scheduling interface is imported. Missing validators produce a
pending result; neither a successful process exit nor an old feasible assessment
is a substitute for a replay bound to these exact inputs.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from _interface.runtime import load_inputs
from _interface.semantics import validate_relations
from _interface.validation import (canonical_hash, contract_hash, file_hash, get_contract,
                                   load_json, read_artifact, validate_json)


SUMMARY_VERSION = "1.0"


class ReplayError(ValueError):
    """An evidence or adapter configuration error, never flight approval."""


class ReplayUnavailable(ReplayError):
    """A missing validator or refreshed input leaves the candidate pending."""


def _check(condition, message):
    if not condition:
        raise ReplayError(message)


def _save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2,
                               allow_nan=False) + "\n", encoding="utf-8")


def _reference_path(reference, base):
    _check(isinstance(reference, dict) and {"path", "sha256"} <= set(reference),
           "Evidence references require path and sha256")
    path = (base / reference["path"]).resolve()
    _check(path.is_file(), f"Evidence is unavailable: {path}")
    _check(file_hash(path) == reference["sha256"], f"Evidence hash mismatch: {path}")
    return path


def _inside(path, base):
    resolved = Path(path).resolve()
    _check(resolved.is_relative_to(base.resolve()), f"Output escaped its directory: {path}")
    return resolved


def _invoke(python, cli, args, output, label, timeout):
    python, cli = Path(python).resolve(), Path(cli).resolve()
    _check(python.is_file() and cli.is_file(), "External interpreter or CLI is unavailable")
    command = [str(python), "-B", "-X", "utf8", str(cli), *map(str, args)]
    env = os.environ.copy()
    env.update({"PYTHONDONTWRITEBYTECODE": "1", "MPLCONFIGDIR": str(output / "cache" / "matplotlib"),
                "ASTROPY_CACHE_DIR": str(output / "cache" / "astropy"),
                "ASTROPY_CONFIG_DIR": str(output / "cache" / "astropy_config")})
    started = datetime.now(timezone.utc)
    process = subprocess.run(command, cwd=output, env=env, capture_output=True,
                             text=True, encoding="utf-8", timeout=float(timeout), shell=False)
    _save(output / f"{label}_command.json", {"command": command, "returncode": process.returncode,
          "stdout": process.stdout, "stderr": process.stderr, "cli_sha256": file_hash(cli),
          "python_path": str(python), "invocation_started_utc": started.isoformat()})
    return process, started


def _fresh_timestamp(path, started):
    value = load_json(path)
    timestamp = datetime.fromisoformat(value["created_at_utc"].replace("Z", "+00:00"))
    _check(timestamp.tzinfo is not None and timestamp >= started.replace(microsecond=0),
           "External CLI returned an old result instead of a fresh invocation result")
    # Common result envelopes record whole seconds; permit only one second of
    # clock/serialization rounding, never an arbitrary future timestamp.
    _check(timestamp <= datetime.now(timezone.utc) + timedelta(seconds=1),
           "External CLI returned a future result timestamp")


def _refresh_after_failure(request, refs, hashes, parameters, config, output):
    """Require real budget and planning invocations; equal numerical bytes are OK."""
    adapter = config.get("budget_refresh", {})
    python, cli = adapter.get("python"), adapter.get("cli")
    if not python or not cli or not Path(python).is_file() or not Path(cli).is_file():
        raise ReplayUnavailable("Power failure needs a configured fresh budget subprocess")
    if "ephemeris" not in refs:
        raise ReplayUnavailable("Fresh power budget requires the original ephemeris artifact")
    budget_request = {"schema_version": request["schema_version"], "run_id": request["run_id"],
                      "module": "power", "operation": "budget", "mission": request["mission"],
                      "parameters": parameters, "inputs": {"ephemeris": refs["ephemeris"]}}
    budget_path = output / "fresh_budget_request.json"
    _save(budget_path, budget_request)
    budget_output = output / "fresh_power_budget"
    process, started = _invoke(python, cli, ["--mode", "model", "--input", budget_path,
                               "--output", budget_output], output, "fresh_budget", adapter.get("timeout_s", 120))
    _check(process.returncode == 0, "Fresh power budget subprocess failed")
    result_path = budget_output / "result.json"
    _fresh_timestamp(result_path, started)
    budget = _source_result({"path": str(result_path), "sha256": file_hash(result_path)}, output, request,
                            hashes, parameters)
    _check(budget["module"] == "power" and budget["operation"] == "budget"
           and budget["parameters_sha256"] == hashes["power_parameters"], "Fresh budget parameter lineage mismatch")
    _check(budget["input_hashes"].get("ephemeris") == hashes["ephemeris"], "Fresh budget ephemeris lineage mismatch")
    if budget["artifact_hashes"].get("energy_budget") != hashes["energy_budget"]:
        raise ReplayUnavailable("Fresh budget differs from planned budget; regenerate the schedule before verification")
    plan = deepcopy(request)
    plan["inputs"] = {alias: deepcopy(refs[ref["artifact_type"]]) for alias, ref in request["inputs"].items()}
    plan_path = output / "fresh_schedule_request.json"
    _save(plan_path, plan)
    plan_output = output / "fresh_schedule"
    process, started = _invoke(config.get("schedule_refresh", {}).get("python", sys.executable), ROOT / "run.py",
        ["--mode", "model", "--input", plan_path, "--output", plan_output], output, "fresh_schedule", 120)
    _check(process.returncode == 0, "Fresh scheduling subprocess failed")
    result_path = plan_output / "result.json"
    _fresh_timestamp(result_path, started)
    planned = _source_result({"path": str(result_path), "sha256": file_hash(result_path)}, output, request,
                             hashes, plan["parameters"], plan["inputs"])
    _check(planned["module"] == "scheduling" and planned["operation"] == "plan", "Fresh scheduling result module mismatch")
    if planned["artifact_hashes"].get("observation_schedule") != hashes["observation_schedule"]:
        raise ReplayUnavailable("Fresh planning produced a different schedule; submit that exact new candidate for replay")
    return budget, planned


def _source_result(reference, base, request, expected_hashes=None, expected_parameters=None, expected_inputs=None):
    path = _reference_path(reference, base)
    result = load_json(path)
    validate_json(result, "result.schema.json")
    _check(result["mode"] == "model" and result["implementation_status"] == "implemented",
           "Fixture/scaffold results cannot establish numerical lineage")
    _check(result["status"] == "completed" and result["validation"]["interface"] == "passed",
           "Source result did not complete interface validation")
    _check(canonical_hash(result["parameters"]) == result["parameters_sha256"],
           "Source result parameter digest mismatch")
    if expected_parameters is not None:
        _check(result["parameters"] == expected_parameters
               and result["parameters_sha256"] == canonical_hash(expected_parameters),
               "Source result requested parameters mismatch")
    for key, expected in (("run_id", request["run_id"]),
                          ("mission_sha256", canonical_hash(request["mission"])),
                          ("contract_sha256", contract_hash())):
        _check(result[key] == expected, f"Source result {key} mismatch")
    operation = get_contract()["modules"][result["module"]]["operations"].get(result["operation"])
    _check(operation is not None, "Source result operation is not declared")
    declared = {**operation["inputs"], **operation.get("optional_inputs", {})}
    provenance, names = {}, set()
    for row in result["inputs"]:
        alias, artifact_type = row["name"], row["artifact_type"]
        _check(alias in declared and declared[alias] == artifact_type,
               "Source input alias/type identity mismatch")
        _check(alias not in names and artifact_type not in provenance,
               "Duplicate source input lineage")
        _check(row["source_kind"] == "derived", f"Source input {alias} is fixture/synthetic, not derived")
        if expected_hashes is not None:
            _check(artifact_type in expected_hashes
                   and row["sha256"] == expected_hashes[artifact_type],
                   f"Source input hash mismatch: {artifact_type}")
        _reference_path(row, path.parent)
        names.add(alias)
        provenance[artifact_type] = row["sha256"]
    _check(set(operation["inputs"]) <= names, "Source result is missing mandatory input lineage")
    if expected_inputs is not None:
        _check(names == set(expected_inputs), "Source result is missing complete requested input lineage")
        for alias, original in expected_inputs.items():
            _check(provenance.get(original["artifact_type"]) == original["sha256"],
                   f"Source requested input hash mismatch: {alias}")
    _check(set(result["artifacts"]) == set(operation["outputs"]),
           "Source result is missing declared output artifacts")
    for name, artifact in result["artifacts"].items():
        _check(name in operation["outputs"] and artifact["artifact_type"] == name,
               "Source output artifact identity mismatch")
        target = _inside(path.parent / artifact["path"], path.parent)
        _check(file_hash(target) == artifact["sha256"], f"Source artifact {name} hash mismatch")
        _check(artifact["source_kind"] == "derived", f"Source artifact {name} is not derived")
    return {"path": str(path), "sha256": file_hash(path),
            "module": result["module"], "operation": result["operation"],
            "parameters_sha256": result["parameters_sha256"],
            "input_hashes": provenance,
            "artifact_hashes": {name: ref["sha256"] for name, ref in result["artifacts"].items()}}


def _artifact_refs(summary, base):
    artifacts = summary.get("artifacts")
    _check(isinstance(artifacts, dict) and artifacts, "Validator must declare evidence artifacts")
    checked = {}
    for name, reference in artifacts.items():
        path = _reference_path(reference, base)
        _inside(path, base)
        checked[name] = {"path": str(path), "sha256": file_hash(path)}
    return checked


def _criteria_pass(criteria):
    if isinstance(criteria, dict) and criteria:
        return all(value is True or isinstance(value, dict) and value.get("passed") is True
                   for value in criteria.values())
    if isinstance(criteria, list) and criteria:
        return all(isinstance(value, dict) and value.get("passed") is True for value in criteria)
    return False


def _validation_summary(path, module, request, expected_hashes, schedule, case_id, invocation_id):
    value = load_json(path)
    required = {"validation_schema_version", "module", "run_id", "case_id", "status",
                "tool_versions", "input_hashes", "criteria", "metrics", "artifacts", "limitations"}
    _check(required <= set(value), "Validator summary does not implement validation schema 1.0")
    _check(value["validation_schema_version"] == SUMMARY_VERSION, "Validator summary version mismatch")
    _check(value["module"] == module and value["run_id"] == request["run_id"],
           "Validator module/run lineage mismatch")
    _check(value["case_id"] == case_id, "Validator case lineage mismatch")
    _check(value.get("invocation_id") == invocation_id, "Validator returned stale invocation evidence")
    _check(value["status"] in {"passed", "failed", "blocked", "not_run"}, "Invalid validator status")
    _check(value.get("mode", "model") == "model", "Fixture result cannot establish numerical replay")
    _check(value.get("validation_kind") == "numerical_replay",
           "Validator must explicitly identify a numerical replay")
    _check(value["tool_versions"], "Validator tool versions are missing")
    for name, digest in expected_hashes.items():
        _check(value["input_hashes"].get(name) == digest, f"Validator input hash mismatch: {name}")
    if value["status"] != "passed":
        _check(isinstance(value["artifacts"], dict), "Validator evidence artifacts must be an object")
        artifacts = _artifact_refs(value, path.parent) if value["artifacts"] else {}
        return value, artifacts
    artifacts = _artifact_refs(value, path.parent)
    _check(_criteria_pass(value["criteria"]), "Passed validator has unmet or missing criteria")
    metrics = value["metrics"]
    _check(metrics.get("exact_schedule_replayed") is True, "Exact scheduled intervals were not replayed")
    if module == "adcs":
        observed = metrics.get("observations")
        _check(isinstance(observed, list), "ADCS replay lacks per-observation results")
        keys = ("observation_id", "satellite_id", "facility_id", "window_id", "start_s", "end_s")
        expected = {row["observation_id"]: tuple(row[k] for k in keys) for row in schedule}
        actual = {}
        for row in observed:
            _check(row.get("passed") is True, "ADCS replay observation failed")
            _check(row["observation_id"] not in actual, "ADCS replay repeats an observation")
            actual[row["observation_id"]] = tuple(row[k] for k in keys)
        _check(actual == expected, "ADCS replay did not cover the exact unchanged schedule")
    else:
        _check(metrics.get("feasible") is True and metrics.get("requires_replan") is False,
               "Power replay did not confirm feasibility")
    return value, artifacts


def _power_result(path, request, expected_hashes, power_parameters):
    _source_result({"path": str(path), "sha256": file_hash(path)}, path.parent, request,
                   expected_hashes, power_parameters)
    result = load_json(path)
    validate_json(result, "result.schema.json")
    _check(result["module"] == "power" and result["operation"] == "verify"
           and result["mode"] == "model" and result["implementation_status"] == "implemented",
           "Expected an implemented power.verify model result")
    _check(result["run_id"] == request["run_id"], "Power result run mismatch")
    _check(result["mission_sha256"] == expected_hashes["mission"], "Power result mission mismatch")
    _check(result["contract_sha256"] == expected_hashes["contract"], "Power result contract mismatch")
    _check(result["parameters"] == power_parameters
           and result["parameters_sha256"] == expected_hashes["power_parameters"],
           "Power verify used different parameters")
    provenance = {row["artifact_type"]: row for row in result["inputs"]}
    for name in ("ephemeris", "observation_windows", "maneuver_estimates", "observation_schedule"):
        _check(name in provenance and provenance[name]["sha256"] == expected_hashes[name],
               f"Power verify input lineage mismatch: {name}")
    artifacts = _artifact_refs(result, path.parent)
    assessment_ref = result["artifacts"].get("power_assessment")
    _check(assessment_ref is not None, "Power result lacks power_assessment")
    assessment = read_artifact(path.parent / assessment_ref["path"], "power_assessment")
    return assessment, artifacts


def _stage(request_path, schedule_path, parameters_path, config, output):
    request = load_json(request_path)
    _check(request.get("module") == "scheduling" and request.get("operation") == "plan",
           "External replay expects the actual scheduling.plan request")
    _, inputs, _ = load_inputs(request, request_path)
    schedule = read_artifact(schedule_path, "observation_schedule")
    validate_relations(request, {**inputs, "observation_schedule": schedule})
    parameters = load_json(parameters_path)
    validate_json(parameters, "power_parameters.schema.json")
    input_paths, references = {}, {}
    for alias, ref in request["inputs"].items():
        expected = {"mission_sha256": canonical_hash(request["mission"]),
                    "contract_sha256": contract_hash(), "source_run_id": request["run_id"]}
        _check(ref.get("source_kind") == "derived", f"Pending/fixture input cannot count as replay: {alias}")
        for key, val in expected.items():
            _check(ref.get(key) == val, f"Input {alias} lacks matching {key}")
        source = _reference_path(ref, request_path.parent)
        target = output / "inputs" / (ref["artifact_type"] + source.suffix)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        input_paths[ref["artifact_type"]] = target
        references[ref["artifact_type"]] = {**ref, "path": str(target)}
    for name, ref in config.get("artifacts", {}).items():
        _check(name in get_contract()["artifacts"] and ref.get("artifact_type") == name,
               "Additional artifact name/type must be a declared contract artifact")
        _check(name not in references, f"Artifact {name} conflicts with scheduling input")
        for key, val in (("mission_sha256", canonical_hash(request["mission"])),
                         ("contract_sha256", contract_hash()), ("source_run_id", request["run_id"]),
                         ("source_kind", "derived")):
            _check(ref.get(key) == val, f"Additional artifact {name} lacks matching {key}")
        source = _reference_path(ref, request_path.parent)
        target = output / "inputs" / (name + source.suffix)
        shutil.copyfile(source, target)
        input_paths[name], references[name] = target, {**ref, "path": str(target)}
    schedule_copy, parameter_copy = output / "observation_schedule.csv", output / "power_parameters.json"
    shutil.copyfile(schedule_path, schedule_copy)
    shutil.copyfile(parameters_path, parameter_copy)
    hashes = {name: file_hash(path) for name, path in input_paths.items()}
    hashes.update({"scheduling_request": file_hash(request_path), "observation_schedule": file_hash(schedule_path),
                   "power_parameters": canonical_hash(parameters), "power_parameters_file": file_hash(parameters_path),
                   "mission": canonical_hash(request["mission"]), "contract": contract_hash()})
    source_results = {name: _source_result(ref, request_path.parent, request, hashes)
                      for name, ref in config.get("source_results", {}).items()}
    return request, inputs, schedule, parameters, references, hashes, source_results


def replay_external(request_path, schedule_path, power_parameters_path, config, output_dir):
    """Replay exact candidate intervals through explicit external CLI adapters.

    ``adcs`` and ``power`` configurations require ``python`` and ``cli`` paths.
    Protocol ``validation_v1`` receives --input verification.json --output DIR.
    ``power_verify`` also supports the existing power model's run.py CLI. No
    supplied path is discovered/imported as a Python module in this process.
    """
    output = Path(output_dir).resolve()
    _inside(output, ROOT)
    _check(output != ROOT, "External replay output must be a new subdirectory")
    _check(not output.exists() or output.is_dir() and not any(output.iterdir()),
           "External replay output must be new or empty")
    output.mkdir(parents=True, exist_ok=True)
    request_path, schedule_path, parameters_path = (Path(p).resolve() for p in
                                                   (request_path, schedule_path, power_parameters_path))
    summary = {"validation_schema_version": SUMMARY_VERSION, "module": "scheduling",
               "run_id": "unavailable", "case_id": config.get("case_id", "external_replay"),
               "status": "blocked", "tool_versions": {"python": platform.python_version()},
               "input_hashes": {}, "criteria": {}, "metrics": {"external_validation_passed": False,
               "candidate_status": "pending_external_validation", "power_feasible": None},
               "artifacts": {}, "limitations": ["Numerical model replay is not flight or image-success validation."],
               "adapter_results": {}}
    started = time.perf_counter()
    try:
        request, inputs, schedule, parameters, refs, hashes, sources = _stage(
            request_path, schedule_path, parameters_path, config, output)
        summary["run_id"], summary["input_hashes"] = request["run_id"], hashes
        summary["source_results"] = sources
        summary["criteria"]["input_lineage"] = True
        previous = config.get("previous_failure")
        feedback = inputs.get("power_assessment")
        failing = bool(feedback and (feedback["feasible"] is False or feedback["requires_replan"]))
        if previous or failing:
            _check(isinstance(previous, dict) and all(previous.get(k) for k in
                   ("schedule_sha256", "energy_budget_sha256", "power_assessment_sha256")),
                   "Prior failure requires previous schedule/budget/assessment digests")
            budget, planned = _refresh_after_failure(request, refs, hashes, parameters, config, output)
            sources["power_budget"], sources["fresh_scheduling"] = budget, planned
            summary["criteria"]["fresh_budget_and_schedule_invocations"] = True
        summary["metrics"]["freshness_required"] = bool(previous or failing)
        summary["metrics"]["fresh_after_failure"] = True if previous or failing else None
        if "power_budget" in sources:
            budget_source = sources["power_budget"]
            _check(budget_source["module"] == "power" and budget_source["operation"] == "budget",
                   "Expected a power.budget source manifest")
            _check(budget_source["parameters_sha256"] == hashes["power_parameters"],
                   "Budget and external verify must use the same power parameters")
            _check(budget_source["artifact_hashes"].get("energy_budget") == hashes["energy_budget"],
                   "Budget source does not identify the actual scheduling budget")
        if "adcs" in sources:
            _check(sources["adcs"]["module"] == "adcs" and sources["adcs"]["operation"] == "analyze",
                   "Expected an adcs.analyze source manifest")
            for name in ("maneuver_estimates", "tracking_capability"):
                _check(sources["adcs"]["artifact_hashes"].get(name) == hashes[name],
                       "ADCS source does not identify the actual " + name)
        verification = {"validation_schema_version": SUMMARY_VERSION,
                        "case_id": summary["case_id"], "run_id": request["run_id"],
                        "invocation_id": uuid4().hex,
                        "mission": request["mission"], "contract_sha256": hashes["contract"],
                        "input_hashes": hashes, "inputs": refs, "source_results": sources,
                        "observation_schedule": {"path": str(output / "observation_schedule.csv"),
                                                 "sha256": hashes["observation_schedule"]},
                        "power_parameters": {"path": str(output / "power_parameters.json"),
                                             "sha256": hashes["power_parameters_file"],
                                             "parameters_sha256": hashes["power_parameters"]}}
        verification_path = output / "verification.json"
        _save(verification_path, verification)
        missing, failed = [], []
        for name in ("adcs", "power_budget"):
            if name not in sources:
                missing.append(name + "_source_manifest")
        for module in ("adcs", "power"):
            adapter = config.get(module, {})
            if adapter.get("enabled") is False:
                missing.append(module)
                summary["adapter_results"][module] = {
                    "status": "not_run",
                    "reason": adapter.get("pending_reason", "Adapter explicitly disabled pending integration")}
                continue
            python = Path(adapter.get("python", "__not_configured__")).resolve()
            cli = Path(adapter.get("cli", "__not_configured__")).resolve()
            if not python.is_file() or not cli.is_file():
                missing.append(module)
                summary["adapter_results"][module] = {"status": "not_run", "reason": "Explicit interpreter/CLI unavailable"}
                continue
            protocol = adapter.get("protocol", "validation_v1")
            _check(protocol in {"validation_v1", "power_verify"}, "Unknown external adapter protocol")
            _check(module == "power" or protocol == "validation_v1", "ADCS analyze is not exact replay")
            module_output = output / module
            if protocol == "power_verify":
                _check("ephemeris" in refs, "power_verify needs an explicit ephemeris artifact")
                power_refs = {name: deepcopy(refs[name]) for name in
                              ("ephemeris", "observation_windows", "maneuver_estimates")}
                power_refs["observation_schedule"] = {"path": str(output / "observation_schedule.csv"),
                    "artifact_type": "observation_schedule", "source_kind": "derived",
                    "sha256": hashes["observation_schedule"], "mission_sha256": hashes["mission"],
                    "contract_sha256": hashes["contract"], "source_run_id": request["run_id"]}
                payload = {"schema_version": request["schema_version"], "run_id": request["run_id"],
                           "module": "power", "operation": "verify", "mission": request["mission"],
                           "parameters": parameters, "inputs": power_refs}
                payload_path = output / "power_verify_request.json"
                _save(payload_path, payload)
                args = ["--mode", "model", "--input", str(payload_path), "--output", str(module_output)]
            else:
                values = {"verification": str(verification_path), "output": str(module_output)}
                templates = adapter.get("args", ["--input", "{verification}", "--output", "{output}"])
                _check(isinstance(templates, list) and all(isinstance(s, str) for s in templates), "args must be an argv list")
                _check(any("{output}" in s for s in templates), "External CLI args must specify the owned output path")
                args = [s.format_map(values) for s in templates]
            process, invocation_started = _invoke(python, cli, args, output, module, adapter.get("timeout_s", 120))
            if process.returncode:
                if protocol == "validation_v1" and process.returncode == 2:
                    summary_path = _inside(module_output / adapter.get("summary_file", "validation_summary.json"), module_output)
                    if summary_path.exists():
                        value, _ = _validation_summary(summary_path, module, request, hashes, schedule,
                                                       summary["case_id"], verification["invocation_id"])
                        _check(value["status"] in {"blocked", "not_run"},
                               "Exit code 2 disagrees with external validation status")
                    missing.append(module)
                    summary["adapter_results"][module] = {
                        "status": "blocked", "reason": "External validator returned unavailable/unassessed exit code 2"}
                    continue
                failed.append(module)
                summary["adapter_results"][module] = {"status": "failed", "reason": "External CLI returned nonzero"}
                continue
            if protocol == "power_verify":
                _fresh_timestamp(module_output / "result.json", invocation_started)
                assessment, artifacts = _power_result(module_output / "result.json", request, hashes, parameters)
                passed = assessment["feasible"] is True and assessment["requires_replan"] is False
                summary["metrics"]["power_feasible"] = assessment["feasible"]
                detail = {"status": "passed" if passed else "failed", "assessment": assessment}
            else:
                summary_path = _inside(module_output / adapter.get("summary_file", "validation_summary.json"), module_output)
                value, artifacts = _validation_summary(summary_path, module, request, hashes, schedule,
                                                       summary["case_id"], verification["invocation_id"])
                passed = value["status"] == "passed"
                detail = {"status": value["status"], "validator_summary": str(summary_path)}
                summary["tool_versions"][module] = value["tool_versions"]
                if module == "power":
                    summary["metrics"]["power_feasible"] = value["metrics"].get("feasible")
            summary["adapter_results"][module] = detail
            summary["artifacts"].update({module + "." + k: v for k, v in artifacts.items()})
            summary["criteria"][module + "_replay"] = passed
            if not passed:
                (missing if detail["status"] in {"blocked", "not_run"} else failed).append(module)
        # Detect tools rewriting the schedule or other staged scientific input.
        for name, reference in refs.items():
            _check(file_hash(reference["path"]) == hashes[name], f"External CLI modified input {name}")
        _check(file_hash(output / "observation_schedule.csv") == hashes["observation_schedule"], "External CLI modified schedule")
        _check(file_hash(output / "power_parameters.json") == hashes["power_parameters_file"], "External CLI modified power parameters")
        if failed:
            summary["status"] = "failed"
            summary["metrics"]["candidate_status"] = "external_validation_failed"
        elif missing:
            summary["limitations"].append("Unavailable validators: " + ", ".join(missing))
        else:
            summary["status"] = "passed"
            summary["metrics"]["external_validation_passed"] = True
            summary["metrics"]["candidate_status"] = "externally_verified_candidate"
    except Exception as error:
        # InterfaceError also lands here. An evidence failure remains reviewable.
        summary["error"] = f"{type(error).__name__}: {error}"
        summary["criteria"]["evidence_integrity"] = False
        if summary["input_hashes"] and not isinstance(error, ReplayUnavailable):
            summary["status"] = "failed"
            summary["metrics"]["candidate_status"] = "external_validation_failed"
    summary["metrics"]["elapsed_s"] = time.perf_counter() - started
    _save(output / "validation_summary.json", summary)
    return summary


def main(argv=None):
    """CLI wrapper; references are hash-checked before any subprocess is run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args(argv)
    specification = load_json(arguments.input)
    base = arguments.input.resolve().parent
    request = _reference_path(specification["scheduling_request"], base)
    schedule = _reference_path(specification["observation_schedule"], base)
    parameters = _reference_path(specification["power_parameters"], base)
    result = replay_external(request, schedule, parameters, specification.get("config", {}), arguments.output)
    print(json.dumps({"status": result["status"], "candidate_status": result["metrics"]["candidate_status"],
                      "summary": str(arguments.output.resolve() / "validation_summary.json")}))
    return 0 if result["status"] == "passed" else 1 if result["status"] == "failed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
