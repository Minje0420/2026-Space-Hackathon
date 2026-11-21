"""Actual terminal-state continuations for all nine GMAT decay scenarios.

Existing first-year/coast outputs are read-only. The censor date remains the
original deployment epoch plus 25 calendar years, not 25 years after restart.
"""
from pathlib import Path
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor, as_completed
import argparse
import json
import os
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import constellation_gmat as g
from constellation_coast import compress_native, _identity
import numpy as np


def compress_continuation_native(root,meta,result):
    """No native file is expected when generation explicitly disabled it."""
    if meta.get('native_dense_limit_s')==0 and not any(Path(p).exists() for p in meta['native_reports'].values()):
        return {'status':'not_applicable','files':[],
                'reason':'Native output explicitly disabled after the verified first year; actual daily/terminal raw files remain intact.'}
    return compress_native(root,meta,result)


def continuation_input(job):
    """Validate actual lineage, epoch, state, configuration and same censor."""
    root=Path(job['root']).resolve();source=Path(job['source_case']).resolve()
    if not source.is_relative_to(root) or g.sha256(source)!=job['source_case_sha256']:
        raise ValueError('Actual parent case path/SHA mismatch')
    previous=json.loads(source.read_text());folder=source.parent
    if previous['run_id']!=job['source_run_id'] or previous['status']!='passed':
        raise ValueError('Actual parent source_run_id/status mismatch')
    for name,key in [('request.json','request_sha256'),('configuration.json','configuration_sha256')]:
        if g.sha256(folder/name)!=previous[key]:raise ValueError('Parent immutable input hash mismatch')
    request=json.loads((folder/'request.json').read_text());meta=json.loads((folder/'configuration.json').read_text())
    if request['mission']['epoch_utc']!=job['original_epoch_utc'] or previous['epoch_utc']!=job['original_epoch_utc']:
        raise ValueError('First-year parent epoch does not match original deployment')
    if request['configuration']['area_m2']!=job['area_m2'] or request['configuration']['flux_sfu']!=job['flux_sfu']:
        raise ValueError('Continuation forces must equal the first-year forces')
    execution=json.loads((folder/'execution.json').read_text())
    if execution['exit_code']!=0 or execution['script_sha256']!=g.sha256(folder/'propagate.script'):
        raise ValueError('Parent actual execution did not pass')
    sid=job['satellite_id'];terminal=previous['terminal_states'][sid]
    elapsed=float(terminal['elapsed_s'])
    if abs(elapsed-365*g.DAY)>.001:raise ValueError('Extension requires actual completed first year')
    # Parse both daily and native first-year reports, not just a supplied JSON state.
    reports,_=g.parse_case(meta);t,y=reports[sid]
    if abs(t[-1]-elapsed)>.001 or not np.array_equal(y[-1],np.asarray(terminal['state_gcrs_m_m_s'])):
        raise ValueError('Parent terminal state differs from actual parsed output')
    epoch=g.add_elapsed_epoch(job['original_epoch_utc'],elapsed)
    duration=float((g.Time(job['censor_epoch_utc'],scale='utc').tai-g.Time(epoch,scale='utc').tai).to_value('sec'))
    if duration<=0 or abs(duration+elapsed-job['original_limit_s'])>.001:
        raise ValueError('Continuation changed the original 25-calendar-year censor')
    mission=deepcopy(request['mission']);mission.update(epoch_utc=epoch,duration_s=duration)
    states={sid:list(terminal['state_gcrs_m_m_s'])}
    return mission,states,elapsed


