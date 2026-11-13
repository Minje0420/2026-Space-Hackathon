"""Run generated external cases with the current isolated interpreter."""
import argparse
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from _interface.runtime import write_json
from _interface.validation import file_hash, load_json
from validation.ortools.runner import execute, versions


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite',type=Path,default=Path(__file__).with_name('suite.json'))
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(); suite_path=args.suite.resolve(); output=args.output.resolve()
    if not output.is_relative_to(ROOT) or output.exists(): raise ValueError('Choose a NEW output folder inside scheduling')
    suite=load_json(suite_path); output.mkdir(parents=True)
    rows=[]
    for case in suite['cases']:
        if not case.get('path'):
            row=dict(case_id=case['case_id'],status='not_run',reason=case['reason']); rows.append(row); continue
        path=suite_path.parent/case['path']
        if file_hash(path)!=case['sha256']: raise ValueError('Verification case hash mismatch')
        summary=execute(path,output/case['case_id'])
        row=dict(case_id=case['case_id'],status=summary['status'],**summary['metrics'],
                 summary_path=f"{case['case_id']}/validation_summary.json")
        rows.append(row); print(f"{case['case_id']}: {row['status']} CP-SAT={row['cp_sat_status']} reward={row['cp_sat_objective']} integer_exact={row['integer_exact_objective']}",flush=True)
    all_pass=all(row['status']=='passed' for row in rows)
    status='passed' if all_pass else 'failed' if any(row['status']=='failed' for row in rows) else 'blocked'
    summary=dict(validation_schema_version='1.0',module='scheduling',run_id='external-ortools-suite',case_id='ortools_suite',
        status=status,tool_versions=versions(),input_hashes=dict(suite_sha256=file_hash(suite_path)),
        criteria=[dict(name='all_declared_cases_pass',passed=all_pass)],
        metrics=dict(case_count=len(rows),passed_count=sum(r['status']=='passed' for r in rows),
             independent_violation_count=sum(r.get('independent_violation_count',0) for r in rows),cases=rows),
        artifacts={row['case_id']:dict(path=row['summary_path'],sha256=file_hash(output/row['summary_path'])) for row in rows if 'summary_path' in row},
        limitations=['Optimizer comparison only. Physical attitude/power replay is a separate validation stage.',
            'OPTIMAL applies to the conservative integer problem, not to original Decimal or continuous-time physics.'])
    write_json(output/'validation_summary.json',summary)
    return 0 if all_pass else 1


if __name__=='__main__': raise SystemExit(main())
