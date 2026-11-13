"""External OR-Tools CP-SAT model with optional intervals and directed paths."""
import time


def solve(problem, settings=None):
    settings=settings or {}
    started=time.perf_counter()
    try:
        import ortools
        from ortools.sat.python import cp_model
    except ImportError as exc:
        return dict(status='NOT_RUN',reason=f'OR-Tools unavailable: {exc}',schedule=None,objective=None,
                    bound=None,gap=None,elapsed_s=time.perf_counter()-started)
    model=cp_model.CpModel(); cs=problem['candidates']; by_sat={}
    selected={}; starts={}; ends={}; intervals={}
    for c in cs:
        wid=c['window_id']; selected[wid]=model.new_bool_var('select:'+wid)
        starts[wid]=model.new_int_var(c['earliest'],c['latest_end']-c['duration'],'start:'+wid)
        ends[wid]=model.new_int_var(c['earliest']+c['duration'],c['latest_end'],'end:'+wid)
        intervals[wid]=model.new_optional_interval_var(starts[wid],c['duration'],ends[wid],selected[wid],'observe:'+wid)
        by_sat.setdefault(c['satellite_id'],[]).append(c)
    costs={(r['satellite_id'],r['from_window_id'],r['to_window_id']):r for r in problem['costs']}
    adjacency={}
    for sat,rows in by_sat.items():
        model.add_no_overlap([intervals[c['window_id']] for c in rows])
        # A single circuit through dummy node0 represents a satellite path.
        # An unselected observation takes its self-loop. Dummy self-loop means
        # empty schedule. Only physically evaluated directed pairs get arcs.
        empty=model.new_bool_var('empty:'+sat); arcs=[(0,0,empty)]
        model.add(sum(selected[c['window_id']] for c in rows)==0).only_enforce_if(empty)
        model.add(sum(selected[c['window_id']] for c in rows)>=1).only_enforce_if(empty.Not())
        energy_terms=[selected[c['window_id']]*c['observation_energy'] for c in rows]
        for index,c in enumerate(rows,1):
            wid=c['window_id']; arcs.append((index,index,selected[wid].Not()))
            first=model.new_bool_var(f'first:{sat}:{wid}'); last=model.new_bool_var(f'last:{sat}:{wid}')
            arcs.extend([(0,index,first),(index,0,last)])
            # No initial acquisition cost is invented at the dummy arcs.
            for other_index,d in enumerate(rows,1):
                if index==other_index: continue
                key=(sat,wid,d['window_id']); move=costs.get(key)
                if move is None: continue
                # Remove structurally impossible arcs without approximation.
                if c['earliest']+c['duration']+move['duration']>d['latest_end']-d['duration']: continue
                arc=model.new_bool_var(f'adjacent:{wid}:{d["window_id"]}')
                arcs.append((index,other_index,arc)); adjacency[key]=arc
                model.add(starts[d['window_id']]>=ends[wid]+move['duration']).only_enforce_if(arc)
                energy_terms.append(arc*move['energy'])
        model.add_circuit(arcs)
        model.add(sum(energy_terms)<=problem['capacity'].get(sat,0))
    for wid in problem['mandatory_window_ids']:
        if wid in selected: model.add(selected[wid]==1)
        else: model.add(False)
    model.maximize(sum(selected[c['window_id']]*c['reward'] for c in cs))
    validity=model.validate()
    if validity:
        return dict(status='MODEL_INVALID',reason=validity,schedule=None,objective=None,bound=None,gap=None,
                    elapsed_s=time.perf_counter()-started,ortools_version=ortools.__version__)
    solver=cp_model.CpSolver()
    solver.parameters.max_time_in_seconds=float(settings.get('time_limit_s',10))
    solver.parameters.num_search_workers=int(settings.get('workers',1))
    solver.parameters.random_seed=int(settings.get('random_seed',1729))
    status=solver.solve(model); name=solver.status_name(status)
    feasible=status in (cp_model.OPTIMAL,cp_model.FEASIBLE)
    schedule=[] if feasible else None
    if feasible:
        for c in cs:
            wid=c['window_id']
            if solver.boolean_value(selected[wid]):
                schedule.append(dict(window_id=wid,satellite_id=c['satellite_id'],
                    start_tick=solver.value(starts[wid]),end_tick=solver.value(ends[wid])))
        schedule.sort(key=lambda r:(r['satellite_id'],r['start_tick'],r['window_id']))
    objective=int(round(solver.objective_value)) if feasible else None
    # Objective upper bounds can be available without an incumbent. A bound
    # from UNKNOWN is retained as reported, never turned into a feasible score.
    bound=float(solver.best_objective_bound) if name not in ('MODEL_INVALID','INFEASIBLE') else None
    return dict(status=name,objective=objective,bound=bound,
        absolute_gap=None if not feasible or bound is None else max(0.,bound-objective),
        gap=None if not feasible or bound is None else max(0.,bound-objective)/max(1,abs(objective)),
        schedule=schedule,optimality_claim=name=='OPTIMAL',ortools_version=ortools.__version__,
        wall_time_s=solver.wall_time,elapsed_s=time.perf_counter()-started,
        conflicts=solver.num_conflicts,branches=solver.num_branches,
        response_stats=solver.response_stats(),model_stats=model.model_stats(),
        directed_adjacency_arc_count=len(adjacency),
        initial_acquisition='Unassessed; dummy first/last arcs carry no invented physical acquisition cost.')
