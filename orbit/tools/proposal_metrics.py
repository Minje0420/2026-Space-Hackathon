"""Frozen proposal-counting, Korean-local-day and assumed-cloud statistics.

No orbit propagation or source-physics imports. P joins gaps STRICTLY below
1800 s; U joins overlaps/touching. Merge globally before filtering starts by
period. A P group's span is not a continuous same-satellite stare.
"""
from datetime import datetime, timedelta, timezone, date
from collections import Counter, defaultdict
from statistics import mean, median
import hashlib
import math
import random

UTC=timezone.utc
KST=timezone(timedelta(hours=9))
DAY=86400.0
DWELL_TIERS=(40.,60.,70.,80.)


def _epoch(value):
    if isinstance(value,datetime):
        result=value
    else:
        result=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if result.tzinfo is None:raise ValueError('epoch must include UTC offset')
    return result.astimezone(UTC)


def _fraction(count,denominator):
    return {'count':int(count),'denominator':int(denominator),
            'fraction':count/denominator if denominator else None,
            'percent':100*count/denominator if denominator else None}


def _date_at(epoch,seconds):return (epoch+timedelta(seconds=float(seconds))).astimezone(KST).date()


def merge_accesses(windows,style='P'):
    """One facility's satellite-level accesses -> time-ordered opportunities."""
    if style not in ('P','U'):raise ValueError('style must be P or U')
    merged=[]
    for index,w in sorted(enumerate(windows),key=lambda pair:(float(pair[1]['start_s']),float(pair[1]['end_s']),str(pair[1].get('satellite_id','')))):
        start,end=float(w['start_s']),float(w['end_s'])
        if not all(map(math.isfinite,[start,end])) or end<=start:raise ValueError('invalid positive-duration access')
        if merged:
            gap=start-merged[-1]['end_s']
            joins=gap<1800.0 if style=='P' else gap<=0.0
        else:joins=False
        wid=w.get('window_id',f"{w.get('satellite_id','sat')}:{start:.9f}:{end:.9f}")
        if joins:
            group=merged[-1];group['end_s']=max(group['end_s'],end)
            group['member_window_ids'].append(wid);group['satellite_access_count']+=1
            group['max_single_access_dwell_s']=max(group['max_single_access_dwell_s'],end-start)
        else:
            merged.append({'start_s':start,'end_s':end,'member_window_ids':[wid],
                           'satellite_access_count':1,'max_single_access_dwell_s':end-start})
    return merged


def _daily_calendar(epoch,start,end,calendar_year,available_start,available_end):
    if calendar_year is not None:
        first=date(int(calendar_year),1,1);stop=date(int(calendar_year)+1,1,1)
    else:
        first=_date_at(epoch,start)
        # end is exclusive; use a microsecond only to choose touched dates.
        stop=_date_at(epoch,end-1e-6)+timedelta(days=1)
    rows=[];current=first
    while current<stop:
        lo=(datetime.combine(current,datetime.min.time(),tzinfo=KST).astimezone(UTC)-epoch).total_seconds()
        hi=lo+DAY
        covered=max(0.,min(hi,end,available_end)-max(lo,start,available_start))
        rows.append({'date_kst':current.isoformat(),'covered_hours':covered/3600.,
                     'full_24h_coverage':abs(covered-DAY)<1e-6,'p_count':0,'u_count':0})
        current+=timedelta(days=1)
    return rows


def _histogram(rows,key):
    counts=Counter(str(min(int(row[key]),3)) for row in rows)
    return {label:_fraction(counts.get(label,0),len(rows)) for label in ['0','1','2','3']}


def _zero_run(rows,key):
    longest=current=0
    for row in rows:
        current=current+1 if row[key]==0 else 0
        longest=max(longest,current)
    return longest


def _gaps(groups,start,end):
    selected=[(max(start,g['start_s']),min(end,g['end_s'])) for g in groups if g['start_s']<end and g['end_s']>start]
    internal=[max(0.,b[0]-a[1]) for a,b in zip(selected,selected[1:])]
    censored=([max(0.,selected[0][0]-start)]+internal+[max(0.,end-selected[-1][1])]) if selected else [end-start]
    starts=[b[0]-a[0] for a,b in zip(selected,selected[1:])]
    return {'mean_internal_gap_h':mean(internal)/3600 if internal else None,
            'max_internal_gap_h':max(internal)/3600 if internal else None,
            'max_gap_with_censored_edges_h':max(censored)/3600,
            'max_start_to_start_h':max(starts)/3600 if starts else None,
            'internal_gaps_count':len(internal),'opportunities_overlapping_period':len(selected)}


