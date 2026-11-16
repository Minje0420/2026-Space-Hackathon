"""Local, explicit tracking intervals; never a duration-only scheduler promise.

Reference-rate crossings use a piecewise-linear model on a <=0.1 s grid and
are moved inward by one grid step at internal boundaries. Every accepted
interval is separately simulated from its declared acquired entry. This is a
sampled engineering screen, not a proof of continuous-time extrema or of
acquisition/continuous wheel history. Shared contract exports remain handled
by model.run_model after intervals have been made into explicit input windows.
"""
import numpy as np

from .dynamics import State, simulate

RATE_CRITERIA = ('mission_target', 'hardware_capability')


def wheel_rate_capacity_rad_s(config, directions=600):
    """Worst-direction steady body rate the wheel set can absorb from h0.

    For body rate w along unit d, momentum exchange requires
    A(h-h0) = -|w| J d with |h_i| <= h_limit.  Each direction is an exact LP
    (scipy HiGHS); directions are a deterministic Fibonacci sphere, so the
    minimum is a sampled worst case.  Gyroscopic coupling, friction and
    momentum already used by an earlier manoeuvre are not included.
    """
    from scipy.optimize import linprog
    n = config.A.shape[1]
    i = np.arange(directions)+.5
    phi = np.arccos(1-2*i/directions); theta = np.pi*(1+5**.5)*i
    dirs = np.column_stack([np.cos(theta)*np.sin(phi), np.sin(theta)*np.sin(phi), np.cos(phi)])
    worst, worst_dir = np.inf, None
    for d in dirs:
        v = config.J@d
        # variables: dh (n) and s; maximise s subject to A dh + s v = 0
        res = linprog(np.r_[np.zeros(n), -1.], A_eq=np.hstack([config.A, v[:, None]]), b_eq=np.zeros(3),
                      bounds=[(-hl-h0, hl-h0) for hl, h0 in zip(config.h_limit, config.h0)]+[(0, None)],
                      method='highs')
        if not res.success:
            raise ValueError('Wheel capacity LP failed')
        if res.x[-1] < worst:
            worst, worst_dir = float(res.x[-1]), d
    return worst, worst_dir


def tracking_rate_limit(config, mission, parameters):
    """Rate limit used to qualify staring, with its basis.

    mission_target (default, historical behaviour): the mission
    stare_peak_rate_target_deg_s is a hard limit for factor*peak rate.
    hardware_capability: the mission value is reported as the expected
    required rate only; factor*peak rate must stay below the smaller of the
    wheel-set rate capacity and the declared star tracker tracking limit.
    Image smear / exposure jitter are NOT assessed by either criterion.
    """
    criterion = parameters.get('tracking_rate_criterion', 'mission_target')
    if criterion not in RATE_CRITERIA:
        raise ValueError(f'tracking_rate_criterion must be one of {RATE_CRITERIA}')
    target = float(np.deg2rad(mission['constraints']['stare_peak_rate_target_deg_s']))
    if criterion == 'mission_target':
        return target, {'criterion': criterion, 'limit_rad_s': target, 'mission_expected_rate_rad_s': target}
    tracker = float(np.deg2rad(float(parameters.get('star_tracker_max_rate_deg_s', 3.0))))
    if not np.isfinite(tracker) or tracker <= 0:
        raise ValueError('star_tracker_max_rate_deg_s must be positive')
    cache = getattr(config, '_rate_capacity_cache', None)
    if cache is None:
        cache = wheel_rate_capacity_rad_s(config)
        config._rate_capacity_cache = cache
    wheel, direction = cache
    limit = min(wheel, tracker)
    return limit, {'criterion': criterion, 'limit_rad_s': limit, 'mission_expected_rate_rad_s': target,
                   'wheel_rate_capacity_rad_s': wheel, 'wheel_worst_direction_body': [float(x) for x in direction],
                   'star_tracker_max_rate_rad_s': tracker,
                   'binding': 'wheel' if wheel < tracker else 'star_tracker',
                   'not_assessed': 'image smear / exposure jitter'}


