"""Contract 1.1.0 adapter; file writing belongs exclusively to the runner.

analyze() exposes local diagnostics; run_model returns only the two CSV tables.
Costs are padded sampled engineering envelopes, NOT certified continuum bounds.
"""
import numpy as np
from .dynamics import Config, State, simulate, initial_state
from .geometry import Ephemeris, Reference
from .qualification import qualified_tracking_intervals


def positive(p,key,default):
    v=float(p.get(key,default))
    if not np.isfinite(v) or v<=0: raise ValueError(f'{key} must be positive finite')
    return v


def acquired_state(c,ref,t):
    q,w,_=ref(t)
    return State(q.copy(),w.copy(),c.h0.copy())


def settling_time(trace,p):
    """Stable attitude/rate suffix, including a final hold and braking."""
    good=(trace['attitude_error_rad']<=float(p.get('pointing_tolerance_rad',.001))) & (trace['rate_error_rad_s']<=float(p.get('rate_tolerance_rad_s',.0005)))
    suffix=np.logical_and.accumulate(good[::-1])[::-1]
    t=trace['time_s']; hold=positive(p,'settling_hold_s',2.)
    ix=np.flatnonzero(suffix & (t<=t[-1]-hold+1e-8))
    return None if len(ix)==0 else float(t[ix[0]]-t[0]+hold)


def trace_metrics(tr,stop=None):
    ix=np.arange(len(tr['time_s'])) if stop is None else np.flatnonzero(tr['time_s']<=stop+1e-8)
    return {'pointing_error_rad':float(np.max(tr['pointing_error_rad'][ix])),
            'attitude_error_rad':float(np.max(tr['attitude_error_rad'][ix])),
            'peak_rate_rad_s':float(np.max(np.linalg.norm(tr['w'][ix],axis=1))),
            'peak_torque_nm':float(np.max(np.abs(tr['u'][ix]))),
            'peak_momentum_nms':float(np.max(np.abs(tr['h'][ix]))),
            'peak_power_w':float(np.max(tr.get('interval_peak_power_w',tr['power_w'])[ix])),
            'energy_wh':float(tr['energy_wh'][ix[-1]]),
            'saturation_samples':int(np.count_nonzero(tr['saturated'][ix]))}


def _reference_map(mission,parameters,windows,ephemeris):
    """Shared reference construction for full-window and local interval studies."""
    facilities={f['facility_id']:f for f in mission['facilities']}
    ranges={}
    padding=2*positive(parameters,'reference_step_s',.1)
    for window in windows:
        sid=window['satellite_id']
        a,b=ranges.get(sid,(window['start_s'],window['end_s']))
        ranges[sid]=(min(a,window['start_s']),max(b,window['end_s']))
    references={}
    for window in windows:
        key=(window['satellite_id'],window['facility_id'])
        if key not in references:
            eph=Ephemeris(ephemeris,key[0],positive(parameters,'max_ephemeris_step_s',5.))
            a,b=ranges[key[0]]
            span=(max(float(eph.t[0]),a-padding),min(float(eph.t[-1]),b+padding))
            references[key]=Reference(eph,facilities[key[1]],mission,parameters,time_range=span)
    return references


def analyze_qualified_intervals(request,inputs,validate_dynamics=True,detailed=False):
    """Return explicitly located local intervals, never shared scheduler rows.

    Each dynamics pass validates the stated acquired entry. A caller must
    create child observation windows with new IDs and hashes and rerun
    run_model, whose full-window/later-entry qualification remains unchanged.
    """
    if request.get('operation')!='analyze':
        raise ValueError('Only analyze supported')
    mission=request['mission']; parameters=request['parameters']
    config=Config.from_parameters(parameters)
    if not np.allclose(config.boresight,[0,0,1]):
        raise ValueError('LOS guidance currently supports boresight_body=[0,0,1] only')
    windows=inputs['observation_windows']
    references=_reference_map(mission,parameters,windows,inputs['ephemeris'])
    records=[]; traces={}
    for window in windows:
        reference=references[(window['satellite_id'],window['facility_id'])]
        result=qualified_tracking_intervals(config,reference,window,mission,parameters,
                                             validate_dynamics,detailed)
        if detailed:
            result,local_traces=result
            traces[window['window_id']]=local_traces
        records.append(result)
    result={'windows':records,'assumptions':{
        'scope':'Local explicit intervals; not contract tracking_capability rows',
        'roll_reference':parameters.get('roll_reference','projected_gcrs_north'),
        'dynamics_validated':bool(validate_dynamics),
        'entry':'Each accepted interval starts pre-acquired with configured initial wheel state',
        'numerics':'Piecewise-linear rate crossings on qualification_step_s<=0.1s, internal boundaries trimmed one step; sampled engineering check, not continuum proof',
        'scheduling':'Split into new located observation windows with lineage and new provenance, then rerun shared full-window and later-start checks'}}
    return (result,traces) if detailed else result


