"""Read-only independent audit of saved GMAT runs; never rerun or rewrite evidence.

Uses only the Python standard library. It verifies recorded hashes, commands,
raw reports, independent vector norms/window arithmetic, and conserved physical
quantities. Only the 2-body analytical circular solution is a second trajectory
reference; J2 invariant diagnostics do not replace external propagation tests.
"""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
CASES = ['01_two_body', '02_j2_frozen_cip', '03_original_500km', '04_changed_650km_v4']
CRITERIA_SHA = '2d4529ebb8f41fa7f1e1c35b727315e3948492310df5a42810c8a32dbaaeb363'
EXE_SHA = '36c880ad6c3f5e69b2e7e90c9d9cec4086eced9c1073fc5b289966d54db15f5f'
CONTRACT_SHA = '9ab28bc826816b9c2b47fc01c357d12215bbe9a1e13ddd56eeb967a51b80d0a7'
_hash_cache = {}


def file_sha(path):
    path = Path(path).resolve()
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _hash_cache:
        h = hashlib.sha256()
        with path.open('rb') as f:
            for block in iter(lambda: f.read(1024 * 1024), b''):
                h.update(block)
        _hash_cache[key] = h.hexdigest()
    return _hash_cache[key]


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def json_sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False, allow_nan=False).encode('utf-8')).hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def close(a, b, label, abs_tol=1e-11, rel_tol=1e-10):
    require(math.isclose(float(a), float(b), abs_tol=abs_tol, rel_tol=rel_tol),
            f'{label}: recomputed {a!r}, recorded {b!r}')


def canonical_artifact(root, relative):
    p = Path(relative)
    require(not p.is_absolute() and '..' not in p.parts, f'Unsafe artifact path: {relative}')
    resolved = (Path(root) / p).resolve()
    require(resolved.is_relative_to(Path(root).resolve()), f'Artifact escapes root: {relative}')
    return resolved


def audit_artifacts(root, summary):
    seen = set()
    for item in summary['artifacts']:
        relative = item['path']
        require(relative not in seen, f'Duplicate artifact {relative}')
        seen.add(relative)
        path = canonical_artifact(root, relative)
        require(path.is_file(), f'Missing artifact {path}')
        require(file_sha(path) == item['sha256'], f'Artifact hash mismatch: {relative}')
    actual = {p.relative_to(root).as_posix() for p in Path(root).rglob('*')
              if p.is_file() and p.name != 'validation_summary.json'}
    # Child summaries are artifacts of the suite; a run never lists itself.
    if summary['case_id'] == '2body-j2-500km-650km':
        actual = {p.relative_to(root).as_posix() for p in Path(root).rglob('*')
                  if p.is_file() and p != Path(root) / 'validation_summary.json'}
    require(seen == actual, f'Unlisted/stale artifacts: missing={sorted(actual-seen)}, extra={sorted(seen-actual)}')
    return len(seen)


def audit_sources(case_dir, summary):
    before = read_json(case_dir / 'source_hashes_before.json')
    after = read_json(case_dir / 'source_hashes_after.json')
    require(before == after and summary['protected_source_unchanged'], 'Source changed during validation')
    for relative, sha in before.items():
        require(file_sha(canonical_artifact(ROOT, relative)) == sha, f'Executed source no longer current: {relative}')
    return len(before)


def norm(v):
    return math.hypot(*v)


def cross(a, b):
    return [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]


def analytic_state(initial, seconds, mu):
    radius = norm(initial[:3])
    n = math.sqrt(mu / radius**3)
    c, s = math.cos(n*seconds), math.sin(n*seconds)
    return [c*initial[i] + s*initial[i+3]/n for i in range(3)] + [
        -n*s*initial[i] + c*initial[i+3] for i in range(3)]