def sampled_intervals(times, margins, boundary_guard_s=0.0):
    """Return separate nonnegative regions of a linearly interpolated margin.

    A crossing is interpolated rather than replaced by its sample timestamp.
    Guards trim only internal crossings; mission/input edges are unchanged.
    Isolated zero-duration contacts are excluded. Disjoint pieces never merge.
    """
    times=np.asarray(times,dtype=float)
    margins=np.asarray(margins,dtype=float)
    guard=float(boundary_guard_s)
    if (times.ndim!=1 or margins.shape!=times.shape or len(times)<2
            or not np.all(np.isfinite(times)) or not np.all(np.isfinite(margins))
            or np.any(np.diff(times)<=0) or not np.isfinite(guard) or guard<0):
        raise ValueError('Finite increasing times, matching margins, and nonnegative guard required')
    intervals=[]
    start=float(times[0]) if margins[0]>=0 else None
    at_input_start=start is not None
    for i in range(len(times)-1):
        left,right=float(times[i]),float(times[i+1])
        a,b=float(margins[i]),float(margins[i+1])
        if (a>=0)!=(b>=0):
            crossing=left+(right-left)*a/(a-b)
            if b>=0:
                start=crossing
                at_input_start=False
            elif start is not None:
                first=start if at_input_start else start+guard
                last=crossing-guard
                if last-first>1e-9:
                    intervals.append((float(first),float(last)))
                start=None
    if start is not None:
        first=start if at_input_start else start+guard
        last=float(times[-1])
        if last-first>1e-9:
            intervals.append((float(first),last))
    return intervals


def candidate_tracking_intervals(reference,start_s,end_s,rate_limit_rad_s,
                                 safety_factor=1.15,step_s=.1):
    """Kinematic candidates with explicit locations; no dynamic pass implied."""
    start,end=float(start_s),float(end_s)
    limit,margin,step=map(float,(rate_limit_rad_s,safety_factor,step_s))
    if (not np.isfinite(start+end+limit+margin+step) or end<=start or limit<0
            or margin<1 or not 0<step<=.1):
        raise ValueError('Positive span, rate>=0, safety>=1 and step in (0,0.1] required')
    count=max(1,int(np.ceil((end-start)/step)))
    times=np.linspace(start,end,count+1)
    rates=np.array([np.linalg.norm(reference(float(t))[1]) for t in times])
    pieces=sampled_intervals(times,limit-margin*rates,boundary_guard_s=step)
    return {'candidate_intervals_s':[[a,b] for a,b in pieces],
            'rate_grid_step_s':float(np.max(np.diff(times))),
            'internal_boundary_guard_s':step,
            'kinematic_sample_count':len(times),
            'maximum_conservative_reference_rate_rad_s':float(margin*np.max(rates)),
            'rate_limit_rad_s':limit,'safety_factor':margin,
            'scope':'Kinematic candidate screen only; closed-loop acquired-entry simulation required'}


