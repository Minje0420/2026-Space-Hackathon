"""No-CUDA synthetic check of physical GPU ledger routing."""
import importlib.util,json,os,sys
from pathlib import Path
from unittest.mock import patch
root=Path(sys.argv[1]).resolve();path=root/'interval/scripts/gpu_interval.py'
spec=importlib.util.spec_from_file_location('routing_fixture_module',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
fixture=root/'model/qualification/UUID_ROUTING_FIXTURE';fixture.mkdir(parents=True,exist_ok=True)
records=[]
with patch.dict(os.environ,{},clear=True),patch('subprocess.check_output',return_value='GPU-physical-card1\n')as tool:
 module.job_event(fixture,'start','synthetic_unmasked',stage='eval',device='cuda:1')
 assert '--id=1'in tool.call_args.args[0]
 records.append({'case':'unmasked cuda:1','nvidia_id':'1','passed':True})
with patch.dict(os.environ,{'CUDA_VISIBLE_DEVICES':'1'},clear=True),patch('subprocess.check_output',return_value='GPU-physical-card1\n')as tool:
 module.job_event(fixture,'start','synthetic_masked',stage='eval',device='cuda:0')
 assert '--id=1'in tool.call_args.args[0]
 records.append({'case':'masked physical1 logicalcuda:0','nvidia_id':'1','passed':True})
rows=[json.loads(x)for x in(fixture/'control/gpu_jobs.jsonl').read_text().splitlines()]
assert all(x['device']=='GPU-physical-card1'for x in rows)
output={'passed':True,'cases':records,'real_GPU_touched':False,'main_project_ledger_touched':False,'scope':'Synthetic subprocess mock; fixture ledger outside actualcontrol'}
(root/'model/FAKE_GPU_LEDGER_ROUTING.json').write_text(json.dumps(output,indent=2)+'\n')
print(json.dumps(output))
