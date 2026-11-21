"""Read-only checks of actual GMAT input, raw bytes and continuation lineage."""
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import math
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g


def uncompressed_sha(path):
    digest=hashlib.sha256()
    with gzip.open(path,'rb') as stream:
        for block in iter(lambda:stream.read(4*1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def case(folder):
    folder=Path(folder);record=json.loads((folder/'CASE_COMPLETED.json').read_text());request=json.loads((folder/'request.json').read_text())
    if record['status']!='passed' or record['run_id']!=request['run_id']:raise ValueError('Actual completed run mismatch')
    for name,key in [('request.json','request_sha256'),('configuration.json','configuration_sha256')]:
        if g.sha256(folder/name)!=record[key]:raise ValueError('Actual immutable input SHA mismatch')
    execution=json.loads((folder/'execution.json').read_text())
    if execution['exit_code']!=0 or execution['script_sha256']!=g.sha256(folder/'propagate.script'):
        raise ValueError('Actual script/execution mismatch')
    compressed={}
    manifest=folder/'RAW_COMPRESSION.json'
    if manifest.exists():
        comp=json.loads(manifest.read_text())
        if comp['status']!='passed' or comp['lossless'] is not True:raise ValueError('Invalid raw compression record')
        compressed={v['raw_path']:v for v in comp['files']}
    checked=0
    for raw in record['raw_outputs']:
        path=folder/raw['path']
        if path.exists():actual=g.sha256(path)
        else:
            item=compressed.get(raw['path'])
            if item is None:raise ValueError('Missing actual output without lossless compression evidence')
            archive=folder/item['gzip_path']
            if item['raw_sha256']!=raw['sha256'] or g.sha256(archive)!=item['gzip_sha256']:
                raise ValueError('Compressed output provenance mismatch')
            actual=uncompressed_sha(archive)
        if actual!=raw['sha256']:raise ValueError('Actual raw bytes changed')
        checked+=1
    parent=request['configuration'].get('parent') or {}
    if 'source_case_path' in parent:
        path=Path(parent['source_case_path']);previous=json.loads(path.read_text())
        if g.sha256(path)!=parent['source_case_sha256'] or previous['run_id']!=parent['source_run_id']:
            raise ValueError('Actual parent run_id/SHA mismatch')
        for sid,state in request['initial_states'].items():
            if state!=previous['terminal_states'][sid]['state_gcrs_m_m_s']:raise ValueError('Actual continuation initial state differs from parent terminal')
            elapsed=previous['terminal_states'][sid]['elapsed_s']
            expected=g.Time(previous['epoch_utc'],scale='utc').tai+g.TimeDelta(elapsed,format='sec')
            error=abs(float((g.Time(request['mission']['epoch_utc'],scale='utc').tai-expected).to_value('sec')))
            if error>.001:raise ValueError('Actual continuation epoch has a gap or overlap')
    return record,request,checked


def maintenance(root,base):
    root=Path(root).resolve();base=Path(base).resolve()
    if not base.is_relative_to(root):raise ValueError('Maintenance path is outside authorized new root')
    summary=json.loads((base/'MAINTENANCE_COMPLETED.json').read_text());folders=sorted(base.glob('segments/*/attempt_001'))
    if len(folders)!=summary['segments']:raise ValueError('Missing maintenance segments')
    totals={sid:0. for sid in summary['delta_v_per_satellite_m_s']};raw_checks=0;executions=[]
    for folder in folders:
        record,request,checked=case(folder);raw_checks+=checked
        for sid,vector in (request['configuration'].get('impulses_m_s') or {}).items():
            totals[sid]+=math.sqrt(sum(v*v for v in vector))
        executions.append({'path':(folder/'CASE_COMPLETED.json').relative_to(root).as_posix(),'sha256':g.sha256(folder/'CASE_COMPLETED.json'),'run_id':record['run_id']})
    for sid,value in totals.items():
        if abs(value-summary['delta_v_per_satellite_m_s'][sid])>1e-8:raise ValueError('Stored maneuver vectors and reported delta-v disagree')
    return {'status':'passed','scope':'Actual input/script/exit code/raw bytes and physical terminal lineage; independent sum of stored physical delta-v vectors.',
            'summary_path':(base/'MAINTENANCE_COMPLETED.json').relative_to(root).as_posix(),
            'summary_sha256':g.sha256(base/'MAINTENANCE_COMPLETED.json'),'actual_GMAT_executions':len(folders),
            'raw_output_byte_checks':raw_checks,'delta_v_independent_sum_m_s':totals,'executions':executions}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--maintenance',required=True);p.add_argument('--output',required=True);a=p.parse_args()
    root=g.verify_gates(a.root);g.configure_environment(root);output=Path(a.output).resolve()
    if not output.is_relative_to(root) or output.exists():raise ValueError('Choose a new audit output within the new root')
    g.save_json(output,maintenance(root,a.maintenance))