def validate_tracking_interval(config,reference,start_s,end_s,mission,parameters,
                               detailed=False,*,off_nadir_max_deg=None):
    """Validate one exact acquired start, with all trace samples in the interval."""
    if not np.allclose(config.boresight,[0,0,1]):
        raise ValueError('LOS guidance currently supports boresight_body=[0,0,1] only')
    start,end=float(start_s),float(end_s)
    if not np.isfinite(start+end) or end<=start:
        raise ValueError('A positive finite interval is required')
    factor=float(parameters.get('cost_safety_factor',1.15))
    tolerance=float(parameters.get('pointing_tolerance_rad',.001))
    if not np.isfinite(factor+tolerance) or factor<1 or tolerance<=0:
        raise ValueError('Safety factor>=1 and positive attitude tolerance required')
    q,w,_=reference(start)
    result=simulate(config,reference,start,end,State(q.copy(),w.copy(),config.h0.copy()))
    trace=result['trace']
    maximum_rate=float(np.max(np.linalg.norm(trace['w'],axis=1)))
    maximum_attitude=float(np.max(trace['attitude_error_rad']))
    maximum_pointing=float(np.max(trace['pointing_error_rad']))
    maximum_h=np.max(np.abs(trace['h']),axis=0)
    rate_limit,rate_basis=tracking_rate_limit(config,mission,parameters)
    off_nadir_limit=mission['constraints']['off_nadir_max_deg']
    if off_nadir_max_deg is not None:
        off_nadir_limit=min(off_nadir_limit,off_nadir_max_deg)
    geometry=bool(reference.visible(start,end,off_nadir_limit))
    rate_pass=bool(factor*maximum_rate<=rate_limit)
    attitude_pass=bool(factor*maximum_attitude<=tolerance)
    wheel_pass=bool(np.all(factor*maximum_h<config.h_limit*(1-1e-7)))
    passed=geometry and rate_pass and attitude_pass and wheel_pass
    record={'start_s':start,'end_s':end,'duration_s':end-start,'passed':passed,
            'geometry_pass':geometry,'tracking_rate_target_pass':rate_pass,
            'attitude_pass':attitude_pass,'wheel_headroom_pass':wheel_pass,
            'peak_rate_rad_s':factor*maximum_rate,'raw_peak_rate_rad_s':maximum_rate,
            'tracking_rate_basis':rate_basis,
            'pointing_error_rad':factor*maximum_pointing,
            'attitude_error_rad':factor*maximum_attitude,
            'peak_torque_nm':factor*float(np.max(np.abs(trace['u']))),
            'peak_momentum_nms':factor*float(np.max(maximum_h)),
            'energy_wh':float(trace['energy_wh'][-1]),
            'validated_entry_start_s':start,'integration_step_s':config.dt,
            'trace_samples':len(trace['time_s']),
            'entry_scope':'Only this exact pre-acquired entry; rerun shared full-window/later-entry checks before scheduling'}
    if detailed:
        return record,trace
    return record


def qualified_tracking_intervals(config,reference,window,mission,parameters,
                                 validate_dynamics=True,detailed=False):
    """Discover and validate explicit subwindows without changing contract rows."""
    if not np.allclose(config.boresight,[0,0,1]):
        raise ValueError('LOS guidance currently supports boresight_body=[0,0,1] only')
    step=float(parameters.get('qualification_step_s',.1))
    factor=float(parameters.get('cost_safety_factor',1.15))
    a,b=float(window['start_s']),float(window['end_s'])
    limit,_=tracking_rate_limit(config,mission,parameters)
    screen=candidate_tracking_intervals(reference,a,b,limit,factor,step)
    record={'parent_window_id':window['window_id'],'satellite_id':window['satellite_id'],
            'facility_id':window['facility_id'],'parent_start_s':a,'parent_end_s':b,
            'roll_reference':getattr(reference,'roll_reference','projected_gcrs_north'),
            **screen,'validated_intervals':[],'rejected_candidates':[],
            'dynamics_validated':bool(validate_dynamics),
            'contract_export':'No duration-only export; split inputs into explicitly located windows with new IDs and provenance, then rerun run_model'}
    traces={}
    if validate_dynamics:
        for index,(start,end) in enumerate(screen['candidate_intervals_s']):
            validation=validate_tracking_interval(config,reference,start,end,mission,parameters,
                detailed,off_nadir_max_deg=window['off_nadir_max_deg'])
            if detailed:
                validation,trace=validation
                traces[str(index)]=trace
            if validation['passed']:
                record['validated_intervals'].append(validation)
            else:
                record['rejected_candidates'].append(validation)
    record['maximum_validated_continuous_duration_s']=max(
        (item['duration_s'] for item in record['validated_intervals']),default=0.)
    target=float(mission['constraints']['stare_duration_target_s'])
    record['same_satellite_target_duration_pass']=any(
        item['duration_s']>=target for item in record['validated_intervals'])
    return (record,traces) if detailed else record
