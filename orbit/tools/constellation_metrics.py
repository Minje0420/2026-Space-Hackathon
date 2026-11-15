"""Constellation passes, visits and exact uniform-arrival P-start latency.

Pure interval/statistics code. It imports no dynamics, frames or prior-run code.
The input is the complete raw satellite/site window list, including look-ahead.
"""
from __future__ import annotations

from bisect import bisect_left
from calendar import monthrange
from collections import Counter,defaultdict
from datetime import date,datetime,timedelta,timezone
from math import ceil,isfinite
from statistics import mean,median
import hashlib
import json

DAY=86400.0
KST=timezone(timedelta(hours=9))
TIERS={'any':0.,'25_percent':.25,'50_percent':.50,'75_percent':.75}
CLASSES={'A_original','A','B','C_future','SSO_reference','650_reference',
         'B_reference','historical_reference_outside_search'}


def _epoch(value):return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(timezone.utc)
def _fraction(count,denominator):
    return {'count':count,'denominator':denominator,'fraction':count/denominator if denominator else None,
            'percent':100*count/denominator if denominator else None}
def _quantile(values,p):
    values=sorted(values)
    if not values:return None
    k=(len(values)-1)*p;lo=int(k);hi=min(lo+1,len(values)-1)
    return values[lo]+(values[hi]-values[lo])*(k-lo)
def _distribution(values):
    values=list(values)
    return {'count':len(values),'minimum':min(values) if values else None,
            'median':median(values) if values else None,'p90':_quantile(values,.9),
            'maximum':max(values) if values else None,'mean':mean(values) if values else None}


def union_intervals(intervals):
    merged=[]
    for left,right in sorted((float(a),float(b)) for a,b in intervals):
        if not isfinite(left+right) or right<left:raise ValueError('Invalid interval')
        if not merged or left>merged[-1][1]:merged.append([left,right])
        else:merged[-1][1]=max(merged[-1][1],right)
    return merged


def _id(prefix,parts):
    payload=json.dumps(parts,separators=(',',':'),ensure_ascii=True).encode()
    return prefix+'-'+hashlib.sha256(payload).hexdigest()[:24]


def build_passes(windows,facilities,*,run_id='unspecified',site_set='sites',candidate_class='A_original'):
    if candidate_class not in CLASSES:raise ValueError('Unrecognized candidate class')
    ids={str(f['facility_id']) for f in facilities};n=len(ids)
    if not n:raise ValueError('At least one site required')
    if n!=len(facilities):raise ValueError('Duplicate site identifiers')
    grouped=defaultdict(list)
    for index,w in enumerate(windows):
        if str(w['facility_id']) not in ids:continue
        left,right=float(w['start_s']),float(w['end_s'])
        if not isfinite(left+right) or right<=left:raise ValueError('Nonfinite or nonpositive access')
        row=dict(w,start_s=left,end_s=right)
        row['window_id']=str(row.get('window_id',f'row-{index}'))
        grouped[str(row['satellite_id'])].append(row)
    result=[]
    for satellite,rows in sorted(grouped.items()):
        groups=[];members=[];end=None
        for row in sorted(rows,key=lambda x:(x['start_s'],x['end_s'],x['window_id'])):
            if members and row['start_s']-end>=600.:
                groups.append(members);members=[];end=None
            members.append(row);end=max(end,row['end_s']) if end is not None else row['end_s']
        if members:groups.append(members)
        for members in groups:
            intervals=union_intervals((r['start_s'],r['end_s']) for r in members)
            sites=sorted({str(r['facility_id']) for r in members});parents=[r['window_id'] for r in members]
            item={'pass_id':_id('PASS',[run_id,site_set,satellite,parents]),'source_run_id':run_id,
                  'candidate_class':candidate_class,'site_set':site_set,'satellite_id':satellite,
                  'start_s':members[0]['start_s'],'end_s':max(r['end_s'] for r in members),
                  'span_s':max(r['end_s'] for r in members)-members[0]['start_s'],
                  'visible_time_s':sum(b-a for a,b in intervals),'unique_site_count':len(sites),
                  'site_count':n,'unique_site_fraction':len(sites)/n,'access_count':len(members),
                  'facility_ids':sites,'member_window_ids':parents,'visible_intervals':intervals}
            for tier,fraction in TIERS.items():item['tier_'+tier]=len(sites)>=(max(1,ceil(fraction*n)))
            result.append(item)
    return sorted(result,key=lambda x:(x['start_s'],x['satellite_id'],x['pass_id']))


