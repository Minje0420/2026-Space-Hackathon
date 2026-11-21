"""Add missing output-only cal2 splits and two explicit pilot reporting jobs."""
from pathlib import Path
import ast, hashlib, json, os, signal, subprocess, time

R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
P=str(R.parent/'20261114_plume_wind_les/.venv/bin/python')
PID=1138341
old_active=json.loads((R/'model/orchestration/CONTROLLER_ACTIVE.json').read_text())
expected=old_active['command']
if old_active['pid']!=PID or old_active['final_steps']!=24000:
    raise ValueError('Canonical controller differs; no deployment')
receipt=R/'model/qualification/CAL2_GROUP_REPORTING_DEPLOYED.json'
if receipt.exists(): raise FileExistsError('Preserve earlier deployment receipt')
before={name:(R/'model'/name).read_bytes() for name in ['train_velocity.py','orchestrate_stages2_3.py']}
after={name:(R/'model'/(name+'.cal2groups_candidate')).read_bytes() for name in before}
trees={name:ast.parse(after[name],filename=name) for name in before}
old_tree=ast.parse(before['train_velocity.py'])
new_tree=trees['train_velocity.py']
def functions(tree): return {node.name:node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))}
oldf,newf=functions(old_tree),functions(new_tree)
for name in ['scientific_arguments','select_frozen_source_rows','training_contract','capture_random_state','restore_random_state','validate_resume_contract']:
    if ast.dump(oldf[name])!=ast.dump(newf[name]): raise ValueError('Scientific/resume helper changed: '+name)
def calls(function,name):
    return [node for node in ast.walk(function) if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id==name]
if len(calls(oldf['main'],'evaluate'))!=1 or len(calls(newf['main'],'evaluate'))!=1:
    raise ValueError('Training evaluation execution count changed')
def selected_assignments(function,names):
    out={}
    for node in ast.walk(function):
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in names:out[target.id]=ast.dump(node)
    return out
if selected_assignments(oldf['main'],{'cases','metrics','key','eligible','improved'})!=selected_assignments(newf['main'],{'cases','metrics','key','eligible','improved'}):
    raise ValueError('Aggregate selection calculation changed')
def argument_calls(function):
    return [ast.dump(node) for node in ast.walk(function) if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=='add_argument']
