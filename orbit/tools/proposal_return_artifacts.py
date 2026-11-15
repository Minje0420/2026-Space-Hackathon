"""Lossless publication recipes for completed C/F/G results; no physics rerun."""
from pathlib import Path
import argparse
import csv
import hashlib
import json


def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk:=stream.read(8*1024*1024):digest.update(chunk)
    return digest.hexdigest()


def load(path):return json.loads(Path(path).read_text(encoding='utf-8'))


def save_new(path,value):
    text=json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists() and path.read_text(encoding='utf-8')!=text:
        raise RuntimeError('Refusing to replace different published artifact: '+str(path))
    if not path.exists():path.write_text(text,encoding='utf-8')


def json_windows_to_csv(source,destination):
    rows=load(source)
    columns=list(dict.fromkeys(k for row in rows for k in row))
    if not columns:columns=['window_id','satellite_id','facility_id','start_s','end_s']
    import io
    buffer=io.StringIO(newline='');writer=csv.DictWriter(buffer,fieldnames=columns)
    writer.writeheader();writer.writerows(rows);text=buffer.getvalue()
    target=Path(destination)
    if target.exists() and target.read_bytes()!=text.encode('utf-8'):
        raise RuntimeError('Different existing CSV: '+str(target))
    if not target.exists():target.write_bytes(text.encode('utf-8'))
    # Confirm every original field survives the CSV serialization, including
    # parent IDs/hashes when a child window was clipped at the study boundary.
    with target.open(encoding='utf-8',newline='') as stream:parsed=list(csv.DictReader(stream))
    assert len(parsed)==len(rows)
    for before,after in zip(rows,parsed):
        for key,value in before.items():
            if isinstance(value,(int,float)):assert float(after[key])==value
            elif value is not None:assert after[key]==str(value)
    return len(rows)


def export(root):
    root=Path(root).resolve();plan=load(root/'control/RUN_PLAN.json')
    defs=root/'control/DEFINITIONS.json';expected=(root/'control/DEFINITIONS.sha256').read_text().split()[0]
    if sha(defs)!=expected:raise RuntimeError('Frozen definitions changed')
    base=next(c for c in plan['cases'] if c['id']=='baseline__inc40')
    def artifact(path):
        path=Path(path)
        return {'path':path.relative_to(root).as_posix(),'sha256':sha(path)}
    def recipe(architecture):
        request=root/'requests'/(architecture+'.json')
        windows=root/'runs'/architecture/'windows.csv'
        case=next(c for c in plan['cases'] if c['id']==architecture)
        if sha(request)!=case['request_sha256']:raise RuntimeError('Source request hash mismatch')
        source=load(request)
        return {'publication_recipe_schema_version':'1.0','kind':'research_postprocessing_request',
                'not_common_contract_request':True,'source_case_id':architecture,'source_run_id':source['run_id'],
                'source_mission_sha256':case['mission_sha256'],'source_contract_sha256':case['contract_sha256'],
                'source_request':artifact(request),'source_windows':artifact(windows),
                'frozen_definitions':artifact(defs),
                'reproduction_note':'Regenerate the source run first; this recipe adds no new simulation and does not relabel historical results.'}
    created=[]
    c=recipe(base['id']);c.update(stage='C',analysis='All satellite-level access quality',
        epoch_utc='2025-01-01T00:00:00Z',available_duration_days=444,annual_duration_days=365,
        site_sets=plan['site_sets'],quality_sample_step_s=.5,safety_multiplier=1.15,
        scope='Dwell and rate tiers are descriptive; no hardware pass threshold or exposure stability certification.')
    path=root/'stageC/request.json';save_new(path,c);created.append(path)
    fsummary=load(root/'stageF/SUMMARY.json');fcsv=0
    for result in fsummary['results']:
        folder=root/'stageF'/(result['season']+'__'+result['facility_id'])
        meta=load(folder/'metadata.json');r=recipe(base['id'])
        r.update(stage='F',case_id=folder.name,epoch_utc=meta['epoch_utc'],time_range_s=meta['time_range_s'],
                 facility=plan['sites'][result['facility_id']],constraints=meta['constraints'],
                 trajectory_metadata=artifact(root/'cache/trajectories'/base['physical_key']/'metadata.json'),
                 independent_configuration=artifact(folder/'metadata.json'),boundary_tolerance_s=1.,
                 scope='Independent application geometry paths on common trajectories; shared ERFA/IERS backend disclosed in metadata.')
        path=folder/'request.json';save_new(path,r);created.append(path)
        for name in ['reference_windows','independent_windows']:
            target=folder/(name+'.csv');json_windows_to_csv(folder/(name+'.json'),target)
            created.append(target);fcsv+=1
    gsummary=load(root/'stageG/SUMMARY.json')
    for architecture,scopes in gsummary['architectures'].items():
        for scope in scopes:
            r=recipe(architecture);r.update(stage='G',case_id=architecture+'__'+scope,
                 site_set_and_period=scope,clear_probabilities_assumed=[.3,.5],repetitions_per_site=20,
                 seed=20261114,cloudy_daily_run_lengths_days=[3,5],
                 scope='Assumed opportunity-independent Bernoulli or stationary daily Markov clouds; not weather observations.',
                 original_raw_output=artifact(root/'stageG/raw'/(architecture+'__'+scope+'.csv')))
            path=root/'stageG/requests'/(architecture+'__'+scope+'.json');save_new(path,r);created.append(path)
    receipt={'status':'passed','role':'Lossless ancillary publication only; original numerical JSON/CSV untouched.',
             'stageF_csv_files':fcsv,'stageF_comparisons':len(fsummary['results']),
             'artifacts':[artifact(path) for path in sorted(created)]}
    save_new(root/'control/ANCILLARY_PUBLICATION_RECEIPT.json',receipt)
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--root',required=True)
    args=parser.parse_args();result=export(args.root)
    print(json.dumps({'status':result['status'],'files':len(result['artifacts']),'stageF_csv_files':result['stageF_csv_files']}))