def build_visits(passes,tier='any'):
    if tier not in TIERS:raise ValueError('Unknown tier')
    selected=sorted([p for p in passes if p['tier_'+tier]],key=lambda x:(x['start_s'],x['pass_id']))
    groups=[];members=[];last_start=None
    for item in selected:
        if members and item['start_s']-last_start>=1800.:
            groups.append(members);members=[]
        members.append(item);last_start=item['start_s']
    if members:groups.append(members)
    result=[]
    for members in groups:
        intervals=union_intervals(i for p in members for i in p['visible_intervals'])
        sites=sorted({s for p in members for s in p['facility_ids']})
        result.append({'visit_id':_id('VISIT',[tier,[p['pass_id'] for p in members]]),
                       'source_run_id':members[0]['source_run_id'],'candidate_class':members[0]['candidate_class'],
                       'site_set':members[0]['site_set'],'tier':tier,'start_s':members[0]['start_s'],
                       'end_s':max(p['end_s'] for p in members),'pass_count':len(members),
                       'visible_time_s':sum(b-a for a,b in intervals),'unique_site_count':len(sites),
                       'facility_ids':sites,'satellite_ids':sorted({p['satellite_id'] for p in members}),
                       'parent_pass_ids':[p['pass_id'] for p in members],'visible_intervals':intervals})
    return result


def _day_template(epoch,start,end,calendar_year,available_start,available_end):
    if calendar_year:
        first=date(calendar_year,1,1);last=date(calendar_year+1,1,1)
    else:
        first=(epoch+timedelta(seconds=start)).astimezone(KST).date()
        last=(epoch+timedelta(seconds=end-1e-6)).astimezone(KST).date()+timedelta(days=1)
    rows=[];current=first
    while current<last:
        day_start=(datetime.combine(current,datetime.min.time(),tzinfo=KST).astimezone(timezone.utc)-epoch).total_seconds()
        covered=max(0.,min(day_start+DAY,end,available_end)-max(day_start,start,available_start))
        rows.append({'date_kst':current.isoformat(),'covered_hours':covered/3600.,'full_24h_coverage':abs(covered-DAY)<1e-6})
        current+=timedelta(days=1)
    return rows


def _in_period(item,epoch,start,end,calendar_year):
    t=item['start_s']
    return start<=t<end and (not calendar_year or (epoch+timedelta(seconds=t)).astimezone(KST).year==calendar_year)


def _event_statistics(events,epoch,start,end,calendar_year,available_start,available_end,normalization_days,kind):
    events=[p for p in events if _in_period(p,epoch,start,end,calendar_year)]
    template=_day_template(epoch,start,end,calendar_year,available_start,available_end)
    counts=Counter((epoch+timedelta(seconds=e['start_s'])).astimezone(KST).date().isoformat() for e in events)
    daily=[dict(d,count=counts[d['date_kst']]) for d in template]
    histogram={str(i):_fraction(sum(min(d['count'],4)==i for d in daily),len(daily)) for i in range(5)}
    longest=0;current=0
    for row in daily:
        current=current+1 if row['count']==0 else 0;longest=max(longest,current)
    intervals=union_intervals((max(start,a),min(end,b)) for e in events for a,b in e['visible_intervals'] if min(end,b)>max(start,a))
    gaps=[b[0]-a[1] for a,b in zip(intervals,intervals[1:])]
    edges=[intervals[0][0]-start,end-intervals[-1][1]] if intervals else [end-start]
    return {'kind':kind,'count':len(events),'per_day':len(events)/normalization_days,
            'visible_time_s':_distribution(e['visible_time_s'] for e in events),
            'unique_site_count':_distribution(e['unique_site_count'] for e in events),
            'daily_histogram':histogram,'days_at_least_one':_fraction(sum(d['count']>=1 for d in daily),len(daily)),
            'daily_histogram_4_label':'4 or more',
            'days_at_least_two':_fraction(sum(d['count']>=2 for d in daily),len(daily)),
            'longest_zero_run_dates':longest,'internal_visible_gap_s':_distribution(gaps),
            'maximum_gap_with_censored_edges_s':max(gaps+edges),
            'capacity_illustration':({'assumed_inspections_per_pass':[4,5],
                 'assumed_inspections_total':[4*len(events),5*len(events)],
                 'unique_site_limited_assumed_inspections_total':[sum(min(k,e['unique_site_count']) for e in events) for k in [4,5]],
                 'not_scheduling_or_imaging_success':True,
                 'requires_enough_distinct_targets_for_uncapped_total':True} if kind=='satellite_pass' else
                 {'not_applicable':'The4to5 assumption is per satellite pass, not per constellation visit.'})},daily


