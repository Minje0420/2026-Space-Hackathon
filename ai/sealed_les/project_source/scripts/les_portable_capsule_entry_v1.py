"""Honest registered name router for actual sealed export or embedded replay."""
import argparse, hashlib, json, os, pathlib, runpy, stat, sys
R=pathlib.Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les')
P=R/'plume_wind'
def need(ok,message):
 if not ok:raise RuntimeError(message)
def sha(path):
 need(path.is_absolute() and path.resolve()==path and path.is_relative_to(R) and not any(p.is_symlink() for p in (path,*path.parents)),'Ordinary target inside actual run required')
 s=path.stat();need(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid(),'Owned ordinary source required')
 return hashlib.sha256(path.read_bytes()).hexdigest()
def main():
 ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--mode',choices=('export','replay'),required=True);ap.add_argument('--target',required=True);ap.add_argument('--target-sha256',required=True);ap.add_argument('--backend-request',required=True);ap.add_argument('arguments',nargs=argparse.REMAINDER);a=ap.parse_args()
 target=pathlib.Path(a.target);request_path=pathlib.Path(a.backend_request);qsha=sha(request_path);q=json.loads(request_path.read_text());job_id=os.environ.get('PLUME_WIND_LES_JOB_ID')
 need(request_path.is_relative_to(R/'control'),'Actual CONTROL request required')
 need(q.get('approved')is True and q.get('kind')=='evaluation' and q.get('test_only')is False and job_id==q['job_id'],'Actual admitted ordinary evaluation required')
 jobdir=R/'control/gpu_jobs'/job_id;job=json.loads((jobdir/'job.json').read_text())
 need(job['source_files'].get(str(request_path))==qsha,'Backend-pinned actual request required')
 need(q['source_files'].get(str(pathlib.Path(__file__)))==sha(pathlib.Path(__file__)) and q['source_files'].get(str(target))==a.target_sha256==sha(target),'Router and target must be exact actual request SOURCES')
 registered=[json.loads(p.read_text())for p in jobdir.glob('phase_*.process.json')]
 need(any(v.get('identity',{}).get('pid')==os.getpid() and v.get('expected_exec_argv')==q['argv']for v in registered),'Original backend registration/argv must remain honest')
 if a.mode=='export':need(target==R/'control/portable_capsule_cuda_v13/export_selected.py','Only exact reviewed v13 export target')
 else:need(target.name=='portable_capsule.py' and target.is_relative_to(R/'portable_capsules_v13'),'Replay only the delivered embedded runtime')
 args=a.arguments[1:]if a.arguments[:1]==['--']else a.arguments
 previous=sys.argv;sys.argv=[str(target),*args]
 try:runpy.run_path(str(target),run_name='__main__')
 finally:sys.argv=previous
 need(sha(target)==a.target_sha256 and sha(request_path)==qsha,'Target/request source changed before router END')
if __name__=='__main__':main()