def analyze(request,inputs,detailed=False):
    if request.get('operation')!='analyze': raise ValueError('Only analyze supported')
    mission=request['mission']; p=request['parameters']; c=Config.from_parameters(p)
    horizon=positive(p,'transition_max_s',60.); stride=positive(p,'transition_sample_step_s',20.)
    margin=positive(p,'cost_safety_factor',1.15)
    if margin<1: raise ValueError('cost_safety_factor must be >=1')
    tol=positive(p,'pointing_tolerance_rad',.001)
    if not np.allclose(c.boresight,[0,0,1]):
        raise ValueError('LOS guidance currently supports boresight_body=[0,0,1] only')
    out={'maneuver_estimates':[],'tracking_capability':[]}; traces={}
    diag={'tracking':[],'transitions':[],'assumptions':{
        'entry':'acquired reference attitude/rate, configured wheel momentum reset per independent trial',
        'cost_scope':'full source-window departure interval; immediate pursuit; acquisition before destination end',
        'cost_bound':'padded sampled engineering envelope; no continuous-time proof',
        'tracking':'full-window mission-qualified capacity or zero; physical tracking reported separately; acquired entry',
        'tracking_rate_metric':'conservative body-rate norm including prescribed roll; tracking only, not a slew-rate cap',
        'initial_acquisition':'separate local experiment, uncharged by contract 1.1.0',
        'baseline':'incremental motor/driver/loss power above initial spin maintenance; electronics excluded'}}
    wins=inputs['observation_windows']
    # A reference must cover all source departure and destination tracking times,
    # not every unused second of a multi-day ephemeris. Padding retains centered
    # reference derivatives at observation boundaries.
    refs=_reference_map(mission,p,wins,inputs['ephemeris'])
    for win in wins:
        key=(win['satellite_id'],win['facility_id'])
        ref=refs[key]; a,b=win['start_s'],win['end_s']
        sim=simulate(c,ref,a,b,acquired_state(c,ref,a)); met=trace_metrics(sim['trace'])
        # Evaluate acquired entry at later sample times as well: a favorable
        # window-start run must not hide a later-start limitation.  Remaining
        # window duration naturally clips the advertised continuous capacity.
        starts=np.linspace(a,b,max(1,int(np.ceil((b-a)/stride)))+1)[:-1]
        entries=[{'start_s':float(a),'metrics':dict(met)}]
        max_h=np.max(np.abs(sim['trace']['h']),axis=0)
        for start in starts[1:]:
            trial=simulate(c,ref,float(start),b,acquired_state(c,ref,float(start)))
            metrics=trace_metrics(trial['trace'])
            entries.append({'start_s':float(start),'metrics':metrics})
            max_h=np.maximum(max_h,np.max(np.abs(trial['trace']['h']),axis=0))
            for key in met: met[key]=max(met[key],metrics[key])
        visible=ref.visible(a,b,min(win['off_nadir_max_deg'],mission['constraints']['off_nadir_max_deg']))
        physical_pass=visible and met['attitude_error_rad']*margin<=tol
        physical_pass=physical_pass and bool(np.all(max_h*margin<c.h_limit*(1-1e-7)))
        # Contract 1.1.0 has no separate mission-target flag.  Qualify shared
        # duration here so the existing duration-only consumer cannot schedule
        # a window that exceeds the tracking target.  This never clips slews.
        rate_pass=met['peak_rate_rad_s']*margin<=np.deg2rad(mission['constraints']['stare_peak_rate_target_deg_s'])
        passed=physical_pass and rate_pass
        out['tracking_capability'].append({'window_id':win['window_id'],'max_tracking_s':float(b-a) if passed else 0.,
             **{k:met[k]*margin for k in ('pointing_error_rad','peak_rate_rad_s','peak_torque_nm','peak_momentum_nms')}})
        diag['tracking'].append({'window_id':win['window_id'],'full_window_pass':bool(passed),'physical_tracking_pass':bool(physical_pass),'geometry_pass':visible,
            'metrics':met,'entry_samples':entries,'tracking_rate_target_pass':bool(rate_pass),
            'reason':None if passed else ('tracking rate target exceeded' if physical_pass else 'geometry, attitude tolerance or wheel headroom failure')})
        if detailed: traces['tracking_'+win['window_id']]=sim['trace']
    for src in wins:
        for dst in wins:
            if src['window_id']==dst['window_id'] or src['satellite_id']!=dst['satellite_id']: continue
            d={'from_window_id':src['window_id'],'to_window_id':dst['window_id'],'samples':[]}; diag['transitions'].append(d)
            if src['end_s']>=dst['end_s']:
                d['omitted_reason']='Full departure interval contains no future destination availability'; continue
            sr=refs[(src['satellite_id'],src['facility_id'])]; dr=refs[(dst['satellite_id'],dst['facility_id'])]
            n=max(1,int(np.ceil((src['end_s']-src['start_s'])/stride)))
            times=np.linspace(src['start_s'],src['end_s'],n+1)
            d['departure_step_s']=float((times[-1]-times[0])/n); d['scope_departure_s']=[float(times[0]),float(times[-1])]
            failed=False
            for j,t in enumerate(times):
                end=min(t+horizon,dr.t[-1],dst['end_s'])
                if end-t<=float(p.get('settling_hold_s',2.)):
                    failed=True; d['samples'].append({'departure_s':float(t),'reason':'insufficient settling horizon'}); continue
                sim=simulate(c,dr,float(t),float(end),acquired_state(c,sr,float(t)))
                duration=settling_time(sim['trace'],p); met=trace_metrics(sim['trace'],None if duration is None else t+duration)
                met['peak_power_w']=max(met['peak_power_w'],sim['summary']['peak_power_w'])
                sample={'departure_s':float(t),'duration_s':duration,'metrics':met,'evaluated_end_s':float(end)}; d['samples'].append(sample)
                if duration is None: failed=True; sample['reason']='did not settle before horizon/destination end'
                if np.any(np.max(np.abs(sim['trace']['h']),axis=0)*margin>=c.h_limit*(1-1e-7)):
                    failed=True; sample['reason']='wheel momentum/speed boundary reached'
                if detailed: traces[f"transition_{src['window_id']}_{dst['window_id']}_{j}"]=sim['trace']
            if failed:
                d['omitted_reason']='At least one departure sample infeasible'; continue
            duration=max(s['duration_s'] for s in d['samples'])*margin+c.dt
            if any(s['departure_s']+duration>s['evaluated_end_s']+1e-8 for s in d['samples']):
                d['omitted_reason']='Padded duration exceeds evaluated settling horizon or destination availability'; continue
            # Peak incremental power times padded duration adds energy reserve
            # above the sampled integrated energy, independent of detailed mode.
            energy=max(max(s['metrics']['energy_wh'] for s in d['samples'])*margin,
                       max(s['metrics']['peak_power_w'] for s in d['samples'])*duration/3600*margin)
            out['maneuver_estimates'].append({'transition_id':f"{src['satellite_id']}:{src['window_id']}->{dst['window_id']}",
                'satellite_id':src['satellite_id'],'from_window_id':src['window_id'],'to_window_id':dst['window_id'],
                'reference_time_s':float(np.mean(times)),'duration_s':float(duration),'energy_wh':float(energy),
                'peak_torque_nm':max(s['metrics']['peak_torque_nm'] for s in d['samples'])*margin,
                'peak_momentum_nms':max(s['metrics']['peak_momentum_nms'] for s in d['samples'])*margin})
            d['exported']=True
    diag['frames']={f'{satellite}/{facility}':ref.frames.metadata()
                    for (satellite,facility),ref in refs.items()}
    diag['assumptions']['reference_frames']='IAU 2006/2000A GCRS/ITRS; offline IERS-A; ground vector cubic interpolation <=60s; no orbit-module imports'
    diag['assumptions']['roll_reference']=p.get('roll_reference','projected_gcrs_north')
    diag['assumptions']['qualified_interval_scope']='Shared output remains full-window or zero. analyze_qualified_intervals reports explicit local candidates; no duration-only scheduling claim.'
    return out,diag,traces


def run_model(request,inputs):
    return analyze(request,inputs)[0]