def point_opportunity_starts(windows,facility_id):
    intervals=sorted((float(w['start_s']),float(w['end_s'])) for w in windows if str(w['facility_id'])==str(facility_id))
    groups=[]
    for left,right in intervals:
        if not isfinite(left+right) or right<=left:raise ValueError('Invalid point access')
        if not groups or left-groups[-1][1]>=1800.:groups.append([left,right])
        else:groups[-1][1]=max(groups[-1][1],right)
    return [x[0] for x in groups]


def _inverse_mixture(intervals,target):
    """Inverse unnormalised CDF sum(clamp(x-low,0,high-low))."""
    if target<0:raise ValueError('Negative CDF target')
    events=defaultdict(float)
    for low,high in intervals:
        if high>low:events[low]+=1.;events[high]-=1.
    if not events:return None
    previous=min(events);mass=0.;slope=0.
    for point in sorted(events):
        increment=slope*(point-previous)
        if slope>0 and target<=mass+increment+1e-8:return previous+max(0.,target-mass)/slope
        mass+=increment;slope+=events[point];previous=point
    return previous if abs(target-mass)<=1e-7 else None


def _latency_segments(starts,start,end,available_end):
    if end<=start or end>available_end+1e-6:raise ValueError('Arrival period outside known forward horizon')
    starts=sorted(set(float(s) for s in starts if s<=available_end))
    left=start;known=[]
    for upcoming in starts[bisect_left(starts,start):]:
        right=min(end,upcoming)
        if right>left:known.append((upcoming-right,upcoming-left));left=right
        if upcoming>=end:break
    censored=[]
    if left<end:censored=[(available_end-end,available_end-left)]
    return known,censored


def _latency_statistics(known,censored,arrival_seconds):
    known_mass=sum(b-a for a,b in known);censored_mass=sum(b-a for a,b in censored)
    if abs(known_mass+censored_mass-arrival_seconds)>max(1e-5,arrival_seconds*1e-12):raise ValueError('Latency probability mass lost')
    answer={'arrival_seconds':arrival_seconds,'known_next_start_arrival_seconds':known_mass,
            'right_censored_arrival_seconds':censored_mass,'right_censored_percent':100*censored_mass/arrival_seconds,
            'quantile_method':'exact piecewise-linear CDF of continuous uniform arrival time',
            'maximum_interpretation':'essential supremum; endpoints of zero probability do not change the distribution',
            'status':'exact' if censored_mass==0 else 'right_censored'}
    for name,p in [('median_s',.5),('p90_s',.9)]:
        lower=_inverse_mixture(known+censored,p*arrival_seconds);upper=_inverse_mixture(known,p*arrival_seconds)
        exact=upper is not None and abs(lower-upper)<1e-6
        answer[name]=upper if exact else None
        answer[name+'_bounds']={'lower':lower,'upper':upper,'identified':exact}
    max_known=max((b for a,b in known),default=0.)
    answer['maximum_s']=max_known if censored_mass==0 else None
    answer['maximum_s_bounds']={'lower':max([max_known]+[b for a,b in censored]),
                                'upper':max_known if censored_mass==0 else None,'identified':censored_mass==0}
    answer['mean_s']=sum((b*b-a*a)/2 for a,b in known)/arrival_seconds if censored_mass==0 else None
    return answer


def latency_statistics(starts,start,end,*,available_end_s):
    known,censored=_latency_segments(starts,float(start),float(end),float(available_end_s))
    return _latency_statistics(known,censored,float(end)-float(start))


def _covers(intervals,start,end):
    return any(a<=start and b>=end for a,b in union_intervals(intervals))


