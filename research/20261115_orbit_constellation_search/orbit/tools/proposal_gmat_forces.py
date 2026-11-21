"""Stage E: actual GMAT high-order gravity/third-body/drag/SRP experiments.

This adapter belongs to the isolated proposal-check working copy.  It does not
change orbit/src or the common contract.  All supplied states are actual GCRS
Cartesian states in m and m/s at mission.epoch_utc; no element/TLE refitting.
"""
from pathlib import Path
import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from validation.gmat.physics import tai_mod_julian, write_frozen_cip_kernel
from validation.gmat.generator import generate_script


def sha256(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            result.update(block)
    return result.hexdigest()


def save_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False,
                                    allow_nan=False) + '\n', encoding='utf-8')


def _quote(path):
    value = Path(path).resolve().as_posix()
    if any(c in value for c in ["'", '\n', '\r']):
        raise ValueError('GMAT paths cannot contain quotes or newlines')
    return "'" + value + "'"


def _states(mission, initial_states):
    result = {}
    for satellite in mission['satellites']:
        sid = satellite['satellite_id']
        value = np.asarray(initial_states[sid], dtype=float)
        if value.shape != (6,) or not np.all(np.isfinite(value)):
            raise ValueError('Expected one finite six-component initial state: ' + sid)
        if not 6e6 < np.linalg.norm(value[:3]) < 9e6:
            raise ValueError('Initial state is not Earth LEO in metres: ' + sid)
        if not 4000 < np.linalg.norm(value[3:]) < 11000:
            raise ValueError('Initial velocity is not Earth LEO in m/s: ' + sid)
        result[sid] = value
    return result


