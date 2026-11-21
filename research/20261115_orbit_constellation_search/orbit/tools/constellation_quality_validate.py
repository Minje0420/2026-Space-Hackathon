"""Reproduce stored original quality values and check acceleration time steps."""
from pathlib import Path
from datetime import datetime,timezone
import argparse
import csv
import hashlib
import json
import sys
import time

ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT))
from tools.constellation_quality import requirements_rows,rate_guard
from tools.proposal_engine import HermiteTrajectory,frame_interpolators


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def save(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def csv_rows(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as stream:return list(csv.DictReader(stream))
def write_csv(path,rows):
    fields=list(dict.fromkeys(k for row in rows for k in row))
    with Path(path).open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)


def run(root,source_root,output,sample_count=64,convergence_count=12):
    root=Path(root).resolve();source=Path(source_root).resolve();out=Path(output).resolve()
    if not out.is_relative_to(root) or out.is_relative_to(source):raise ValueError('New output root required')
    if out.exists():raise FileExistsError('Use a new output folder')
    method_path=root/'control/STAGE3_ADCS_METHODS.json';method=read(method_path)
    if sha(method_path)!=(root/'control/STAGE3_ADCS_METHODS.sha256').read_text().split()[0]:raise ValueError('Analysis method changed')
    if sha(ORBIT/'tools/proposal_quality.py')!=method['frozen_geometry_sha256']:raise ValueError('Frozen geometry helper changed')
    request_path=source/'requests/baseline__inc40.json';request=read(request_path)
    receipt=read(source/'runs/baseline__inc40/RUN_COMPLETED.json');plan=read(source/'control/RUN_PLAN.json')
    windows_path=source/'runs/baseline__inc40/windows.csv';reference_path=source/'stageC/quality.csv'
    if sha(request_path)!=receipt['request_sha256'] or sha(windows_path)!=receipt['windows_sha256']:raise ValueError('Original lineage mismatch')
    if sha(reference_path)!=read(source/'stageC/SUMMARY.json')['quality_sha256']:raise ValueError('Original quality output changed')
    ids=set(plan['site_sets']['K68_origin_lat0.0_lon0.0']+plan['site_sets']['N8_sites'])
    windows=[w for w in csv_rows(windows_path) if w['facility_id'] in ids and 0<=float(w['start_s'])<365*86400.]
    windows.sort(key=lambda w:(float(w['start_s']),w['satellite_id'],w['facility_id'],w['window_id']))
    lookup={w['window_id']:w for w in windows};reference={w['window_id']:w for w in csv_rows(reference_path) if w['window_id'] in lookup}
    if set(lookup)!=set(reference):raise ValueError('Original K63/N8 window/quality lineage differs')
    selected={windows[round(i*(len(windows)-1)/(sample_count-1))]['window_id'] for i in range(sample_count)}
    for field in ['peak_fixed_north_body_rate_deg_s','peak_los_rate_deg_s','dwell_s']:
        ordered=sorted(reference.values(),key=lambda w:(float(w[field]),w['window_id']))
        selected.update(w['window_id'] for w in ordered[:8]+ordered[-8:])
    selected_windows=[w for w in windows if w['window_id'] in selected]
    convergence_windows=[selected_windows[round(i*(len(selected_windows)-1)/(convergence_count-1))] for i in range(convergence_count)]
    trajectory_folder=source/'cache/trajectories'/receipt['physics_cache'];frame_folder=source/'cache/frames_2025_extended'
    input_files=[request_path,windows_path,reference_path,trajectory_folder/'metadata.json',frame_folder/'metadata.json']
    input_record={'schema_version':'1.0','created_at_utc':datetime.now(timezone.utc).isoformat(),
        'methods_sha256':sha(method_path),'case_id':'baseline__inc40','candidate_class':'A_original',
        'source_files':[{'path':str(p),'sha256':sha(p)} for p in input_files],
        'implementation_sha256':{name:sha(ORBIT/'tools'/name) for name in ['constellation_quality.py','constellation_quality_validate.py']},
        'selected_window_ids':[w['window_id'] for w in selected_windows],
        'selection_rule':'64 rounded evenly spaced chronological windows plus first/last8 by each stored fixed-north peak,LOS peak,dwell; duplicate IDs removed. Regression extremes are not candidate optimization.',
        'convergence_window_ids':[w['window_id'] for w in convergence_windows],
        'regression_absolute_tolerance':1e-8,'convergence_relative_percent':1.,'convergence_absolute_deg_s2':.001,
        'original_full_K63_N8_access_count':len(windows),'selected_access_count':len(selected_windows)}
    out.mkdir(parents=True);save(out/'input_and_criteria.json',input_record)
    trajectory=HermiteTrajectory(trajectory_folder);rotation,_=frame_interpolators(frame_folder)
    started=time.monotonic()
    calculated=requirements_rows(selected_windows,request,trajectory.state,rotation,include_acceleration=False)
    differences=[]
    for row in calculated:
        old=reference[row['window_id']]
        for key,value in row.items():
            if isinstance(value,(int,float)):
                differences.append({'window_id':row['window_id'],'field':key,'stored':float(old[key]),'new':value,'difference':value-float(old[key])})
    maximum=max((abs(d['difference']) for d in differences),default=0.)
    write_csv(out/'frozen_quality_regression.csv',differences)
    guard=rate_guard(selected_windows,request,trajectory.state,rotation,return_rows=False)
    convergence=[];step_results={}
    for step in method['sampling']['convergence_sample_steps_s']:
        rows=requirements_rows(convergence_windows,request,trajectory.state,rotation,sample_step_s=step,
                               derivative_half_step_s=step/2,include_acceleration=True)
        step_results[step]={r['window_id']:r for r in rows}
        write_csv(out/f'quality_step_{step:g}.csv',rows)
    finest=min(step_results)
    for step,rows in step_results.items():
        if step==finest:continue
        for identity,row in rows.items():
            for field in ['peak_fixed_north_body_rate_deg_s','peak_los_rate_deg_s',
                          'peak_fixed_north_angular_acceleration_deg_s2','peak_min_rotation_angular_acceleration_deg_s2']:
                fine=step_results[finest][identity][field];difference=abs(row[field]-fine)
                relative=100*difference/abs(fine) if fine else None
                passed=difference<=.001 or (relative is not None and relative<=1.)
                convergence.append({'window_id':identity,'field':field,'step_s':step,'fine_step_s':finest,
                                    'coarse':row[field],'fine':fine,'absolute_difference':difference,
                                    'relative_percent':relative,'passed':passed})
    write_csv(out/'convergence.csv',convergence)
    summary={'status':'passed' if maximum<=1e-8 and all(r['passed'] for r in convergence) else 'failed',
             'candidate_class':'A_original','source_run_id':request['run_id'],'methods_sha256':sha(method_path),
             'selected_access_count':len(selected_windows),'full_original_K63_N8_access_count':len(windows),
             'numeric_field_comparisons':len(differences),'maximum_frozen_quality_difference':maximum,
             'guard_sample':guard,'original_full_K63_N8_reference_max_raw_fixed_north_deg_s':max(float(r['peak_fixed_north_body_rate_deg_s']) for r in reference.values()),
             'acceleration_convergence_access_count':len(convergence_windows),'convergence_failures':[r for r in convergence if not r['passed']],
             'elapsed_s':time.monotonic()-started,'implementation_sha256':input_record['implementation_sha256'],
             'limitations':['Regression selection includes stored extremes and uniform chronological samples, not a recalculation of all38630accesses.','The all-access guard API does not select or remove input accesses; full baseline execution is separate.','Kinematic angular acceleration and free-roll slew lower bounds are not hardware,controller or imaging performance.'],
             'artifacts':[{'path':p.name,'sha256':sha(p)} for p in sorted(out.iterdir()) if p.is_file()]}
    if any(sha(ORBIT/'tools'/name)!=digest for name,digest in input_record['implementation_sha256'].items()):raise RuntimeError('Implementation changed during validation')
    save(out/'SUMMARY.json',summary);return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True)
    parser.add_argument('--source-root',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args();result=run(args.root,args.source_root,args.output)
    print(json.dumps({k:result[k] for k in ['status','selected_access_count','maximum_frozen_quality_difference','acceleration_convergence_access_count','elapsed_s']}))
    raise SystemExit(0 if result['status']=='passed' else 1)
