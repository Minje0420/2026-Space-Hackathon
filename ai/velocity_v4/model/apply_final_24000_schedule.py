"""Pre-outcome final schedule update; restart the sole verified idle own controller."""
from pathlib import Path
import json, os, signal, subprocess, time

R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
PID=891112
P=str(R.parent/'20261114_plume_wind_les/.venv/bin/python')
expected=[P,'-B',str(R/'model/orchestrate_stages2_3.py'),'--root',str(R),
          '--batch-size','16','--training-field-gib','8','--train-reserve-gib','24','--max-train-jobs-per-card','3']

def read(rel): return json.loads((R/rel).read_text())
def atomic(rel,value):
    target=R/rel
    temporary=target.with_name(target.name+'.pending')
    temporary.write_text(json.dumps(value,indent=2)+'\n')
    temporary.replace(target)
def cmd(pid): return (Path('/proc')/str(pid)/'cmdline').read_bytes().rstrip(b'\0').decode().split('\0')
def children(pid):
    result=[]
    for p in Path('/proc').iterdir():
        if not p.name.isdigit(): continue
        try:
            values={line.split(':',1)[0]:line.split(':',1)[1].strip() for line in (p/'status').read_text().splitlines() if ':' in line}
            if values.get('PPid')==str(pid): result.append(int(p.name))
        except (FileNotFoundError,PermissionError): pass
    return result
def check_idle():
    if cmd(PID)!=expected or os.getsid(PID)!=PID or os.readlink(Path('/proc')/str(PID)/'fd/0')!='/dev/null':
        raise RuntimeError('Target process identity changed; no signal sent')
    if read('model/orchestration/JOBS.json')!={} or children(PID):
        raise RuntimeError('Controller is not completely idle; no signal sent')
    if (R/'data/evaluation/cal2/DATASET.json').exists() or (R/'model/DESIGN_CHOICE.json').exists():
        raise RuntimeError('Outcomes or actual calibration freeze already exist')
    if any(any((R/'model'/part).glob(pattern)) for part in ['pilots','checkpoints','final']
           for pattern in ['**/best.pt','**/COMPLETE.json']):
        raise RuntimeError('Existing completed model outcome; no schedule mutation allowed')
    state=read('model/STAGES2_3_STATE.json')
    if state['accepted_new_physical_runs']['cal']>=6 or state['jobs_running'] or state['jobs_complete'] or state['failures']:
        raise RuntimeError('Controller is no longer waiting before first outcome')
    found=[]
    for p in Path('/proc').iterdir():
        if not p.name.isdigit(): continue
        try:
            args=cmd(int(p.name))
            if str(R/'model/orchestrate_stages2_3.py') in args: found.append(int(p.name))
        except (FileNotFoundError,PermissionError): pass
    if found!=[PID]: raise RuntimeError('Sole own controller not proved: '+str(found))
    return state

for rel in ['model/FINAL_TRAINING_SCHEDULE.json','model/orchestration/CONTROLLER_ACTIVE.json']:
    if (R/rel).exists(): raise FileExistsError('Preserve existing receipt: '+rel)
plan=read('control/FINAL_PLAN.json')
if plan['minimum_final_optimizer_steps_per_seed']!=20000:
    raise RuntimeError('Minimum final training guard differs')
state=check_idle()
time.sleep(.2)
check_idle()
old_identity={'pid':PID,'command':expected,'sid':os.getsid(PID),'stdin':os.readlink(Path('/proc')/str(PID)/'fd/0'),
              'children':children(PID),'all_owned_jobs':read('model/orchestration/JOBS.json')}