def generate_full_force_script(mission, initial_states, output_dir, gmat_root,
                               drag_area_m2=0.25, solar_flux=150.0,
                               max_step_s=30.0, drag_enabled=True,
                               accuracy=1e-12):
    """Generate EGM96 20x20, Sun+Luna, MSISE90, SRP; return report metadata.

    Weather is an assumed constant F107=F107A and Kp=3, not observed weather.
    Nodrag changes only atmospheric drag and provides a decay-difference control.
    """
    output_dir, gmat_root = Path(output_dir).resolve(), Path(gmat_root).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    script = output_dir / 'propagate.script'
    if script.exists():
        raise FileExistsError('Choose a new GMAT output folder')
    duration = float(mission['duration_s'])
    values = [duration, drag_area_m2, solar_flux, max_step_s, accuracy]
    if not all(math.isfinite(float(x)) and x > 0 for x in values):
        raise ValueError('Duration, areas, flux, step and accuracy must be positive')
    if mission.get('position_frame', 'GCRS') != 'GCRS':
        raise ValueError('GCRS initial axes are required')
    states = _states(mission, initial_states)
    gravity = gmat_root / 'data/gravity/earth/EGM96.cof'
    if not gravity.is_file():
        raise FileNotFoundError(gravity)
    with gravity.open(encoding='ascii') as stream:
        gravity_header = next(line.strip() for line in stream if line.startswith('POTFIELD'))
    lines = ['% Stage E: realistic-forces sensitivity; NOT a matched J2 model.',
             'Create CoordinateSystem EarthGCRS;',
             'GMAT EarthGCRS.Origin = Earth;',
             'GMAT EarthGCRS.Axes = ICRF;']
    reports, columns, names = {}, {}, []
    for index, sat in enumerate(mission['satellites'], 1):
        sid = sat['satellite_id']; name = 'Probe' + str(index); report = 'States' + str(index)
        names.append(name)
        report_path = output_dir / ('states_' + str(index) + '.txt')
        columns[sid] = [name + '.ElapsedSecs'] + [name + '.EarthGCRS.' + c for c in ['X','Y','Z','VX','VY','VZ']]
        reports[sid] = str(report_path)
        lines += [f'Create Spacecraft {name};', f'GMAT {name}.DateFormat = TAIModJulian;',
                  f"GMAT {name}.Epoch = '{tai_mod_julian(mission['epoch_utc'])}';",
                  f'GMAT {name}.CoordinateSystem = EarthGCRS;',
                  f'GMAT {name}.DisplayStateType = Cartesian;']
        lines += [f'GMAT {name}.{c} = {value/1000.0:.17g};' for c,value in zip(['X','Y','Z','VX','VY','VZ'],states[sid])]
        lines += [f'GMAT {name}.DryMass = 50;',f'GMAT {name}.Cd = 2.2;',
                  f'GMAT {name}.Cr = 1.8;',f'GMAT {name}.DragArea = {drag_area_m2:.17g};',
                  f'GMAT {name}.SRPArea = 0.5;',f'Create ReportFile {report};',
                  f'GMAT {report}.Filename = {_quote(report_path)};',f'GMAT {report}.Precision = 17;',
                  f'GMAT {report}.WriteHeaders = true;',f'GMAT {report}.LeftJustify = On;',
                  f'GMAT {report}.ZeroFill = Off;',f'GMAT {report}.ColumnWidth = 28;',
                  f"GMAT {report}.Add = {{{', '.join(columns[sid])}}};"]
    lines += ['Create ForceModel Forces;','GMAT Forces.CentralBody = Earth;',
              'GMAT Forces.PrimaryBodies = {Earth};','GMAT Forces.PointMasses = {Sun, Luna};',
              'GMAT Forces.GravityField.Earth.Degree = 20;',
              'GMAT Forces.GravityField.Earth.Order = 20;',
              f'GMAT Forces.GravityField.Earth.PotentialFile = {_quote(gravity)};',
              "GMAT Forces.GravityField.Earth.TideModel = 'None';",
              'GMAT Forces.SRP = On;','GMAT Forces.SRP.SRPModel = Spherical;',
              'GMAT Forces.SRP.Flux = 1367;','GMAT Forces.RelativisticCorrection = Off;',
              'GMAT Forces.ErrorControl = RSSStep;']
    if drag_enabled:
        lines += ['GMAT Forces.Drag.AtmosphereModel = MSISE90;',
                  'GMAT Forces.Drag.DragModel = Spherical;',
                  'GMAT Forces.Drag.HistoricWeatherSource = ConstantFluxAndGeoMag;',
                  'GMAT Forces.Drag.PredictedWeatherSource = ConstantFluxAndGeoMag;',
                  f'GMAT Forces.Drag.F107 = {solar_flux:.17g};',
                  f'GMAT Forces.Drag.F107A = {solar_flux:.17g};',
                  'GMAT Forces.Drag.MagneticIndex = 3;']
    else:
        lines.append('GMAT Forces.Drag.AtmosphereModel = None;')
    lines += ['Create Propagator Integrator;','GMAT Integrator.FM = Forces;',
              'GMAT Integrator.Type = RungeKutta89;',f'GMAT Integrator.InitialStepSize = {max_step_s:.17g};',
              f'GMAT Integrator.Accuracy = {accuracy:.17g};','GMAT Integrator.MinStep = 0.000001;',
              f'GMAT Integrator.MaxStep = {max_step_s:.17g};','GMAT Integrator.MaxStepAttempts = 100;',
              'GMAT Integrator.StopIfAccuracyIsViolated = true;','BeginMissionSequence;',
              f"Propagate Integrator({', '.join(names)}) {{{names[0]}.ElapsedSecs = {duration:.17g}}};"]
    script.write_text('\n'.join(lines)+'\n',encoding='ascii')
    meta = dict(script_path=str(script),reports=reports,report_columns=columns,
                report_frame='EarthGCRS',report_units='km,km/s',report_sampling='integrator_steps',
                report_step_s=float(max_step_s),duration_s=duration,epoch_utc=mission['epoch_utc'],
                initial_states_gcrs_m_m_s={s:x.tolist() for s,x in states.items()},
                force_model=dict(kind='full' if drag_enabled else 'full_without_drag',
                    gravity='EGM96',degree=20,order=20,gravity_header=gravity_header,
                    pole='GMAT native evolving Earth BodyFixed axes',third_bodies=['Sun','Luna'],
                    atmosphere='MSISE90' if drag_enabled else None,mass_kg=50.,cd=2.2,
                    drag_area_m2=float(drag_area_m2),f107=float(solar_flux),f107a=float(solar_flux),
                    magnetic_index_kp=3.,weather='assumed constant flux and geomagnetism, not observations',
                    srp=True,srp_cr=1.8,srp_area_m2=.5,srp_flux_w_m2=1367.,
                    relativity=False,tides=False,station_keeping=False),
                integrator='RungeKutta89',accuracy=float(accuracy),max_step_s=float(max_step_s),
                supporting_files=[dict(role='gravity',path=str(gravity),sha256=sha256(gravity))],
                limitations=['Compared with the local fixed-CIP J2geo model, measured gravity constants, native pole and perturbing forces all differ.',
                             'This is sensitivity of a prescribed spacecraft and constant space-weather assumptions, not orbit prediction certification.'])
    save_json(output_dir/'configuration.json',meta)
    return meta


