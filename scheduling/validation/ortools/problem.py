"""Conservative Decimal-to-integer transform, search, and independent audit.

No production Planner helpers or external solver calls are used here.
"""
from collections import defaultdict
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import math
import time


def D(value):
    return Decimal(str(value))


def ceil_units(value, step):
    return int((D(value)/D(step)).to_integral_value(rounding=ROUND_CEILING))


def floor_units(value, step):
    return int((D(value)/D(step)).to_integral_value(rounding=ROUND_FLOOR))


def priority(request, facility_id):
    p=request['parameters']; d=p.get('facility_priorities',{}).get(facility_id,{})
    weights=dict(base=1,risk=1,age=1,repair=5); weights.update(p.get('priority_weights',{}))
    age=(D(p.get('replan_time_s',0))-D(d['last_observed_s']))/D(p.get('age_scale_s',86400)) if 'last_observed_s' in d else D(0)
    return (D(weights['base'])*D(d.get('base_priority',1)) + D(weights['risk'])*D(d.get('risk_score',0))
            + D(weights['age'])*age+D(weights['repair'])*int(d.get('repair_confirmation',False)))


def quantize(request, inputs, settings=None, extra=None):
    settings=settings or {}; extra=extra or {}
    tq=D(settings.get('time_step_s',0.1)); eq=D(settings.get('energy_step_wh',0.0001))
    scale=D(settings.get('reward_scale',1000000))
    if not all(v.is_finite() and v>0 for v in (tq,eq,scale)) or scale!=int(scale):
        raise ValueError('Quantization requires positive finite time/energy steps and integer reward_scale')
    p=request['parameters']; mission=request['mission']; constraints=mission['constraints']
    budgets=defaultdict(list)
    for row in inputs['energy_budget']: budgets[row['satellite_id']].append(row)
    capacity={sat:floor_units(max(D(0),min(D(r['usable_energy_wh']) for r in rows)-D(p.get('energy_reserve_wh',0))),eq)
              for sat,rows in budgets.items()}
    tracking={r['window_id']:r for r in inputs['tracking_capability']}
    feedback=inputs.get('power_assessment'); blocked=set()
    if feedback and (feedback['feasible'] is False or feedback['requires_replan']):
        blocked={row['satellite_id'] for row in feedback['violations']} or {s['satellite_id'] for s in mission['satellites']}
    excluded=set(p.get('failed_window_ids',[])) | set(p.get('unavailable_window_ids',[]))
    candidates=[]; decisions=[]
    for w in sorted(inputs['observation_windows'],key=lambda r:r['window_id']):
        wid=w['window_id']; sat=w['satellite_id']; override=p.get('window_parameters',{}).get(wid,{})
        duration=D(override.get('requested_duration_s',p.get('requested_duration_s',constraints['stare_duration_target_s'])))
        power=D(override.get('observation_extra_power_w',p.get('observation_extra_power_w',20)))
        reason=None
        if sat in blocked: reason='power_feedback_requires_replan'
        elif wid in excluded: reason='failed_or_unavailable_window'
        elif w['cloud_fraction']>p.get('max_cloud_fraction',0.5): reason='cloud_limit'
        elif w['off_nadir_max_deg']>constraints['off_nadir_max_deg']: reason='off_nadir_limit'
        elif w['sun_elevation_min_deg']<constraints['min_sun_elevation_deg']: reason='sun_elevation_limit'
        elif wid not in tracking: reason='missing_tracking'
        elif sat not in budgets: reason='missing_budget'
        elif duration<=0 or power<0: raise ValueError('Duration must be positive and extra power nonnegative')
        if reason is None:
            earliest=max(D(w['start_s']),D(p.get('replan_time_s',0)),min(D(r['time_s']) for r in budgets[sat]))
            latest=min(D(w['end_s']),D(mission['duration_s']),max(D(r['time_s']) for r in budgets[sat]))
            start=ceil_units(earliest,tq); end=floor_units(latest,tq)
            ticks=ceil_units(duration,tq); track=floor_units(tracking[wid]['max_tracking_s'],tq)
            if ticks>track: reason='quantized_tracking_limit'
            elif start+ticks>end: reason='quantized_window_or_budget_coverage'
            else:
                reward=priority(request,w['facility_id'])
                if reward<0: raise ValueError('Priority must be nonnegative')
                candidates.append(dict(window_id=wid,satellite_id=sat,facility_id=w['facility_id'],
                    earliest=start,latest_end=end,duration=ticks,tracking=track,
                    observation_energy=ceil_units(power*D(ticks)*tq/D(3600),eq),
                    reward=floor_units(reward*scale,1),original_reward=str(reward),
                    mode=override.get('mode',p.get('observation_mode','inspection'))))
        decisions.append(dict(window_id=wid,decision='eligible' if reason is None else 'excluded',reason=reason or 'eligible_quantized_candidate'))
    costs=[]
    for row in inputs['maneuver_estimates']:
        costs.append(dict(satellite_id=row['satellite_id'],from_window_id=row['from_window_id'],to_window_id=row['to_window_id'],
             duration=ceil_units(D(row['duration_s'])+D(p.get('extra_settling_s',0)),tq),
             energy=ceil_units(row['energy_wh'],eq)))
    mandatory=extra.get('mandatory_window_ids',[])
    if not isinstance(mandatory,list) or not all(isinstance(v,str) for v in mandatory): raise ValueError('mandatory_window_ids must be string list')
    unknown=set(mandatory)-{w['window_id'] for w in inputs['observation_windows']}
    if unknown: raise ValueError(f'Unknown mandatory windows: {sorted(unknown)}')
    if 'minimum_observation_count' in extra:
        raise ValueError('minimum_observation_count is unsupported; use validation-only mandatory_window_ids')
    return dict(problem_version='1.0',time_step_s=str(tq),energy_step_wh=str(eq),reward_scale=int(scale),
        now=ceil_units(p.get('replan_time_s',0),tq),candidates=candidates,costs=costs,capacity=capacity,
        decisions=decisions,mandatory_window_ids=mandatory,
        duplicate_policy='At most once per window; distinct accesses to the same facility are allowed.',
        rounding=dict(start='ceil',end='floor',duration='ceil',tracking='floor',maneuver_and_settling='ceil_combined',
             observation_energy='ceil_power_times_quantized_duration',maneuver_energy='ceil',capacity='floor_min_snapshot_minus_reserve',
             reward='floor_original_reward_times_scale'),
        scope='Conservative sampled-budget integer problem, separate from original Decimal exact-duration problem; initial acquisition and continuous attitude/power remain unassessed.')


