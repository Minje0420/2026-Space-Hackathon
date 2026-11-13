"""External validation entry point; production run.py and outputs are untouched."""
import argparse
import json
import sys

from validation.ortools.runner import execute


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    try:
        summary=execute(args.input,args.output)
    except Exception as exc:
        print(json.dumps(dict(error=type(exc).__name__,message=str(exc)),ensure_ascii=False),file=sys.stderr)
        return 2
    print(json.dumps(dict(status=summary['status'],case_id=summary['case_id'],
        cp_sat_status=summary['metrics']['cp_sat_status'],summary='validation_summary.json'),ensure_ascii=False))
    return 0 if summary['status']=='passed' else 1 if summary['status']=='failed' else 2


if __name__=='__main__':
    raise SystemExit(main())
