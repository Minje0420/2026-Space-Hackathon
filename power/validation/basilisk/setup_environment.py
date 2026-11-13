"""Install the official wheel in power/.venv-basilisk and retain original logs.

No global installs, proxy changes, shared environments or approval escalation.
The default respects PIP_NO_INDEX; --download checks official PyPI over the
environment's ordinary network path before an offline wheel installation.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import traceback
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
VERSION = "2.12.2"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--wheel-dir", type=Path, default=ROOT / "validation/basilisk/vendor")
    args = parser.parse_args()
    out = args.output.resolve()
    if not out.is_relative_to(ROOT) or out.exists():
        parser.error("Choose a new output directory inside power")
    out.mkdir(parents=True)
    local_python = ROOT / ".venv-basilisk" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = dict(os.environ)
    temp = ROOT / ".cache/basilisk/tmp"
    temp.mkdir(parents=True, exist_ok=True)
    env.update(TMP=str(temp), TEMP=str(temp), TMPDIR=str(temp), PYTHONDONTWRITEBYTECODE="1",
               PIP_CACHE_DIR=str(ROOT / ".cache/basilisk/pip"))
    commands = []

    def command(tag, argv):
        try:
            result = subprocess.run(argv, text=True, encoding="utf-8", errors="replace",
                                    capture_output=True, env=env, timeout=55)
            code, stdout, stderr = result.returncode, result.stdout, result.stderr
        except Exception:
            code, stdout, stderr = -1, "", traceback.format_exc()
        (out / (tag + ".stdout.txt")).write_text(stdout, encoding="utf-8")
        (out / (tag + ".stderr.txt")).write_text(stderr, encoding="utf-8")
        commands.append(dict(tag=tag, command=list(map(str, argv)), returncode=code,
                             stdout=tag+".stdout.txt", stderr=tag+".stderr.txt"))
        return code

    if not local_python.exists():
        command("create_environment", [sys.executable, "-m", "venv", "--without-pip", str(ROOT / ".venv-basilisk")])
    downloads = []
    if args.download:
        try:
            metadata = urllib.request.urlopen(f"https://pypi.org/pypi/bsk/{VERSION}/json", timeout=20).read()
            (out / "pypi_metadata.json").write_bytes(metadata)
            data = json.loads(metadata)
            suffix = "win_amd64.whl" if os.name == "nt" else "manylinux_2_28_x86_64.whl"
            candidates = [x for x in data["urls"] if x["filename"].endswith(suffix)]
            if not candidates:
                raise RuntimeError("No fixed-version wheel matching this bootstrap platform")
            wheel = candidates[0]
            target = args.wheel_dir.resolve() / wheel["filename"]
            if not target.is_relative_to(ROOT):
                raise ValueError("Downloads must stay inside power")
            target.parent.mkdir(parents=True, exist_ok=True)
            with urllib.request.urlopen(wheel["url"], timeout=25) as response:
                target.write_bytes(response.read())
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            if digest != wheel["digests"]["sha256"]:
                raise ValueError("Official wheel SHA256 mismatch")
            downloads.append(dict(path=str(target), sha256=digest, url=wheel["url"]))
            (out / "download.log").write_text("Official wheel downloaded and hash checked.\n", encoding="utf-8")
        except Exception:
            (out / "download.log").write_text(traceback.format_exc(), encoding="utf-8")
    command("install", [sys.executable, "-m", "pip", "--python", str(local_python), "install",
                        "--no-index", "--find-links", str(args.wheel_dir.resolve()), "-r",
                        str(ROOT / "validation/basilisk/requirements.txt")])
    probe = command("probe", [str(local_python), "-B", "-c",
        "import Basilisk; from Basilisk.simulation import eclipse,simpleSolarPanel,simplePowerSink,simpleBattery; "
        "print(Basilisk.__version__); print(Basilisk.__file__)"])
    command("freeze", [sys.executable, "-m", "pip", "--python", str(local_python), "freeze", "--all"])
    report = dict(status="passed" if probe == 0 else "blocked", scope="installation and imports only; not runtime validation",
                  python=sys.version, platform=platform.platform(), environment=str(local_python),
                  requested_basilisk_version=VERSION, commands=commands, downloads=downloads,
                  pip_no_index=os.environ.get("PIP_NO_INDEX"), global_environment_modified=False)
    (out / "installation_summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if probe == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