def generate_matched_j2_script(mission, initial_states, output_dir, gmat_root,
                               max_step_s=30., force_epoch_utc='2025-01-01T00:00:00Z'):
    """J2geo control from arbitrary seasonal state, retaining Stage A's Jan-1 pole."""
    states=_states(mission,initial_states)
    request={'mission':mission,'parameters':{'force_model':'j2'}}
    meta=generate_script(request,output_dir,max_step_s=max_step_s,report_step_s=max_step_s,
                         axis_policy='frozen_cip',gmat_root=gmat_root)
    path=Path(meta['script_path']);script=path.read_text()
    for i,sat in enumerate(mission['satellites'],1):
        sid=sat['satellite_id']
        for component,value in zip(['X','Y','Z','VX','VY','VZ'],states[sid]/1000.):
            pattern=rf'^GMAT Probe{i}\.{component} = .*;$'
            script,count=re.subn(pattern,f'GMAT Probe{i}.{component} = {value:.17g};',script,flags=re.M)
            if count!=1:raise RuntimeError('Unexpected matched-J2 script initial-state layout')
        meta['initial_states'][sid]={'gcrs_m_m_s':states[sid].tolist(),'gmat_icrf_km_km_s':(states[sid]/1000).tolist()}
    path.write_text(script,encoding='ascii')
    kernel=Path(output_dir)/'frozen_cip.tf'
    fixed=write_frozen_cip_kernel(kernel,force_epoch_utc)
    meta['fixed_axis']=fixed;meta['force_epoch_utc']=force_epoch_utc
    meta['duration_s']=float(mission['duration_s']);meta['epoch_utc']=mission['epoch_utc']
    meta['initial_states_gcrs_m_m_s']={s:x.tolist() for s,x in states.items()}
    meta['conventions']['local_j2_axis_gcrs']=fixed['pole_gcrs']
    meta['conventions']['force_axis_epoch_utc']=force_epoch_utc
    for artifact in meta['supporting_files']:
        if artifact['role']=='fixed_axis_kernel':artifact['sha256']=sha256(kernel)
    save_json(Path(output_dir)/'configuration.json',meta)
    return meta