def analyze_period(windows,facilities,epoch_utc,start_s,end_s,*,local_calendar_year=None,
                   denominator_days=None,available_start_s=0.,available_end_s=None):
    """Return per-site P/U, daily rows and correctly denominated aggregate stats.

    local_calendar_year fixes exactly that year's KST dates. This can exclude
    starts in the UTC horizon's final partial next-year KST date. For ordinary
    90-day UTC intervals, report all 91 touched KST dates and full/partial-day
    histograms separately. Normalization remains 90 physical days.
    """
    epoch=_epoch(epoch_utc);start,end=float(start_s),float(end_s)
    if not math.isfinite(start+end) or end<=start:raise ValueError('invalid period')
    normalization=(end-start)/DAY if denominator_days is None else float(denominator_days)
    if not normalization>0:raise ValueError('positive day denominator required')
    available_end=end if available_end_s is None else float(available_end_s)
    available_start=float(available_start_s)
    template=_daily_calendar(epoch,start,end,local_calendar_year,available_start,available_end)
    daily_index={r['date_kst']:i for i,r in enumerate(template)}
    by_site=defaultdict(list)
    for w in windows:by_site[w['facility_id']].append(w)
    per_site=[];daily_rows=[]
    for facility in facilities:
        fid=facility['facility_id'];raw=by_site[fid]
        daily=[dict(r,facility_id=fid) for r in template]
        row={'facility_id':fid,'name':facility.get('name',fid),'raw_satellite_accesses_starting_in_period':sum(start<=float(w['start_s'])<end for w in raw)}
        for style in ['P','U']:
            key=style.lower();groups=merge_accesses(raw,style)
            eligible=[g for g in groups if start<=g['start_s']<end]
            selected=[];outside_calendar=0
            for group in eligible:
                ds=_date_at(epoch,group['start_s']).isoformat()
                if ds in daily_index:
                    selected.append(group);daily[daily_index[ds]][key+'_count']+=1
                else:outside_calendar+=1
            row[key+'_count']=len(selected);row[key+'_per_day']=len(selected)/normalization
            row[key+'_starts_excluded_by_calendar_year']=outside_calendar
            full=[d for d in daily if d['full_24h_coverage']]
            row[key+'_daily_hist_all_dates']=_histogram(daily,key+'_count')
            row[key+'_daily_hist_full_days']=_histogram(full,key+'_count')
            row[key+'_days_at_least_one']=_fraction(sum(d[key+'_count']>=1 for d in daily),len(daily))
            row[key+'_days_at_least_two']=_fraction(sum(d[key+'_count']>=2 for d in daily),len(daily))
            row[key+'_full_days_at_least_one']=_fraction(sum(d[key+'_count']>=1 for d in full),len(full))
            row[key+'_full_days_at_least_two']=_fraction(sum(d[key+'_count']>=2 for d in full),len(full))
            row[key+'_longest_zero_run_dates']=_zero_run(daily,key+'_count')
            row[key+'_longest_zero_run_full_days']=_zero_run(full,key+'_count')
            row[key+'_gaps']=_gaps(groups,max(start,available_start),min(end,available_end))
            row[key+'_dwell_opportunity_counts']={str(int(t)):sum(g['max_single_access_dwell_s']>=t for g in selected) for t in DWELL_TIERS}
            row[key+'_dwell_opportunities_per_day']={t:n/normalization for t,n in row[key+'_dwell_opportunity_counts'].items()}
        per_site.append(row);daily_rows.extend(daily)
    aggregate={'site_count':len(per_site),'calendar_dates_per_site':len(template),
               'full_24h_days_per_site':sum(d['full_24h_coverage'] for d in template),
               'partial_kst_dates':[{'date_kst':d['date_kst'],'covered_hours':d['covered_hours']} for d in template if not d['full_24h_coverage']],
               'covered_hours_per_site':sum(d['covered_hours'] for d in template)}
    full_daily=[d for d in daily_rows if d['full_24h_coverage']]
    for style in ['p','u']:
        aggregate[style+'_count_total']=sum(r[style+'_count'] for r in per_site)
        aggregate[style+'_mean_per_day']=aggregate[style+'_count_total']/(len(per_site)*normalization) if per_site else None
        aggregate[style+'_daily_hist_site_dates']=_histogram(daily_rows,style+'_count')
        aggregate[style+'_daily_hist_full_site_days']=_histogram(full_daily,style+'_count')
        aggregate[style+'_days_at_least_one']=_fraction(sum(d[style+'_count']>=1 for d in daily_rows),len(daily_rows))
        aggregate[style+'_days_at_least_two']=_fraction(sum(d[style+'_count']>=2 for d in daily_rows),len(daily_rows))
        zeros=[r[style+'_longest_zero_run_dates'] for r in per_site]
        gaps=[r[style+'_gaps']['max_gap_with_censored_edges_h'] for r in per_site]
        aggregate[style+'_longest_zero_run_dates_max']=max(zeros) if zeros else None
        aggregate[style+'_longest_zero_run_dates_mean']=mean(zeros) if zeros else None
        aggregate[style+'_max_censored_gap_h']=max(gaps) if gaps else None
        aggregate[style+'_dwell_mean_opportunities_per_day']={str(int(t)):sum(r[style+'_dwell_opportunity_counts'][str(int(t))] for r in per_site)/(len(per_site)*normalization) if per_site else None for t in DWELL_TIERS}
    period={'epoch_utc':epoch.isoformat(),'start_s':start,'end_s':end,'duration_days':(end-start)/DAY,
            'normalization_days':normalization,'local_calendar_year':local_calendar_year,
            'start_utc':(epoch+timedelta(seconds=start)).isoformat(),'end_utc_exclusive':(epoch+timedelta(seconds=end)).isoformat(),
            'available_start_s':available_start,'available_end_s':available_end,
            'daily_timezone':'UTC+09:00','daily_membership':'opportunity start date',
            'opportunity_count_filter':'merge all accesses, then require start in [start_s,end_s) and selected KST calendar',
            'histogram_3_label':'3 or more','gaps':'previous opportunity end to next start; censored edges also reported',
            'dwell_tier_rule':'original P/U opportunity has at least one same-satellite member access of duration >=tier; never use group span as stare dwell'}
    return {'period':period,'per_site':per_site,'aggregate':aggregate,'daily_rows':daily_rows}


