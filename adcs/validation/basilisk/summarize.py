"""Aggregate actual saved execution evidence. Never upgrades a blocked run."""
import argparse,json,platform,re,sys
from pathlib import Path
from .artifacts import sha,write_json


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args(); root=Path(__file__).resolve().parents[2]; output=args.output.resolve()
    if not output.is_relative_to(root): raise ValueError('Output must stay in ADCS')
    cases=[json.loads(p.read_text(encoding='utf8')) for p in sorted(output.glob('*/validation_summary.json'))]
    if len(cases)!=3: raise ValueError('Expected three execution suites')
    external_count=sum(c['metrics']['externally_executed'] for c in cases)
    states=[c['status'] for c in cases]
    data={'validation_schema_version':'1.0','module':'adcs','run_id':'external-basilisk-20261113-v1',
        'case_id':'all_requested_scenarios','status':'failed' if 'failed' in states else ('blocked' if 'blocked' in states else 'passed'),
        'external_runtime_executed':external_count>0,'tool_versions':cases[0]['tool_versions'],
        'input_hashes':{c['case_id']:c['input_hashes'] for c in cases},'criteria':cases[0]['criteria'],
        'metrics':{'scenario_count':sum(len(c['scenarios']) for c in cases),'external_scenarios_executed':external_count,
                   'local_preparation_scenarios':sum(len(c['scenarios']) for c in cases)},
        'suites':[{'case_id':c['case_id'],'status':c['status'],'scenario_count':len(c['scenarios'])} for c in cases],
        'artifacts':{},'limitations':[
            'Actual Basilisk integration has not run if external_scenarios_executed is zero; local traces/import/unit tests cannot substitute.',
            'No external attitude_trace.csv/metadata handoff is emitted for blocked runs.',
            'Exact acquired observation starts reset wheel state independently; no continuous operation or inherited-state cost bound.',
            'No sensor noise, estimation, flexible-body jitter, hardware power maps or real flight performance validation.']}
    log=output/'regression_tests.log'
    if log.exists():
        raw=log.read_bytes(); text=raw.decode('utf16' if raw[:2] in (b'\xff\xfe',b'\xfe\xff') else 'utf8',errors='replace')
        match=re.search(r'Ran (\d+) tests in ([\d.]+)s',text)
        data['metrics']['regression_tests']={'count':int(match[1]) if match else None,
            'status':'passed' if match and re.search(r'^OK\s*$',text,re.M) else 'failed',
            'scope':'Regression and preparation-unit tests; not an external runtime validation'}
    data['metrics']['v4_local_frozen_replay']=json.loads((output/'frozen_v4_local_replay_comparison.json').read_text(encoding='utf8'))
    data['metrics']['protected_source_check']=json.loads((output/'protected_source_check.json').read_text(encoding='utf8'))
    data['environment_evidence']={name:{'path':f'validation/basilisk/{name}','sha256':sha(root/'validation/basilisk'/name)}
        for name in ('installation_attempt_20261113.json','network_diagnostic_20261113.json','wheelhouse/acquisition.json')}
    data['adapter_source_sha256']={p.relative_to(root).as_posix():sha(p)
        for p in (root/'validation/basilisk').glob('*.py')}
    data['adapter_source_sha256']['validate_external.py']=sha(root/'validate_external.py')
    if not external_count:
        data['tool_versions']['Basilisk_runtime']={'distribution':'bsk','requested_version':'2.12.2',
            'installed_version':None,'namespace_path':None,'spacecraft_module_path':None,'wheel_module_path':None,
            'status':'not installed/importable; actual runtime unexecuted'}
    data['artifacts']={p.relative_to(output).as_posix():{'sha256':sha(p),'bytes':p.stat().st_size}
                       for p in output.rglob('*') if p.is_file() and p!=output/'validation_summary.json'}
    write_json(output/'validation_summary.json',data)
    print(json.dumps({'status':data['status'],'external_scenarios_executed':external_count,
        'scenario_count':data['metrics']['scenario_count'],'tests':data['metrics'].get('regression_tests')}))


if __name__=='__main__':
    main()