def audit_raw_report(path, columns, metadata, sid, duration, tolerance):
    initial = metadata['initial_states'][sid]['gmat_icrf_km_km_s']
    initial_si = [x*1000 for x in initial]
    conventions = metadata['conventions']
    mu = conventions['mu_m3_s2']
    j2 = conventions['j2']
    req = conventions['equatorial_radius_m']
    pole = conventions['local_j2_axis_gcrs']
    times = []
    raw_initial = None
    energy_min = math.inf; energy_max = -math.inf
    axial_min = math.inf; axial_max = -math.inf
    initial_energy = None; initial_axial = None
    armax = 0.; avmax = 0.; max_gap = 0.
    previous = None
    with Path(path).open(encoding='utf-8-sig') as f:
        header = next((line.split() for line in f if line.strip()), None)
        require(header == columns, f'Raw header mismatch: {path}')
        for lineno, line in enumerate(f, start=2):
            parts = line.split()
            if not parts or parts == columns:
                continue
            require(len(parts) == 7, f'Raw output has wrong columns at {path}:{lineno}')
            data = [float(x.replace('D','E')) for x in parts]
            require(all(math.isfinite(x) for x in data), f'Nonfinite raw output: {path}:{lineno}')
            t = data[0]; state = [x*1000 for x in data[1:]]
            if raw_initial is None:
                raw_initial = state
                require(abs(t) <= tolerance, 'Raw start is not epoch')
                close(norm([a-b for a,b in zip(state[:3],initial_si[:3])]), 0., 'Initial position round-trip', abs_tol=.001)
                close(norm([a-b for a,b in zip(state[3:],initial_si[3:])]), 0., 'Initial velocity round-trip', abs_tol=1e-6)
            if previous is not None:
                require(t > previous, 'Non-increasing raw times')
                max_gap = max(max_gap, t-previous)
            previous = t; times.append(t)
            radius = norm(state[:3])
            require(6e6 < radius < 9e6 and 5000 < norm(state[3:]) < 10000, 'Raw km/m scale inconsistent with Earth LEO')
            cosine = sum(r*p for r,p in zip(state[:3],pole))/radius
            energy = .5*sum(v*v for v in state[3:]) - mu/radius*(1-j2*(req/radius)**2*.5*(3*cosine*cosine-1))
            axial = sum(h*p for h,p in zip(cross(state[:3],state[3:]),pole))
            if initial_energy is None:
                initial_energy,initial_axial = energy,axial
            energy_min = min(energy_min,energy); energy_max = max(energy_max,energy)
            axial_min = min(axial_min,axial); axial_max = max(axial_max,axial)
            if j2 == 0:
                analytical = analytic_state(initial_si,t,mu)
                armax = max(armax,norm([a-b for a,b in zip(state[:3],analytical[:3])]))
                avmax = max(avmax,norm([a-b for a,b in zip(state[3:],analytical[3:])]))
    require(len(times) >= 2, 'Missing raw samples')
    require(abs(times[-1]-duration) <= tolerance, 'Raw final time differs from requested duration')
    require(max_gap <= metadata['max_step_s']+tolerance, 'Raw maximum step exceeds declared integration limit')
    metric = dict(rows=len(times), start_s=times[0], end_s=times[-1], maximum_gap_s=max_gap,
                  initial_position_m=raw_initial[:3],initial_velocity_m_s=raw_initial[3:],
                  energy_relative_range=(energy_max-energy_min)/abs(initial_energy),
                  axial_angular_momentum_relative_range=(axial_max-axial_min)/abs(initial_axial))
    if j2 == 0:
        metric.update(independent_analytic_position_max_m=armax,independent_analytic_velocity_max_m_s=avmax)
    return times,metric


def audit_comparison_csv(path, recorded, raw_times):
    rows = 0; maxr = 0.; maxv = 0.; sumr = 0.; sumv = 0.; initial_r = []; initial_v = []
    indexes = {sid:0 for sid in raw_times}
    with Path(path).open(newline='',encoding='utf-8') as f:
        for row in csv.DictReader(f):
            sid = row['satellite_id']; index = indexes[sid]; indexes[sid] += 1
            close(float(row['time_s']),raw_times[sid][index],'Raw/CSV actual time',abs_tol=1e-12,rel_tol=0)
            r = norm([float(row[k]) for k in ['dx_m','dy_m','dz_m']])
            v = norm([float(row[k]) for k in ['dvx_m_s','dvy_m_s','dvz_m_s']])
            close(r,row['position_error_m'],'Position CSV norm'); close(v,row['velocity_error_m_s'],'Velocity CSV norm')
            if index == 0:
                initial_r.append(r); initial_v.append(v)
            maxr=max(maxr,r); maxv=max(maxv,v); sumr+=r*r; sumv+=v*v; rows+=1
    require(all(indexes[s] == len(t) for s,t in raw_times.items()), 'CSV/raw row count differs')
    result = dict(samples=rows,position_max_m=maxr,velocity_max_m_s=maxv,
                  position_rms_m=math.sqrt(sumr/rows),velocity_rms_m_s=math.sqrt(sumv/rows),
                  initial_position_max_m=max(initial_r),initial_velocity_max_m_s=max(initial_v))
    for key,value in result.items():
        close(value,recorded[key],f'State summary {key}')
    return result


