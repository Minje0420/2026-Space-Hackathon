"""Observed first-year engineering guard crossings from unchanged GMAT coasts.

This is not the annual observation/performance guard. Calendar-period access
metrics must be evaluated separately on the corresponding completed periods.
"""
from pathlib import Path
import argparse
import csv
import io
import json
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g
from proposal_engine import frame_interpolators
import erfa
import numpy as np
from scipy.interpolate import CubicHermiteSpline
from scipy.optimize import brentq


def daily_intervals(end):
    """Whole-day decisions with existing1ms clock tolerance; never pad states."""
    end=float(end)
    return [(day,(day-1)*g.DAY,min(day*g.DAY,end))
            for day in range(1,min(365,int(np.floor((end+.001)/g.DAY)))+1)]


def first_crossing(t,value,limit,value_at=None):
    indices=np.flatnonzero(value>limit)
    if not len(indices):return {'status':'not_observed_within_actual_native_coverage','time_s':None,'coverage_end_s':float(t[-1])}
    index=int(indices[0]);time=float(t[index])
    if index>0 and value_at is not None:
        time=float(brentq(lambda x:value_at(x)-limit,float(t[index-1]),float(t[index]),xtol=.0001))
    return {'status':'observed','time_s':time,'last_passing_sample_s':float(t[max(0,index-1)]),
            'first_failing_sample_s':float(t[index]),'numerically_refined':value_at is not None and index>0}