def search(problem, exact=False, beam_width=128, node_limit=100000, exact_max_windows=9):
    """Own integer enumeration/beam search, independent of the CP-SAT model.

    A fixed sequence uses earliest placement. Constant nonnegative costs and
    total capacity make delays unable to improve feasibility or reward.
    """
    started=time.perf_counter(); cs=problem['candidates']; groups=defaultdict(list)
    for c in cs: groups[c['satellite_id']].append(c)
    if exact and any(len(rows)>exact_max_windows for rows in groups.values()):
        return dict(status='NOT_RUN',reason='eligible_window_limit',schedule=None,objective=None,elapsed_s=time.perf_counter()-started)
    # Satellites are independent; mandatory IDs remain local to their satellite.
    costs={(r['satellite_id'],r['from_window_id'],r['to_window_id']):r for r in problem['costs']}
    global_schedule=[]; total_reward=0; total_nodes=0; feasible=True; complete=True
    mandatory=set(problem['mandatory_window_ids'])
    if mandatory-{c['window_id'] for c in cs}:
        return dict(status='INFEASIBLE' if exact else 'UNKNOWN',reason='mandatory_window_not_eligible',schedule=None,objective=None,elapsed_s=time.perf_counter()-started)
    for sat,rows in sorted(groups.items()):
        rows.sort(key=lambda c:(c['earliest'],c['latest_end'],c['window_id']))
        required=mandatory & {r['window_id'] for r in rows}
        empty=((),problem['now'],0,0,frozenset())
        def extend(state,c):
            path,end,energy,reward,used=state
            gap=extra_energy=0
            if path:
                move=costs.get((sat,path[-1]['window_id'],c['window_id']))
                if move is None: return None
                gap=move['duration']; extra_energy=move['energy']
            start=max(c['earliest'],end+gap); finish=start+c['duration']
            spent=energy+extra_energy+c['observation_energy']
            if finish>c['latest_end'] or spent>problem['capacity'].get(sat,0): return None
            row=dict(window_id=c['window_id'],satellite_id=sat,start_tick=start,end_tick=finish)
            return (path+(row,),finish,spent,reward+c['reward'],used|{c['window_id']})
        def rank(state): return (-state[3],-len(state[0]),state[2],state[1],tuple(r['window_id'] for r in state[0]))
        best=empty if not required else None
        if not exact:
            for ordered in (rows,sorted(rows,key=lambda c:(-c['reward'],c['earliest'],c['window_id']))):
                state=empty
                for c in ordered:
                    nxt=extend(state,c)
                    if nxt is not None: state=nxt
                if required<=state[4] and (best is None or rank(state)<rank(best)): best=state
        frontier=[empty]; nodes=0
        for _ in range(len(rows)):
            following=[]; limit=False
            for state in frontier:
                for c in rows:
                    if c['window_id'] in state[4]: continue
                    if nodes>=node_limit: limit=True; complete=False; break
                    nodes+=1; nxt=extend(state,c)
                    if nxt is not None:
                        following.append(nxt)
                        if required<=nxt[4] and (best is None or rank(nxt)<rank(best)): best=nxt
                if limit: break
            if limit or not following: break
            following.sort(key=rank); frontier=following if exact else following[:beam_width]
        total_nodes+=nodes
        if best is None: feasible=False; break
        global_schedule.extend(best[0]); total_reward+=best[3]
    status=('OPTIMAL' if exact and complete else 'FEASIBLE') if feasible else ('INFEASIBLE' if exact and complete else 'UNKNOWN')
    if exact and not complete: status='UNKNOWN'
    return dict(status=status,objective=total_reward if feasible else None,schedule=global_schedule if feasible else None,
                nodes=total_nodes,elapsed_s=time.perf_counter()-started,optimality_claim=exact and complete and feasible)