def audit_windows(root, recorded, duration):
    left=read_json(root/'local_windows.json')
    right=read_json(root/'gmat_trajectory_shared_geometry_windows.json')
    all_ids=[]
    for group in [left,right]:
        ids=set()
        for w in group:
            require(w['window_id'] not in ids, 'Duplicate window ID')
            ids.add(w['window_id'])
            require(0 <= w['start_s'] < w['end_s'] <= duration,'Invalid window bounds')
        all_ids.append(ids)
    close(len(left),recorded['local_count'],'Local window count')
    close(len(right),recorded['external_count'],'External window count')
    maxedge=0.; maxduration=0.; pairs=0
    lmap={w['window_id']:w for w in left}; rmap={w['window_id']:w for w in right}
    with (root/'window_comparison.csv').open(newline='',encoding='utf-8') as f:
        for row in csv.DictReader(f):
            require(row['local_window_id'] and row['external_window_id'],'Unmatched window in final passed result')
            a=lmap[row['local_window_id']]; b=rmap[row['external_window_id']]
            require((a['satellite_id'],a['facility_id'])==(b['satellite_id'],b['facility_id']), 'Window pairing crosses target/satellite')
            for key,prefix in [('start_s','start'),('end_s','end')]:
                difference=b[key]-a[key]
                close(difference,row[prefix+'_difference_s'],'Window edge arithmetic')
                close(a[key],row['local_'+key],'Window local CSV time')
                close(b[key],row['external_'+key],'Window external CSV time')
                maxedge=max(maxedge,abs(difference))
            difference=(b['end_s']-b['start_s'])-(a['end_s']-a['start_s'])
            close(difference,row['duration_difference_s'],'Window duration arithmetic')
            maxduration=max(maxduration,abs(difference)); pairs+=1
    require(pairs==len(left)==len(right) and recorded['count_match'], 'Window pairing count differs')
    close(maxedge,recorded['boundary_max_s'],'Window summary edge maximum')
    close(maxduration,recorded['duration_max_s'],'Window summary duration maximum')
    return dict(local_count=len(left),external_count=len(right),matched_pairs=pairs,
                boundary_max_s=maxedge,duration_max_s=maxduration)


def audit_case(case_dir):
    summary=read_json(case_dir/'validation_summary.json')
    for key in ['validation_schema_version','module','run_id','case_id','status','tool_versions',
                'input_hashes','criteria','metrics','artifacts','limitations']:
        require(key in summary,f'Missing summary field {key}')
    require(summary['status']=='passed','Final case is not passed')
    require(summary['validation_schema_version']=='1.0' and summary['module']=='orbit','Unexpected validation schema/module')
    count=audit_artifacts(case_dir,summary)
    require(file_sha(case_dir/'criteria.json')==CRITERIA_SHA,'Criteria file changed')
    require(summary['input_hashes']['criteria_sha256']==CRITERIA_SHA,'Summary criteria hash changed')
    require(summary['criteria']==read_json(case_dir/'criteria.json'),'Summary criteria differs from saved criteria')
    require(summary['input_hashes']['contract_sha256']==CONTRACT_SHA,'Unexpected contract hash')
    request=read_json(case_dir/'model_request.json'); external=read_json(case_dir/'external_request.json')
    require(summary['input_hashes']['model_request_sha256']==file_sha(case_dir/'model_request.json'),'Model request hash differs')
    require(summary['input_hashes']['external_request_sha256']==file_sha(case_dir/'external_request.json'),'External request hash differs')
    require(summary['run_id']==external['run_id'] and summary['case_id']==external['case_id'],'Case/run identity differs')
    require(summary['input_hashes']['mission_sha256']==json_sha(request['mission']),'Mission canonical hash differs')
    require(summary['input_hashes']['parameters_sha256']==json_sha(request['parameters']),'Parameter canonical hash differs')
    source_count=audit_sources(case_dir,summary)
    exe=summary['tool_versions']['gmat']
    require(exe['sha256']==EXE_SHA and file_sha(exe['executable'])==EXE_SHA,'Executable identity changed')
    require(exe['version_exit_code']==0,'Version command failed')
    result=dict(case_id=summary['case_id'],status='passed',artifact_hashes_checked=count,protected_sources_checked=source_count,
                levels={},windows={},summary_sha256=file_sha(case_dir/'validation_summary.json'))
    duration=float(request['mission']['duration_s']); tol=summary['criteria']['timestamp_max_s']
    for level,metric_key,csv_name in [('coarse','states','state_comparison.csv'),('refined','refined_states','refined_state_comparison.csv')]:
        folder=case_dir/level; metadata=read_json(folder/'configuration.json'); execution=read_json(folder/'execution.json')
        require(execution['exit_code']==0 and execution['executable_sha256']==EXE_SHA,'External command failed or executable differs')
        command=execution['command']
        require('--run' in command and '--startup_file' in command and '--logfile' in command,'Actual command lacks required official options')
        require(Path(command[command.index('--run')+1]).resolve()==(folder/'propagate.script').resolve(),'Actual command ran different script')
        startup=command[command.index('--startup_file')+1]
        require(file_sha(startup)==execution['startup_sha256'],'Startup file changed')
        require('Mission run completed.' in (folder/'stdout.log').read_text(encoding='utf-8',errors='replace'),'No GMAT completion message')
        require(metadata['report_units']=='km,km/s' and metadata['conventions']['gmat_frame_definition']['Axes']=='ICRF','Output unit/frame declaration mismatch')
        for support in metadata.get('supporting_files',[]):
            require(file_sha(support['path'])==support['sha256'],'Supporting gravity-axis/kernel file changed')
        if metadata['conventions'].get('axis_policy')=='frozen_cip':
            require(metadata['conventions']['gmat_frame_definition']['Origin']=='FrozenEarth','Frozen-body origin mismatch')
            require(metadata['conventions']['j2_axis_models_identical'],'Frozen-axis equivalence undeclared')
            fk=next((Path(x['path']) for x in metadata['supporting_files'] if x['role']=='fixed_axis_kernel'),None)
            text=fk.read_text(encoding='ascii')
            entries=[float(x) for x in re.search(r'_MATRIX\s*=\s*\((.*?)\)',text,re.S).group(1).split()]
            pole=metadata['conventions']['local_j2_axis_gcrs']
            require(len(entries)==9 and all(abs(entries[6+i]-pole[i])<1e-15 for i in range(3)),'FK column-major z axis differs from recorded CIP')
        raw_times={}; raw_metrics={}
        for sid,report_path in metadata['reports'].items():
            path=folder/Path(report_path).name
            raw_times[sid],raw_metrics[sid]=audit_raw_report(path,metadata['report_columns'][sid],metadata,sid,duration,tol)
        vector_metrics=audit_comparison_csv(case_dir/csv_name,summary['metrics'][metric_key],raw_times)
        result['levels'][level]=dict(external_exit_code=execution['exit_code'],raw_reports=raw_metrics,recomputed_csv_metrics=vector_metrics)
    for folder,key in [(case_dir,'windows'),(case_dir/'refined_windows','refined_windows')]:
        result['windows'][key]=audit_windows(folder,summary['metrics'][key],duration)
    require(all(summary.get('checks',{}).values()),'Passed summary contains failed checks')
    return result


