"""Original (unquantized) problem: independent exhaustive Decimal oracle.

This is separate from both CP-SAT and the integer search. It never imports
production Planner, quantize, or any solver extension/ranking helper.
"""
from collections import defaultdict
from decimal import Decimal
from itertools import permutations
import time


def solve(request, inputs, max_windows=9, max_permutations=1000000):
    started=time.perf_counter(); D=lambda x:Decimal(str(x))
    p=request['parameters']; constraints=request['mission']['constraints']; candidates=defaultdict(list)
    budgets=defaultdict(list); tracking={r['window_id']:r for r in inputs['tracking_capability']}
    for row in inputs['energy_budget']: budgets[row['satellite_id']].append(row)
    feedback=inputs.get('power_assessment'); blocked=set()
    if feedback and (feedback['feasible'] is False or feedback['requires_replan']):
        blocked={v['satellite_id'] for v in feedback['violations']} or {s['satellite_id'] for s in request['mission']['satellites']}
    for w in inputs['observation_windows']:
        wid=w['window_id']; sat=w['satellite_id']; override=p.get('window_parameters',{}).get(wid,{})
        dur=D(override.get('requested_duration_s',p.get('requested_duration_s',constraints['stare_duration_target_s'])))
        if sat in blocked or wid in p.get('failed_window_ids',[]) or wid in p.get('unavailable_window_ids',[]): continue
        if w['cloud_fraction']>p.get('max_cloud_fraction',0.5) or w['off_nadir_max_deg']>constraints['off_nadir_max_deg'] or w['sun_elevation_min_deg']<constraints['min_sun_elevation_deg']: continue
        if wid not in tracking or dur>D(tracking[wid]['max_tracking_s']) or sat not in budgets: continue
        earliest=max(D(w['start_s']),D(p.get('replan_time_s',0)),min(D(b['time_s']) for b in budgets[sat]))
        latest=min(D(w['end_s']),max(D(b['time_s']) for b in budgets[sat]))
        if dur<=0 or earliest+dur>latest: continue
        data=p.get('facility_priorities',{}).get(w['facility_id'],{}); weights=dict(base=1,risk=1,age=1,repair=5)
        weights.update(p.get('priority_weights',{}))
        age=(D(p.get('replan_time_s',0))-D(data['last_observed_s']))/D(p.get('age_scale_s',86400)) if 'last_observed_s' in data else D(0)
        reward=D(weights['base'])*D(data.get('base_priority',1))+D(weights['risk'])*D(data.get('risk_score',0))+D(weights['age'])*age+D(weights['repair'])*int(data.get('repair_confirmation',False))
        watts=D(override.get('observation_extra_power_w',p.get('observation_extra_power_w',20)))
        candidates[sat].append(dict(wid=wid,start=earliest,end=latest,duration=dur,energy=watts*dur/D(3600),reward=reward))
    if any(len(rows)>max_windows for rows in candidates.values()):
        return dict(status='NOT_RUN',reason='original_decimal_window_limit',objective=None,elapsed_s=time.perf_counter()-started)
    moves={(r['satellite_id'],r['from_window_id'],r['to_window_id']):r for r in inputs['maneuver_estimates']}
    reward_total=D(0); schedules={}; count=0
    for sat,rows in sorted(candidates.items()):
        cap=max(D(0),min(D(b['usable_energy_wh']) for b in budgets[sat])-D(p.get('energy_reserve_wh',0)))
        best=D(0); best_path=[]
        for size in range(1,len(rows)+1):
            for sequence in permutations(rows,size):
                count+=1
                if count>max_permutations:
                    return dict(status='UNKNOWN',reason='original_decimal_permutation_limit',objective=None,permutations=count,elapsed_s=time.perf_counter()-started)
                finish=D(p.get('replan_time_s',0)); energy=D(0); reward=D(0); previous=None; path=[]
                for c in sequence:
                    gap=D(0)
                    if previous is not None:
                        cost=moves.get((sat,previous,c['wid']))
                        if cost is None: break
                        gap=D(cost['duration_s'])+D(p.get('extra_settling_s',0)); energy+=D(cost['energy_wh'])
                    start=max(c['start'],finish+gap); finish=start+c['duration']; energy+=c['energy']; reward+=c['reward']
                    if finish>c['end'] or energy>cap: break
                    path.append(dict(window_id=c['wid'],start_s=str(start),end_s=str(finish))); previous=c['wid']
                else:
                    if reward>best: best=reward; best_path=path
        reward_total+=best; schedules[sat]=best_path
    return dict(status='OPTIMAL',objective=str(reward_total),schedule=schedules,permutations=count,
                elapsed_s=time.perf_counter()-started,scope='Original Decimal exact-duration problem; no quantization and no validation-only mandatory constraints.')
