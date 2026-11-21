"""Generate a complete orbit-side kinematic requirements sheet from saved data.

Input paths resolve relative to the analysis-request JSON. Original request,
windows, trajectory and frame files are read only. Outputs are a new directory.
"""
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor,as_completed
from collections import defaultdict
from datetime import datetime,timezone
from statistics import mean,median
import argparse
import csv
import hashlib
import json
import sys
import time

ORBIT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ORBIT))
from tools.constellation_quality import requirements_rows,slew_rows
from tools.constellation_metrics import build_passes
from tools.proposal_engine import HermiteTrajectory,frame_interpolators

_REQUEST=None;_TRAJECTORY=None;_ROTATION=None;_TRAJ_OFFSET=0.


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def read(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def save(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def write_csv(path,rows):
    fields=list(dict.fromkeys(k for row in rows for k in row))
    with Path(path).open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
        writer.writerows({k:json.dumps(v,ensure_ascii=False,separators=(',',':')) if isinstance(v,(dict,list)) else v for k,v in row.items()} for row in rows)


class OffsetRotation:
    def __init__(self,rotation,offset):self.rotation=rotation;self.offset=float(offset)
    def __call__(self,times):return self.rotation(times+self.offset)
    def derivative(self):return OffsetRotation(self.rotation.derivative(),self.offset)


def _initialize(request,trajectory_path,frame_path,trajectory_offset,frame_offset):
    global _REQUEST,_TRAJECTORY,_ROTATION,_TRAJ_OFFSET
    _REQUEST=request;_TRAJECTORY=HermiteTrajectory(trajectory_path)
    _ROTATION=OffsetRotation(frame_interpolators(frame_path)[0],frame_offset);_TRAJ_OFFSET=float(trajectory_offset)


def _state(sid,times):return _TRAJECTORY.state(sid,times+_TRAJ_OFFSET)
def _quality_job(windows):return requirements_rows(windows,_REQUEST,_state,_ROTATION)
def _slew_job(job):
    passes,windows=job
    return slew_rows(passes,windows,_REQUEST,_state,_ROTATION)


def _distribution(values):
    values=sorted(values)
    def quantile(p):
        k=(len(values)-1)*p;i=int(k);j=min(i+1,len(values)-1)
        return values[i]+(values[j]-values[i])*(k-i)
    return {'count':len(values),'minimum':values[0] if values else None,'median':median(values) if values else None,
            'p90':quantile(.9) if values else None,'maximum':values[-1] if values else None,'mean':mean(values) if values else None}


def run(root,input_path,output,workers=8):
    root=Path(root).resolve();input_path=Path(input_path).resolve();out=Path(output).resolve()
    if not out.is_relative_to(root) or not input_path.is_relative_to(root):raise ValueError('Use the new root for request and output')
    if out.exists():raise FileExistsError('Use a new output directory')
    analysis=read(input_path);resolve=lambda key:(input_path.parent/analysis[key]).resolve()
    request_path=resolve('mission_request_json');windows_path=resolve('windows_csv')
    trajectory_path=resolve('trajectory_folder');frame_path=resolve('frame_folder')
    request=read(request_path);mission=request['mission'];trajectory_metadata=read(trajectory_path/'metadata.json');frame_metadata=read(frame_path/'metadata.json')
    if analysis['source_run_id']!=request['run_id']:raise ValueError('source_run_id differs from the source mission request')
    source_paths={'mission_request_json':request_path,'windows_csv':windows_path,
                  'trajectory_metadata':trajectory_path/'metadata.json','frame_metadata':frame_path/'metadata.json'}
    hashes={key:sha(path) for key,path in source_paths.items()}
    if set(analysis['expected_sha256'])!=set(source_paths):raise ValueError('Declare all four source input hashes')
    if any(hashes.get(key)!=digest for key,digest in analysis['expected_sha256'].items()):raise ValueError('Analysis input SHA256 mismatch')
    cache_hashes={}
    parts={part['satellite_id']:part for part in trajectory_metadata.get('parts',[])}
    for sid in trajectory_metadata['satellites']:
        digest=sha(trajectory_path/(sid+'.npy'));cache_hashes['trajectory/'+sid+'.npy']=digest
        if sid not in parts or digest!=parts[sid].get('state_sha256'):raise ValueError('Trajectory state bytes/metadata hash mismatch')
    for name,expected in frame_metadata['files'].items():
        digest=sha(frame_path/name);cache_hashes['frames/'+name]=digest
        if digest!=expected:raise ValueError('Frame cache bytes/metadata hash mismatch')
    methods=root/'control/STAGE3_ADCS_METHODS.json'
    if sha(methods)!=(root/'control/STAGE3_ADCS_METHODS.sha256').read_text().split()[0]:raise ValueError('Frozen methods changed')
    if sha(ORBIT/'tools/proposal_quality.py')!=read(methods)['frozen_geometry_sha256']:raise ValueError('Frozen quality physics changed')
    offsets=[float(analysis.get('trajectory_time_offset_s',0.)),float(analysis.get('frame_time_offset_s',0.))]
    epoch=lambda x:datetime.fromisoformat(x.replace('Z','+00:00'))
    for metadata,offset,name in [(trajectory_metadata,offsets[0],'trajectory'),(frame_metadata,offsets[1],'frame')]:
        if abs((epoch(mission['epoch_utc'])-epoch(metadata['epoch_utc'])).total_seconds()-offset)>1e-6:
            raise ValueError(name+' epoch/offset mismatch')
        if offset<0 or offset+float(mission['duration_s'])>float(metadata['duration_s'])+1e-6:
            raise ValueError(name+' does not cover the mission without extrapolation')
    with windows_path.open(encoding='utf-8-sig',newline='') as stream:all_windows=list(csv.DictReader(stream))
    site_sets=analysis['site_sets'];site_ids={fid for ids in site_sets.values() for fid in ids}
    mission_ids={f['facility_id'] for f in mission['facilities']}
    if not site_ids<=mission_ids:raise ValueError('Unknown requested site ID')
    begin=float(analysis.get('start_s',0.));end=float(analysis.get('end_s',365*86400.))
    all_selected=[w for w in all_windows if w['facility_id'] in site_ids]
    selected=[w for w in all_selected if begin<=float(w['start_s'])<end]
    groups=defaultdict(list)
    for w in selected:groups[(w['satellite_id'],w['facility_id'])].append(w)
    implementation={name:sha(ORBIT/'tools'/name) for name in ['constellation_quality.py','constellation_requirements_run.py','constellation_metrics.py']}
    out.mkdir(parents=True);(out/'analysis_request.json').write_bytes(input_path.read_bytes())
    save(out/'INPUT_PROVENANCE.json',{'request_sha256':sha(input_path),'input_path_relative_to_root':input_path.relative_to(root).as_posix(),
          'source_sha256':hashes,'cache_file_sha256':cache_hashes,'methods_sha256':sha(methods),
          'implementation_sha256':implementation,'source_run_id':request['run_id'],'candidate_class':analysis['candidate_class'],
          'window_count':len(selected),'scope_start_s':begin,'scope_end_s':end,'workers':workers})
    started=time.monotonic();rows=[];transitions=[]
    initialize=(request,str(trajectory_path),str(frame_path),offsets[0],offsets[1])
    pool=ProcessPoolExecutor(max_workers=max(1,int(workers)),initializer=_initialize,initargs=initialize)
    try:
        futures={pool.submit(_quality_job,group):key for key,group in groups.items()}
        for index,future in enumerate(as_completed(futures),1):
            rows.extend(future.result())
            if index%20==0 or index==len(futures):print(json.dumps({'part':'quality','completed_groups':index,'total_groups':len(futures),'access_rows':len(rows)}),flush=True)
        lookup={w['window_id']:w for w in all_selected};all_passes=[]
        for site_set,ids in site_sets.items():
            facilities=[f for f in mission['facilities'] if f['facility_id'] in set(ids)]
            passes=build_passes(all_selected,facilities,run_id=request['run_id'],site_set=site_set,candidate_class=analysis['candidate_class'])
            all_passes.extend(p for p in passes if begin<=p['start_s']<end)
        futures={pool.submit(_slew_job,([p],[lookup[i] for i in p['member_window_ids']])):p['pass_id'] for p in all_passes}
        for index,future in enumerate(as_completed(futures),1):
            transitions.extend(future.result())
            if index%200==0 or index==len(futures):print(json.dumps({'part':'slew','completed_passes':index,'total_passes':len(futures),'transition_rows':len(transitions)}),flush=True)
    finally:pool.shutdown(wait=True,cancel_futures=True)
    rows.sort(key=lambda r:(r['start_s'],r['satellite_id'],r['facility_id'],r['window_id']))
    transitions.sort(key=lambda r:(r['site_set'],r['pass_id'],r['order']))
    metadata={'source_run_id':request['run_id'],'source_case_id':analysis['case_id'],'candidate_class':analysis['candidate_class'],
              'source_windows_sha256':hashes['windows_csv']}
    rows=[dict(row,**metadata) for row in rows]
    write_csv(out/'access_requirements.csv',rows);write_csv(out/'target_transitions.csv',transitions)
    summaries={}
    for name,ids in site_sets.items():
        ids=set(ids);q=[r for r in rows if r['facility_id'] in ids];s=[r for r in transitions if r['site_set']==name]
        fields=['peak_fixed_north_body_rate_deg_s','peak_min_rotation_body_rate_deg_s',
                'peak_fixed_north_angular_acceleration_deg_s2','peak_min_rotation_angular_acceleration_deg_s2',
                'peak_fixed_north_body_rate_safety_deg_s','peak_min_rotation_body_rate_safety_deg_s',
                'peak_fixed_north_angular_acceleration_safety_deg_s2','peak_min_rotation_angular_acceleration_safety_deg_s2']
        summaries[name]={'access_count':len(q),'transition_count':len(s),'tracking_distributions':{field:_distribution(r[field] for r in q) for field in fields},
             'transition_distributions':{field:_distribution(r[field] for r in s if r[field] is not None) for field in ['common_handover_target_LOS_angle_deg','fixed_north_start_attitude_slew_deg',
                     'free_optical_roll_minimum_alignment_deg','available_start_to_start_s','signed_full_window_end_to_start_gap_s',
                     'fixed_north_minimum_average_rate_deg_s','free_roll_minimum_average_rate_deg_s']},
             'overlapping_full_window_transitions':sum(r['full_window_overlap_s']>0 for r in s),
             'zero_start_separation_transitions':sum(r['available_start_to_start_s']==0 for r in s)}
    if any(sha(ORBIT/'tools'/name)!=digest for name,digest in implementation.items()):raise RuntimeError('Implementation changed during execution')
    summary={'requirements_schema_version':'1.0','status':'completed','source_run_id':request['run_id'],'candidate_class':analysis['candidate_class'],
             'case_id':analysis['case_id'],'elapsed_s':time.monotonic()-started,'source_sha256':hashes,'methods_sha256':sha(methods),
             'implementation_sha256':implementation,'site_sets':summaries,
             'limitations':['Tracking kinematics only; not wheel/controller/star-tracker/jitter or imaging capability.',
                            'Slew order uses first unique target starts and zero exposure time; overlap and signed gaps remain explicit, no real schedule.',
                            'Free optical-roll alignment is a geometric lower bound, not a unique integrated attitude history.',
                            'Acceleration step convergence evidence is separate; no acceleration hardware limit inferred.'],
             'artifacts':[{'path':p.name,'sha256':sha(p)} for p in sorted(out.iterdir()) if p.is_file()]}
    save(out/'SUMMARY.json',summary);return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',required=True);parser.add_argument('--input',required=True)
    parser.add_argument('--output',required=True);parser.add_argument('--workers',type=int,default=8)
    args=parser.parse_args();result=run(args.root,args.input,args.output,args.workers)
    print(json.dumps({'status':result['status'],'case_id':result['case_id'],'elapsed_s':result['elapsed_s']}))