def audit_model_regression(regression, suite):
    """Check actual original CLI receipts and interface/science separation."""
    result = {}
    for label, case_id in [('model_500km','03_original_500km'),('model_650km','04_changed_650km_v4')]:
        folder=regression/label
        receipt=read_json(folder/'result.json')
        request=read_json(suite/case_id/'model_request.json')
        require(receipt['mode']=='model' and receipt['implementation_status']=='implemented','Model CLI receipt is a fixture/scaffold')
        require(receipt['validation']['science']=='not_assessed','Common science value was changed')
        require(receipt['validation']['interface']=='passed','Common interface validation failed')
        require(receipt['mission_sha256']==json_sha(request['mission']),'CLI/GMAT mission mixing')
        require(receipt['parameters_sha256']==json_sha(request['parameters']),'CLI/GMAT parameters mixing')
        require(receipt['contract_sha256']==CONTRACT_SHA,'CLI contract mixing')
        require(set(receipt['artifacts'])=={'ephemeris','observation_windows'},'Official outputs changed')
        for artifact in receipt['artifacts'].values():
            require(file_sha(canonical_artifact(folder,artifact['path']))==artifact['sha256'],'Official CSV hash mismatch')
        times_by_sat={s['satellite_id']:[] for s in request['mission']['satellites']}
        ephemeris=folder/receipt['artifacts']['ephemeris']['path']
        with ephemeris.open(newline='',encoding='utf-8') as f:
            for row in csv.DictReader(f):
                require(row['frame']=='GCRS','Official ephemeris frame changed')
                times_by_sat[row['satellite_id']].append(float(row['time_s']))
        for sid,times in times_by_sat.items():
            require(times[0]==0 and times[-1]==request['mission']['duration_s'],'Official ephemeris does not cover mission')
            require(all(0<b-a<=5 for a,b in zip(times,times[1:])),'Official ephemeris exceeds downstream five-second limit')
        with (folder/receipt['artifacts']['observation_windows']['path']).open(newline='',encoding='utf-8') as f:
            windows=list(csv.DictReader(f))
        reference_windows=read_json(suite/case_id/'local_windows.json')
        reference_by_id={w['window_id']:w for w in reference_windows}
        require(len(windows)==len(reference_windows),'Model CLI/final comparison window counts differ')
        for w in windows:
            ref=reference_by_id[w['window_id']]
            close(w['start_s'],ref['start_s'],'Model CLI/window replay start',abs_tol=1e-8,rel_tol=0)
            close(w['end_s'],ref['end_s'],'Model CLI/window replay end',abs_tol=1e-8,rel_tol=0)
        result[label]=dict(result_sha256=file_sha(folder/'result.json'),validation=receipt['validation'],
                           ephemeris_rows=sum(map(len,times_by_sat.values())),window_rows=len(windows),
                           official_outputs=list(receipt['artifacts']),mission_sha256=receipt['mission_sha256'])
    return result


