"""Independent Decimal recheck of integer schedules against raw input rows."""
from collections import defaultdict
from decimal import Decimal


def audit_source(request,inputs,problem,schedule):
    if schedule is None: return dict(evaluated=False,violations=[],original_reward=None)
    D=lambda x:Decimal(str(x)); step=D(problem['time_step_s']); p=request['parameters']; windows={w['window_id']:w for w in inputs['observation_windows']}
    tracking={t['window_id']:t for t in inputs['tracking_capability']}; budgets=defaultdict(list)
    for b in inputs['energy_budget']: budgets[b['satellite_id']].append(b)
    moves={(m['satellite_id'],m['from_window_id'],m['to_window_id']):m for m in inputs['maneuver_estimates']}
    seen=set(); grouped=defaultdict(list); violations=[]; energy=defaultdict(Decimal); reward=D(0)
    feedback=inputs.get('power_assessment'); blocked=set()
    if feedback and (feedback['feasible'] is False or feedback['requires_replan']):
        blocked={v['satellite_id'] for v in feedback['violations']} or {s['satellite_id'] for s in request['mission']['satellites']}
    def fail(code,wid): violations.append(dict(code=code,window_id=wid))
    for row in schedule:
        wid=row['window_id']; sat=row['satellite_id']; w=windows.get(wid)
        if w is None: fail('RAW_UNKNOWN_WINDOW',wid); continue
        if wid in seen: fail('RAW_DUPLICATE_WINDOW',wid)
        seen.add(wid); start=D(row['start_tick'])*step; end=D(row['end_tick'])*step
        if sat!=w['satellite_id']: fail('RAW_SATELLITE_IDENTITY',wid)
        if not D(w['start_s'])<=start<end<=D(w['end_s']): fail('RAW_WINDOW',wid)
        if start<D(p.get('replan_time_s',0)): fail('RAW_PAST',wid)
        if sat in blocked: fail('RAW_FEEDBACK',wid)
        if wid in p.get('failed_window_ids',[]) or wid in p.get('unavailable_window_ids',[]): fail('RAW_UNAVAILABLE',wid)
        if w['cloud_fraction']>p.get('max_cloud_fraction',0.5): fail('RAW_CLOUD',wid)
        if w['off_nadir_max_deg']>request['mission']['constraints']['off_nadir_max_deg']: fail('RAW_OFF_NADIR',wid)
        if w['sun_elevation_min_deg']<request['mission']['constraints']['min_sun_elevation_deg']: fail('RAW_SUN',wid)
        override=p.get('window_parameters',{}).get(wid,{})
        duration=D(override.get('requested_duration_s',p.get('requested_duration_s',request['mission']['constraints']['stare_duration_target_s'])))
        if end-start<duration: fail('RAW_REQUESTED_MINIMUM_DURATION',wid)
        if wid not in tracking or end-start>D(tracking[wid]['max_tracking_s']): fail('RAW_TRACKING',wid)
        samples=budgets.get(sat,[])
        if not samples or not min(D(b['time_s']) for b in samples)<=start<end<=max(D(b['time_s']) for b in samples): fail('RAW_BUDGET_COVERAGE',wid)
        watts=D(override.get('observation_extra_power_w',p.get('observation_extra_power_w',20)))
        energy[sat]+=watts*(end-start)/D(3600)
        data=p.get('facility_priorities',{}).get(w['facility_id'],{}); weights={'base':1,'risk':1,'age':1,'repair':5}; weights.update(p.get('priority_weights',{}))
        age=(D(p.get('replan_time_s',0))-D(data['last_observed_s']))/D(p.get('age_scale_s',86400)) if 'last_observed_s' in data else D(0)
        reward+=D(weights['base'])*D(data.get('base_priority',1))+D(weights['risk'])*D(data.get('risk_score',0))+D(weights['age'])*age+D(weights['repair'])*int(data.get('repair_confirmation',False))
        grouped[sat].append((start,end,wid))
    for sat,rows in grouped.items():
        rows.sort()
        for a,b in zip(rows,rows[1:]):
            if a[1]>b[0]: fail('RAW_OVERLAP',b[2])
            move=moves.get((sat,a[2],b[2]))
            if move is None: fail('RAW_MISSING_DIRECTED_COST',b[2])
            else:
                if b[0]-a[1]<D(move['duration_s'])+D(p.get('extra_settling_s',0)): fail('RAW_MANEUVER_SETTLING',b[2])
                energy[sat]+=D(move['energy_wh'])
        cap=max(D(0),min(D(b['usable_energy_wh']) for b in budgets[sat])-D(p.get('energy_reserve_wh',0)))
        if energy[sat]>cap: fail('RAW_EXTRA_ENERGY',sat)
    return dict(evaluated=True,violations=violations,original_reward=str(reward),
                additional_energy_wh={sat:str(value) for sat,value in energy.items()},
                duration_interpretation='Quantized exposures are at least original requested duration; exact-duration original oracle remains separate.')
