"""One owned continuation; waits on calculation completion instead of chat polling."""
import os,sys,json,time,select,subprocess,traceback
from pathlib import Path
R=Path(__file__).resolve().parent
def put(name,value):(R/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def main():
 expected=[f'CAL_SHARD{x}_COMPLETE.json' for x in (0,1)]
 fds=[]
 for i,pid in enumerate((3544779,3544780)):
  if (R/'logs'/expected[i]).exists():continue
  try:fds.append(os.pidfd_open(pid))
  except ProcessLookupError:pass
 if fds:
  deadline=time.time()+1500
  while fds:
   ready,_,_=select.select(fds,[],[],max(0,deadline-time.time()))
   if not ready:raise RuntimeError('Calibration prediction job exceeded expected finish; preserve logs for ETA update')
   for fd in ready:os.close(fd);fds.remove(fd)
 if not all((R/'logs'/x).exists() for x in expected):raise RuntimeError('Calibration prediction worker failed; inspect its existing log')
 env=dict(os.environ,CUDA_VISIBLE_DEVICES='0',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',PYTHONDONTWRITEBYTECODE='1')
 for name,args in [('calibration',['calibration.py']),('reporting',['evaluate_existing.py']),('report',['report.py'])]:
  put('STATE.json',{'phase':name,'time_unix':time.time(),'cal_only_choice':True,'estimated_finish_kst':'2026-11-16 18:20'})
  with (R/'logs'/(name+'.log')).open('w',encoding='utf-8') as f:subprocess.run([sys.executable,'-B','-u',*args],cwd=R,env=env,stdout=f,stderr=subprocess.STDOUT,check=True)
 put('EXISTING_SOURCES_COMPLETE.json',{'time_unix':time.time(),'status':'complete','methods':['stageD','sealed_target','sealed_general'],'reporting_sets':82,'calibration_roles_only':True,'new_model_integration':'separate hooks before Stage4 validation/test; checkpoints pending'})
if __name__=='__main__':
 try:main()
 except BaseException:
  put('EXISTING_SOURCES_FAILURE.json',{'time_unix':time.time(),'traceback':traceback.format_exc()});raise
