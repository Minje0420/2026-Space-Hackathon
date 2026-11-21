"""Runtime routing alias; original b021 selection/seal/scoring stays unchanged."""
from les_final_user_v2 import *
import les_final_user_v2 as original
from les_final_runtime_v3 import metadata_routing as runtime_routing

def prepare(request,project=ROOT):
 with runtime_routing():return original.prepare(request,project)
def validate_plan(plan,project=ROOT):
 with runtime_routing():return original.validate_plan(plan,project)
def seal_plan(path,project=ROOT):
 with runtime_routing():return original.seal_plan(path,project)
def verify_completed_operation(node,project=ROOT):
 with runtime_routing():return original.verify_completed_operation(node,project)
def verify_completion(path,project=ROOT):
 with runtime_routing():return original.verify_completion(path,project)

def main(argv=None):
 import argparse,json
 ap=argparse.ArgumentParser(description=__doc__);group=ap.add_mutually_exclusive_group(required=True)
 group.add_argument('--prepare');group.add_argument('--seal');group.add_argument('--verify-completion');ap.add_argument('--output')
 a=ap.parse_args(argv)
 if a.prepare:
  need(a.output,'A fresh prepared output is required');value=prepare(runtime.read_json(a.prepare));grid.new_json(Path(a.output),value)
 elif a.seal:value=seal_plan(a.seal)
 else:value=verify_completion(a.verify_completion)
 print(json.dumps({'status':value.get('status'),'protected_predictions_executed':False,'operations':len(value.get('operations',value.get('allowed_final_operations',{})))}),flush=True)
if __name__=='__main__':main()
