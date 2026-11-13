"""Bounded read-only PALM runtime/data probes; no global installation or fake run."""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from urllib.request import Request,urlopen

ROOT=Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0,str(ROOT))
from _interface.runtime import write_json
from _interface.validation import file_hash

SOURCES=[
    {"url":"https://docs.palm-model.org/25.04/Get_Started/","role":"official installation requirements, not simulation output"},
    {"url":"https://gitlab.palm-model.org/releases/palm_model_system/-/archive/v25.04/palm_model_system-v25.04.tar.gz","role":"official versioned source archive; not simulation output"},
    {"url":"https://doi.org/10.57707/fmi-b2share.aa26887f3a584d0e965e42fd73e7707f","role":"published PALM6.0 wind/dispersion dataset candidate, via Etsin/FMI"},
    {"url":"https://etsin.fairdata.fi/dataset/ddd814f6-6196-4d68-a52d-5ecd01d039de/data","role":"external dispersion dataset files metadata"},
]
RESEARCH=[
    dict(url="https://docs.palm-model.org/25.04/Get_Started/",finding="Linux, bash, Fortran/C++ compilers, MPI3 and matching NetCDF required; installation and example_cbl commands documented."),
    dict(url="https://docs.palm-model.org/25.04/Reference/LES_Model/Output_quantities/",finding="Native passive scalar s uses kg m-3 OR ppm; chemistry kc_X units also vary; scalar transport may have numerical nonconservation."),
    dict(url="https://gitlab.palm-model.org/releases/palm_model_system/-/tags",finding="Requested v25.04 release is tagged cf4162a9 (May26 2025); newer versions are not silently substituted."),
    dict(url="https://gmd.copernicus.org/articles/13/1335/2020/",finding="Maronga2020: PALM6.0 core, passive scalar and turbulence model background; not CH4 detection validation."),
    dict(url="https://gmd.copernicus.org/articles/14/3317/2021/",finding="Gronemeier2021 evaluates PALM6.0 r3921 neutral urban winds/turbulence versus wind tunnel, not methane sensor detection; input/measurement DOI10.25835/0015082 and source DOI10.25835/0046914."),
    dict(url="https://etsin.fairdata.fi/dataset/ddd814f6-6196-4d68-a52d-5ecd01d039de/data",finding="FMI catalog identifies external simulated wind/point-source passive scalar dispersion with PALM6.0; candidate is not yet acquired or validated."),
]


def _decode(data):
    if not data:
        return ""
    if data.count(b"\0")>len(data)//6:
        return data.decode("utf-16-le",errors="replace")
    return data.decode("utf-8",errors="replace")


def preflight():
    commands={name:shutil.which(name) for name in ("palmrun","palmbuild","palmtest","gfortran","g++","cmake","make","mpif90","mpifort","mpirun","nf-config","wsl","docker")}
    result=dict(platform=platform.platform(),python=sys.executable,commands=commands,
                optional_modules={m:importlib.util.find_spec(m) is not None for m in ("xarray","numpy","scipy","netCDF4","h5netcdf")},
                actual_palm_run_attempted=False,actual_palm_run_completed=False)
    if commands["wsl"]:
        try:
            p=subprocess.run([commands["wsl"],"--list","--quiet"],capture_output=True,timeout=10)
            result["wsl_probe"]=dict(command=["wsl","--list","--quiet"],exit_code=p.returncode,stdout=_decode(p.stdout),stderr=_decode(p.stderr))
        except (OSError,subprocess.TimeoutExpired) as exc:
            result["wsl_probe"]=dict(error=f"{type(exc).__name__}: {exc}")
    missing=[name for name in ("palmrun","gfortran","mpirun","nf-config") if not commands[name]]
    result["runtime_ready"]=platform.system()=="Linux" and not missing
    result["blocking_reasons"]=["PALM is not installed/configured in this environment"] if missing else []
    if platform.system()!="Linux":
        result["blocking_reasons"].append("Host is not Linux; WSL enumeration does not provide an accessible Linux runtime")
    result["missing_commands"]=missing
    return result


