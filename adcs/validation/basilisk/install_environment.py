"""Install official bsk in a new dedicated ADCS environment and record evidence.

Online: python validation/basilisk/install_environment.py
Offline: add --wheelhouse <official Windows wheel and all dependency wheels>
Existing discipline environments and managed network settings are preserved.
"""
import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = "2.12.2"
WHEEL_NAME = "bsk-2.12.2-cp39-abi3-win_amd64.whl"
WHEEL_SHA256 = "db43095b1bf3fdc484289eeca8fa2798cefae54b2200ae2aa5539c3d941027a4"
MARKER = ".adcs-basilisk-environment.json"
OWNER = "adcs-basilisk-installer"
OFFICIAL_INSTALL = "https://avslab.github.io/basilisk/Install.html"
OFFICIAL_METADATA = "https://pypi.org/pypi/bsk/2.12.2/json"


def truthy(value):
    return str(value).strip().lower() not in {"", "0", "false", "no", "off", "none"}


def network_policy(environment):
    """Observe managed restrictions; never remove or override them."""
    blockers = []
    if truthy(environment.get("CODEX_SANDBOX_NETWORK_DISABLED", "")):
        blockers.append("CODEX_SANDBOX_NETWORK_DISABLED prevents online installation")
    if truthy(environment.get("PIP_NO_INDEX", "")):
        blockers.append("PIP_NO_INDEX prevents package-index access")
    return {
        "online_blocked": bool(blockers),
        "blockers": blockers,
        "proxy_variable_names_present": [key for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY") if environment.get(key)],
        "policy_overridden": False,
    }


def target_environment(path):
    path = path.resolve()
    if not path.is_relative_to(ROOT) or path == ROOT:
        raise ValueError("Environment must be a dedicated subdirectory inside ADCS")
    if any(path.is_relative_to((ROOT / name).resolve()) for name in (".venv", ".venv-basilisk")):
        raise ValueError("Existing .venv and .venv-basilisk are protected; select a new directory")
    if path.is_relative_to((ROOT / "_interface").resolve()):
        raise ValueError("ADCS _interface is read-only")
    return path


def run(command, environment):
    result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True,
                            text=True, encoding="utf8", errors="replace")
    return {"command": command, "exit_code": result.returncode,
            "stdout": result.stdout, "stderr": result.stderr}


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def check_wheelhouse(path):
    """Pin the official Windows bsk wheel by published SHA256, not just its name."""
    path = path.resolve()
    if not path.is_dir():
        raise ValueError("Wheelhouse directory does not exist")
    wheel = path / WHEEL_NAME
    if not wheel.is_file():
        raise ValueError(f"Wheelhouse lacks the official wheel {WHEEL_NAME}")
    digest = sha256(wheel)
    if digest != WHEEL_SHA256:
        raise ValueError("Official bsk wheel SHA256 does not match PyPI release metadata")
    with zipfile.ZipFile(wheel) as archive:
        metadata_paths = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        if len(metadata_paths) != 1:
            raise ValueError("Expected exactly one distribution METADATA entry")
        metadata = archive.read(metadata_paths[0]).decode("utf8").splitlines()
        if "Name: bsk" not in metadata or f"Version: {VERSION}" not in metadata:
            raise ValueError("Wheel metadata is not the pinned official bsk release")
    return {"path": str(path), "official_bsk_wheel": str(wheel), "official_bsk_sha256": digest,
            "files": [{"name": item.name, "sha256": sha256(item)} for item in sorted(path.glob("*.whl"))]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--environment", type=Path, default=ROOT / ".venv-basilisk-external")
    parser.add_argument("--resume-existing", action="store_true",
                        help="Resume only an environment previously created by this installer")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    now = datetime.now(timezone.utc)
    report = (args.report or ROOT / f"validation/basilisk/installation_report_{now:%Y%m%dT%H%M%S%fZ}.json").resolve()
    if not report.is_relative_to(ROOT) or report.is_relative_to((ROOT / "_interface").resolve()):
        raise ValueError("Report must stay inside ADCS outside _interface")
    if any(report.is_relative_to((ROOT / name).resolve()) for name in (".venv", ".venv-basilisk")):
        raise ValueError("Do not write a report into an existing discipline environment")
    if report.exists():
        raise FileExistsError("Choose a new report path")
    environment = os.environ.copy()
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    result = {
        "attempt_utc": now.isoformat(), "status": "blocked", "distribution": f"bsk=={VERSION}",
        "import_namespace": "Basilisk", "official_install": OFFICIAL_INSTALL,
        "official_release_metadata": OFFICIAL_METADATA, "host_python": sys.executable,
        "host_python_version": platform.python_version(), "host_platform": platform.platform(),
        "network_policy": network_policy(environment), "install_attempted": False,
        "external_dynamics_executed": False, "protected_existing_environments_modified": False,
        "global_python_modified": False, "blockers": [],
    }
    try:
        envdir = target_environment(args.environment)
        result["environment"] = str(envdir)
        python = envdir / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        if not (3, 9) <= sys.version_info[:2] < (3, 15):
            raise ValueError("Official bsk 2.12.2 requires Python >=3.9,<3.15")
        if sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"}:
            raise ValueError("This pinned installer targets Windows x86_64 only")
        if envdir.exists():
            marker = envdir / MARKER
            if not args.resume_existing or not marker.is_file() or json.loads(marker.read_text(encoding="utf8")).get("owner") != OWNER:
                raise FileExistsError("Environment already exists; use a new directory, or explicitly resume an installer-owned environment")
        else:
            result["create_environment"] = run([sys.executable, "-B", "-m", "venv", "--without-pip", str(envdir)], environment)
            if result["create_environment"]["exit_code"] != 0:
                raise RuntimeError("Creating the isolated environment failed; see create_environment")
            (envdir / MARKER).write_text(json.dumps({"owner": OWNER, "created_utc": now.isoformat()}, indent=2) + "\n", encoding="utf8")
        wheelhouse = check_wheelhouse(args.wheelhouse) if args.wheelhouse else None
        if wheelhouse:
            result["wheelhouse"] = wheelhouse
        if result["network_policy"]["online_blocked"] and wheelhouse is None:
            result["blockers"].extend(result["network_policy"]["blockers"])
            result["blockers"].append("No verified local official bsk wheelhouse was supplied")
        else:
            temporary = ROOT / ".tmp/basilisk_install"
            temporary.mkdir(parents=True, exist_ok=True)
            environment.update(TEMP=str(temporary), TMP=str(temporary))
            command = [sys.executable, "-m", "pip", "--python", str(python), "install", "--only-binary=:all:",
                       "--disable-pip-version-check", "--no-cache-dir", "--retries", "0", "--timeout", "15",
                       "-r", str(ROOT / "validation/basilisk/requirements.txt")]
            command.extend(["--no-index", "--find-links", wheelhouse["path"]] if wheelhouse else ["--index-url", "https://pypi.org/simple"])
            result["install_attempted"] = True
            result["install"] = run(command, environment)
        probe = ('import json,sys,Basilisk; from importlib.metadata import version; '
                 'from Basilisk.simulation import spacecraft,reactionWheelStateEffector; '
                 'print(json.dumps(dict(python=sys.executable,version=version("bsk"),'
                 'namespace=Basilisk.__file__,spacecraft=spacecraft.__file__,'
                 'reactionWheelStateEffector=reactionWheelStateEffector.__file__)))')
        result["probe"] = run([str(python), "-B", "-c", probe], environment)
        if result["probe"]["exit_code"] == 0:
            runtime = json.loads(result["probe"]["stdout"])
            if runtime["version"] != VERSION or not all(Path(runtime[key]).resolve().is_relative_to(envdir) for key in ("namespace", "spacecraft", "reactionWheelStateEffector")):
                raise RuntimeError("Runtime version or module paths do not match the isolated official package")
            result["runtime"] = runtime
            result["status"] = "installed"
        else:
            result["blockers"].append("Actual Basilisk spacecraft/reactionWheelStateEffector import failed")
    except Exception as error:
        result["blockers"].append(f"{type(error).__name__}: {error}")
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps({"status": result["status"], "report": str(report)}, ensure_ascii=False))
    return 0 if result["status"] == "installed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