def run(root,label='original'):
    root=g.verify_gates(root);g.configure_environment(root);base=root/'stage3'/label
    done=base/'NO_CONTROL_ENGINEERING_FIRSTYEAR.json'
    if done.exists():
        saved=json.loads(done.read_text())
        if saved.get('analysis_source_sha256')!=g.sha256(__file__):raise ValueError('Analysis implementation changed; preserve the existing analysis')
        if saved['calibration_sha256']!=g.sha256(base/'CALIBRATION.json'):raise ValueError('Changed calibration')
        if saved['daily_csv']['sha256']!=g.sha256(root/saved['daily_csv']['path']):raise ValueError('Changed daily diagnostic CSV')
        for item in saved['cases']:
            for source in item['sources']:
                path=root/source['case_path'];folder=path.parent
                if g.sha256(path)!=source['case_sha256'] or g.sha256(folder/'configuration.json')!=source['configuration_sha256']:
                    raise ValueError('Changed actual source case')
                if g.sha256(folder/'RAW_COMPRESSION.json')!=source['raw_compression_manifest_sha256']:raise ValueError('Changed raw compression provenance')
                for raw in json.loads((folder/'RAW_COMPRESSION.json').read_text())['files']:
                    if g.sha256(folder/raw['gzip_path'])!=raw['gzip_sha256']:raise ValueError('Changed compressed actual source bytes')
        print('Verified existing immutable engineering analysis; no new GMAT or analysis execution.',flush=True)
        return saved
    plan=json.loads((base/'COAST_PLAN.json').read_text());cal=json.loads((base/'CALIBRATION.json').read_text())
    refs=cal['reference_mean_a_m'];frame=root/'cache/frames_2025_extended'
    if not frame.exists():frame=root.parent/'20261114_orbit_proposal_check/cache/frames_2025_extended'
    rotation,_=frame_interpolators(frame);allrows=[];dailyrows=[]
    for area in [.15,.25,.5]:
        for flux in [100,150,200]:
            selected=[j for j in plan['jobs'] if j['area_m2']==area and j['flux_sfu']==flux];reports={};sources=[]
            for job in selected:
                folder=Path(job['folder']);case_path=folder/'CASE_COMPLETED.json'
                if not case_path.exists():raise ValueError('Coast still running; wait for immutable completion: '+str(folder))
                case=json.loads(case_path.read_text());meta=json.loads((folder/'configuration.json').read_text())
                if case['status']!='passed' or g.sha256(folder/'configuration.json')!=case['configuration_sha256']:
                    raise ValueError('Corrupt actual coast input/completion')
                sid=job['satellite_id'];reports[sid]=g.parse_native(meta['native_reports'][sid],meta['native_columns'][sid],meta['max_step_s'],
                                                       expected_initial=np.asarray(meta['expected_post_burn_states'][sid]),checkpoint_duplicates=True)
                sources.append({'satellite_id':sid,'case_path':str(case_path.relative_to(root)),'case_sha256':g.sha256(case_path),
                                'source_run_id':case['run_id'],'configuration_sha256':case['configuration_sha256'],
                                'raw_compression_manifest_sha256':g.sha256(folder/'RAW_COMPRESSION.json')})
            ids=[j['satellite_id'] for j in selected];satrows={};node_splines={};end=min(reports[s][0][-1] for s in ids)
            # Native per-satellite clocks are irregular; interpolate RAAN only for
            # a diagnostic common<=30s grid, then refine detected crossings using
            # each original Cartesian Hermite curve.
            curves={sid:CubicHermiteSpline(t,y[:,:3],y[:,3:]) for sid,(t,y) in reports.items()}
            times=np.arange(0,end,20.);times=np.r_[times,end]
            satellites={s['satellite_id']:s for s in selected[0]['mission']['satellites']}
            target_nodes=np.array([satellites[sid]['raan_deg'] for sid in ids])
            target_gaps=(np.roll(target_nodes,-1)-target_nodes)%360.
            def states_at(sid,t):return np.concatenate([curves[sid](t),curves[sid](t,1)],axis=-1)
            for sid,(t,y) in reports.items():
                a,nodes=g.state_diagnostics(y);height=erfa.gc2gd(1,np.einsum('nij,nj->ni',rotation(t),y[:,:3]))[2]
                def negative_height(x):return -float(erfa.gc2gd(1,rotation(x)@curves[sid](x))[2])
                crossing=first_crossing(t,-height,-450000.,negative_height)
                if crossing['time_s'] is not None:crossing['epoch_utc']=g.add_elapsed_epoch('2025-01-01T00:00:00Z',crossing['time_s'])
                means=[]
                for day,left,right in daily_intervals(end):
                    mask=(t>left)&(t<right);tt=np.r_[left,t[mask],right]
                    aa=np.interp(tt,t,a);mean=float(np.trapezoid(aa,tt)/(right-left));error=mean-refs[sid]
                    means.append((day,error));dailyrows.append({'area_m2':area,'flux_sfu':flux,'satellite_id':sid,'day_end':day,
                                                                 'mean_semimajor_axis_m':mean,'reference_mean_a_m':refs[sid],'error_m':error})
                failed=next(((d,e) for d,e in means if abs(e)>5000.),None)
                node_change=float(np.rad2deg(np.unwrap(np.deg2rad(nodes)))[-1]-nodes[0])
                satrows[sid]={'native_coverage_end_s':float(t[-1]),'first_WGS84_lower450km_crossing':crossing,'minimum_native_sample_height_m':float(height.min()),
                              'maximum_native_sample_height_m':float(height.max()),
                              'actual_GCRS_RAAN_net_change_deg':node_change,
                              'actual_mean_GCRS_RAAN_rate_deg_per_day':node_change/(float(t[-1])/g.DAY),
                              'first_daily_mean_a_band_failure':{'status':'observed','day_end':failed[0],'time_s':failed[0]*g.DAY,'error_m':failed[1]} if failed else {'status':'not_observed_within_actual_native_coverage','coverage_end_s':float(t[-1])},
                              'height_extrema_scope':'Sampled extrema;450km first detected crossing refined with native Cartesian Hermite and frozen Earth transform. Boundary adoption extrema use a separate refinement guard.'}
            def gap_error(x):
                nodes=np.array([g.state_diagnostics(states_at(sid,x))[1] for sid in ids]);gaps=(np.roll(nodes,-1,axis=0)-nodes)%360.
                return np.max(np.abs(g.angle_error_deg(gaps,target_gaps[:,None] if np.ndim(x)>0 else target_gaps)),axis=0)
            errors=gap_error(times);cross=first_crossing(times,errors,2.,lambda x:float(gap_error(x)))
            if cross['time_s'] is not None:cross['epoch_utc']=g.add_elapsed_epoch('2025-01-01T00:00:00Z',cross['time_s'])
            allrows.append({'area_m2':area,'flux_sfu':flux,'covered_s':float(end),'full365day_native_coverage':bool(end>=365*g.DAY-.001),'sources':sources,'satellites':satrows,
                            'first_RAAN_spacing2deg_failure':cross,'RAAN_spacing_max_deg_sampled':float(np.max(errors)),
                            'RAAN_scope':'Chosen initial RAAN gaps only; not argument-of-latitude/along-track phase control.'})
            print(json.dumps({'experiment':'firstyear_no_control_engineering','area':area,'flux':flux,'status':'passed'}),flush=True)
    csvpath=base/'NO_CONTROL_DAILY_MEAN_A_v3.csv'
    fields=['area_m2','flux_sfu','satellite_id','day_end','mean_semimajor_axis_m','reference_mean_a_m','error_m']
    stream=io.StringIO(newline='');writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(dailyrows)
    payload=stream.getvalue().encode('utf-8')
    if csvpath.exists():
        if csvpath.read_bytes()!=payload:raise ValueError('Existing diagnostic CSV differs; preserve the earlier output')
    else:csvpath.write_bytes(payload)
    summary={'status':'passed','scope':'Observed first-year no-thrust engineering guards only; not a future extrapolation or annual access-performance guard.',
             'analysis_source_sha256':g.sha256(__file__),
             'cases':allrows,'calibration_sha256':g.sha256(base/'CALIBRATION.json'),'frame_metadata_sha256':g.sha256(frame/'metadata.json'),
             'daily_csv':{'path':csvpath.relative_to(root).as_posix(),'sha256':g.sha256(csvpath)},
             'limitations':['First365days only. Absence of an event is right-censored at the actual coverage end.',
                            'Daily mean-a decision time is day end; physical450km and RAAN crossings are separately refined.',
                            'Annual/spring/summer constellation, dwell and fixed-north rate guards require the separate completed-period access analysis.',
                            'Month/cumulative access diagnostics must not be called the first annual-performance failure date.']}
    diagnostic=root/'stage3/AXIS_CONVENTION_DIAGNOSTIC.json'
    if diagnostic.exists():
        summary['initial_axis_diagnostic']={'path':diagnostic.relative_to(root).as_posix(),'sha256':g.sha256(diagnostic),
            'interpretation':'GCRS40deg elements do not imply equal inclination relative to epoch CIP/native Earth axes. This is an explanatory diagnostic; its first-order CIP-axis nodal rate is not exact GCRS RAAN and does not replace actual GMAT drift or maneuver budgets.'}
    g.save_json(done,summary);return summary


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--label',default='original');a=p.parse_args();run(a.root,a.label)
