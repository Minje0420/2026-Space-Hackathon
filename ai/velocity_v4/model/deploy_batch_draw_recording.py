"""Deploy observed per-step physical draw logging; leave controller/jobs alive."""
from pathlib import Path
import ast,hashlib,json,os,subprocess,time
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
P=str(R.parent/'20261114_plume_wind_les/.venv/bin/python')
receipt=R/'model/qualification/BATCH_DRAW_RECORDING_DEPLOYED.json'
if receipt.exists():raise FileExistsError('Preserve prior deployment')
source=R/'model/train_velocity.py';candidate=R/'model/train_velocity.py.batch_draws_candidate'
before=source.read_bytes();after=candidate.read_bytes()
old=ast.parse(before);new=ast.parse(after)
def functions(tree):return {x.name:x for x in tree.body if isinstance(x,ast.FunctionDef)}
oldf,newf=functions(old),functions(new)
for name in ['scientific_arguments','select_frozen_source_rows','training_contract','capture_random_state','restore_random_state','validate_resume_contract']:
    if ast.dump(oldf[name])!=ast.dump(newf[name]):raise ValueError('Scientific helper changed: '+name)
important={'random.seed','np.random.seed','torch.manual_seed','torch.cuda.manual_seed_all','sampler.batch','model','velocity_loss',
           'loss.backward','torch.nn.utils.clip_grad_norm_','optimizer.zero_grad','optimizer.step','scheduler.step','evaluate',
           'aggregate','split_metrics','choice_key','restore_random_state','capture_random_state','VelocityFieldNet',
           'torch.optim.AdamW','torch.optim.lr_scheduler.OneCycleLR','model.load_state_dict','optimizer.load_state_dict','scheduler.load_state_dict'}
def scientific_calls(function):
    return sorted(ast.dump(x) for x in ast.walk(function) if isinstance(x,ast.Call) and ast.unparse(x.func) in important)
if scientific_calls(oldf['main'])!=scientific_calls(newf['main']):raise ValueError('Scientific/stochastic execution call changed')
def arguments(function):return sorted(ast.dump(x) for x in ast.walk(function) if isinstance(x,ast.Call) and isinstance(x.func,ast.Attribute) and x.func.attr=='add_argument')
if arguments(oldf['main'])!=arguments(newf['main']):raise ValueError('CLI changed')
test="""from pathlib import Path
import copy,importlib.util,random,sys
from importlib.machinery import SourceFileLoader
import numpy as np,torch
r=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4');sys.path.insert(0,str(r/'model'))
l=SourceFileLoader('draw_candidate',str(r/'model/train_velocity.py.batch_draws_candidate'));s=importlib.util.spec_from_loader(l.name,l);m=importlib.util.module_from_spec(s);l.exec_module(m)
rows=[{'run_id':'metadata_fixture','target_draw':True,'emission_kgph':150.,'les_output_index':[0,1,21],'dt1_s':2.,'dt2_s':40.,'gsd_m':25.},
      {'run_id':'metadata_fixture','target_draw':False,'emission_kgph':1000.,'les_output_index':[10,30,50],'dt1_s':40.,'dt2_s':40.,'gsd_m':10.}]
original=copy.deepcopy(rows);p=random.getstate();n=np.random.get_state();t=torch.get_rng_state().clone()
value=m.batch_draw_record(37,rows)
assert rows==original and random.getstate()==p and np.array_equal(np.random.get_state()[1],n[1]) and np.random.get_state()[2:]==n[2:] and torch.equal(torch.get_rng_state(),t)
assert value['step']==37 and value['sample_count']==2 and value['target_draw_count']==1 and value['low_emission_count_100_200']==1
assert value['frame_indices']==[[0,1,21],[10,30,50]] and value['dt1_s']==[2.,40.] and value['dt2_s']==[40.,40.] and value['gsd_m']==[25.,10.]
assert value['recording']=='observed_batch_metadata'
print('EXISTING_METADATA_RECORD_AND_UNCHANGED_RNG_PASSED')
"""
check=subprocess.run([P,'-B','-c',test],cwd=R,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
if check.returncode:raise RuntimeError(check.stdout+check.stderr)
print(check.stdout.strip())
jobs=json.loads((R/'model/orchestration/JOBS.json').read_text())
if any(j['status']=='running' and j['stage']=='train' for j in jobs.values()):raise RuntimeError('Live training exists; preserve source as run')
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit():continue
    try:
        args=(proc/'cmdline').read_bytes().rstrip(b'\0').decode().split('\0')
        if str(source) in args:raise RuntimeError('Actual training worker exists: '+proc.name)
    except (FileNotFoundError,PermissionError):pass
active_path=R/'model/orchestration/CONTROLLER_ACTIVE.json';active=json.loads(active_path.read_text())
if active['source_sha256']['train_velocity.py']!=hashlib.sha256(before).hexdigest():raise ValueError('Canonical training source differs')
pid=active['pid'];proc=Path('/proc')/str(pid)
if (proc/'cmdline').read_bytes().rstrip(b'\0').decode().split('\0')!=active['command'] or os.getsid(pid)!=pid:
    raise RuntimeError('Active controller identity changed')
now=time.time();provenance=R/'model/provenance'
backup=provenance/('train_velocity_before_batch_draws_'+str(int(now))+'.py')
with backup.open('xb') as stream:stream.write(before)
canonical_backup=provenance/('CONTROLLER_ACTIVE.before_batch_draws_'+str(int(now))+'.json')
canonical_backup.write_text(json.dumps(active,indent=2)+'\n')
candidate.replace(source)
record={'schema':'plume_wind_observed_batch_draw_recording_deployment_v1','deployed_unix':now,
        'source':'model/train_velocity.py','old_script_sha256':hashlib.sha256(before).hexdigest(),
        'new_script_sha256':hashlib.sha256(after).hexdigest(),'preserved_source_as_run':str(backup.relative_to(R)),
        'future_file':'BATCH_DRAWS.jsonl','future_recording':'observed_batch_metadata',
        'fields':['step','source_run_id','sample_count','frame_indices','dt1_s','dt2_s','gsd_m','target_draw','target_draw_count','emission_kgph','low_emission_count_100_200'],
        'from_existing_batch_metadata_only':True,'new_sampling_randomness_neural_calls_or_images':False,
        'scientific_execution_CLI_resume_RNG_helpers_AST_identical':True,'metadata_fixture_RNG_and_values_passed':True,
        'existing_incomplete_attempt_draw_rows_preserved_on_resume':True,'COMPLETE_and_checkpoint_link_draw_file':True,
        'controller_pid_unchanged':pid,'controller_restarted':False,'processes_signalled':[],
        'model_loss_source_pool_batch_steps_and_selection_unchanged':True}
with receipt.open('x') as stream:json.dump(record,stream,indent=2);stream.write('\n')
active['source_sha256']['train_velocity.py']=hashlib.sha256(after).hexdigest()
active['batch_draw_recording_deployment']=str(receipt.relative_to(R))
pending=active_path.with_name('CONTROLLER_ACTIVE.pending.json');pending.write_text(json.dumps(active,indent=2)+'\n');pending.replace(active_path)
print(json.dumps(record))