def _rng(seed,site,scenario,rep):
    text=f'{int(seed)}|{site}|{scenario}|{rep}'.encode('utf-8')
    return random.Random(int.from_bytes(hashlib.sha256(text).digest()[:16],'big'))


def simulate_clouds(windows,facilities,epoch_utc,start_s,end_s,*,local_calendar_year=2025,
                    probabilities=(.3,.5),repetitions=20,seed=20261114,cloudy_run_lengths=(3,5),
                    denominator_days=None,available_start_s=0.,available_end_s=None):
    """Assumed clear Bernoulli opportunities or stationary two-state cloudy days.

    Markov state is one state per KST day; all opportunities on that day share
    it. P(cloudy->clear)=1/L, P(clear->cloudy)=(1-p)/(p*L), hence stationary
    clear fraction p and mean cloudy run length L days. No weather data used.
    """
    epoch=_epoch(epoch_utc);start,end=float(start_s),float(end_s)
    normal=(end-start)/DAY if denominator_days is None else float(denominator_days)
    available_end=end if available_end_s is None else float(available_end_s)
    template=_daily_calendar(epoch,start,end,local_calendar_year,float(available_start_s),available_end)
    dates=[d['date_kst'] for d in template];date_set=set(dates);by_site=defaultdict(list)
    for w in windows:by_site[w['facility_id']].append(w)
    scenarios=[]
    for p in probabilities:
        p=float(p)
        if not 0<p<1:raise ValueError('clear probability must lie in (0,1)')
        scenarios.append(('independent_opportunity',p,None))
        for length in cloudy_run_lengths:
            length=float(length);clear_to_cloud=(1-p)/(p*length)
            if length<1 or not 0<=clear_to_cloud<=1:raise ValueError('invalid stationary daily transition parameters')
            scenarios.append(('daily_markov',p,length))
    repetition_rows=[];summaries=[]
    for facility in facilities:
        fid=facility['facility_id']
        opportunities=[g for g in merge_accesses(by_site[fid],'P') if start<=g['start_s']<end and _date_at(epoch,g['start_s']).isoformat() in date_set]
        for model,p,length in scenarios:
            scenario=f'{model}:clear={p:.12g}:cloud_run={length}'
            selected_rows=[]
            for rep in range(int(repetitions)):
                rng=_rng(seed,fid,scenario,rep)
                if model=='independent_opportunity':clear=[g for g in opportunities if rng.random()<p]
                else:
                    state=rng.random()<p;states={}
                    for i,ds in enumerate(dates):
                        if i:
                            state=(rng.random()>((1-p)/(p*length))) if state else (rng.random()<1/length)
                        states[ds]=state
                    clear=[g for g in opportunities if states[_date_at(epoch,g['start_s']).isoformat()]]
                daily=Counter(_date_at(epoch,g['start_s']).isoformat() for g in clear)
                rolling_total=max(0,len(dates)-6)
                rolling_success=sum(any(daily[d] for d in dates[i:i+7]) for i in range(rolling_total))
                gaps=_gaps(clear,max(start,float(available_start_s)),min(end,available_end))
                row={'facility_id':fid,'model':model,'clear_probability_assumption':p,'mean_cloudy_run_days':length,
                     'repetition':rep,'seed':int(seed),'opportunities':len(opportunities),'clear_opportunities':len(clear),
                     'clear_opportunities_per_day':len(clear)/normal,
                     'max_internal_clear_gap_h':gaps['max_internal_gap_h'],
                     'max_censored_clear_gap_h':gaps['max_gap_with_censored_edges_h'],
                     'max_clear_start_to_start_h':gaps['max_start_to_start_h'],
                     'rolling_7day_successes':rolling_success,'rolling_7day_trials':rolling_total,
                     'rolling_7day_percent':100*rolling_success/rolling_total if rolling_total else None}
                repetition_rows.append(row);selected_rows.append(row)
            internal=[r['max_internal_clear_gap_h'] for r in selected_rows if r['max_internal_clear_gap_h'] is not None]
            starts=[r['max_clear_start_to_start_h'] for r in selected_rows if r['max_clear_start_to_start_h'] is not None]
            successes=sum(r['rolling_7day_successes'] for r in selected_rows);trials=sum(r['rolling_7day_trials'] for r in selected_rows)
            summaries.append({'facility_id':fid,'model':model,'clear_probability_assumption':p,'mean_cloudy_run_days':length,
                              'repetitions':int(repetitions),'base_P_opportunities':len(opportunities),
                              'clear_opportunities_per_day_mean':mean(r['clear_opportunities_per_day'] for r in selected_rows),
                              'clear_opportunities_per_day_min':min(r['clear_opportunities_per_day'] for r in selected_rows),
                              'clear_opportunities_per_day_max':max(r['clear_opportunities_per_day'] for r in selected_rows),
                              'realized_clear_fraction':_fraction(sum(r['clear_opportunities'] for r in selected_rows),len(opportunities)*int(repetitions)),
                              'median_longest_internal_clear_gap_h':median(internal) if internal else None,
                              'internal_gap_repetitions_with_at_least_two_observations':len(internal),
                              'median_longest_censored_clear_gap_h':median(r['max_censored_clear_gap_h'] for r in selected_rows),
                              'median_longest_clear_start_to_start_h':median(starts) if starts else None,
                              'probability_at_least_one_clear_in_7day_window':_fraction(successes,trials)})
    aggregate_summaries=[]
    for model,p,length in scenarios:
        rows=[r for r in repetition_rows if r['model']==model and r['clear_probability_assumption']==p and r['mean_cloudy_run_days']==length]
        if not rows:continue
        internal=[r['max_internal_clear_gap_h'] for r in rows if r['max_internal_clear_gap_h'] is not None]
        successes=sum(r['rolling_7day_successes'] for r in rows);trials=sum(r['rolling_7day_trials'] for r in rows)
        aggregate_summaries.append({'model':model,'clear_probability_assumption':p,'mean_cloudy_run_days':length,
                                    'site_count':len(facilities),'site_repetition_count':len(rows),
                                    'clear_opportunities_count':sum(r['clear_opportunities'] for r in rows),
                                    'opportunity_trials':sum(r['opportunities'] for r in rows),
                                    'clear_opportunities_per_day_mean':mean(r['clear_opportunities_per_day'] for r in rows),
                                    'realized_clear_fraction':_fraction(sum(r['clear_opportunities'] for r in rows),sum(r['opportunities'] for r in rows)),
                                    'median_longest_internal_clear_gap_h':median(internal) if internal else None,
                                    'internal_gap_site_repetitions_with_at_least_two_observations':len(internal),
                                    'median_longest_censored_clear_gap_h':median(r['max_censored_clear_gap_h'] for r in rows),
                                    'gap_aggregation_scope':'median across site-by-repetition maxima, not a constellation-wide global union',
                                    'probability_at_least_one_clear_in_7day_window':_fraction(successes,trials)})
    return {'metadata':{'seed':int(seed),'random_engine':'Python random.Random MT19937, SHA256-derived site/scenario/repetition substreams',
                        'assumption':'Synthetic cloud probabilities only; not weather observations or climatology',
                        'opportunity_style':'P; one Bernoulli draw per merged opportunity in independent variant',
                        'markov':'stationary initial day; one state per KST day; cloudy->clear=1/L, clear->cloudy=(1-p)/(p*L)',
                        'calendar_dates_per_repetition':len(dates),'rolling_7day_windows_per_repetition':max(0,len(dates)-6),
                        'rolling_membership':'7 consecutive KST calendar dates, clear opportunity starts; first partial day retained and flagged',
                        'partial_kst_dates':[{'date_kst':d['date_kst'],'covered_hours':d['covered_hours']} for d in template if not d['full_24h_coverage']],
                        'normalization_days':normal,'start_s':start,'end_s':end},
            'per_site_summaries':summaries,'aggregate_summaries':aggregate_summaries,'repetition_rows':repetition_rows}
