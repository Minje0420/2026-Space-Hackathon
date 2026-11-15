"""Batched proposal study driver: unchanged J2 physics, reusable states/frames.

All writes are to the isolated run directory. This module never imports a
sibling project field. Production is gated by frozen definitions and anchors.
"""
from pathlib import Path
import csv
import hashlib
import json
import math
import os
import sys
import time
from copy import deepcopy

import numpy as np
from scipy.integrate import solve_ivp
from scipy.interpolate import CubicSpline
from scipy.optimize import brentq,minimize_scalar

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.dynamics import Propagator,MU,R_EARTH,J2,sso_inclination_deg
from src.frames import FrameContext
from src.model import AccessAnalysis,sample_times
from _interface.validation import canonical_hash,contract_hash,load_json
from _interface.runtime import load_inputs

try:
    from numba import njit
    COMPILED=True
except ImportError:
    COMPILED=False
    def njit(*args,**kwargs):
        def apply(function):return function
        return apply


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def write_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.tmp.'+str(os.getpid()))
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    temporary.replace(path)


WINDOW_COLUMNS=['window_id','satellite_id','facility_id','start_s','end_s','off_nadir_max_deg','sun_elevation_min_deg','cloud_fraction']


def write_csv(path,rows,columns=WINDOW_COLUMNS):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.tmp.'+str(os.getpid()))
    with temporary.open('w',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,fieldnames=columns);writer.writeheader();writer.writerows(rows)
    temporary.replace(path)


def read_windows(path):
    with Path(path).open(newline='',encoding='utf-8') as f:
        return [{k:(v if k in ['window_id','satellite_id','facility_id'] else float(v)) for k,v in row.items()}
                for row in csv.DictReader(f)]


@njit(cache=True,fastmath=False)
def rhs(t,state,px,py,pz,two_body):
    x,y,z,vx,vy,vz=state
    r2=x*x+y*y+z*z;rn=np.sqrt(r2)
    central=-MU/(r2*rn)
    ax,ay,az=central*x,central*y,central*z
    if not two_body:
        q=x*px+y*py+z*pz
        scale=1.5*J2*MU*R_EARTH**2/(r2*r2*rn)
        k=5.*q*q/r2-1.
        ax+=scale*(k*x-2.*q*px);ay+=scale*(k*y-2.*q*py);az+=scale*(k*z-2.*q*pz)
    return np.array([vx,vy,vz,ax,ay,az])


class StudyPropagator(Propagator):
    """Same DOP853/tolerances, optional compiled scalar form of the same RHS."""
    def _solution(self,satellite):
        sat=self._satellites[satellite] if isinstance(satellite,str) else satellite
        sid=sat['satellite_id']
        if sid not in self.solutions:
            sol=solve_ivp(rhs,(0.,self.duration_s),self.initial_state(sat),args=(*self.pole,self.force_model=='two_body'),
                          method='DOP853',rtol=self.rtol,atol=self.atol,max_step=self.max_step_s,dense_output=True)
            if not sol.success:raise RuntimeError(sol.message)
            self.solutions[sid]=sol
        return self.solutions[sid]


class HermiteTrajectory:
    def __init__(self,path,metadata=None):
        self.path=Path(path)
        self.meta=metadata or load_json(self.path/'metadata.json')
        self.step=float(self.meta['cache_step_s']);self.duration=float(self.meta['duration_s'])
        self.data={sid:np.load(self.path/(sid+'.npy'),mmap_mode='r') for sid in self.meta['satellites']}

    def state(self,satellite,times):
        sid=satellite if isinstance(satellite,str) else satellite['satellite_id']
        t=np.asarray(times,dtype=float)
        if np.any(t<0) or np.any(t>self.duration):raise ValueError('No trajectory extrapolation')
        a=self.data[sid];index=np.minimum((t/self.step).astype(np.int64),len(a)-2)
        left=index*self.step;right=np.minimum(left+self.step,self.duration)
        h=(right-left)[...,None];u=((t-left)/(right-left))[...,None]
        y0,y1=a[index],a[index+1];r0,v0=y0[...,:3],y0[...,3:];r1,v1=y1[...,:3],y1[...,3:]
        position=(2*u**3-3*u*u+1)*r0+(u**3-2*u*u+u)*h*v0+(-2*u**3+3*u*u)*r1+(u**3-u*u)*h*v1
        velocity=((6*u*u-6*u)/h)*r0+(3*u*u-4*u+1)*v0+((-6*u*u+6*u)/h)*r1+(3*u*u-2*u)*v1
        return np.concatenate((position,velocity),axis=-1)


