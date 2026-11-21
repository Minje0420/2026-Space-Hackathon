"""Validated representation of GMAT native states; the physical model is untouched."""
from pathlib import Path
import csv,hashlib,json,math,sys
import numpy as np
from numba import njit

ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT/'tools'))
from proposal_engine import HermiteTrajectory

def sha(path):
 h=hashlib.sha256()
 with Path(path).open('rb') as stream:
  for b in iter(lambda:stream.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

def save(path,value):Path(path).write_text(json.dumps(value,indent=2,allow_nan=False)+'\n',encoding='utf-8')

def clean_indices(times,minimum_spacing_s=.1):
 times=np.asarray(times,float)
 if times.ndim!=1 or len(times)<3 or not np.all(np.isfinite(times)) or np.any(np.diff(times)<=0):raise ValueError('Atleast3strictlyorderedfinite nativeknots')
 selected=[0]
 for index in range(1,len(times)-1):
  if times[index]-times[selected[-1]]>=minimum_spacing_s:selected.append(index)
 while len(selected)>1 and times[-1]-times[selected[-1]]<minimum_spacing_s:selected.pop()
 selected.append(len(times)-1)
 if len(selected)<3:raise ValueError('Insufficient wellspaced nativeknots')
 return np.asarray(selected,np.int64)

@njit(cache=True)
def _hermite5(t,y,query,indices):
 answer=np.empty((len(query),6))
 for row in range(len(query)):
  i=indices[row];origin=t[i+1];scale=t[i+2]-t[i]
  z=np.empty(6);table=np.zeros((6,6,3))
  for j in range(3):
   z[2*j]=(t[i+j]-origin)/scale;z[2*j+1]=z[2*j]
   for c in range(3):
    table[2*j,0,c]=y[i+j,c];table[2*j+1,0,c]=y[i+j,c]
    table[2*j+1,1,c]=y[i+j,c+3]*scale
    if j>0:table[2*j,1,c]=(table[2*j,0,c]-table[2*j-1,0,c])/(z[2*j]-z[2*j-1])
  for a in range(2,6):
   for b in range(2,a+1):
    for c in range(3):table[a,b,c]=(table[a,b-1,c]-table[a-1,b-1,c])/(z[a]-z[a-b])
  x=(query[row]-origin)/scale
  for c in range(3):
   val=table[5,5,c];derivative=0.
   for k in range(4,-1,-1):
    derivative=derivative*(x-z[k])+val;val=val*(x-z[k])+table[k,k,c]
   answer[row,c]=val;answer[row,c+3]=derivative/scale
 return answer

class NativeHermite5:
 def __init__(self,times,states,*,clean=True):
  times=np.asarray(times,float);states=np.asarray(states,float)
  if states.shape!=(len(times),6) or not np.all(np.isfinite(states)):raise ValueError('FiniteNx6SIstatesrequired')
  indices=clean_indices(times) if clean else np.arange(len(times))
  if len(indices)<3 or np.any(np.diff(times)<=0):raise ValueError('Insufficient orderedknots')
  self.indices=indices;self.t=times[indices].copy();self.y=states[indices].copy()
 def state(self,times):
  query=np.asarray(times,float);flat=query.reshape(-1)
  if not np.all(np.isfinite(flat)) or np.any(flat<self.t[0]) or np.any(flat>self.t[-1]):raise ValueError('No native extrapolation or nonfinitequeries')
  starts=np.clip(np.searchsorted(self.t,flat,side='right')-2,0,len(self.t)-3).astype(np.int64)
  answer=_hermite5(self.t,self.y,flat,starts)
  # Exact known rows retain the actual printed native states.
  exact=np.searchsorted(self.t,flat);valid=exact<len(self.t)
  hits=np.flatnonzero(valid)
  hits=hits[self.t[exact[hits]]==flat[hits]]
  answer[hits]=self.y[exact[hits]]
  return answer.reshape(query.shape+(6,))

def check_errors(reference,actual):
 delta=np.asarray(actual)-np.asarray(reference)
 return np.linalg.norm(delta[:,:3],axis=1),np.linalg.norm(delta[:,3:],axis=1)

def select_check_indices(length,limit=10000):return np.unique(np.linspace(0,length-1,min(limit,length)).astype(np.int64))

def export_native(root,reports,output_dir,*,epoch_utc,source_artifacts,duration_s=None):
 """Return metadata andINTERPOLATION_VALIDATION; freshNEWoutput only.

 reports: {satellite_id:(native_elapsed_seconds,Nx6_GCRS_SI_states)}.
 source_artifacts: caller-verified parentpaths/SHA/run_id/force metadata.
 """
 root=Path(root).resolve();out=Path(output_dir).resolve()
 if not out.is_relative_to(root) or out.exists():raise ValueError('Fresh NEWroot nativeexportfolderrequired')
 if root.name!='20261115_orbit_constellation_search':raise ValueError('Onlyisolatednewstudyroot')
 method=root/'control/NATIVE_ACCESS_INTERPOLATION_METHOD.json';method_sha=sha(method)
 if method_sha!=method.with_suffix('.sha256').read_text().split()[0]:raise ValueError('Native interpolationmethodchanged')
 criteria=json.loads(method.read_text())['numerical_criteria']
 if criteria['maximum_position_error_m']!=1. or criteria['maximum_velocity_error_m_s']!=.001:raise ValueError('Fixedcriteriachanged')
 if not source_artifacts:raise ValueError('Explicitverifiednativeparentprovenancerequired')
 out.mkdir(parents=True);parts=[];checks=[];rows=[];radius_max=0.;speed_max=0.
 common_duration=min(float(np.asarray(pair[0])[-1]) for pair in reports.values())
 horizons=[]
 for sid,(t,y) in reports.items():
  t=np.asarray(t,float);y=np.asarray(y,float)
  if not isinstance(sid,str) or '/' in sid or '\\' in sid or '..' in sid:raise ValueError('Unsafesatelliteid')
  if len(t)<5 or abs(t[0])>.001 or np.max(np.diff(t))>30.001:raise ValueError('Missingfullnativefirstepochorstep>30s')
  if t[0]!=0.:raise ValueError('Nativeelapsedmustbeginexactly0; notrelabeling')
  r=np.linalg.norm(y[:,:3],axis=1);v=np.linalg.norm(y[:,3:],axis=1)
  if not np.all((r>6e6)&(r<9e6)) or not np.all((v>4000)&(v<11000)):raise ValueError('Native frame/SIunits mismatch')
  native_duration=float(t[-1]);horizons.append(native_duration);duration=common_duration
  if duration_s is not None and abs(native_duration-duration_s)>.001:raise ValueError('Nativehorizondiffersfromdeclaredmission')
  interp=NativeHermite5(t,y)
  if np.max(np.diff(interp.t))>30.101:raise ValueError('Derivedknotgapexceedsfrozenbound')
  coarse_idx=np.unique(np.r_[np.arange(0,len(interp.t),2),len(interp.t)-1]).astype(np.int64)
  coarse=NativeHermite5(interp.t[coarse_idx],interp.y[coarse_idx],clean=False)
  withheld=np.setdiff1d(np.arange(len(interp.t)),coarse_idx)
  chosen=withheld[select_check_indices(len(withheld))]
  pe,ve=check_errors(interp.y[chosen],coarse.state(interp.t[chosen]))
  checks.append({'satellite_id':sid,'check':'actual_native_withheld_coarse60s','samples':len(chosen),
   'position_max_m':float(pe.max()),'velocity_max_m_s':float(ve.max()),'coarse_max_step_s':float(np.diff(coarse.t).max())})
  rows.extend({'satellite_id':sid,'check':'actual_native_withheld_coarse60s','time_s':float(time),
   'position_error_m':float(a),'velocity_error_m_s':float(b)} for time,a,b in zip(interp.t[chosen],pe,ve))
  count=int(math.ceil(duration/20.))+1;sample=np.minimum(np.arange(count)*20.,duration)
  target=out/(sid+'.npy');array=np.lib.format.open_memmap(target,mode='w+',dtype=np.float64,shape=(count,6))
  for offset in range(0,count,20000):array[offset:offset+20000]=interp.state(sample[offset:offset+20000])
  array.flush();rmax=float(np.linalg.norm(array[:,:3],axis=1).max());vmax=float(np.linalg.norm(array[:,3:],axis=1).max());del array
  part={'satellite_id':sid,'cache_step_s':20.,'duration_s':duration,'samples':count,'state_sha256':sha(target),
   'radius_max_m':rmax,'speed_max_m_s':vmax,'source_native_rows':len(t),'native_duration_s':native_duration,'interpolation_native_knots':len(interp.t),
   'minimum_clean_gap_s':float(np.diff(interp.t).min()),'maximum_clean_gap_s':float(np.diff(interp.t).max())}
  parts.append(part);save(out/(sid+'.json'),part);radius_max=max(radius_max,rmax);speed_max=max(speed_max,vmax)
 if max(horizons)-min(horizons)>.001:raise ValueError('Native satelliteshaveunequalhorizons')
 meta={'epoch_utc':epoch_utc,'duration_s':min(horizons),'cache_step_s':20.,'satellites':list(reports),
  'radius_max_m':radius_max,'speed_max_m_s':speed_max,'parts':parts,'model':'ActualGMAT nativefullforces; quinticHermite-to20srepresentation, notlocalJ2propagation.',
  'source_artifacts':source_artifacts,'method_sha256':method_sha,'source_hashes':{'constellation_native_interpolation.py':sha(Path(__file__)),'proposal_engine.py':sha(ORBIT/'tools/proposal_engine.py')}}
 save(out/'metadata.json',meta)
 exported=HermiteTrajectory(out)
 for sid,(t,y) in reports.items():
  eligible=np.flatnonzero(np.asarray(t)<=common_duration);chosen=eligible[select_check_indices(len(eligible))]
  pe,ve=check_errors(y[chosen],exported.state(sid,t[chosen]))
  checks.append({'satellite_id':sid,'check':'native_to20s_to_frozenHermite','samples':len(chosen),
   'position_max_m':float(pe.max()),'velocity_max_m_s':float(ve.max())})
  rows.extend({'satellite_id':sid,'check':'native_to20s_to_frozenHermite','time_s':float(time),
   'position_error_m':float(a),'velocity_error_m_s':float(b)} for time,a,b in zip(t[chosen],pe,ve))
 del exported
 passed=all(c['position_max_m']<=1. and c['velocity_max_m_s']<=.001 for c in checks)
 with (out/'interpolation_checks.csv').open('w',newline='') as stream:
  writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
 result={'status':'passed' if passed else 'failed','criteria':criteria,'checks':checks,'method_sha256':method_sha,
  'metadata_sha256':sha(out/'metadata.json'),'raw_checks_sha256':sha(out/'interpolation_checks.csv'),
  'scope':'Actualnative-output numericalrepresentation crosscheck; sharedgeometrystillrequiresseparateanalysis.',
  'source_artifacts':source_artifacts,'state_array_sha256':{p['satellite_id']:p['state_sha256'] for p in parts},
  'source_sha256':sha(Path(__file__))}
 save(out/'INTERPOLATION_VALIDATION.json',result)
 if not passed:raise ValueError('Nativeinterpolationcriteriafailed; downstreamaccessmustnotrun')
 return meta,result
