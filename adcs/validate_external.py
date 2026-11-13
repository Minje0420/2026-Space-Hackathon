"""Run the separate Basilisk validation; never changes contract result.json."""
import argparse,json,sys,subprocess,importlib.util,hashlib,platform
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    root=Path(__file__).resolve().parent
    # Use the separate environment when its official distribution is installed.
    for environment in ('.venv-basilisk-external','.venv-basilisk'):
        envpython=root/environment/('Scripts/python.exe' if sys.platform=='win32' else 'bin/python')
        if envpython.exists() and Path(sys.executable).resolve()!=envpython.resolve():
            probe=subprocess.run([str(envpython),'-B','-c','import Basilisk; from Basilisk.simulation import spacecraft,reactionWheelStateEffector'],capture_output=True)
            if probe.returncode==0:
                return subprocess.run([str(envpython),'-B',str(Path(__file__).resolve()),*sys.argv[1:]]).returncode
    existed=args.output.exists()
    try:
        from validation.basilisk.runner import execute
        result=execute(args.input,args.output)
    except Exception as exc:
        status='blocked' if isinstance(exc,ImportError) else 'failed'
        failure={'validation_schema_version':'1.0','module':'adcs','run_id':'unreadable','case_id':'unreadable',
            'status':status,'external_runtime_executed':False,'tool_versions':{'python':platform.python_version(),'interpreter':sys.executable},
            'input_hashes':{},'criteria':{},'metrics':{},'artifacts':{},
            'limitations':[f'{type(exc).__name__}: {exc}']}
        try:
            data=json.loads(args.input.read_text(encoding='utf8'))
            failure.update(run_id=data.get('run_id','unreadable'),case_id=data.get('case_id','unreadable'))
            failure['input_hashes']['validation_request']=hashlib.sha256(args.input.read_bytes()).hexdigest()
        except Exception:
            pass
        output=args.output.resolve()
        if not existed and output.is_relative_to(root) and not output.is_relative_to(root/'_interface'):
            output.mkdir(parents=True,exist_ok=True)
            (output/'validation_summary.json').write_text(json.dumps(failure,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
        print(json.dumps(failure),file=sys.stderr)
        return 2 if status=='blocked' else 1
    print(json.dumps({'status':result['status'],'external_runtime_executed':result['external_runtime_executed'],
                      'summary':str(args.output.resolve()/'validation_summary.json')}))
    return 0 if result['status']=='passed' else (2 if result['status']=='blocked' else 1)


if __name__=='__main__':
    raise SystemExit(main())