def physical_key(request):
    return canonical_hash({'epoch':request['mission']['epoch_utc'],'duration_s':request['mission']['duration_s'],
                           'satellites':request['mission']['satellites'],
                           'force_model':request['parameters'].get('force_model','j2'),
                           'numerics':{k:request['parameters'].get(k,d) for k,d in [('rtol',1e-10),('atol',1e-5),('max_step_s',120.)]},
                           'source_dynamics_sha256':sha(ROOT/'src/dynamics.py'),'cache_step_s':20.})[:24]


def propagate_cache_job(job):
    request=job['request'];folder=Path(job['folder']);sid=job['satellite_id'];step=20.
    folder.mkdir(parents=True,exist_ok=True);result=folder/(sid+'.json')
    if result.exists():
        saved=load_json(result)
        if (folder/(sid+'.npy')).is_file() and sha(folder/(sid+'.npy'))==saved['state_sha256']:return saved
        raise ValueError('Corrupt existing trajectory cache')
    begin=time.monotonic();prop=StudyPropagator(request['mission'],request['parameters']);duration=prop.duration_s
    count=int(math.ceil(duration/step))+1
    temporary=folder/(sid+'.npy.tmp.'+str(os.getpid()))
    states=np.lib.format.open_memmap(temporary,mode='w+',dtype=np.float64,shape=(count,6))
    radius_max=speed_max=0.
    for offset in range(0,count,50000):
        times=np.minimum(np.arange(offset,min(offset+50000,count))*step,duration)
        data=prop.state(sid,times);states[offset:offset+len(times)]=data
        radius_max=max(radius_max,float(np.max(np.linalg.norm(data[:,:3],axis=1))))
        speed_max=max(speed_max,float(np.max(np.linalg.norm(data[:,3:],axis=1))))
    states.flush();del states;temporary.replace(folder/(sid+'.npy'))
    saved={'satellite_id':sid,'cache_step_s':step,'duration_s':duration,'samples':count,'radius_max_m':radius_max,
           'speed_max_m_s':speed_max,'state_sha256':sha(folder/(sid+'.npy')),'elapsed_s':time.monotonic()-begin,
           'compiled_rhs':COMPILED,'propagator':prop.metadata()}
    write_json(result,saved)
    return saved


def finish_physical_metadata(folder,request):
    folder=Path(folder);sids=[s['satellite_id'] for s in request['mission']['satellites']]
    parts=[load_json(folder/(s+'.json')) for s in sids]
    meta={'epoch_utc':request['mission']['epoch_utc'],'duration_s':request['mission']['duration_s'],'cache_step_s':20.,
          'satellites':sids,'radius_max_m':max(x['radius_max_m'] for x in parts),'speed_max_m_s':max(x['speed_max_m_s'] for x in parts),
          'request_sha256':canonical_hash(request),'parts':parts,'model':'unchanged epoch-CIP J2; DOP853; cubic Hermite export'}
    write_json(folder/'metadata.json',meta);return meta