def run_generated(meta, executable, timeout_s=1800):
    """Actual process with per-run startup outputs, preserving shared runtime files."""
    executable=Path(executable).resolve();out=Path(meta['script_path']).parent
    source=executable.parent/'gmat_startup_file.txt';text=source.read_text()
    override={'ROOT_PATH':executable.parents[1].as_posix()+'/',
              'OUTPUT_PATH':out.as_posix()+'/',
              'FILE_UPDATE_PATH':(out/'updates').as_posix()+'/',
              'GUI_CONFIG_PATH':(out/'gui_config').as_posix()+'/'}
    for folder in [out/'updates',out/'gui_config']:folder.mkdir(exist_ok=True)
    for key,value in override.items():
        text,count=re.subn(rf'^{key}\s*=.*$',key+' = '+value,text,flags=re.M)
        if count!=1:raise ValueError('Missing/ambiguous startup key: '+key)
    startup=out/'gmat_startup_isolated.txt';startup.write_text(text)
    command=[str(executable),'--startup_file',str(startup),'--logfile',str(out/'gmat.log'),'--run',meta['script_path']]
    start=time.monotonic();env=os.environ.copy();env.update({'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1'})
    error=None
    try:
        process=subprocess.run(command,cwd=executable.parent,env=env,capture_output=True,timeout=timeout_s,
                               creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        stdout,stderr,exit_code=process.stdout,process.stderr,process.returncode
    except subprocess.TimeoutExpired as exc:
        stdout,stderr,exit_code=exc.stdout or b'',exc.stderr or b'',None
        error='GMAT timed out'
    except OSError as exc:
        stdout,stderr,exit_code=b'',str(exc).encode(),None
        error='GMAT could not launch: '+str(exc)
    (out/'stdout.log').write_bytes(stdout);(out/'stderr.log').write_bytes(stderr)
    record=dict(command=command,cwd=str(executable.parent),exit_code=exit_code,
                elapsed_s=time.monotonic()-start,executable_sha256=sha256(executable),startup_sha256=sha256(startup),
                script_sha256=sha256(meta['script_path']),timeout_s=timeout_s)
    if error:record['error']=error
    save_json(out/'execution.json',record)
    message=(stdout+stderr).decode(errors='replace')
    if error or exit_code!=0 or 'Mission run completed.' not in message:
        raise RuntimeError('GMAT execution failed; inspect raw logs: '+str(out))
    return record


def parse_report(path, columns, duration_s, max_step_s, time_tolerance_s=1e-4):
    """Long-run ReportFile parser; no one-day/regular-grid assumption."""
    path=Path(path)
    with path.open(encoding='utf-8-sig') as stream:
        header=next((line.split() for line in stream if line.strip()),[])
        if header!=list(columns) or len(header)!=7:raise ValueError('Wrong GMAT frame/header: '+str(path))
        rows=[]
        for line in stream:
            if not line.strip() or line.split()==header:continue
            row=[float(x.replace('D','E')) for x in line.split()]
            if len(row)!=7:raise ValueError('Corrupt GMAT row')
            rows.append(row)
    data=np.asarray(rows,dtype=float)
    if data.ndim!=2 or len(data)<2 or not np.all(np.isfinite(data)):raise ValueError('Missing/nonfinite GMAT states')
    t=data[:,0];states=data[:,1:]*1000.
    if abs(t[0])>time_tolerance_s or abs(t[-1]-duration_s)>time_tolerance_s:raise ValueError('Incomplete GMAT horizon')
    if np.any(np.diff(t)<=0) or np.max(np.diff(t))>max_step_s+time_tolerance_s:raise ValueError('Nonmonotonic/missing GMAT samples')
    if not np.all((np.linalg.norm(states[:,:3],axis=1)>5e6)&(np.linalg.norm(states[:,:3],axis=1)<1e8)):
        raise ValueError('GMAT report does not have declared Earth-relative km units')
    if not np.all((np.linalg.norm(states[:,3:],axis=1)>4000)&(np.linalg.norm(states[:,3:],axis=1)<11000)):
        raise ValueError('GMAT report velocity does not have declared Earth LEO km/s units')
    return t,states


def parse_generated(meta, output_npz=None):
    reports={sid:parse_report(path,meta['report_columns'][sid],meta['duration_s'],meta['max_step_s'])
             for sid,path in meta['reports'].items()}
    for sid,(t,y) in reports.items():
        expected=np.asarray(meta['initial_states_gcrs_m_m_s'][sid])
        if np.linalg.norm(y[0,:3]-expected[:3])>0.001 or np.linalg.norm(y[0,3:]-expected[3:])>1e-6:
            raise ValueError('GMAT initial state/frame/time mismatch: '+sid)
    if output_npz:
        arrays={}
        for index,(sid,(t,y)) in enumerate(reports.items()):arrays['t'+str(index)]=t;arrays['y'+str(index)]=y
        np.savez_compressed(output_npz,**arrays)
    return reports


def daily_orbit_diagnostics(reports, mu_m3_s2=3.986004415e14,
                            radius_m=6378137.0, duration_s=None):
    """Time-weighted dynamical-day means, not unweighted accepted-step means.

    Altitude here is a geocentric-radius proxy.  Kepler a and GCRS RAAN are
    osculating diagnostics in a non-Keplerian force model, not fitted elements.
    """
    rows=[]
    for sid,(t,y) in reports.items():
        t=np.asarray(t);y=np.asarray(y)
        end=float(duration_s if duration_s is not None else t[-1])
        if abs(end-round(end))<1e-4:end=float(round(end))
        r=np.linalg.norm(y[:,:3],axis=1);v2=np.sum(y[:,3:]**2,axis=1)
        a=1./(2./r-v2/mu_m3_s2)
        h=np.cross(y[:,:3],y[:,3:])
        raan=np.unwrap(np.arctan2(h[:,0],-h[:,1]))
        for day in range(int(np.ceil(end/86400.))):
            left,right=day*86400.,min((day+1)*86400.,end)
            if right<=left:continue
            grid=np.r_[left,t[(t>left)&(t<right)],right]
            def mean(values):return float(np.trapezoid(np.interp(grid,t,values),grid)/(right-left))
            rows.append(dict(satellite_id=sid,elapsed_day=day,start_s=left,end_s=right,
                             mean_geocentric_altitude_m=mean(r)-radius_m,
                             mean_osculating_semimajor_axis_m=mean(a),
                             mean_raan_gcrs_deg=float(np.rad2deg(mean(raan)))))
    return rows


def plane_spacing_diagnostics(daily_rows):
    """Ordered sat-ID node gaps for the original three-plane comparison."""
    result=[]
    for day in sorted({r['elapsed_day'] for r in daily_rows}):
        rows=sorted([r for r in daily_rows if r['elapsed_day']==day],key=lambda r:r['satellite_id'])
        if len(rows)!=3:continue
        nodes=np.asarray([r['mean_raan_gcrs_deg'] for r in rows])
        gaps=(np.roll(nodes,-1)-nodes)%360.
        result.append(dict(elapsed_day=day,satellite_ids=[r['satellite_id'] for r in rows],
                           node_gaps_deg=gaps.tolist(),max_absolute_error_from_120_deg=float(np.max(np.abs(gaps-120.)))))
    return result


def rough_lifetime_from_drag_controls(drag_rows,nodrag_rows,reference_altitude_m=500000.,
                                      reentry_altitude_m=120000.,scale_heights_km=(40.,50.,70.)):
    """Rough constant-weather exponential-density estimate, not a lifetime propagation.

    Remove the no-drag control's mean-a motion, fit the secular drag difference,
    then integrate dh/dt=-decay(h0)*exp((h0-h)/H).  Frozen H=50 km with40/70
    km brackets is an illustration of uncertainty, not calibrated density data.
    """
    controls={(r['satellite_id'],r['elapsed_day']):r for r in nodrag_rows}
    records=[]
    for sid in sorted({r['satellite_id'] for r in drag_rows}):
        rows=sorted([r for r in drag_rows if r['satellite_id']==sid and (sid,r['elapsed_day']) in controls],key=lambda r:r['elapsed_day'])
        if len(rows)<3:
            records.append(dict(satellite_id=sid,status='undefined',reason='Fewer than3 daily controls'))
            continue
        x=np.asarray([(r['start_s']+r['end_s'])/2/86400. for r in rows])
        delta=np.asarray([r['mean_osculating_semimajor_axis_m']-controls[(sid,r['elapsed_day'])]['mean_osculating_semimajor_axis_m'] for r in rows])
        slope=float(np.polyfit(x,delta,1)[0]);decay=-slope
        record=dict(satellite_id=sid,drag_relative_semimajor_axis_slope_m_day=slope,
                    fit_days=len(rows),reference_altitude_m=reference_altitude_m,reentry_altitude_m=reentry_altitude_m,
                    formula='t_days=H_m/decay_m_day*(1-exp(-(h0-h_reentry)/H_m))')
        if decay<=0:
            record.update(status='undefined',reason='No positive drag-only decay inferred; no numeric lifetime invented')
        else:
            estimates={str(int(h)):float(h*1000/decay*(1-np.exp(-(reference_altitude_m-reentry_altitude_m)/(h*1000)))/365.2425) for h in scale_heights_km}
            record.update(status='rough_estimate_only',lifetime_years_by_scale_height_km=estimates,
                          limitations=['Assumed constant F107/F107A/Kp and fixed ballistic areas; solar cycle, attitude-area changes and future weather not forecast.',
                                       'An exponential scale-height illustration extrapolated from a90-day decay comparison, not an integration to reentry or disposal-compliance assessment.'])
        records.append(record)
    return records


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--gmat-root',required=True);parser.add_argument('--drag-area',type=float,default=.25)
    parser.add_argument('--solar-flux',type=float,default=150.);parser.add_argument('--max-step',type=float,default=30.)
    parser.add_argument('--no-drag',action='store_true');parser.add_argument('--generate-only',action='store_true')
    args=parser.parse_args();request=json.loads(Path(args.input).read_text(encoding='utf-8-sig'))
    out=Path(args.output).resolve()
    if out.exists():raise FileExistsError('Use a NEW output folder')
    out.mkdir(parents=True);save_json(out/'request.json',request)
    meta=generate_full_force_script(request['mission'],request['initial_states'],out,args.gmat_root,
                                    drag_area_m2=args.drag_area,solar_flux=args.solar_flux,
                                    max_step_s=args.max_step,drag_enabled=not args.no_drag)
    if not args.generate_only:
        run_generated(meta,Path(args.gmat_root)/'bin'/('GmatConsole.exe' if os.name=='nt' else 'GmatConsole'))
        reports=parse_generated(meta,out/'trajectory.npz')
        save_json(out/'parse_summary.json',{'status':'passed','source_request_sha256':sha256(args.input),
                  'reports':{sid:{'samples':len(t),'first_s':float(t[0]),'last_s':float(t[-1]),
                                  'raw_sha256':sha256(meta['reports'][sid])} for sid,(t,y) in reports.items()}})
    print(str(out))


if __name__=='__main__':main()
