"""Deploy two logging-only device arguments while preserving active pilots."""
from pathlib import Path
import ast, hashlib, json, time
R=Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
target=R/'model/train_velocity.py'
candidate=R/'model/train_velocity.py.telemetry_candidate'
receipt=R/'model/qualification/TRAIN_DEVICE_MEMORY_TELEMETRY_FIX.json'
if receipt.exists(): raise FileExistsError('Preserve deployed telemetry receipt')
before=target.read_bytes()
after=candidate.read_bytes()
old_alloc=b'torch.cuda.memory_allocated()/1024**3'
old_reserved=b'torch.cuda.memory_reserved()/1024**3'
if before.count(old_alloc)!=1 or before.count(old_reserved)!=1:
    raise ValueError('Original telemetry call identities differ')
expected=before.replace(old_alloc,b'torch.cuda.memory_allocated(a.device)/1024**3').replace(old_reserved,b'torch.cuda.memory_reserved(a.device)/1024**3')
if after!=expected: raise ValueError('Candidate includes more than the two logging arguments')
ast.parse(after,filename=str(target))
now=time.time()
backup=R/'model/provenance'/('train_velocity_before_device_telemetry_'+str(int(now))+'.py')
backup.parent.mkdir(parents=True,exist_ok=True)
with backup.open('xb') as f:f.write(before)
jobs=json.loads((R/'model/orchestration/JOBS.json').read_text())
running={key:value['pid'] for key,value in jobs.items() if value['status']=='running'}
if any(not Path('/proc',str(pid)).exists() for pid in running.values()):
    raise RuntimeError('A monitored training process changed before deployment; inspect first')
candidate.replace(target)
record={'schema':'plume_wind_logging_only_memory_device_fix_v1','deployed_unix':now,
        'source':'model/train_velocity.py','backup_source':str(backup.relative_to(R)),
        'old_script_sha256':hashlib.sha256(before).hexdigest(),'new_script_sha256':hashlib.sha256(after).hexdigest(),
        'exact_change':'Pass existing a.device to torch.cuda.memory_allocated and memory_reserved log fields; default CUDA0 produced zero telemetry for a CUDA1 training process',
        'scientific_forward_loss_rng_data_selection_and_inference_unchanged':True,
        'only_two_logging_arguments_changed':True,'syntax_check_passed':True,'neural_execution_for_fix':False,
        'array_or_checkpoint_payload_reads_for_fix':False,'processes_signalled':[],
        'existing_loaded_pilots_preserved':running,
        'effective_for':'Future training processes; current pilot CUDA1 memory log zeros remain preserved, physical nvidia-smi telemetry is authoritative',
        'historical_guard_receipt_preserved':'model/orchestration/STAGE3_GUARDS_DEPLOYED.json'}
with receipt.open('x') as f:json.dump(record,f,indent=2);f.write('\n')
print(json.dumps(record))
