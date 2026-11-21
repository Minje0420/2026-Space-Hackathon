"""Copy completed parallel studies into a NEW, independently auditable folder."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.runtime import write_json
from _interface.validation import load_json, read_artifact, file_hash
from tools.run_studies import source_hashes, write_aggregate, comparison_plots


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs',nargs='+',required=True)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    target=(ROOT/args.output).resolve()
    if not target.is_relative_to(ROOT) or target.exists():
        raise ValueError('Choose a new study folder within orbit')
    sources=source_hashes()
    found={}; convergence_source=None; started=[]
    for name in args.inputs:
        source=(ROOT/name).resolve()
        if not source.is_relative_to(ROOT):
            raise ValueError('Study source must be within orbit')
        summary=load_json(source/'summary.json')
        if summary['source_sha256']!=sources:
            raise ValueError('Study code hash mismatch')
        started.append(summary['started_at_utc'])
        for case in summary['cases']:
            key=case['case']
            if key in found:
                raise ValueError('Duplicate study case '+key)
            analysis=load_json(source/key/'analysis.json')
            if file_hash(source/key/'result.json')!=case['common_result_sha256']:
                raise ValueError('Changed result manifest '+key)
            found[key]=(source,analysis)
        if (source/'convergence.json').exists():
            if convergence_source:
                raise ValueError('Multiple convergence studies')
            convergence_source=source
    expected=set(load_json(ROOT/'examples/model_cases/provenance.json')['cases'])
    if convergence_source:
        expected.update(load_json(convergence_source/'convergence_requests/provenance.json')['cases'])
    if len(expected)!=20 or set(found)!=expected:
        raise ValueError('Expected exactly16 design and4 convergence cases')
    target.mkdir(parents=True,exist_ok=False)
    shutil.copytree(convergence_source/'convergence_requests',target/'convergence_requests')
    shutil.copy2(convergence_source/'convergence.json',target/'convergence.json')
    analyses=[]; windows={}; origins={}
    ordered=list(load_json(ROOT/'examples/model_cases/provenance.json')['cases'])+sorted(expected-set(load_json(ROOT/'examples/model_cases/provenance.json')['cases']))
    for key in ordered:
        source,analysis=found[key]
        shutil.copytree(source/key,target/key)
        origins[key]={'original_directory':str((source/key).relative_to(ROOT)),
                      'original_request_path':analysis['request_path']}
        if key.startswith('convergence_'):
            analysis['request_path']=(target/'convergence_requests'/f'{key}.json').relative_to(ROOT).as_posix()
            write_json(target/key/'analysis.json',analysis)
        analyses.append(analysis)
        windows[key]=read_artifact(target/key/'observation_windows.csv','observation_windows')
    write_aggregate(target,analyses,min(started),sources)
    comparison_plots(target,analyses,windows)
    write_json(target/'assembly.json',{'created_at_utc':datetime.now(timezone.utc).isoformat(),
       'policy':'New output folder; copied numerical CSV/result.json unchanged. Only convergence analysis request-path pointers relocated.',
       'origins':origins,'assembler_sha256':file_hash(Path(__file__))})
    print(f'Assembled {len(analyses)} model cases: {target}')


if __name__=='__main__':
    main()
