"""Replay frozen cloud trials and add exact168-hour/full-calendar supplements.

The original seven-KST-date statistic is never changed. This implements the
continuous7-day coverage supplement already named in frozen DEFINITIONS.json.
"""
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime,timezone
from collections import Counter,defaultdict
import argparse,csv,hashlib,json,sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from proposal_metrics import _epoch,_date_at,_daily_calendar,_rng,_gaps,merge_accesses,DAY

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def load(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def continuous_coverage(clear_starts,start,end,width=7*DAY):
    """Lebesgue measure of window starts whose following width contains a hit."""
    stop=end-width
    if stop<=start:raise ValueError('Horizon must exceed window width')
    intervals=sorted((max(start,float(t)-width),min(stop,float(t))) for t in clear_starts)
    covered=0.;right=start
    for lo,hi in intervals:
        if hi>max(lo,right):covered+=hi-max(lo,right);right=hi
    denominator=stop-start
    return {'covered_window_start_seconds':covered,'window_start_seconds':denominator,
            'percent':100*covered/denominator}


def full_calendar_trials(dates,full_flags,clear_date_counts):
    eligible=[i for i in range(max(0,len(dates)-6)) if all(full_flags[i:i+7])]
    return (sum(any(clear_date_counts[d] for d in dates[i:i+7]) for i in eligible),len(eligible))


def replay_job(job):
    root=Path(job['root']);architecture=job['architecture'];scope=job['scope']
    source=root/'stageG/raw'/(architecture+'__'+scope+'.csv')
    meta=job['metadata'];start=meta['start_s'];end=meta['end_s'];epoch=_epoch('2025-01-01T00:00:00Z')
    template=_daily_calendar(epoch,start,end,2025 if scope.endswith('__year') else None,0.,444*DAY)
    dates=[r['date_kst'] for r in template];date_set=set(dates)
    with source.open(newline='',encoding='utf-8') as stream:original=list(csv.DictReader(stream))
    wanted={r['facility_id'] for r in original};by_site=defaultdict(list)
    window_source=root/'runs'/architecture/'windows.csv'
    with window_source.open(newline='',encoding='utf-8') as stream:
        for row in csv.DictReader(stream):
            if row['facility_id'] in wanted:
                row['start_s']=float(row['start_s']);row['end_s']=float(row['end_s']);by_site[row['facility_id']].append(row)
    opportunities={fid:[g for g in merge_accesses(rows,'P') if start<=g['start_s']<end and _date_at(epoch,g['start_s']).isoformat() in date_set]
                   for fid,rows in by_site.items()}
    output=[]
    for raw in original:
        fid=raw['facility_id'];model=raw['model'];p=float(raw['clear_probability_assumption'])
        length=float(raw['mean_cloudy_run_days']) if raw['mean_cloudy_run_days'] else None
        rng=_rng(int(raw['seed']),fid,f'{model}:clear={p:.12g}:cloud_run={length}',int(raw['repetition']))
        groups=opportunities.get(fid,[])
        if model=='independent_opportunity':clear=[g for g in groups if rng.random()<p]
        else:
            state=rng.random()<p;states={}
            for i,ds in enumerate(dates):
                if i:state=(rng.random()>((1-p)/(p*length))) if state else (rng.random()<1/length)
                states[ds]=state
            clear=[g for g in groups if states[_date_at(epoch,g['start_s']).isoformat()]]
        daily=Counter(_date_at(epoch,g['start_s']).isoformat() for g in clear)
        legacy_success=sum(any(daily[d] for d in dates[i:i+7]) for i in range(len(dates)-6))
        if len(groups)!=int(raw['opportunities']) or len(clear)!=int(raw['clear_opportunities']) or legacy_success!=int(raw['rolling_7day_successes']):
            raise RuntimeError('Frozen trial replay mismatch: '+str((source,fid,raw['repetition'],model,p,length)))
        gaps=_gaps(clear,start,end)
        for old,new in [('max_internal_clear_gap_h','max_internal_gap_h'),('max_censored_clear_gap_h','max_gap_with_censored_edges_h'),('max_clear_start_to_start_h','max_start_to_start_h')]:
            if raw[old]:
                if gaps[new] is None or abs(float(raw[old])-gaps[new])>1e-9:raise RuntimeError('Gap replay mismatch')
            elif gaps[new] is not None:raise RuntimeError('Null gap mismatch')
        full_success,full_trials=full_calendar_trials(dates,[r['full_24h_coverage'] for r in template],daily)
        output.append(dict(raw,full_7KST_successes=full_success,full_7KST_trials=full_trials,
            full_7KST_percent=100*full_success/full_trials if full_trials else None,
            **continuous_coverage([g['start_s'] for g in clear],start,end)))
    destination=root/'stageG/continuous_7day/raw'/source.name;destination.parent.mkdir(parents=True,exist_ok=True)
    with destination.open('w',newline='',encoding='utf-8') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(output[0]));writer.writeheader();writer.writerows(output)
    primary_request=root/'requests'/(architecture+'.json')
    request_path=root/'stageG/continuous_7day/requests'/(source.stem+'.json')
    save(request_path,{'kind':'supplemental_replay_request','source_case_id':architecture,
        'source_run_id':load(primary_request)['run_id'],'source_request_sha256':sha(primary_request),
        'primary_cloud_csv_sha256':sha(source),'definitions_sha256':sha(root/'control/DEFINITIONS.json'),
        'scope':scope,'metadata':meta,'seed':20261114,'original_primary_metric_changed':False,
        'continuous_window_seconds':7*DAY,'event':'clear P-opportunity start; dwell is not added to the interval'})
    aggregate=[]
    for model,p,length in sorted({(r['model'],r['clear_probability_assumption'],r['mean_cloudy_run_days']) for r in output}):
        rows=[r for r in output if (r['model'],r['clear_probability_assumption'],r['mean_cloudy_run_days'])==(model,p,length)]
        covered=sum(r['covered_window_start_seconds'] for r in rows);total=sum(r['window_start_seconds'] for r in rows)
        successes=sum(r['full_7KST_successes'] for r in rows);trials=sum(r['full_7KST_trials'] for r in rows)
        aggregate.append({'model':model,'clear_probability_assumption':float(p),'mean_cloudy_run_days':float(length) if length else None,
            'site_repetitions':len(rows),'covered_window_start_seconds':covered,'window_start_seconds':total,'continuous168h_percent':100*covered/total,
            'full_7KST_successes':successes,'full_7KST_trials':trials,'full_7KST_percent':100*successes/trials if trials else None})
    return {'architecture':architecture,'scope':scope,'replayed_rows':len(output),'source_csv':{'path':source.relative_to(root).as_posix(),'sha256':sha(source)},
        'window_source':{'path':window_source.relative_to(root).as_posix(),'sha256':sha(window_source)},
        'request':{'path':request_path.relative_to(root).as_posix(),'sha256':sha(request_path)},
        'output_csv':{'path':destination.relative_to(root).as_posix(),'sha256':sha(destination)},'aggregate':aggregate}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--workers',type=int,default=30)
    args=parser.parse_args();root=Path(args.root).resolve();defs=root/'control/DEFINITIONS.json'
    assert sha(defs)==(root/'control/DEFINITIONS.sha256').read_text().split()[0]
    primary=load(root/'stageG/SUMMARY.json');jobs=[]
    for architecture,scopes in primary['architectures'].items():
        for scope,value in scopes.items():jobs.append({'root':str(root),'architecture':architecture,'scope':scope,'metadata':value['metadata']})
    with ProcessPoolExecutor(max_workers=min(args.workers,len(jobs))) as pool:results=list(pool.map(replay_job,jobs))
    result={'status':'passed','definitions_sha256':sha(defs),'primary_summary_sha256':sha(root/'stageG/SUMMARY.json'),
        'source_sha256':sha(Path(__file__)),'replayed_rows':sum(r['replayed_rows'] for r in results),'cases':results,
        'definition':'Supplement already specified in frozen definitions. Uniform continuous window starts in [period_start, period_end-168h]; hit means an original clear P-opportunity start falls in the following168h. Lebesgue time fraction, not a finite calendar count.',
        'full_calendar_definition':'Only seven consecutive KST dates all having24h source coverage. Annual358 and seasonal83 such windows per site-repetition. Primary359/85-date metric stays unchanged, including its flagged boundary dates.',
        'limitations':['Same original RNG streams, P-opportunities and assumed clouds; not new weather evidence.','Continuous and calendar probabilities have different start-domain denominators and are reported separately.']}
    save(root/'stageG/continuous_7day/SUMMARY.json',result)
    print(json.dumps({'status':result['status'],'replayed_rows':result['replayed_rows'],'jobs':len(results)}),flush=True)


if __name__=='__main__':main()