def _job(job):
    root=Path(job['root']);g.configure_environment(root);folder=Path(job['folder']);done=folder.parent/'CONTINUATION_COMPLETED.json'
    if done.exists():
        saved=json.loads(done.read_text())
        if saved['job_hash']!=g.canonical(job):raise ValueError('Changed completed continuation input')
        for item in saved['artifacts']:
            if g.sha256(folder.parent/item['path'])!=item['sha256']:raise ValueError('Corrupt continuation artifact')
        return saved
    mission,states,parent_elapsed=continuation_input(job)
    before={name:g.sha256(Path(__file__).parent/name) for name in ['constellation_gmat.py','constellation_coast.py','constellation_coast_extend.py']}
    meta,reports,_,result=g.run_case(root,mission,states,folder,output_mode='daily_terminal',native_dense_days=0,
                                    stop_mode='reentry',area_m2=job['area_m2'],flux_sfu=job['flux_sfu'],timeout_s=172800,
                                    parent={'source_case_path':job['source_case'],'source_case_sha256':job['source_case_sha256'],
                                            'source_run_id':job['source_run_id'],'source_epoch_utc':job['original_epoch_utc'],
                                            'source_terminal_elapsed_s':parent_elapsed,'original_censor_epoch_utc':job['censor_epoch_utc'],
                                            'scope':'Fresh actual GMAT continuation from actual first-year terminal Cartesian state; no extrapolation or relabeling.'})
    if before!={name:g.sha256(Path(__file__).parent/name) for name in before}:raise ValueError('Continuation implementation changed during execution')
    sid=job['satellite_id'];t,y=reports[sid]
    terminal=np.loadtxt(meta['terminal_reports'][sid]['path'],skiprows=1);height=float(terminal[7]);reached=abs(height-120.)<=.001
    total=parent_elapsed+float(t[-1]);compression=compress_continuation_native(root,meta,result)
    record={'status':'passed','job_hash':g.canonical(job),'satellite_id':sid,'area_m2':job['area_m2'],'flux_sfu':job['flux_sfu'],
            'source_run_id':job['source_run_id'],'source_case_path':job['source_case'],'source_case_sha256':job['source_case_sha256'],
            'continuation_run_id':result['run_id'],'original_epoch_utc':job['original_epoch_utc'],'restart_epoch_utc':mission['epoch_utc'],
            'censor_epoch_utc':job['censor_epoch_utc'],'terminal_epoch_utc':g.add_elapsed_epoch(mission['epoch_utc'],t[-1]),
            'parent_elapsed_s':parent_elapsed,'continuation_elapsed_s':float(t[-1]),'elapsed_s_from_deployment':total,
            'elapsed_years_365_2425':total/(365.2425*g.DAY),'native_terminal_geodetic_altitude_km':height,
            'lifetime_status':'reentered_120km' if reached else 'censored_at_25_calendar_years',
            'lifetime_guard_25y':reached,'secondary_5y_comparison':reached and total<=job['five_year_s'],
            'source_hashes':before,'raw_compression':compression,'artifacts':[],
            'limitations':['Prescribed MSISE90 future fixed space weather and clamped GMAT EOP; not a weather forecast.',
                           'Representative deployment no-thrust states; not an actual terminal state after five years of maintenance.',
                           'Daily post-first-year output is for lifetime events and is not qualified for observation geometry.',
                           'Five-year and25year benchmarks do not certify legal disposal compliance.']}
    for path in sorted(folder.rglob('*')):
        if path.is_file():record['artifacts'].append({'path':path.relative_to(folder.parent).as_posix(),'sha256':g.sha256(path)})
    g.save_json(done,record);return record


def prepare(root,label):
    base=root/'stage3'/label;plan=json.loads((base/'COAST_PLAN.json').read_text());jobs=[]
    for original in plan['jobs']:
        if original['calendar_year_limit']==25:continue
        folder=Path(original['folder']);record_path=folder.parent/'COAST_COMPLETED.json'
        if not record_path.exists():raise ValueError('Initial one-year coast has not completed: '+str(folder))
        record=json.loads(record_path.read_text())
        if record['status']!='passed':raise ValueError('Initial coast failed')
        if record['lifetime_status']=='reentered_120km':continue
        source=folder/'CASE_COMPLETED.json';case=json.loads(source.read_text());mission=original['mission'];epoch=mission['epoch_utc']
        dt=g.Time(epoch,scale='utc').utc.datetime;censor=g.Time(dt.replace(year=dt.year+25),scale='utc').utc.isot+'Z'
        stop=float((g.Time(censor,scale='utc').tai-g.Time(epoch,scale='utc').tai).to_value('sec'))
        jobs.append({'root':str(root),'source_case':str(source),'source_case_sha256':g.sha256(source),'source_run_id':case['run_id'],
                     'folder':str(folder.parent/'continuation_to_original_25y/attempt_001'),
                     'original_epoch_utc':epoch,'censor_epoch_utc':censor,'original_limit_s':stop,
                     'five_year_s':original['five_year_s'],'satellite_id':original['satellite_id'],
                     'area_m2':original['area_m2'],'flux_sfu':original['flux_sfu']})
    return jobs