def analyze_constellation(windows,facilities,epoch_utc,start_s,end_s,*,calendar_year=None,
                          available_start_s=0.,available_end_s=None,run_id='unspecified',site_set='sites',
                          candidate_class='A_original',known_no_access_intervals=(),include_months=True):
    """Primary API; returns auditable rows and summary without writing files.

    Counts retain the prior UTC-horizon+KST-date convention. Uniform request
    times instead cover the complete KST calendar year/month by explicit rule.
    The unpropagated first9h requires a separately verified no-access interval.
    """
    windows=list(windows);facilities=list(facilities);epoch=_epoch(epoch_utc)
    start,end=float(start_s),float(end_s)
    if not end>start:raise ValueError('Positive period required')
    available_end=float(available_end_s if available_end_s is not None else end)
    passes=build_passes(windows,facilities,run_id=run_id,site_set=site_set,candidate_class=candidate_class)
    visits={tier:build_visits(passes,tier) for tier in TIERS}
    periods=[('year' if calendar_year else 'period',start,end,calendar_year,(end-start)/DAY)]
    if calendar_year and include_months:
        for month in range(1,13):
            a=datetime(calendar_year,month,1,tzinfo=KST).astimezone(timezone.utc)
            b=datetime(calendar_year+1,1,1,tzinfo=KST).astimezone(timezone.utc) if month==12 else datetime(calendar_year,month+1,1,tzinfo=KST).astimezone(timezone.utc)
            periods.append((f'm_{month:02d}',(a-epoch).total_seconds(),(b-epoch).total_seconds(),None,float(monthrange(calendar_year,month)[1])))
    by_site=defaultdict(list)
    for row in windows:by_site[str(row['facility_id'])].append(row)
    starts_by_site={str(f['facility_id']):point_opportunity_starts(by_site[str(f['facility_id'])],f['facility_id']) for f in facilities}
    all_statistics={};daily_rows=[];latency_rows=[]
    for label,a,b,year,days in periods:
        result={'period':{'epoch_utc':epoch_utc,'start_s':a,'end_s':b,'normalization_days':days,
                         'calendar_year':year,'available_start_s':available_start_s,'available_end_s':available_end},
                'source_run_id':run_id,'site_set':site_set,'candidate_class':candidate_class,'site_count':len(facilities),'tiers':{}}
        for tier in TIERS:
            p,daily=_event_statistics([p for p in passes if p['tier_'+tier]],epoch,a,b,year,available_start_s,available_end,days,'satellite_pass')
            v,vdaily=_event_statistics(visits[tier],epoch,a,b,year,available_start_s,available_end,days,'constellation_visit')
            result['tiers'][tier]={'minimum_sites':max(1,ceil(TIERS[tier]*len(facilities))),'passes':p,'visits':v}
            for kind,rows in [('pass',daily),('visit',vdaily)]:
                daily_rows.extend(dict(row,period=label,tier=tier,kind=kind,source_run_id=run_id,site_set=site_set,candidate_class=candidate_class) for row in rows)
        if year:
            la=(datetime(year,1,1,tzinfo=KST).astimezone(timezone.utc)-epoch).total_seconds()
            lb=(datetime(year+1,1,1,tzinfo=KST).astimezone(timezone.utc)-epoch).total_seconds()
        else:la,lb=a,b
        if la<available_start_s and not _covers(known_no_access_intervals,la,available_start_s):
            raise ValueError('Unpropagated arrival prefix needs a verified no-access interval')
        per_site=[];known_all=[];censored_all=[]
        for facility in facilities:
            fid=str(facility['facility_id']);known,censored=_latency_segments(starts_by_site[fid],la,lb,available_end)
            latency=_latency_statistics(known,censored,lb-la)
            row=dict(latency,facility_id=fid,name=facility.get('name',fid),period=label,
                     arrival_start_s=la,arrival_end_s=lb,source_run_id=run_id,site_set=site_set,candidate_class=candidate_class)
            per_site.append(row);latency_rows.append(row);known_all.extend(known);censored_all.extend(censored)
        pooled=_latency_statistics(known_all,censored_all,len(facilities)*(lb-la))
        result['latency']={'definition':'next per-site P START after continuous uniform request arrival; active access does not imply zero wait',
                           'arrival_start_s':la,'arrival_end_s':lb,'known_horizon_s':available_end,
                           'known_no_access_intervals':list(known_no_access_intervals),
                           'pooled_equal_site_uniform_time':pooled,'per_site':per_site,
                           'mean_site_median_s':mean(x['median_s'] for x in per_site) if all(x['median_s'] is not None for x in per_site) else None,
                           'mean_site_p90_s':mean(x['p90_s'] for x in per_site) if all(x['p90_s'] is not None for x in per_site) else None}
        all_statistics[label]=result
    selected=[p for p in passes if _in_period(p,epoch,start,end,calendar_year)]
    selected_visits=[v for tier in TIERS for v in visits[tier] if _in_period(v,epoch,start,end,calendar_year)]
    return {'statistics':all_statistics,'pass_rows':selected,'visit_rows':selected_visits,
            'daily_rows':daily_rows,'latency_rows':latency_rows}
