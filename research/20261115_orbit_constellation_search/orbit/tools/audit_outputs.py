"""Read-only audit of all 20 completed study cases and protected starter files.

Checks stored data, independent Draft 2020-12 schemas and real-byte provenance.
Does not propagate orbits, modify artifacts, clip numerical values, or change
the common runtime's science=not_assessed statement.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
from pathlib import Path, PurePosixPath
import sys
import time
import traceback
import zipfile

import numpy as np
from jsonschema import Draft202012Validator, FormatChecker

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.runtime import load_inputs
from _interface.semantics import validate_relations
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json, read_artifact


def require(condition,message):
    if not condition:
        raise AssertionError(message)


def module_path(path):
    path=Path(path)
    resolved=(path if path.is_absolute() else ROOT/path).resolve()
    require(resolved.is_relative_to(ROOT),f"Path outside independent orbit folder: {resolved}")
    return resolved


def validators():
    result={}
    for name in ("request","result","ephemeris.rows","observation_windows.rows"):
        schema=load_json(ROOT/"_interface"/"schemas"/(name+".schema.json"))
        Draft202012Validator.check_schema(schema)
        result[name]=Draft202012Validator(schema,format_checker=FormatChecker())
    return result


def check_schema(value,validator,label):
    error=next(validator.iter_errors(value),None)
    require(error is None,f"Independent JSON Schema validation failed for {label}: {error}")


def actual_sources(snapshot=None):
    paths=[ROOT/"requirements.txt",*sorted((ROOT/"src").glob("*.py")),
           ROOT/"tools"/"run_studies.py",ROOT/"tools"/"generate_cases.py"]
    if snapshot is None:
        return {path.relative_to(ROOT).as_posix():file_hash(path) for path in paths}
    snapshot=module_path(snapshot)
    record=load_json(snapshot.with_name('source_snapshot_manifest.json'))
    require(file_hash(snapshot)==record['source_snapshot_sha256'],'Historical source archive hash mismatch')
    with zipfile.ZipFile(snapshot) as archive:
        names=archive.namelist()
        require(len(names)==len(set(names)),'Duplicate historical source entries')
        require(set(names)=={path.relative_to(ROOT).as_posix() for path in paths},'Historical source file set mismatch')
        hashes={name:hashlib.sha256(archive.read(name)).hexdigest() for name in names}
    require(hashes==record['source_sha256'],'Historical source contents differ from recorded executed source hashes')
    return hashes


def independent_initial_state(satellite):
    # Independent element-to-Cartesian calculation; constants are WGS84.
    mu=3.986004418e14
    a=6378137.+satellite["altitude_m"]
    i,node,arg=np.deg2rad([satellite["inclination_deg"],satellite["raan_deg"],satellite["argument_of_latitude_deg"]])
    rotation=np.array([[np.cos(node),-np.sin(node)*np.cos(i),np.sin(node)*np.sin(i)],
                       [np.sin(node), np.cos(node)*np.cos(i),-np.cos(node)*np.sin(i)],
                       [0.,np.sin(i),np.cos(i)]])
    position=rotation@np.array([a*np.cos(arg),a*np.sin(arg),0.])
    velocity=rotation@np.array([-np.sqrt(mu/a)*np.sin(arg),np.sqrt(mu/a)*np.cos(arg),0.])
    return np.r_[position,velocity]


def audit_case(case,record,study,summary_record,sources,schema_validators):
    directory=study/case
    analysis_path=directory/"analysis.json"
    result_path=directory/"result.json"
    analysis=load_json(analysis_path)
    result=load_json(result_path)
    require(analysis["case"]==case,f"{case}: analysis case mismatch")
    require(analysis["source_sha256"]==sources,f"{case}: source hashes differ from actual current calculation code")
    request_path=module_path(analysis["request_path"])
    request=load_json(request_path)
    check_schema(request,schema_validators["request"],f"{case} request")
    check_schema(result,schema_validators["result"],f"{case} result")
    load_inputs(request,request_path)
    digests={"sha256":file_hash(request_path),"mission_sha256":canonical_hash(request["mission"]),
             "parameters_sha256":canonical_hash(request["parameters"]),"contract_sha256":contract_hash(),
             "run_id":request["run_id"]}
    for field,actual in digests.items():
        require(record[field]==actual,f"{case}: registered request {field} mismatch")
        require(analysis["request_provenance"][field]==actual,f"{case}: analysis {field} mismatch")
        require(summary_record["request_provenance"][field]==actual,f"{case}: summary {field} mismatch")
    for field in ("mission_sha256","parameters_sha256","contract_sha256","run_id"):
        require(result[field]==digests[field],f"{case}: result {field} mismatch")
    require(analysis["mission"]==request["mission"],f"{case}: analysis mission snapshot mismatch")
    require(analysis["parameters"]==request["parameters"]==result["parameters"],f"{case}: parameter snapshot mismatch")
    expected_validation={"interface":"passed","science":"not_assessed"}
    require(result["validation"]==analysis["common_validation"]==summary_record["common_validation"]==expected_validation,
            f"{case}: common validation flag changed")
    require(result["mode"]=="model" and result["implementation_status"]=="implemented",f"{case}: result not model implementation")
    require(result["module"]=="orbit" and result["operation"]=="analyze",f"{case}: incorrect module/operation")
    require(result["schema_version"]==request["schema_version"]=="1.1.0",f"{case}: schema version mismatch")
    require(result["inputs"]==[] and request["inputs"]=={},f"{case}: unexpected orbit file inputs")
    digest=file_hash(result_path)
    require(analysis["common_result_sha256"]==summary_record["common_result_sha256"]==digest,f"{case}: result.json hash changed")
    require(set(result["artifacts"])=={"ephemeris","observation_windows"},f"{case}: incorrect output keys")
    tables={}
    artifact_digests={}
    for kind,artifact in result["artifacts"].items():
        artifact_path=(directory/artifact["path"]).resolve()
        require(artifact_path.is_relative_to(directory.resolve()),f"{case}: artifact path escaped its output directory")
        require(artifact["artifact_type"]==kind and artifact["source_kind"]=="derived",f"{case}: incorrect artifact provenance")
        digest=file_hash(artifact_path)
        require(digest==artifact["sha256"],f"{case}: {kind} actual file SHA256 mismatch")
        artifact_digests[kind]=digest
        rows=read_artifact(artifact_path,kind)
        check_schema(rows,schema_validators[kind+".rows"],f"{case} {kind} row array")
        tables[kind]=rows
    validate_relations(request,tables)

    mission=request["mission"]
    duration=mission["duration_s"]
    ephemeris=defaultdict(list)
    for row in tables["ephemeris"]:
        ephemeris[row["satellite_id"]].append(row)
    require(set(ephemeris)=={s["satellite_id"] for s in mission["satellites"]},f"{case}: ephemeris satellite coverage mismatch")
    initial_errors={}
    for sat in mission["satellites"]:
        rows=ephemeris[sat["satellite_id"]]
        times=[r["time_s"] for r in rows]
        require(times[0]==0 and times[-1]==duration,f"{case}: missing exact mission ephemeris endpoints for {sat['satellite_id']}")
        require(all(b>a for a,b in zip(times,times[1:])),f"{case}: ephemeris times not strictly increasing")
        columns=("x_m","y_m","z_m","vx_m_s","vy_m_s","vz_m_s")
        initial=np.array([rows[0][key] for key in columns])
        reference=independent_initial_state(sat)
        max_error=float(np.max(np.abs(initial-reference)))
        require(max_error<=1e-5,f"{case}: initial Cartesian state differs from declared elements ({max_error})")
        initial_errors[sat["satellite_id"]]=max_error

    grouped=defaultdict(list)
    max_off_excess=-float("inf")
    min_sun_excess=float("inf")
    for row in tables["observation_windows"]:
        require(0<=row["start_s"]<row["end_s"]<=duration,f"{case}: invalid/unclipped window horizon")
        off_excess=row["off_nadir_max_deg"]-mission["constraints"]["off_nadir_max_deg"]
        sun_excess=row["sun_elevation_min_deg"]-mission["constraints"]["min_sun_elevation_deg"]
        require(off_excess<=1e-4,f"{case}: reported off-nadir limit violation {off_excess} deg")
        require(sun_excess>=-1e-4,f"{case}: reported ground Sun-elevation violation {sun_excess} deg")
        require(row["cloud_fraction"]==0.,f"{case}: weather data claimed outside clear-sky assumption")
        grouped[(row["satellite_id"],row["facility_id"])].append((row["start_s"],row["end_s"]))
        max_off_excess=max(max_off_excess,off_excess)
        min_sun_excess=min(min_sun_excess,sun_excess)
    for key,intervals in grouped.items():
        ordered=sorted(intervals)
        require(all(a[1]<=b[0] for a,b in zip(ordered,ordered[1:])),f"{case}: overlapping same-satellite/facility windows {key}")
    return {"case":case,"status":"passed","request_path":str(request_path.relative_to(ROOT)),
            "request_provenance":digests,"common_result_sha256":file_hash(result_path),
            "analysis_sha256":file_hash(analysis_path),"artifacts_sha256":artifact_digests,
            "ephemeris_rows":len(tables["ephemeris"]),"observation_window_rows":len(tables["observation_windows"]),
            "initial_state_max_component_error":initial_errors,
            "max_reported_off_nadir_excess_deg":max_off_excess if grouped else None,
            "min_reported_sun_elevation_excess_deg":min_sun_excess if grouped else None,
            "common_science":"not_assessed"}


def protected_name(relative):
    value=PurePosixPath(relative)
    return (str(value).startswith("_interface/") and "__pycache__" not in value.parts
            or str(value) in {"run.py","examples/request.json","docs/INTERFACE.md","tests/test_interface.py"}
            or str(value).startswith("examples/fixtures/"))


def audit_starter(path):
    path=Path(path).resolve()
    originals={}
    if path.is_file():
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                parts=PurePosixPath(info.filename).parts
                relative=PurePosixPath(*parts[1:]).as_posix() if parts and parts[0]=="orbit" else PurePosixPath(*parts).as_posix()
                if protected_name(relative):
                    originals[relative]=hashlib.sha256(archive.read(info)).hexdigest()
    else:
        require(path.is_dir(),f"Starter not found: {path}")
        for original in path.rglob("*"):
            relative=original.relative_to(path).as_posix()
            if original.is_file() and protected_name(relative):
                originals[relative]=file_hash(original)
    require(len(originals)==34,f"Expected 34 protected v1.1.0 starter files, found {len(originals)}")
    checked={}
    for relative,original_digest in originals.items():
        current=module_path(relative)
        actual=file_hash(current)
        require(actual==original_digest,f"Protected starter file changed: {relative}")
        checked[relative]=actual
    return {"starter_path":str(path),"protected_files_checked":len(checked),"status":"passed","sha256":checked}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study",type=Path,required=True,help="Completed 20-case study root")
    parser.add_argument("--output",type=Path,help="New audit output folder (inside orbit)")
    parser.add_argument("--starter",type=Path,help="Optional original v1.1.0 ZIP or extracted orbit folder")
    parser.add_argument("--source-snapshot",type=Path,help="Explicit historical executed-source ZIP; report labels historical scope, never current code")
    args=parser.parse_args()
    study=module_path(args.study)
    output=module_path(args.output or Path("outputs")/("audit_"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")))
    output.mkdir(parents=True,exist_ok=False)
    started=time.perf_counter()
    report={"status":"failed","schema_version":"1.1.0","study":str(study),"cases":[],
            "created_at_utc":datetime.now(timezone.utc).isoformat(),"jsonschema_version":version("jsonschema"),
            "checks":"Independent Draft202012 request/result/row-array schemas with format checking; unchanged runtime relations; actual byte hashes; endpoints and declared initial elements; nonoverlap/constraint summaries; no numerical repropagation or input mutation."}
    report['source_scope']='historical_snapshot' if args.source_snapshot else 'current_source'
    if args.source_snapshot:
        report['source_snapshot_sha256']=file_hash(module_path(args.source_snapshot))
    exit_code=0
    try:
        require(study.is_dir(),f"Study does not exist: {study}")
        require(not (study/"failure.json").exists(),"Study contains failure.json")
        provenance=load_json(ROOT/"examples"/"model_cases"/"provenance.json")
        convergence=load_json(study/"convergence_requests"/"provenance.json")
        records={**provenance["cases"],**convergence["cases"]}
        require(len(records)==20,f"Expected all 20 registered cases, got {len(records)}")
        summary=load_json(study/"summary.json")
        require(summary["contract_sha256"]==provenance["contract_sha256"]==convergence["contract_sha256"]==contract_hash(),"Contract hash mismatch")
        sources=actual_sources(args.source_snapshot)
        require(summary["source_sha256"]==sources,"Summary source hashes differ from actual calculation code")
        summary_cases={r["case"]:r for r in summary["cases"]}
        require(len(summary["cases"])==len(summary_cases)==20 and set(summary_cases)==set(records),"Study is incomplete or contains duplicate/unregistered cases")
        schema_validators=validators()
        failures=[]
        for case,record in records.items():
            try:
                result=audit_case(case,record,study,summary_cases[case],sources,schema_validators)
                report["cases"].append(result)
                print(f"{case}: independent schemas, hashes, relations and stored geometry checks passed",flush=True)
            except Exception as error:
                failures.append(case)
                report["cases"].append({"case":case,"status":"failed","error":str(error),"traceback":traceback.format_exc()})
                print(f"{case}: FAILED: {error}",flush=True)
        if args.starter:
            report["protected_starter"]=audit_starter(args.starter)
        report["source_sha256"]=sources
        report["summary_sha256"]=file_hash(study/"summary.json")
        report["registered_case_count"]=len(records)
        report["passed_case_count"]=len(records)-len(failures)
        require(not failures,f"Failed cases: {failures}")
        report["status"]="passed"
    except Exception as error:
        exit_code=1
        report["error"]=str(error)
        report["traceback"]=traceback.format_exc()
    report["elapsed_s"]=time.perf_counter()-started
    (output/"audit.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print(json.dumps({"status":report["status"],"audit_path":str(output/"audit.json"),"passed_cases":report.get("passed_case_count"),"elapsed_s":report["elapsed_s"],"error":report.get("error")},ensure_ascii=False,indent=2))
    return exit_code


if __name__=="__main__":
    raise SystemExit(main())