def build_frame_cache(folder,epoch_utc,duration_s):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    meta=folder/'metadata.json'
    if meta.exists():
        saved=load_json(meta)
        if saved['epoch_utc']!=epoch_utc or saved['duration_s']<duration_s:raise ValueError('Incompatible frame cache')
        return saved
    times=sample_times(duration_s,60.);context=FrameContext(epoch_utc)
    r=np.lib.format.open_memmap(folder/'rotation.npy',mode='w+',dtype=np.float64,shape=(len(times),3,3))
    sun=np.lib.format.open_memmap(folder/'sun_itrs.npy',mode='w+',dtype=np.float64,shape=(len(times),3))
    for i in range(0,len(times),20000):
        t=times[i:i+20000];rotation=context.rotation(t);r[i:i+len(t)]=rotation
        sun[i:i+len(t)]=np.einsum('nij,nj->ni',rotation,context.sun_gcrs(t))
    r.flush();sun.flush();del r,sun
    np.save(folder/'times.npy',times)
    saved={'epoch_utc':epoch_utc,'duration_s':duration_s,'step_s':60.,'frames':context.metadata(),
           'files':{name:sha(folder/name) for name in ['times.npy','rotation.npy','sun_itrs.npy']}}
    write_json(meta,saved);return saved


_FRAME_CACHES={}
_TRAJECTORIES={}


def frame_interpolators(folder):
    key=str(folder)
    if key not in _FRAME_CACHES:
        path=Path(folder);times=np.load(path/'times.npy',mmap_mode='r')
        _FRAME_CACHES[key]=(CubicSpline(times,np.load(path/'rotation.npy',mmap_mode='r'),axis=0),
                            CubicSpline(times,np.load(path/'sun_itrs.npy',mmap_mode='r'),axis=0))
    return _FRAME_CACHES[key]


def cached_trajectory(folder):
    key=str(folder)
    if key not in _TRAJECTORIES:
        # Bound per-worker open maps, not physics/results: a worker may visit
        # many different cases in a long sensitivity batch.
        if len(_TRAJECTORIES)>=4:_TRAJECTORIES.pop(next(iter(_TRAJECTORIES)))
        _TRAJECTORIES[key]=HermiteTrajectory(folder)
    return _TRAJECTORIES[key]


class Geometry:
    def __init__(self,constraints,facilities):
        self.constraints=constraints
        self._grounds={f['facility_id']:FrameContext.ground(f) for f in facilities}
    geometry=AccessAnalysis.geometry


def fast_windows(times,margins,evaluate,tolerance,ranges=None,screen=True):
    """Vectorized original sign crossings and negative-sample grazing search."""
    times=np.asarray(times);margins=np.asarray(margins);positive=margins>=0
    changes=np.flatnonzero(positive[:-1]!=positive[1:])
    starts=[float(times[0])] if positive[0] else [];ends=[]
    for i in changes:
        root=float(brentq(evaluate,float(times[i]),float(times[i+1]),xtol=tolerance/8))
        (starts if positive[i+1] else ends).append(root)
    if positive[-1]:ends.append(float(times[-1]))
    intervals=[(a,b) for a,b in zip(starts,ends) if b-a>tolerance]
    left=np.r_[margins[0],margins[:-1]];right=np.r_[margins[1:],margins[-1]]
    mask=(margins>=-.5)&(margins<0)&(margins>=left)&(margins>=right)
    if screen and ranges is not None:mask&=np.asarray(ranges)<=2500000.
    for i in np.flatnonzero(mask):
        a=float(times[max(0,i-1)]);b=float(times[min(len(times)-1,i+1)])
        if a==b:continue
        peak=minimize_scalar(lambda t:-evaluate(t),bounds=(a,b),method='bounded',options={'xatol':tolerance/4})
        if -peak.fun>0:
            p=float(peak.x)
            start=a if evaluate(a)>=0 else float(brentq(evaluate,a,p,xtol=tolerance/8))
            end=b if evaluate(b)>=0 else float(brentq(evaluate,p,b,xtol=tolerance/8))
            if end-start>tolerance:intervals.append((start,end))
    intervals.sort();merged=[]
    for a,b in intervals:
        if merged and a<=merged[-1][1]:merged[-1][1]=max(b,merged[-1][1])
        else:merged.append([a,b])
    return merged


