"""Validate completed continuation output without executing or altering GMAT.

The original continuation controller may record a postprocessing KeyError when
native output was intentionally disabled. Actual CASE_COMPLETED plus strict
daily/terminal and lineage checks are authoritative for this separate recovery.
All original failure logs, configurations and raw output remain unchanged.
"""
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g
import constellation_coast_extend as continuation
from constellation_coast import _identity
import numpy as np


def recover(job):
    root=Path(job['root']);folder=Path(job['folder']);case_path=folder/'CASE_COMPLETED.json'
    result=json.loads(case_path.read_text());request=json.loads((folder/'request.json').read_text());meta=json.loads((folder/'configuration.json').read_text())
    source=Path(job['source_case']);parent=json.loads(source.read_text());sid=job['satellite_id'];first=parent['terminal_states'][sid]
    if g.sha256(source)!=job['source_case_sha256'] or parent['run_id']!=job['source_run_id']:raise ValueError('Parent lineage mismatch')
    if result['status']!='passed' or result['run_id']!=request['run_id'] or meta['run_id']!=request['run_id']:raise ValueError('Actual result/run_id mismatch')
    for name,key in [('request.json','request_sha256'),('configuration.json','configuration_sha256')]:
        if g.sha256(folder/name)!=result[key]:raise ValueError('Actual input hash mismatch')
    if result['execution']['exit_code']!=0 or g.sha256(folder/'propagate.script')!=result['execution']['script_sha256']:
        raise ValueError('Actual GMAT execution/script mismatch')
    configuration=request['configuration'];lineage=configuration['parent']
    for key,expected in [('source_case_path',str(source)),('source_case_sha256',job['source_case_sha256']),('source_run_id',job['source_run_id'])]:
        if lineage[key]!=expected:raise ValueError('Serialized actual parent mismatch')
    if configuration['area_m2']!=job['area_m2'] or configuration['flux_sfu']!=job['flux_sfu']:raise ValueError('Actual force mismatch')
    if configuration['output_mode']!='daily_terminal' or configuration['native_dense_days']!=0 or meta['native_dense_limit_s']!=0:
        raise ValueError('Native absence is only allowed for explicitly disabled output')
    epoch=g.add_elapsed_epoch(job['original_epoch_utc'],first['elapsed_s'])
    if request['mission']['epoch_utc']!=epoch or result['epoch_utc']!=epoch:raise ValueError('Actual restart epoch mismatch')
    if not np.array_equal(request['initial_states'][sid],first['state_gcrs_m_m_s']):raise ValueError('Actual restart state mismatch')
    total_limit=float(first['elapsed_s'])+request['mission']['duration_s']
    if abs(total_limit-job['original_limit_s'])>.001:raise ValueError('Actual original25year censor changed')
    for item in result['raw_outputs']:
        path=folder/item['path']
        if not path.is_file() or g.sha256(path)!=item['sha256']:raise ValueError('Missing or corrupt actual raw daily/terminal output')
    reports,_=g.parse_case(meta);t,y=reports[sid]
    if not np.array_equal(y[-1],np.asarray(result['terminal_states'][sid]['state_gcrs_m_m_s'])):raise ValueError('Parsed terminal state mismatch')
    terminal=np.loadtxt(meta['terminal_reports'][sid]['path'],skiprows=1);height=float(terminal[7]);reached=abs(height-120.)<=.001
    total=float(first['elapsed_s'])+float(t[-1]);record={
        'status':'passed','job_hash':g.canonical(job),'run_id':result['run_id'],'case_id':result['case_id'],
        'satellite_id':sid,'area_m2':job['area_m2'],'flux_sfu':job['flux_sfu'],
        'source_run_id':job['source_run_id'],'source_case_path':str(source),'source_case_sha256':job['source_case_sha256'],
        'continuation_run_id':result['run_id'],'original_epoch_utc':job['original_epoch_utc'],'restart_epoch_utc':epoch,
        'censor_epoch_utc':job['censor_epoch_utc'],'terminal_epoch_utc':g.add_elapsed_epoch(epoch,t[-1]),
        'parent_elapsed_s':float(first['elapsed_s']),'continuation_elapsed_s':float(t[-1]),'elapsed_s_from_deployment':total,'elapsed_s':total,
        'elapsed_years_365_2425':total/(365.2425*g.DAY),'native_terminal_geodetic_altitude_km':height,
        'lifetime_status':'reentered_120km' if reached else 'censored_at_25_calendar_years',
        'lifetime_guard_25y':reached,'secondary_5y_comparison':reached and total<=job['five_year_s'],
        'postprocessing_recovery':{'reason':'Native output explicitly disabled, so no native file required compression. Controller KeyError/failure log preserved.',
                                   'actual_GMAT_rerun':False,'actual_case_completed_sha256':g.sha256(case_path),
                                   'parser':'Unchanged strict daily/terminal parser; original position/velocity/time/mass checks retained.'},
        'artifacts':[],
        'limitations':['Prescribed fixed MSISE90 future weather and GMAT EOP approximation, not a forecast.',
                       'Representative deployment state, not the terminal state of an actual five-year maintenance run.',
                       'Daily lifetime output is not an observation trajectory. Five/25year benchmarks do not certify legal compliance.']}
    for path in sorted(folder.rglob('*')):
        if path.is_file():record['artifacts'].append({'path':path.relative_to(folder.parent).as_posix(),'sha256':g.sha256(path)})
    done=folder.parent/'CONTINUATION_RECOVERED.json'
    if done.exists():
        if g.canonical(json.loads(done.read_text()))!=g.canonical(record):raise ValueError('Existing recovered record differs')
    else:g.save_json(done,record)
    return record


def run(root,label='original'):
    root=g.verify_gates(root);g.configure_environment(root);base=root/'stage3'/label
    for name in ['COAST_CONTROLLER.lock','COAST_EXTENSION_CONTROLLER.lock']:
        path=base/name
        if path.exists():
            record=json.loads(path.read_text());live=_identity(record['pid'])
            if live and live['state']!='Z' and live['start_tick']==record['start_tick']:
                raise RuntimeError('Wait for actual GMAT controllers to terminate; do not race their outputs')
    plan=json.loads((base/'COAST_CONTINUATION_PLAN.json').read_text());records=[recover(job) for job in plan['jobs']]
    summary=continuation.combine(root,label,records)
    g.save_json(base/'COAST_CONTINUATION_POSTPROCESS_RECEIPT.json',{'status':summary['status'],'actual_reruns':0,'validated_continuations':len(records),
        'full_grid_cases':summary['actual_complete_satellite_cases'],'source_controller_failure_logs_preserved':True,
        'scope':'Fresh independent postprocessing of actual completed GMAT daily/terminal outputs; no propagation re-execution or result relabeling.'})
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--label',default='original');a=p.parse_args();result=run(a.root,a.label);raise SystemExit(0 if result['status']=='passed' else 1)