def execute_small(case,request_dir,output_dir):
    """Run an explicitly supplied local PALM job, never a shell or installation.

    execution.command is a list beginning with the resolved palmrun executable.
    execution.cwd, config_file {path,sha256}, and expected_outputs [{path}] must
    name methane-contained paths. Outputs must be absent before execution, then
    exist as actual NetCDF bytes after exit 0. Success asserts only execution and
    output integrity; scientific/source setup remains in the adapter manifest.
    """
    output_dir=Path(output_dir).resolve()
    if not output_dir.is_relative_to(ROOT) or output_dir==ROOT:
        raise ValueError("Direct PALM execution logs must remain inside methane")
    output_dir.mkdir(parents=True,exist_ok=True)
    if (output_dir/"direct_execution.json").exists():
        raise ValueError("Choose a new PALM execution output folder")
    report=dict(status="blocked",actual_run_attempted=False,actual_run_completed=False,
                checked_at_utc=datetime.now(timezone.utc).isoformat(),output_files=[])
    specification=case.get("execution",{})
    executable=shutil.which("palmrun")
    if platform.system()!="Linux" or not executable:
        report["reason"]="No accessible Linux PALM palmrun runtime; execution was not attempted."
    elif not specification:
        report["reason"]="No explicit small PALM job command/configuration was supplied."
    else:
        try:
            command=specification.get("command")
            if (not isinstance(command,list) or not command or not all(isinstance(s,str) for s in command)
                    or Path(shutil.which(command[0]) or command[0]).resolve()!=Path(executable).resolve()):
                raise ValueError("execution.command must be a list starting with the installed palmrun executable")
            cwd=(Path(request_dir)/specification["cwd"]).resolve()
            config=(cwd/specification["config_file"]["path"]).resolve()
            if not cwd.is_relative_to(ROOT) or not config.is_relative_to(ROOT):
                raise ValueError("Execution working directory and configuration must remain inside methane")
            if not config.is_file() or file_hash(config)!=specification["config_file"].get("sha256"):
                raise ValueError("Explicit PALM configuration hash mismatch")
            expected=[]
            for reference in specification.get("expected_outputs",[]):
                path=(cwd/reference["path"]).resolve()
                if not path.is_relative_to(ROOT) or path.exists():
                    raise ValueError("Expected native outputs must be new methane-contained paths")
                expected.append((path,reference.get("sha256")))
            if not expected:
                raise ValueError("Declare expected native PALM NetCDF output files")
            timeout=specification.get("timeout_s",60)
            if not isinstance(timeout,(int,float)) or not 1<=timeout<=60:
                raise ValueError("Small PALM execution timeout must be 1..60 seconds")
            report.update(command=command,cwd=str(cwd),config_file=dict(path=str(config),sha256=file_hash(config)),
                          palmrun_executable=dict(path=str(Path(executable).resolve()),sha256=file_hash(executable)),
                          timeout_s=timeout,actual_run_attempted=True,status="failed")
            try:
                completed=subprocess.run(command,cwd=cwd,capture_output=True,timeout=timeout,shell=False)
                report["exit_code"]=completed.returncode
                (output_dir/"stdout.log").write_text(_decode(completed.stdout),encoding="utf-8")
                (output_dir/"stderr.log").write_text(_decode(completed.stderr),encoding="utf-8")
                if completed.returncode:
                    raise ValueError("palmrun exited unsuccessfully; see stdout/stderr logs")
            except subprocess.TimeoutExpired as exc:
                (output_dir/"stdout.log").write_text(_decode(exc.stdout),encoding="utf-8")
                (output_dir/"stderr.log").write_text(_decode(exc.stderr),encoding="utf-8")
                raise ValueError("Small PALM job timed out; partial output is not validated") from exc
            for path,expected_hash in expected:
                if not path.is_file():
                    raise ValueError(f"PALM did not create expected native output {path.name}")
                with path.open("rb") as f:
                    signature=f.read(8)
                if not (signature.startswith(b"CDF") or signature==b"\x89HDF\r\n\x1a\n"):
                    raise ValueError("Expected output is not a native NetCDF container")
                digest=file_hash(path)
                if expected_hash and digest!=expected_hash:
                    raise ValueError("Expected native output hash mismatch")
                report["output_files"].append(dict(path=str(path),sha256=digest,bytes=path.stat().st_size))
            report.update(status="ready",actual_run_completed=True,reason="palmrun exited0 and created new native NetCDF outputs; setup/science checks remain separate.")
        except (ValueError,KeyError,OSError) as exc:
            report.update(status="failed",reason=f"{type(exc).__name__}: {exc}")
    write_json(output_dir/"direct_execution.json",report)
    return report


