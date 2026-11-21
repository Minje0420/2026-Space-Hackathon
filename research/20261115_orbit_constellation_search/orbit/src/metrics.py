"""Finite-horizon geometric metrics, separate from interface artifacts."""
import numpy as np


def union_intervals(intervals):
    merged = []
    for start,end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(end,merged[-1][1])
        else:
            merged.append([float(start),float(end)])
    return merged


def facility_metrics(windows, mission):
    duration = mission['duration_s']
    target = mission['constraints']['stare_duration_target_s']
    rows=[]
    for facility in mission['facilities']:
        selected=[w for w in windows if w['facility_id']==facility['facility_id']]
        merged=union_intervals([(w['start_s'],w['end_s']) for w in selected])
        internal=[b[0]-a[1] for a,b in zip(merged,merged[1:])]
        censored=([merged[0][0]]+internal+[duration-merged[-1][1]]) if merged else [duration]
        horizon=7*86400.
        if duration < horizon:
            rolling=None
        elif duration == horizon:
            rolling=float(bool(merged))
        else:
            covered=union_intervals([(max(0,a-horizon),min(duration-horizon,b)) for a,b in merged
                                     if max(0,a-horizon)<min(duration-horizon,b)])
            rolling=sum(b-a for a,b in covered)/(duration-horizon)
        qualifying=[w for w in selected if w['end_s']-w['start_s']>=target]
        rows.append({'facility_id':facility['facility_id'],'name':facility['name'],
                     'satellite_opportunities':len(selected),'union_opportunities':len(merged),
                     'satellite_opportunities_per_day':len(selected)*86400/duration,
                     'union_opportunities_per_day':len(merged)*86400/duration,
                     'mean_internal_gap_s':float(np.mean(internal)) if internal else None,
                     'max_internal_gap_s':max(internal) if internal else None,
                     'mean_gap_with_censored_edges_s':float(np.mean(censored)),
                     'max_gap_with_censored_edges_s':max(censored),
                     'single_satellite_stare_opportunities':len(qualifying),
                     'union_stare_opportunities':sum(b-a>=target for a,b in merged),
                     'rolling_7day_access_fraction':rolling,
                     'satellite_counts':{s['satellite_id']:sum(w['satellite_id']==s['satellite_id'] for w in selected)
                                         for s in mission['satellites']},
                     'union_intervals_s':merged})
    return rows
