"""Isolated GMAT subprocess; no Python import of GMAT or other project fields."""
import os
from pathlib import Path
import subprocess
import time
from .io import digest, write_json


class ExternalUnavailable(RuntimeError):
    pass


class ExternalFailed(RuntimeError):
    pass


def discover_executable(config, input_path):
    configured = config.get('executable') or os.environ.get('GMAT_EXECUTABLE')
    if configured:
        path = (Path(input_path).resolve().parent / configured).resolve()
        if not path.is_file():
            raise ExternalUnavailable('Configured GMAT executable missing: '+str(path))
        return path
    vendor=Path(__file__).resolve().parent/'vendor'
    matches=sorted([*vendor.rglob('GmatConsole.exe'), *vendor.rglob('GmatConsole')])
    if len(matches)!=1:
        raise ExternalUnavailable('Install official GMAT or set GMAT_EXECUTABLE; expected exactly one GmatConsole under validation/gmat/vendor')
    return matches[0].resolve()


def run_gmat(executable, script, output_dir, timeout_s=300):
    executable,script,output_dir=map(lambda p:Path(p).resolve(),(executable,script,output_dir))
    output_dir.mkdir(parents=True,exist_ok=True)
    startup=executable.parent/'gmat_startup_file.txt'
    if not startup.is_file():
        raise ExternalUnavailable('GMAT startup file missing beside executable: '+str(startup))
    command=[str(executable),'--startup_file',str(startup),'--logfile',str(output_dir/'gmat.log'),'--run',str(script)]
    record=dict(command=command,cwd=str(executable.parent),executable_sha256=digest(executable),
                startup_sha256=digest(startup),exit_code=None,timeout_s=timeout_s)
    start=time.monotonic()
    try:
        process=subprocess.run(command,cwd=executable.parent,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                               timeout=timeout_s,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        record['exit_code']=process.returncode
        stdout,stderr=process.stdout,process.stderr
    except subprocess.TimeoutExpired as exc:
        stdout,stderr=exc.stdout or b'',exc.stderr or b''
        record['timed_out']=True
    except OSError as exc:
        record['launch_error']=str(exc)
        stdout,stderr=b'',str(exc).encode('utf-8')
    record['elapsed_s']=time.monotonic()-start
    (output_dir/'stdout.log').write_bytes(stdout)
    (output_dir/'stderr.log').write_bytes(stderr)
    write_json(output_dir/'execution.json',record)
    if record.get('launch_error'):
        raise ExternalUnavailable(record['launch_error'])
    if record['exit_code']!=0:
        raise ExternalFailed('GMAT failed/timed out; see execution.json and raw logs')
    # Console may return zero even after a script interpreter failure.
    text=stdout.decode('utf-8',errors='replace')+'\n'+stderr.decode('utf-8',errors='replace')
    if any(marker in text.lower() for marker in ['error interpreting','failed to run','mission run failed','*** error','exception:']):
        raise ExternalFailed('GMAT reported script/runtime error despite exit code zero; inspect stdout.log')
    return record


def version_probe(executable, output_dir):
    executable,output_dir=Path(executable),Path(output_dir)
    try:
        result=subprocess.run([str(executable),'--version'],cwd=executable.parent,capture_output=True,
                              timeout=30,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except OSError as exc:
        raise ExternalUnavailable('Cannot launch GMAT --version: '+str(exc)) from exc
    except subprocess.TimeoutExpired as exc:
        raise ExternalFailed('GMAT --version timed out') from exc
    (output_dir/'gmat_version.log').write_bytes(result.stdout+result.stderr)
    if result.returncode:
        raise ExternalFailed('GMAT --version failed')
    return dict(executable=str(executable),sha256=digest(executable),
                reported_version=result.stdout.decode('utf-8',errors='replace'),version_exit_code=result.returncode)