def run(input_dir,output,allow_incomplete=False,regression=None):
    input_dir=Path(input_dir).resolve(); output=Path(output).resolve()
    require(input_dir.is_relative_to(ROOT) and output.is_relative_to(ROOT) and output!=ROOT,'Audit paths must remain inside orbit')
    require(not output.exists(),'Choose a NEW audit output folder')
    output.mkdir(parents=True)
    result=dict(validation_schema_version='1.0',module='orbit',run_id='gmat-independent-audit-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'),
                case_id='saved-external-output-audit',status='not_run',tool_versions={'python':sys.version},
                input_hashes={'auditor_sha256':file_sha(__file__)},criteria={'required_frozen_sha256':CRITERIA_SHA},
                metrics={'cases':[]},artifacts=[],limitations=[
                    'Read-only audit of actual saved results; no GMAT rerun or independent observation geometry.',
                    '2-body analytical trajectory and conserved-quantity calculations use only standard-library math; J2 invariants are descriptive diagnostics, not a second full trajectory reference.'
                ])
    missing=[]
    for name in CASES:
        if not (input_dir/name/'validation_summary.json').is_file():
            missing.append(name);continue
        try:
            record=audit_case(input_dir/name)
        except Exception as exc:
            record=dict(case_id=name,status='failed',error=str(exc))
        result['metrics']['cases'].append(record)
    if (input_dir/'validation_summary.json').is_file():
        try:
            parent=read_json(input_dir/'validation_summary.json')
            require(parent['status']=='passed','Suite summary is not passed')
            result['metrics']['suite_artifact_hashes_checked']=audit_artifacts(input_dir,parent)
            require(parent['criteria']['sha256']==CRITERIA_SHA,'Parent criteria hash differs')
            require([x['case_id'] for x in parent['metrics']['cases']]==CASES,'Case order differs')
            for child in parent['metrics']['cases']:
                path=canonical_artifact(input_dir,child['summary_path'])
                require(file_sha(path)==child['summary_sha256'] and child['exit_code']==0,'Parent-child summary hash/exit differs')
            result['input_hashes']['suite_summary_sha256']=file_sha(input_dir/'validation_summary.json')
        except Exception as exc:
            result['metrics']['suite_error']=str(exc)
    else:
        missing.append('suite_validation_summary')
    if regression is not None:
        regression=Path(regression).resolve()
        require(regression.is_relative_to(ROOT),'Regression evidence must remain inside orbit')
        try:
            result['metrics']['official_model_cli_receipts']=audit_model_regression(regression,input_dir)
        except Exception as exc:
            result['metrics']['model_cli_error']=str(exc)
    failed=any(x['status']!='passed' for x in result['metrics']['cases']) or any(k in result['metrics'] for k in ['suite_error','model_cli_error'])
    result['status']='failed' if failed else 'not_run' if missing else 'passed'
    result['metrics']['missing']=missing
    if missing and not allow_incomplete:
        result['status']='failed'
    write_json(output/'independent_audit.json',result)
    result['artifacts']=[dict(path='independent_audit.json',sha256=file_sha(output/'independent_audit.json'))]
    write_json(output/'validation_summary.json',result)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--allow-incomplete',action='store_true')
    parser.add_argument('--regression',help='Optional existing model CLI evidence directory to audit read-only')
    args=parser.parse_args()
    audit=run(args.input,args.output,args.allow_incomplete,args.regression)
    print(json.dumps({'status':audit['status'],'cases':[(x['case_id'],x['status'],x.get('error')) for x in audit['metrics']['cases']],
                      'suite_error':audit['metrics'].get('suite_error'),'missing':audit['metrics']['missing']},ensure_ascii=False))
    raise SystemExit(0 if audit['status']=='passed' else 3 if audit['status']=='not_run' else 1)