def _probe(url,folder,index,max_bytes=2*1024*1024):
    result=dict(url=url,method="GET",timeout_s=8,max_bytes=max_bytes)
    try:
        request=Request(url,headers={"User-Agent":"MethaneIndependentValidation/1.1","Range":f"bytes=0-{max_bytes-1}"})
        with urlopen(request,timeout=8) as response:
            blob=response.read(max_bytes+1)
            content_range=response.headers.get("Content-Range")
            match=re.fullmatch(r"bytes\s+(\d+)-(\d+)/(\d+|\*)",content_range or "",flags=re.IGNORECASE)
            range_start=range_end=range_total=None
            if match:
                range_start,range_end=int(match[1]),int(match[2])
                range_total=None if match[3]=="*" else int(match[3])
            partial=response.status==206 or content_range is not None
            complete_range=(range_start==0 and range_total is not None and range_end==range_total-1
                            and len(blob)==range_total)
            content_length=response.headers.get("Content-Length")
            declared_length=int(content_length) if content_length and content_length.isdigit() else None
            truncated=(len(blob)>max_bytes or (partial and not complete_range)
                       or (declared_length is not None and len(blob)!=declared_length))
            result.update(http_status=response.status,final_url=response.url,content_type=response.headers.get("Content-Type"),
                content_length=response.headers.get("Content-Length"),content_range=content_range,
                range_start=range_start,range_end=range_end,range_total_bytes=range_total,
                partial_http_response=partial,bytes_read=len(blob),truncated=truncated,
                downloaded_body_complete=not truncated)
        if len(blob)<=max_bytes:
            suffix=".json" if "json" in (result["content_type"] or "") else ".bin"
            if truncated:
                suffix=".partial"+suffix
            path=folder/f"source_probe_{index:02d}{suffix}"
            path.write_bytes(blob)
            result.update(saved_path=path.name,sha256=hashlib.sha256(blob).hexdigest(),
                hash_scope="downloaded_partial_bytes" if truncated else "complete_response_body",
                artifact_kind="partial_http_response" if truncated else "downloaded_response_body")
        result["status"]="metadata_or_source_reachable"
    except Exception as exc:
        result.update(status="unavailable",error=f"{type(exc).__name__}: {exc}")
    return result


def probe(output_dir,network=True):
    """Record actual command/HTTPS attempts. Metadata is never marked raw-data success."""
    output_dir=Path(output_dir).resolve()
    if not output_dir.is_relative_to(ROOT) or output_dir==ROOT:
        raise ValueError("PALM probe output must remain inside methane")
    output_dir.mkdir(parents=True,exist_ok=True)
    if (output_dir/"acquisition_attempts.json").exists():
        raise ValueError("Choose a fresh PALM probe output")
    runtime=preflight()
    attempts=[]
    if network:
        for i,source in enumerate(SOURCES):
            attempts.append({**source,**_probe(source["url"],output_dir,i)})
    result=dict(status="blocked",checked_at_utc=datetime.now(timezone.utc).isoformat(),runtime=runtime,
        access_attempts=attempts,research_sources=RESEARCH,external_data_acquired=False,
        actual_palm_execution_validated=False,
        reason="No verified native dispersion output with emission/configuration provenance available; runtime details are recorded separately.",
        next_step="Provide a versioned PALM NetCDF scalar output, matching namelist/config, source hashes and external simulation provenance; see adapter case contract.")
    write_json(output_dir/"acquisition_attempts.json",result)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--no-network",action="store_true")
    args=parser.parse_args()
    report=probe(args.output,not args.no_network)
    print(json.dumps(dict(status=report["status"],blocking_reasons=report["runtime"]["blocking_reasons"],
                         access_attempt_count=len(report["access_attempts"])),ensure_ascii=False))
