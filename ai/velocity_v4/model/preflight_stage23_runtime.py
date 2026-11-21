"""Read-only import/CLI and metadata preflight; no array/model execution."""
from pathlib import Path
import ast, json, subprocess

R = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
P = str(R.parent/'20261114_plume_wind_les/.venv/bin/python')
files = [R/'model'/name for name in ['orchestrate_stages2_3.py','train_velocity.py','velocity_net.py','evaluate_velocity.py']]
files += [R/'data'/name for name in ['freeze_evaluation.py','gpu_synthesis.py']]
for p in files:
    ast.parse(p.read_text(), filename=str(p))
print('AST_OK', len(files))
for rel in ['data/freeze_evaluation.py','model/train_velocity.py','model/evaluate_velocity.py']:
    r = subprocess.run([P,'-B',str(R/rel),'--help'], cwd=R, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    print('CLI',rel,r.returncode, r.stderr[-4000:])
sources = json.loads((R/'data/LES_SOURCES.json').read_text())['sources']
for role in ['train','cal','val']:
    rows=[x for x in sources if x.get('origin')=='v4' and x.get('accepted') and x['role']==role]
    flows = {}
    for row in rows:
        flows.setdefault(row.get('flow_run_id',row['run_id']),[]).append(row)
    print('SOURCES',role,len(flows),len(rows),{flow:sorted(x.get('tracer_id','?') for x in value) for flow,value in flows.items()})
    for row in rows:
        for name,binding in row.get('files',{}).items():
            path=R/row['path']/name
            if not path.is_file():
                raise FileNotFoundError(path)
            if isinstance(binding,dict) and 'bytes' in binding and path.stat().st_size != binding['bytes']:
                raise ValueError('Copied source size differs: '+name)
print('NO_SOURCE_HASHING_OR_ARRAY_PAYLOAD_READS')
for rel in ['model/STAGES2_3_STATE.json','model/qualification/STAGE3_TRAINING_GUARDS.json','model/qualification/THIN_SCENE_POLICY.json','model/orchestration/JOBS.json']:
    p=R/rel
    print('FILE',rel,p.read_text()[:12000] if p.is_file() else 'MISSING')