os.kill(PID,signal.SIGTERM)
deadline=time.time()+15
while Path('/proc',str(PID)).exists() and time.time()<deadline: time.sleep(.1)
if Path('/proc',str(PID)).exists(): raise RuntimeError('Verified idle controller did not exit; no other process signalled')
now=time.time()
schedule={'schema':'plume_wind_preoutcome_final_training_schedule_v1','created_unix':now,
          'seeds':[7,17,27],'previous_intended_steps_per_seed':20000,'intended_steps_per_seed':24000,
          'minimum_final_optimizer_steps_per_seed':20000,'cal2_eligible_checkpoint_steps':[20000,21000,22000,23000,24000],
          'training_completion_optimizer_steps_per_seed':24000,'selected_checkpoint_minimum_optimizer_steps':20000,
          'step_semantics':'COMPLETE.optimizer_steps records whole completed training (24000); COMPLETE.selected_checkpoint_step and selected checkpoint optimizer_steps record the cal2-chosen eligible step (20000..24000). Existing seal/report/loader semantics remain unchanged.',
          'selection_set':'cal2','selection_domain':'velocity only','emission_or_validation_or_test_choice':False,
          'rationale':'Declare a 24000-step final schedule before any cal2 freeze, pilot or model outcome so cal2 can choose among five checkpoints that each satisfy the unchanged 20000-step minimum.',
          'preoutcome_evidence':{'cal2_frozen':False,'pilots_started':False,'model_outcomes_present':False,
                                 'accepted_new_physical_runs':state['accepted_new_physical_runs'],'prior_owned_jobs':{}},
          'resource_estimate':{'three_seed_training_card_hours_before':4.95,'three_seed_training_card_hours_after':5.94,
                               'estimate_excludes_cal2_evaluation':True,'training_and_evaluation_planning_card_hours':30,
                               'whole_project_card_hour_ceiling':80,'LES_card_hour_ceiling_unchanged':50},
          'unchanged_settings':['seed7/17/27','model/design choice','all3 valid-only loss terms','batch16','field8GiB',
                                'reserve24GiB','max3training jobs/card','source and background pools','pilot2000','checkpoint2000',
                                'cal2-only velocity selection rule','minimum20000','FP32 final inference source'],
          'authorization':'Root explicitly authorized before any observed training/calibration result',
          'no_LES_processes_signalled':True,'signalled_processes':[old_identity],
          'historical_guard_receipt_preserved':'model/orchestration/STAGE3_GUARDS_DEPLOYED.json'}
atomic('model/FINAL_TRAINING_SCHEDULE.json',schedule)
plan['intended_final_optimizer_steps_per_seed']=24000
plan['final_cal2_eligible_checkpoint_steps']=[20000,21000,22000,23000,24000]
plan['final_training_schedule_record']='model/FINAL_TRAINING_SCHEDULE.json'
atomic('control/FINAL_PLAN.json',plan)
command=[*expected,'--final-steps','24000']
log_rel='model/orchestration/controller_final24000_'+str(int(now))+'.log'
env=dict(os.environ)
for key in ['OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS']: env[key]='1'
with (R/log_rel).open('xb') as log:
    process=subprocess.Popen(command,cwd=R,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
time.sleep(1.)
if process.poll() is not None or cmd(process.pid)!=command or os.getsid(process.pid)!=process.pid:
    raise RuntimeError('New controller startup verification failed; preserve log')
identity={'command_exact':True,'sid':os.getsid(process.pid),'ppid_at_launch':os.getpid(),
          'stdin':os.readlink(Path('/proc')/str(process.pid)/'fd/0'),'detached_new_session':True}
atomic('model/orchestration/CONTROLLER_ACTIVE.json',{'schema':'plume_wind_stage23_controller_active_v1',
       'pid':process.pid,'command':command,'identity':identity,'resources':{'batch_size':16,'training_field_gib':8,
       'train_reserve_gib':24,'max_train_jobs_per_card':3,'owned_reserved_cap_gib':75,'total_admission_cap_gib':90},
       'final_steps':24000,'minimum_final_optimizer_steps_per_seed':20000,
       'schedule':'model/FINAL_TRAINING_SCHEDULE.json','log':log_rel,'launched_unix':now,
       'previous_verified_idle_controller':old_identity,'no_LES_processes_signalled':True})
print(json.dumps({'changed':'final schedule only','new_pid':process.pid,'final_steps':24000,
      'minimum_final_steps':20000,'eligible_checkpoints':[20000,21000,22000,23000,24000],
      'canonical_receipt':'model/orchestration/CONTROLLER_ACTIVE.json','log':log_rel,'no_LES_processes_signalled':True}))
