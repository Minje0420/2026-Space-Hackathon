"""Admit the user's three finals now; canonical locks prevent duplicate training."""
from pathlib import Path
import argparse, fcntl, hashlib, json, os, subprocess, time

def read(path):
    return json.loads(path.read_text())

def put(path,value):
    q=path.with_name(path.name+'.pending')
    q.write_text(json.dumps(value,indent=2)+'\n');q.replace(path)

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--root',type=Path,required=True)
    ap.add_argument('--device',type=int,default=1);a=ap.parse_args()
    root=a.root.resolve();assert root.name=='20261116_plume_wind_velocity_v4'
    folder=root/'model/early_final';folder.mkdir(exist_ok=True)
    lock=(folder/'OWNER.lock').open('a+b')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert not (folder/'LAUNCH.json').exists(),'Existing launch receipt: inspect canonical owners; never relaunch blindly'
    admission=read(root/'model/EARLY_FINAL_TRAINING_ADMISSION.json')
    assert admission['enabled'] is True and admission['user_authorized'] is True
    choice=read(root/'model/DESIGN_CHOICE.json')
    gpu_output=subprocess.check_output(['nvidia-smi','--query-gpu=index,uuid,memory.used','--format=csv,noheader,nounits'],text=True)
    states={int(v[0]):{'uuid':v[1].strip(),'memory_gib':float(v[2])/1024}for line in gpu_output.splitlines()if(v:=line.split(','))}
    assert states[a.device]['memory_gib']+72<=90,'Insufficient capacity for three24GiB reservations'
    assert not (root/'control/STOP_GPU').exists()and not(root/'STOP_GPU').exists()
    # Only canonical final workers; validation/test generation stays with the
    # already running original controller. No existing process is signalled.
    python=root.parent/'20261114_plume_wind_les/.venv/bin/python'
    jobs={};live={}
    put(folder/'LAUNCH.json',{'pid':os.getpid(),'started_unix':time.time(),'device':a.device,
        'seeds':[7,17,27],'steps':24000,'scope':'final training only; no LES/test generation',
        'existing_processes_stopped_or_restarted':False,'canonical_training_locks':True})
    def event(kind,job):
        with (root/'control/gpu_jobs.jsonl').open('a')as stream:
            fcntl.flock(stream,fcntl.LOCK_EX)
            stream.write(json.dumps({'event':kind,'time_unix':time.time(),'pid':job['pid'],'stage':'train',
                'device':states[a.device]['uuid'],'job_id':'early_final_seed'+str(job['seed'])})+'\n')
            stream.flush()
    env=dict(os.environ,OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',PYTHONDONTWRITEBYTECODE='1')
    for seed in (7,17,27):
        output='model/final/seed'+str(seed)
        assert not (root/output).exists(),'Canonical output already exists; inspect instead of duplicate'
        command=[str(python),'-B','-u',str(root/'model/train_velocity.py'),'--root',str(root),
            '--initialiser',choice['initialiser'],'--batch-size','16','--cal-batch-size','16',
            '--flow-updates',str(choice['flow_updates']),'--field-gib','8','--bf16','--new-only',
            '--design',choice['chosen_design'],'--schedule','final','--steps','24000','--eval-every','1000',
            '--source-list','model/FINAL_SOURCE_POOL_24.json','--allow-reduced-final-budget',
            '--seed',str(seed),'--output',output,'--device','cuda:'+str(a.device)]
        with (folder/('seed'+str(seed)+'.log')).open('xb')as stream:
            child=subprocess.Popen(command,cwd=root,env=env,stdin=subprocess.DEVNULL,stdout=stream,stderr=stream,start_new_session=True)
        job={'seed':seed,'pid':child.pid,'command':command,'device':a.device,'started_unix':time.time(),'status':'running'}
        jobs[str(seed)]=job;live[seed]=child;event('start',job)
        put(folder/'JOBS.json',jobs)
    while live:
        for seed,child in list(live.items()):
            code=child.poll()
            if code is None:continue
            job=jobs[str(seed)];job.update(returncode=code,ended_unix=time.time(),status='complete'if code==0 else'failed')
            event('end',job);del live[seed]
            if code==0:
                proof=read(root/('model/final/seed'+str(seed)+'/COMPLETE.json'))
                assert proof['optimizer_steps']==24000 and proof['new_train_flow_runs']==24
            put(folder/'JOBS.json',jobs)
        if live:time.sleep(5)
    if any(job['status']!='complete'for job in jobs.values()):
        put(folder/'FAILED.json',{'jobs':jobs,'status':'failed; no automatic retries or process stops'})
        raise RuntimeError('Canonical final worker failed; preserved logs require concrete repair')
    put(folder/'COMPLETE.json',{'status':'complete','seeds':[7,17,27],'optimizer_steps_per_seed':24000,
        'train_flows':24,'selection_set':'cal2','finished_unix':time.time(),'jobs':jobs})

if __name__=='__main__':main()
