"""State comparison and explicitly shared-geometry access-window replay."""
from collections import defaultdict
import numpy as np
from .io import write_csv
from .parser import ReportTrajectory
from src.model import AccessAnalysis
from src.dynamics import acceleration


def local_at_report_times(propagator, sid, times):
    """Exact actual report times, with Taylor extension only for <=10 us endpoint roundoff."""
    clipped=np.clip(times,0,propagator.duration_s)
    if np.max(np.abs(times-clipped))>1e-5:
        raise ValueError('Report epoch outside local propagation horizon')
    states=propagator.state(sid,clipped).copy()
    for i in np.flatnonzero(times!=clipped):
        dt=times[i]-clipped[i]
        acc=acceleration(states[i,:3],propagator.pole,propagator.force_model)
        states[i,:3]+=states[i,3:]*dt+0.5*acc*dt*dt
        states[i,3:]+=acc*dt
    return states


def compare_states(reports, propagator, output_csv):
    rows, all_r, all_v = [], [], []
    initial_r,initial_v = [],[]
    for sid,(times,external) in reports.items():
        local = local_at_report_times(propagator,sid,times)
        delta = external-local
        dr,dv = np.linalg.norm(delta[:,:3],axis=1),np.linalg.norm(delta[:,3:],axis=1)
        initial_r.append(float(dr[0])); initial_v.append(float(dv[0]))
        all_r.extend(dr); all_v.extend(dv)
        for t,d,r,v in zip(times,delta,dr,dv):
            rows.append(dict(satellite_id=sid,time_s=float(t),dx_m=float(d[0]),dy_m=float(d[1]),dz_m=float(d[2]),
                             dvx_m_s=float(d[3]),dvy_m_s=float(d[4]),dvz_m_s=float(d[5]),position_error_m=float(r),velocity_error_m_s=float(v)))
    write_csv(output_csv,rows)
    return dict(position_max_m=float(np.max(all_r)),position_rms_m=float(np.sqrt(np.mean(np.square(all_r)))),
                velocity_max_m_s=float(np.max(all_v)),velocity_rms_m_s=float(np.sqrt(np.mean(np.square(all_v)))),
                initial_position_max_m=max(initial_r),initial_velocity_max_m_s=max(initial_v),samples=len(rows))


def compare_windows(request, reports, output_dir):
    from pathlib import Path
    from .io import write_json
    output_dir=Path(output_dir)
    local = AccessAnalysis(request)
    local_windows=local.windows()
    external = AccessAnalysis(request)
    external.propagator=ReportTrajectory(reports)
    external_windows=external.windows()
    write_json(output_dir/'local_windows.json',local_windows)
    write_json(output_dir/'gmat_trajectory_shared_geometry_windows.json',external_windows)
    grouped=[defaultdict(list),defaultdict(list)]
    for group,windows in zip(grouped,[local_windows,external_windows]):
        for w in windows:
            group[(w['satellite_id'],w['facility_id'])].append(w)
    rows=[]; count_match=True
    for key in sorted(set(grouped[0])|set(grouped[1])):
        left,right=(sorted(g[key],key=lambda w:w['start_s']) for g in grouped)
        count_match &= len(left)==len(right)
        # Match ordinal only when counts agree; never hide unmatched windows.
        for i in range(max(len(left),len(right))):
            a=left[i] if i<len(left) else None; b=right[i] if i<len(right) else None
            rows.append(dict(satellite_id=key[0],facility_id=key[1],local_window_id=a['window_id'] if a else '',
                             external_window_id=b['window_id'] if b else '',local_start_s=a['start_s'] if a else '',
                             local_end_s=a['end_s'] if a else '',external_start_s=b['start_s'] if b else '',
                             external_end_s=b['end_s'] if b else '',
                             start_difference_s=b['start_s']-a['start_s'] if a and b else '',
                             end_difference_s=b['end_s']-a['end_s'] if a and b else '',
                             duration_difference_s=(b['end_s']-b['start_s'])-(a['end_s']-a['start_s']) if a and b else ''))
    columns=['satellite_id','facility_id','local_window_id','external_window_id','local_start_s','local_end_s',
             'external_start_s','external_end_s','start_difference_s','end_difference_s','duration_difference_s']
    write_csv(output_dir/'window_comparison.csv',rows,columns)
    valid=[x for x in rows if x['start_difference_s']!='']
    return dict(local_count=len(local_windows),external_count=len(external_windows),count_match=bool(count_match),
                boundary_max_s=max([abs(x[k]) for x in valid for k in ['start_difference_s','end_difference_s']],default=0.),
                duration_max_s=max([abs(x['duration_difference_s']) for x in valid],default=0.),
                method='GMAT propagation replay through the SAME local AccessAnalysis; NOT independent access geometry')