def audit(problem, schedule):
    """Recalculate all integer constraints and reward without solver helpers."""
    if schedule is None: return dict(violations=[],evaluated=False,objective=None)
    candidates={c['window_id']:c for c in problem['candidates']}; seen=set(); groups=defaultdict(list)
    energy=defaultdict(int); reward=0; violations=[]
    def report(code,wid=None): violations.append(dict(code=code,window_id=wid))
    for r in schedule:
        wid=r['window_id']; c=candidates.get(wid)
        if wid in seen: report('DUPLICATE_WINDOW',wid)
        seen.add(wid)
        if c is None: report('INELIGIBLE_WINDOW',wid); continue
        start,end=r['start_tick'],r['end_tick']
        if not isinstance(start,int) or not isinstance(end,int): report('NONINTEGER_TIME',wid)
        if r['satellite_id']!=c['satellite_id']: report('SATELLITE_IDENTITY',wid)
        if not c['earliest']<=start<end<=c['latest_end']: report('WINDOW_OR_COVERAGE',wid)
        if end-start!=c['duration'] or end-start>c['tracking']: report('DURATION_TRACKING',wid)
        if start<problem['now']: report('REPLAN_TIME',wid)
        groups[r['satellite_id']].append(r); energy[r['satellite_id']]+=c['observation_energy']; reward+=c['reward']
    costs={(c['satellite_id'],c['from_window_id'],c['to_window_id']):c for c in problem['costs']}
    for sat,rows in groups.items():
        ordered=sorted(rows,key=lambda r:r['start_tick'])
        for a,b in zip(ordered,ordered[1:]):
            if a['end_tick']>b['start_tick']: report('OVERLAP',b['window_id'])
            move=costs.get((sat,a['window_id'],b['window_id']))
            if move is None: report('MISSING_DIRECTED_ADJACENCY',b['window_id'])
            else:
                if b['start_tick']-a['end_tick']<move['duration']: report('MANEUVER_SETTLING',b['window_id'])
                energy[sat]+=move['energy']
        if energy[sat]>problem['capacity'].get(sat,0): report('ENERGY_CAPACITY')
    if not set(problem['mandatory_window_ids'])<=seen: report('VALIDATION_ONLY_MANDATORY')
    return dict(evaluated=True,violations=violations,objective=reward,energy_units=dict(energy),observation_count=len(schedule))


def export_schedule(problem,schedule):
    cs={c['window_id']:c for c in problem['candidates']}; tq=D(problem['time_step_s']); scale=D(problem['reward_scale'])
    return [dict(observation_id='observation-'+r['window_id'],satellite_id=r['satellite_id'],
        facility_id=cs[r['window_id']]['facility_id'],window_id=r['window_id'],
        start_s=float(D(r['start_tick'])*tq),end_s=float(D(r['end_tick'])*tq),mode=cs[r['window_id']]['mode'],
        priority_score=float(D(cs[r['window_id']]['reward'])/scale)) for r in schedule or []]
