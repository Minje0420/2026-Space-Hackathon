"""Copy a compact, hashed 500 km rate-counterexample from supplied audit evidence.

Usage: python scripts/prepare_feedback_case.py <audit cli_reproduction/adcs>
Only examples/feedback_cases (or another destination inside adcs) is written.
The supplied audit and original fixtures remain unchanged.
"""
from copy import deepcopy
from pathlib import Path
import argparse
import json
import math
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.runtime import load_inputs, write_artifact
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json


def prepare(source,destination):
    source=source.resolve(); destination=destination.resolve()
    if not destination.is_relative_to(ROOT):
        raise ValueError('Feedback cases must stay inside adcs')
    source_request=source/'request.json'
    request=load_json(source_request)
    _,inputs,_=load_inputs(request,source_request)
    windows=inputs['observation_windows']
    if len(windows)!=1:
        raise ValueError('Expected the single-window 500 km audit counterexample')
    window=windows[0]
    # Keep a full one-second interpolation margin around the 80-second window.
    begin=math.floor((window['start_s']-1)*2)/2
    end=math.ceil((window['end_s']+1)*2)/2
    ephemeris=[row for row in inputs['ephemeris'] if row['satellite_id']==window['satellite_id']
               and begin<=row['time_s']<=end]
    destination.mkdir(parents=True,exist_ok=True)
    request=deepcopy(request)
    request['run_id']='adcs-feedback-rate500-v1'
    request['mission']['mission_id']='adcs-feedback-rate500-v1'
    request['mission']['assumptions']['fixtures']='This feedback input is a derived subset of the independent analytic physical orbit, not the original protocol fixture.'
    request['mission']['assumptions']['feedback_source']='Independent ADCS verification 2026-11-12; latest 500 km/40 deg 80-second rate counterexample; dynamics and limits unchanged.'
    request['inputs']={}
    for kind,rows in (('ephemeris',ephemeris),('observation_windows',windows)):
        path=destination/(kind+'.csv')
        write_artifact(path,kind,rows)
        request['inputs'][kind]=dict(path=path.name,artifact_type=kind,source_kind='derived',
            sha256=file_hash(path),mission_sha256=canonical_hash(request['mission']),
            contract_sha256=contract_hash(),source_run_id=request['run_id'])
    target=destination/'request_rate_exceeded.json'
    target.write_text(json.dumps(request,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    manifest=dict(generator='scripts/prepare_feedback_case.py',
        source='adcs_independent_verification_20261112/latest_final/cli_reproduction/adcs',
        source_sha256={name:file_hash(source/name) for name in ('request.json','ephemeris.csv','observation_windows.csv')},
        ephemeris_rows=len(ephemeris),subset_interval_s=[begin,end],
        request_sha256=file_hash(target),
        note='Source is read-only. Runtime needs only the derived files in this directory.')
    (destination/'provenance.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    load_inputs(request,target)
    return target


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('--destination',type=Path,default=ROOT/'examples/feedback_cases')
    args=parser.parse_args()
    print(prepare(args.source,args.destination))