def combine(root,label,records):
    base=root/'stage3'/label;plan=json.loads((base/'COAST_PLAN.json').read_text());answer=[];missing=[]
    continuations={(v['area_m2'],v['flux_sfu'],v['satellite_id']):v for v in records if v['status']=='passed'}
    for job in plan['jobs']:
        path=Path(job['folder']).parent/'COAST_COMPLETED.json'
        if not path.exists():missing.append(str(path));continue
        original=json.loads(path.read_text());key=(job['area_m2'],job['flux_sfu'],job['satellite_id'])
        if original['status']!='passed':missing.append(str(path));continue
        if original['lifetime_status']=='one_year_sensitivity_only':
            if key not in continuations:missing.append(str(path.parent/'continuation_to_original_25y/CONTINUATION_COMPLETED.json'));continue
            row=continuations[key]
        else:
            row=dict(original);row['elapsed_s_from_deployment']=row['elapsed_s'];row['original_epoch_utc']=row['initial_epoch_utc']
        answer.append(row)
    complete=len(answer)==27 and not missing
    summary={'status':'passed' if complete else 'not_run','execution_scope':'Actual all-nine-grid GMAT no-thrust lifetime, three satellites per combination.',
             'design':label,'cases':answer,'expected_satellite_cases':27,'actual_complete_satellite_cases':len(answer),'missing':missing,
             'all9_25year_guard_passed':all(r['lifetime_guard_25y'] is True for r in answer) if complete else None,
             'all9_5year_benchmark_passed':all(r['secondary_5y_comparison'] is True for r in answer) if complete else None,
             'limitations':['No grid point is certified by monotonicity or first-year extrapolation.',
                            'Fixed future space weather and EOP approximations limit physical interpretation.',
                            'Post-thrust representative no-thrust lifetime is not legal disposal certification.']}
    if complete:g.save_json(base/'COAST_FULL_GRID_SUMMARY.json',summary)
    else:g.save_json(base/'COAST_FULL_GRID_PENDING.json',summary)
    return summary


def run(root,label='original',workers=1):
    root=g.verify_gates(root);g.configure_environment(root);base=root/'stage3'/label;lock=base/'COAST_EXTENSION_CONTROLLER.lock'
    if lock.exists():
        old=json.loads(lock.read_text());current=_identity(old['pid'])
        if current and current['state']!='Z' and current['start_tick']==old['start_tick']:raise RuntimeError('Continuation controller is still live')
        raise RuntimeError('Inspect stale controller and orphan GMAT before choosing a new execution; automatic duplicate restart refused')
    identity=_identity(os.getpid())
    with os.fdopen(os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o644),'w') as stream:json.dump({'pid':os.getpid(),'start_tick':identity['start_tick']},stream)
    try:
        jobs=prepare(root,label);g.save_json(base/'COAST_CONTINUATION_PLAN.json',{'jobs':jobs,'workers':workers,'scope':'Actual continuations, no inferred grid passes.'})
        records=[]
        with ProcessPoolExecutor(max_workers=min(workers,len(jobs))) as pool:
            pending={pool.submit(_job,j):j for j in jobs}
            for future in as_completed(pending):
                try:row=future.result()
                except Exception as exc:row={'status':'failed','job':pending[future],'error':str(exc)}
                records.append(row);g.save_json(base/'COAST_CONTINUATION_PROGRESS.json',{'completed':len(records),'total':len(jobs),'records':records})
                print(json.dumps({'stage':3,'experiment':'actual_lifetime_continuation','completed':len(records),'total':len(jobs),'status':row['status']}),flush=True)
        summary=combine(root,label,records)
        if any(r['status']!='passed' for r in records):summary['status']='failed';g.save_json(base/'COAST_CONTINUATION_FAILURES.json',records)
        return summary
    finally:
        if lock.exists() and json.loads(lock.read_text())['pid']==os.getpid():lock.unlink()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--label',default='original');p.add_argument('--workers',type=int,default=1)
    a=p.parse_args();result=run(a.root,a.label,a.workers);raise SystemExit(0 if result['status']=='passed' else 1)