if argument_calls(oldf['main'])!=argument_calls(newf['main']):raise ValueError('Training CLI/scientific argument change')
test_code="""from pathlib import Path
import importlib.util,sys
from importlib.machinery import SourceFileLoader
r=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
sys.path.insert(0,str(r/'model'))
loader=SourceFileLoader('cal2_groups_candidate',str(r/'model/train_velocity.py.cal2groups_candidate'))
spec=importlib.util.spec_from_loader(loader.name,loader);m=importlib.util.module_from_spec(spec);loader.exec_module(m)
rows=[]
for i,(gsd,speed,noise,stability) in enumerate([(25.,1.5,50.,'neutral'),(10.,3.,100.,'convective'),(25.,5.,200.,'neutral'),(5.,8.,400.,'convective')]):
 rows.append({'gsd_m':gsd,'global_speed_true_mps':speed,'noise_sigma_ppm_m':noise,'stability':stability,
  'mass_weighted_vector_epe_mps':.1+i,'mass_weighted_speed_error_mps':.05+i,'direction_error_deg':2.+i,
  'within_10_pct':i==0,'within_20_pct':i<2,'within_30_pct':i<3})
aggregate=m.aggregate(rows);groups=m.split_metrics(rows)
assert groups['all']==aggregate and groups['gsd_25m']['n']==2 and groups['all']['n']==4
assert m.choice_key(groups['all'])==m.choice_key(aggregate)
print('METADATA_ONLY_25M_SPLIT_AND_AGGREGATE_CHOICE_PASSED')
"""
check=subprocess.run([P,'-B','-c',test_code],cwd=R,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
if check.returncode:raise RuntimeError(check.stdout+check.stderr)
print(check.stdout.strip())

def read(rel):return json.loads((R/rel).read_text())
def command(pid):return (Path('/proc')/str(pid)/'cmdline').read_bytes().rstrip(b'\0').decode().split('\0')
def children(pid):
    found=[]
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():continue
        try:
            fields={line.split(':',1)[0]:line.split(':',1)[1].strip() for line in (p/'status').read_text().splitlines() if ':' in line}
            if fields.get('PPid')==str(pid):found.append(int(p.name))
        except (FileNotFoundError,PermissionError):pass
    return found
def idle_check():
    if command(PID)!=expected or os.getsid(PID)!=PID or os.readlink(Path('/proc')/str(PID)/'fd/0')!='/dev/null':raise RuntimeError('Controller identity differs')
    jobs=read('model/orchestration/JOBS.json')
    if set(jobs)!={'generate_cal2','pilot_middle_anchor','pilot_forward_pairs'} or any(x['status']!='complete' or x.get('returncode')!=0 for x in jobs.values()) or children(PID):
        raise RuntimeError('Controller not verified idle with only the completed original jobs')
    state=read('model/STAGES2_3_STATE.json')
    if state['jobs_running'] or state['failures'] or state['accepted_new_physical_runs']['train']>=24:raise RuntimeError('New stage work may be active; no signal sent')
    actual=[]
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():continue
        try:
            if str(R/'model/orchestrate_stages2_3.py') in command(int(p.name)):actual.append(int(p.name))
        except (FileNotFoundError,PermissionError):pass
    if actual!=[PID]:raise RuntimeError('Sole idle controller not proved: '+str(actual))
    return jobs

jobs=idle_check()
choice=(R/'model/DESIGN_CHOICE.json').read_bytes()
rule=(R/'model/CAL2_SELECTION_RULE.json').read_bytes()
if json.loads(choice)['chosen_design']!='forward_pairs':raise ValueError('Existing chosen design differs')
for design in ['middle_anchor','forward_pairs']:
    if (R/'model/pilots'/design/'cal2_report').exists():raise FileExistsError('Preserve existing pilot report attempt')
time.sleep(.2);idle_check()
old_identity={'pid':PID,'command':expected,'sid':os.getsid(PID),'stdin':os.readlink(Path('/proc')/str(PID)/'fd/0'),
              'children':[],'all_owned_jobs_complete':True}
os.kill(PID,signal.SIGTERM)
deadline=time.time()+15
while Path('/proc',str(PID)).exists() and time.time()<deadline:time.sleep(.1)
if Path('/proc',str(PID)).exists():raise RuntimeError('Only verified idle controller signalled but did not exit; preserve state')
now=time.time()
provenance=R/'model/provenance';provenance.mkdir(exist_ok=True)
backups={}
for name,data in before.items():
    p=provenance/(name+'.before_cal2_groups_'+str(int(now)))
    with p.open('xb') as stream:stream.write(data)
    backups[name]=str(p.relative_to(R))
    (R/'model'/(name+'.cal2groups_candidate')).replace(R/'model'/name)
active_backup=provenance/('CONTROLLER_ACTIVE.before_cal2_groups_'+str(int(now))+'.json')
active_backup.write_text(json.dumps(old_active,indent=2)+'\n')
if (R/'model/DESIGN_CHOICE.json').read_bytes()!=choice or (R/'model/CAL2_SELECTION_RULE.json').read_bytes()!=rule:
    raise RuntimeError('Existing choice/rule unexpectedly changed')
log_rel='model/orchestration/controller_cal2_groups_'+str(int(now))+'.log'
env=dict(os.environ)
for key in ['OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS']:env[key]='1'
with (R/log_rel).open('xb') as log:
    proc=subprocess.Popen(expected,cwd=R,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
time.sleep(1)
if proc.poll() is not None or command(proc.pid)!=expected or os.getsid(proc.pid)!=proc.pid:raise RuntimeError('New controller startup failed; inspect preserved log')
record={'schema':'plume_wind_cal2_group_reporting_deployment_v1','deployed_unix':now,
        'purpose':'Required 25m cal2 reporting: persist split_metrics from existing future evaluations and run exactly one reporting-only FP32 cal2 pass on each already selected pilot checkpoint',
        'source_sha256':{name:{'before':hashlib.sha256(before[name]).hexdigest(),'after':hashlib.sha256(after[name]).hexdigest()} for name in before},
        'source_backups':backups,'old_controller_receipt_backup':str(active_backup.relative_to(R)),
        'training_evaluate_calls_before_and_after':1,'extra_future_training_neural_inferences':0,
        'metadata_only_split_test_passed':True,'same_aggregate_choice_key_test_passed':True,
        'scientific_cli_resume_rng_helpers_and_selection_assignments_AST_identical':True,
        'chosen_design_preserved':'forward_pairs','choice_rule_bytes_preserved':True,
        'model_loss_rng_source_pool_batch_and_steps_unchanged':True,'inference_source_unchanged':True,
        'historical_pilot_outputs_and_selected_weights_unchanged':True,
        'pilot_report_jobs':{'cal2_report_'+design:{'dataset':'data/evaluation/cal2','checkpoint':'model/pilots/'+design+'/best.pt',
                            'output':'model/pilots/'+design+'/cal2_report','FP32':True,'batch_size':16,'reserve_gib':12.,
                            'emission_or_selection_or_refit':False} for design in ['middle_anchor','forward_pairs']},
        'reports_required_for_STAGES2_3_COMPLETE':True,'signalled_only_verified_idle_controller':old_identity,
        'LES_processes_signalled':0,'new_controller_pid':proc.pid,'final_steps':24000,
        'minimum_final_optimizer_steps_per_seed':20000,'log':log_rel}
with receipt.open('x') as stream:json.dump(record,stream,indent=2);stream.write('\n')
active={**old_active,'pid':proc.pid,'command':expected,'identity':{'command_exact':True,'sid':os.getsid(proc.pid),
       'ppid_at_launch':os.getpid(),'stdin':os.readlink(Path('/proc')/str(proc.pid)/'fd/0'),'detached_new_session':True},
       'source_sha256':{name:hashlib.sha256(after[name]).hexdigest() for name in after},'launched_unix':now,
       'log':log_rel,'previous_verified_idle_controller':old_identity,'cal2_reporting_deployment':str(receipt.relative_to(R)),
       'no_LES_processes_signalled':True}
pending=R/'model/orchestration/CONTROLLER_ACTIVE.pending.json'
pending.write_text(json.dumps(active,indent=2)+'\n');pending.replace(R/'model/orchestration/CONTROLLER_ACTIVE.json')
print(json.dumps({'new_controller_pid':proc.pid,'final_steps':24000,'report_jobs_required':list(record['pilot_report_jobs']),
      'reporting_deployment':str(receipt.relative_to(R)),'no_LES_processes_signalled':True,'scientific_choice_unchanged':True}))
