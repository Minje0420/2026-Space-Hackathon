"""Prescribed altitude/roll trade study with unchanged angular-rate limits.

This root-only design tool may compare field implementations. Field adapters
remain independent. Kinematic qualification is not a dynamics or sensor result.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import csv
from datetime import datetime, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path
import sys
import time

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from interface_sdk.runtime import write_json
from interface_sdk.validation import canonical_hash, contract_hash, file_hash, load_json, validate_json
from orbit.src.model import AccessAnalysis


def make_request(altitude_km, run_id):
    original=load_json(ROOT/'orbit/examples/request.json')
    request=deepcopy(original)
    request.update(run_id=run_id,module='orbit',operation='analyze',inputs={})
    mission=request['mission']
    mission['mission_id']=f'qualified-altitude-{altitude_km:g}km-v1'
    mission['epoch_utc']='2025-06-21T00:00:00Z'
    mission['duration_s']=86400.
    for index,satellite in enumerate(mission['satellites']):
        satellite.update(altitude_m=float(altitude_km*1000),inclination_deg=40.,
                         raan_deg=float(index*120),argument_of_latitude_deg=0.)
    for index,facility in enumerate(mission['facilities']):
        facility['facility_id']=f'design-syn-{index+1}'
        facility['name']=f'Synthetic design point {index+1}; not a real facility'
    mission['assumptions']={
        'targets':'Synthetic36/36.5degN,127/128degE point targets; no actual facility list.',
        'baseline':'500km3sat40deg,RAAN0/120/240,u0 preserved; named altitude variants are explicit redesigns.',
        'weather':'cloud_fraction=0 is a clear-sky assumption; not observed weather.',
        'payload':'Alternative roll is conditional on payload roll freedom. Fixedoptics pixel scale grows with altitude;25m at500km implies25*h/500m, not25m atallaltitudes.',
        'design':'Prescribed altitude set and samephysicalconstraints; no tuning to produce2.5x SSO ratio.',
    }
    request['parameters']={
        'force_model':'j2','rtol':1e-10,'atol':1e-5,'max_step_s':120.,
        'event_step_s':60.,'event_tolerance_s':1e-5,'frame_interpolation_step_s':10.,
        'cloud_fraction':0.,'ephemeris_step_s':5.,
    }
    validate_json(request,'request.schema.json')
    return request


def rate_runs(times,rate,limit=.8,guard_s=.1):
    """Linear crossing interpolation, then one-grid guard at internal edges."""
    times=np.asarray(times); rate=np.asarray(rate)
    intervals=[]; begin=float(times[0]) if rate[0]<=limit else None
    for a,b,ra,rb in zip(times[:-1],times[1:],rate[:-1],rate[1:]):
        if (ra<=limit)!=(rb<=limit):
            crossing=float(a+(limit-ra)/(rb-ra)*(b-a))
            if rb<=limit:
                begin=crossing+guard_s
            elif begin is not None:
                end=crossing-guard_s
                if end>begin: intervals.append([begin,end])
                begin=None
    if begin is not None and times[-1]>begin:
        intervals.append([begin,float(times[-1])])
    return intervals


def ground_vectors(analysis,facility,times):
    ground,_=analysis.frames.ground(facility)
    return np.einsum('nji,j->ni',analysis.frames.rotation(times),ground)


def los_lower_bound(analysis,satellite,facility,times):
    """|unitLOSdot|, physical minimum instantaneous body rate with free roll.

    Target velocity is a centered0.05s exact terrestrial-to-celestial difference.
    Satellite velocity comes directly from the same dense Cartesian solution.
    """
    times=np.asarray(times)
    state=analysis.propagator.state(satellite,times)
    ground=ground_vectors(analysis,facility,times)
    delta=.05
    ground_velocity=(ground_vectors(analysis,facility,times+delta)-
                     ground_vectors(analysis,facility,times-delta))/(2*delta)
    los=ground-state[:,:3]
    distance=np.linalg.norm(los,axis=1)
    unit=los/distance[:,None]
    relative_velocity=ground_velocity-state[:,3:]
    derivative=(relative_velocity-unit*np.sum(relative_velocity*unit,axis=1)[:,None])/distance[:,None]
    return np.linalg.norm(derivative,axis=1)


def sparse_ephemeris(analysis,satellite,start,end):
    # Diagnostic reference only: local window+padding, not a contract artifact.
    begin=max(0.,np.floor((start-.5)/5.)*5.)
    finish=min(analysis.duration,np.ceil((end+.5)/5.)*5.)
    times=np.unique(np.r_[np.arange(begin,finish,5.),finish])
    names=['x_m','y_m','z_m','vx_m_s','vy_m_s','vz_m_s']
    return [{'satellite_id':satellite['satellite_id'],'time_s':float(t),'frame':'GCRS',
             **dict(zip(names,map(float,state)))} for t,state in zip(times,analysis.propagator.state(satellite,times))]


def source_hashes(lower_only):
    paths=[Path(__file__),*sorted((ROOT/'orbit/src').glob('*.py')),ROOT/'orbit/requirements.txt']
    if not lower_only:
        paths.extend([*sorted((ROOT/'adcs/src').glob('*.py')),ROOT/'adcs/requirements.txt'])
    return {p.relative_to(ROOT).as_posix():file_hash(p) for p in paths}


def make_plots(output,rows):
    os.environ.setdefault('MPLCONFIGDIR',str(output/'.mplconfig'))
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    modes=sorted({row['roll_reference'] for row in rows})
    fig,axes=plt.subplots(2,1,figsize=(10,8),sharex=True,constrained_layout=True)
    for mode in modes:
        selected=[row for row in rows if row['roll_reference']==mode]
        altitudes=sorted({row['altitude_km'] for row in selected})
        axes[0].plot(altitudes,[max(row['conservative_peak_rate_deg_s'] for row in selected if row['altitude_km']==h) for h in altitudes],'-o',label=mode)
        axes[1].plot(altitudes,[max(row['longest_rate_qualified_s'] for row in selected if row['altitude_km']==h) for h in altitudes],'-o',label=mode)
    axes[0].axhline(.8,color='black',linestyle='--',label='unchanged0.8deg/s limit')
    axes[1].axhline(80,color='black',linestyle='--',label='80s target')
    axes[1].axhline(105,color='gray',linestyle=':',label='105s individualinterval')
    axes[0].set_ylabel('Largest window peak with1.15margin (deg/s)')
    axes[1].set_ylabel('Longest continuous rate-qualified interval (s)')
    axes[1].set_xlabel('Explicit altitude redesign (km);500km baseline retained')
    for ax in axes: ax.grid(alpha=.3); ax.legend(fontsize=8)
    fig.suptitle('Kinematic screening only:3sat40deg,30degpointing/Sun; synthetic2targets')
    fig.savefig(output/'altitude_roll_screening.png',dpi=160); plt.close(fig)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--altitudes-km',type=float,nargs='+',default=[500,550,600,650,700,750,800,1000])
    parser.add_argument('--lower-bound-only',action='store_true')
    parser.add_argument('--reference-step-s',type=float,default=.1)
    args=parser.parse_args()
    if not 0<args.reference_step_s<=.2: raise ValueError('reference step must be in(0,.2]')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    output=(ROOT/(args.output or Path('outputs')/('qualified_design_screen_'+stamp))).resolve()
    if not output.is_relative_to(ROOT): raise ValueError('Output must remain in project')
    output.mkdir(parents=True,exist_ok=False)
    sources=source_hashes(args.lower_bound_only)
    if not args.lower_bound_only:
        from adcs.src.geometry import Ephemeris, Reference
        if 'parallel_transport' not in inspect.getsource(Reference):
            raise RuntimeError('Wait for the explicit parallel_transport Reference implementation')
    started=time.perf_counter(); all_rows=[]; case_reports=[]
    for altitude in args.altitudes_km:
        name=f'altitude_{altitude:g}km'
        directory=output/name; directory.mkdir()
        request=make_request(altitude,stamp+'-'+name)
        write_json(directory/'orbit_request.json',request)
        tick=time.perf_counter(); analysis=AccessAnalysis(request); windows=analysis.windows()
        satellites={s['satellite_id']:s for s in request['mission']['satellites']}
        facilities={f['facility_id']:f for f in request['mission']['facilities']}
        with (directory/'geometric_windows.csv').open('w',encoding='utf8',newline='') as handle:
            writer=csv.DictWriter(handle,fieldnames=list(windows[0]) if windows else ['window_id'])
            writer.writeheader(); writer.writerows(windows)
        rows=[]
        for window in windows:
            satellite=satellites[window['satellite_id']]; facility=facilities[window['facility_id']]
            a,b=window['start_s'],window['end_s']
            times=np.linspace(a,b,max(3,int(np.ceil((b-a)/args.reference_step_s))+1))
            lower=los_lower_bound(analysis,satellite,facility,times)
            modes=[('los_lower_bound',times,lower)]
            if not args.lower_bound_only:
                eph=Ephemeris(sparse_ephemeris(analysis,satellite,a,b),satellite['satellite_id'])
                for mode in ['projected_gcrs_north','parallel_transport']:
                    params={'earth_rotation_model':'iau2006_2000a','reference_step_s':args.reference_step_s,
                            'frame_interpolation_step_s':10.,'roll_reference':mode}
                    ref=Reference(eph,facility,request['mission'],params,time_range=(max(eph.t[0],a-.2),min(eph.t[-1],b+.2)))
                    mask=(ref.t>=a)&(ref.t<=b)
                    rt=np.r_[a,ref.t[mask],b]
                    rate=np.linalg.norm(np.vstack([ref(float(t))[1] for t in rt]),axis=1)
                    modes.append((mode,rt,rate))
            for mode,times_for_mode,rate in modes:
                conservative=np.rad2deg(rate)*1.15
                intervals=rate_runs(times_for_mode,conservative,.8,args.reference_step_s)
                longest=max((end-start for start,end in intervals),default=0.)
                row={'altitude_km':float(altitude),'satellite_id':window['satellite_id'],
                     'facility_id':window['facility_id'],'window_id':window['window_id'],
                     'roll_reference':mode,'geometric_start_s':a,'geometric_end_s':b,
                     'geometric_duration_s':b-a,'raw_peak_rate_deg_s':float(np.rad2deg(rate).max()),
                     'conservative_peak_rate_deg_s':float(conservative.max()),
                     'full_window_rate_pass':bool(np.all(conservative<=.8)),
                     'longest_rate_qualified_s':float(longest),'kinematic_ge80s':bool(longest>=80.),
                     'kinematic_ge105s':bool(longest>=105.),
                     'fixed_optics_pixel_scale_m':25.*altitude/500.,
                     'rate_qualified_intervals_s':intervals,'qualification':'kinematic_only; requires actual ADCS dynamics and split-window revalidation'}
                rows.append(row); all_rows.append(row)
        report={'request_sha256':file_hash(directory/'orbit_request.json'),'mission_sha256':canonical_hash(request['mission']),
                'parameters_sha256':canonical_hash(request['parameters']),'contract_sha256':contract_hash(),
                'altitude_km':float(altitude),'geometric_window_count':len(windows),'rows':rows,
                'propagation':analysis.propagator.metadata(),'frames':analysis.frames.metadata(),
                'elapsed_s':time.perf_counter()-tick}
        write_json(directory/'screening.json',report); case_reports.append({k:v for k,v in report.items() if k not in ['rows','propagation','frames']})
        counts={mode:sum(r['kinematic_ge80s'] for r in rows if r['roll_reference']==mode) for mode in sorted({r['roll_reference'] for r in rows})}
        print(f'{altitude:g}km: {len(windows)} geometricwindows;>=80s ratescreen={counts};{report["elapsed_s"]:.2f}s',flush=True)
    changed=[name for name,digest in sources.items() if file_hash(ROOT/name)!=digest]
    summary={'status':'completed','scope':'Kinematic prescribed design screen, not actualdynamics qualification or acquisition/detection success',
             'rate_limit_deg_s':.8,'cost_safety_factor':1.15,'reference_step_s':args.reference_step_s,
             'source_sha256':sources,'source_changed_during_run':changed,'cases':case_reports,'rows':all_rows,
             'constraints_unchanged':'30deg offnadir;30degSun;3sat40deg;RAAN0/120/240;u0;clear-sky;synthetic2targets',
             'tradeoff':'Altitude variants explicitly change design. Pixel scaling assumes fixed optics; no25mGSD guarantee above500km. Parallel transport assumes roll-free payload.',
             'elapsed_s':time.perf_counter()-started}
    write_json(output/'summary.json',summary)
    flat=[{**{k:v for k,v in row.items() if k!='rate_qualified_intervals_s'},'intervals_json':json.dumps(row['rate_qualified_intervals_s'])} for row in all_rows]
    if flat:
        with (output/'summary.csv').open('w',encoding='utf8',newline='') as handle:
            writer=csv.DictWriter(handle,fieldnames=list(flat[0]));writer.writeheader();writer.writerows(flat)
        make_plots(output,all_rows)
    print(json.dumps({'output':str(output),'rows':len(all_rows),'source_changed_during_run':changed,'elapsed_s':summary['elapsed_s']}),flush=True)


if __name__=='__main__':
    main()
