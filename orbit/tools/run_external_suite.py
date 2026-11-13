"""Execute the fixed GMAT cases in scientific dependency order, retaining every exit code."""
import argparse
from datetime import datetime,timezone
from pathlib import Path
import subprocess
import sys
import json

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from validation.gmat.io import digest,write_json

CASES=['01_two_body','02_j2_frozen_cip','03_original_500km','04_changed_650km_v4']


def run(output):
    output=Path(output).resolve()
    if not output.is_relative_to(ROOT) or output==ROOT or output.exists():
        raise ValueError('Choose a NEW suite directory inside orbit')
    output.mkdir(parents=True)
    rows=[]
    for name in CASES:
        case=ROOT/'examples'/'external_validation'/(name+'.json')
        target=output/name
        command=[sys.executable,'-X','utf8',str(ROOT/'validate_external.py'),'--input',str(case),'--output',str(target)]
        print('Running '+name,flush=True)
        result=subprocess.run(command,cwd=ROOT,capture_output=True,timeout=900)
        (output/(name+'.stdout.log')).write_bytes(result.stdout)
        (output/(name+'.stderr.log')).write_bytes(result.stderr)
        path=target/'validation_summary.json'
        summary=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'status':'failed','error':'No summary produced'}
        rows.append(dict(case_id=name,status=summary['status'],command=command,exit_code=result.returncode,
                         summary_path=path.relative_to(output).as_posix(),summary_sha256=digest(path) if path.exists() else None,
                         metrics=summary.get('metrics',{})))
        print(name+': '+summary['status'],flush=True)
        write_json(output/'suite_progress.json',rows)
    artifacts=[dict(path=p.relative_to(output).as_posix(),sha256=digest(p)) for p in sorted(output.rglob('*')) if p.is_file()]
    passed=all(x['status']=='passed' and x['exit_code']==0 for x in rows)
    summary=dict(validation_schema_version='1.0',module='orbit',run_id='gmat-external-suite-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'),
                 case_id='2body-j2-500km-650km',status='passed' if passed else 'failed',tool_versions={'python':sys.version},
                 input_hashes={p.name:digest(p) for p in (ROOT/'examples/external_validation').glob('*.json')},
                 criteria={'path':'01_two_body/criteria.json','sha256':digest(ROOT/'validation/gmat/criteria.json')},
                 metrics={'cases':rows},artifacts=artifacts,limitations=[
                     'External propagation and shared geometry only; independent observation geometry not run.',
                     'One-day synthetic design cases; no absolute orbit accuracy, ADCS, imaging or methane-detection certification.'
                 ])
    write_json(output/'validation_summary.json',summary)
    return 0 if passed else 1


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True)
    raise SystemExit(run(p.parse_args().output))