def access_job(job):
    output=Path(job['output']);receipt=output.with_suffix('.json')
    if receipt.exists():
        saved=load_json(receipt)
        if output.exists() and sha(output)==saved['sha256']:return saved
        raise ValueError('Corrupt access shard')
    begin=time.monotonic();request=job['request'];mission=request['mission'];parameters=request['parameters']
    start=float(job['start_s']);end=float(job['end_s']);duration=float(mission['duration_s'])
    lo=max(0.,start-600.);hi=min(duration,end+600.)
    times=np.unique(np.r_[lo,np.arange(math.ceil(lo/60)*60,hi,60.),hi])
    traj=cached_trajectory(job['trajectory_folder']);rotation,sun=frame_interpolators(job['frame_folder'])
    sid=job['satellite_id'];states=traj.state(sid,times)
    matrices=rotation(times);positions=np.einsum('nij,nj->ni',matrices,states[:,:3]);suns=sun(times)
    facilities=job['facilities'];geom=Geometry(mission['constraints'],facilities);result=[]
    can_screen=traj.meta['radius_max_m']<=7200000 and traj.meta['speed_max_m_s']+600<=10000 and mission['constraints']['off_nadir_max_deg']<=35
    for facility in facilities:
        ground,_=geom._grounds[facility['facility_id']]
        margins=geom.geometry(positions,suns,facility)[0]
        ranges=np.linalg.norm(positions-ground,axis=1)
        def at(t):return geom.geometry(rotation(t)@traj.state(sid,t)[:3],sun(t),facility)
        intervals=fast_windows(times,margins,lambda t:float(at(t)[0]),parameters.get('event_tolerance_s',.001),ranges,can_screen)
        for a,b in intervals:
            if not start<=a<end:continue
            if b>=hi-1e-6 and hi<duration:raise RuntimeError('Padding clipped a full access; increase implementation padding')
            probes=np.linspace(a,b,9);gs=[at(float(t)) for t in probes]
            mx=minimize_scalar(lambda t:-float(at(t)[1]),bounds=(a,b),method='bounded')
            mn=minimize_scalar(lambda t:float(at(t)[2]),bounds=(a,b),method='bounded')
            wid=f"{sid}:{facility['facility_id']}:{a:.6f}"
            result.append({'window_id':wid,'satellite_id':sid,'facility_id':facility['facility_id'],'start_s':a,'end_s':b,
                           'off_nadir_max_deg':max([float(g[1]) for g in gs]+[-float(mx.fun)]),
                           'sun_elevation_min_deg':min([float(g[2]) for g in gs]+[float(mn.fun)]),'cloud_fraction':0.})
    result.sort(key=lambda w:(w['start_s'],w['satellite_id'],w['facility_id']))
    write_csv(output,result)
    saved={'path':str(output),'sha256':sha(output),'windows':len(result),'start_s':start,'end_s':end,
           'sites':len(facilities),'satellite_id':sid,'elapsed_s':time.monotonic()-begin,'range_screen_enabled':can_screen}
    write_json(receipt,saved);return saved


def assemble_case(case_folder,part_paths):
    folder=Path(case_folder);rows=[]
    for path in part_paths:rows.extend(read_windows(path))
    rows.sort(key=lambda w:(w['start_s'],w['satellite_id'],w['facility_id']))
    keys=[(w['satellite_id'],w['facility_id'],round(w['start_s'],4)) for w in rows]
    if len(keys)!=len(set(keys)):raise ValueError('Overlapping shard ownership duplicated accesses')
    write_csv(folder/'windows.csv',rows)
    write_json(folder/'windows_manifest.json',{'rows':len(rows),'sha256':sha(folder/'windows.csv'),'parts':len(part_paths),
                                              'part_hashes':{str(Path(p).name):sha(p) for p in part_paths}})
    return rows
