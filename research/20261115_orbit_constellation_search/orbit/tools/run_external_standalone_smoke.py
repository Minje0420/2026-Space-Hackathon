"""Run a fresh orbit-only source copy with a separately installed GMAT executable."""
import argparse
from pathlib import Path
import os
import shutil
import subprocess
import sys
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from validation.gmat.io import digest,write_json


def run(source_snapshot,output):
    source_snapshot,output=Path(source_snapshot).resolve(),Path(output).resolve()
    if not source_snapshot.is_relative_to(ROOT) or not output.is_relative_to(ROOT) or output.exists() or output==ROOT:
        raise ValueError('Use an existing snapshot and NEW output inside orbit')
    executable=(ROOT/'validation/gmat/vendor/bin/GmatConsole.exe').resolve()
    output.mkdir(parents=True)
    isolated=output/'orbit'
    shutil.copytree(source_snapshot,isolated)
    shutil.copytree(ROOT/'examples/external_validation',isolated/'examples/external_validation')
    env=os.environ.copy();env.pop('PYTHONPATH',None);env['GMAT_EXECUTABLE']=str(executable)
    target=isolated/'outputs/standalone_650km'
    command=[sys.executable,'-X','utf8',str(isolated/'validate_external.py'),'--input',
             str(isolated/'examples/external_validation/04_changed_650km_v4.json'),'--output',str(target)]
    process=subprocess.run(command,cwd=isolated,env=env,capture_output=True,timeout=900)
    (output/'stdout.log').write_bytes(process.stdout);(output/'stderr.log').write_bytes(process.stderr)
    receipt=dict(validation_schema_version='1.0',module='orbit',run_id='orbit-only-smoke-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'),
                 case_id='standalone-650km-external',status='passed' if process.returncode==0 else 'failed',
                 tool_versions={'python':sys.version,'gmat_executable':str(executable),'gmat_sha256':digest(executable)},
                 input_hashes={'source_snapshot_validation_cli':digest(source_snapshot/'validate_external.py')},criteria={'child_summary':'orbit/outputs/standalone_650km/validation_summary.json'},
                 metrics={'command':command,'cwd':str(isolated),'exit_code':process.returncode,'copied_sibling_modules':[],
                          'pythonpath_removed':True},artifacts=[],limitations=[
                     'Fresh orbit source/input copy only; existing pinned Python dependencies and external official GMAT installation reused.',
                     'No other four domain folders, root SDK/contracts/config or frozen output dependencies are copied/imported.'
                 ])
    paths=[output/'stdout.log',output/'stderr.log',target/'validation_summary.json']
    receipt['artifacts']=[dict(path=p.relative_to(output).as_posix(),sha256=digest(p)) for p in paths if p.is_file()]
    write_json(output/'validation_summary.json',receipt)
    print(receipt['status'])
    return process.returncode


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--source-snapshot',required=True);p.add_argument('--output',required=True)
    args=p.parse_args();raise SystemExit(run(args.source_snapshot,args.output))
