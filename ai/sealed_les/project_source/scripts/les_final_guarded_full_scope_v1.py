"""Honest final entry/metadata routing; original guardedv3 execution and math.

Only metadata changes: actual entry name and inclusion of the four already
verified replica roles in the native diagnostic. No producer/model is replaced.
"""
import argparse,ast,contextlib,hashlib,importlib.util,inspect,json,sys,threading
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
ROUTER_PATH=Path(__file__).resolve()
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'src'),str(ROOT.parent/'control')]
import les_final_user_v2 as core
import les_final_guarded_user_v3 as original
import les_final_runtime_v3 as runtime
import les_real as real
from plume_wind import final_byte_guard_user_v2 as byte
GUARD_SHA='31cd466f54dfc13d3cdbe2c5a0c2bc4ca7afb93162ef78ea5ddbfa7a1d3e9ef2'
REAL_SHA='f73cffc149d405bd96ff86418ea40784b96837aaf23dcbefe02c7dcd707ebb87'
ADAPTER_SHA='6f09b67f44eddbd727312b6a9ad7eec5726d8af777beb36259ffd51667ca0aae'
READY_SHA='15ee83abef678bdb86d148fffa9fabcc5e7ca5fc4db43bc89fe75fa9fbc8f196'
_LOCK=threading.RLock();_OWNER=None;_DEPTH=0
def need(x,m):
 if not x:raise ValueError(m)
def record(p):
 p=Path(p)
 with p.open('rb')as f:h=hashlib.file_digest(f,'sha256').hexdigest()
 return{'sha256':h,'bytes':p.stat().st_size}
def checked_source(p,sha):
 need(record(p)['sha256']==sha,'Original qualified source changed: '+str(p));return Path(p)
def reference():return{'path':ROUTER_PATH.relative_to(ROOT).as_posix(),**record(ROUTER_PATH)}
def _adapter():
 p=checked_source(ROOT/'verification/final_postmask_metadata_adapter_v2.py',ADAPTER_SHA)
 name='_final_postmask_metadata_adapter_v2'
 if name not in sys.modules:
  spec=importlib.util.spec_from_file_location(name,p);module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module)
 need(Path(sys.modules[name].__file__).resolve()==p.resolve(),'Actual Root metadata adapter identity changed');return sys.modules[name]
def _native_roles(method):
 return sorted(role for role in set(method.get('roles',()))if role in('general','target')or role.startswith('replica_'))
def _required_native_roles(selected):
 return {'general','target'}<={role for method in selected for role in method['roles']}
def _shape(node):return ast.dump(node,include_attributes=False)
class _Roles(ast.NodeTransformer):
 def __init__(self):self.selected=0;self.coverage=0
 def visit_Assign(self,node):
  if len(node.targets)==1 and isinstance(node.targets[0],ast.Name)and node.targets[0].id=='roles'and _shape(node.value)==_shape(ast.parse("sorted(set(method.get('roles', ())) & {'general', 'target'})",mode='eval').body):
   self.selected+=1;node.value=ast.parse('_native_roles(method)',mode='eval').body
  return self.generic_visit(node)
 def visit_Compare(self,node):
  if _shape(node)==_shape(ast.parse("{role for method in selected for role in method['roles']} == {'general', 'target'}",mode='eval').body):
   self.coverage+=1;return ast.copy_location(ast.parse('_required_native_roles(selected)',mode='eval').body,node)
  return self.generic_visit(node)
class _Entry(ast.NodeTransformer):
 def __init__(self):self.count=0
 def visit_Call(self,node):
  if _shape(node)==_shape(ast.parse('str(Path(__file__))',mode='eval').body):
   self.count+=1;return ast.copy_location(ast.parse('str(ROUTER_PATH)',mode='eval').body,node)
  return self.generic_visit(node)
def _clone(function,transformer):
 tree=transformer.visit(ast.parse(inspect.getsource(function)));ast.fix_missing_locations(tree)
 # Original helper/module objects and globals are delegated unchanged; filename
 # and public function module truthfully identify this new metadata router.
 namespace=dict(function.__globals__);namespace.update(ROUTER_PATH=ROUTER_PATH,_native_roles=_native_roles,_required_native_roles=_required_native_roles)
 exec(compile(tree,str(ROUTER_PATH),'exec'),namespace);value=namespace[function.__name__];value.__module__=__name__;return value
def _implementations():
 checked_source(Path(original.__file__),GUARD_SHA);checked_source(Path(real.__file__),REAL_SHA)
 r=_Roles();native=_clone(real.real_spec,r);need((r.selected,r.coverage)==(1,1),'Only the two declared native-role metadata expressions may change')
 e=_Entry();execute=_clone(original._execute_original,e);need(e.count==1,'Only the declared truthful entry assertion may change');return native,execute
_NATIVE_IMPL,_EXECUTE_IMPL=_implementations()
def _native_spec(methods,plan_ref,project=ROOT):
 spec=_NATIVE_IMPL(methods,plan_ref,project);ready=Path(project).parent/'control/SELECTED_COMMON_RUNTIME_GRAPH_READY_BINDING_v1.json';checked_source(ready,READY_SHA);binding=json.loads(ready.read_text())
 expected={v['key']for v in binding['selected_methods']};actual={v['key']for v in spec['methods']}
 need(len(spec['methods'])==6 and actual==expected,'Native diagnostic must preserve all six actual fixed learned methods')
 need(len(spec.get('baseline_suboperations',[]))==3,'Native diagnostic must retain all three original cached baseline branches')
 need(all(v['roles']==_native_roles(v)for v in spec['methods']),'Native role names may not be relabelled')
 spec['holds'][reference()['path']]=record(ROUTER_PATH)
 return spec
@contextlib.contextmanager
def metadata_context():
 global _OWNER,_DEPTH
 owner=threading.get_ident()
 with _LOCK:
  need(_OWNER in(None,owner),'Another thread owns final metadata routing')
  if _DEPTH:
   _DEPTH+=1
   try:yield
   finally:_DEPTH-=1
   return
  with runtime.metadata_routing():
   with _adapter().completed_postmask_metadata(core):
    old_native,old_bind=real.real_spec,byte.bind_nodes
    need(old_native is not _native_spec,'Native routing cannot be nested through another alias')
    def bind(nodes,policy_ref,project):
     policy=byte.read(byte.checked(policy_ref,project));need(policy.get('metadata_router')==reference(),'Actual new entry/router source must be explicitly bound before sealing')
     old_bind(nodes,policy_ref,project)
     for node in nodes:
      if node['kind']in('pipeline_emission','real_pipeline'):
       need(node['argv'][3]==str(Path(project)/'scripts/les_final_guarded_user_v3.py'),'Original guardedv3 route changed');node['argv'][3]=str(ROUTER_PATH)
    _OWNER=owner;_DEPTH=1;real.real_spec=_native_spec;byte.bind_nodes=bind
    try:
     yield
     need(real.real_spec is _native_spec and byte.bind_nodes is bind,'Final metadata aliases changed')
    finally:real.real_spec=old_native;byte.bind_nodes=old_bind;_OWNER=None;_DEPTH=0
def prepare(request,project=ROOT):
 with metadata_context():return core.prepare(request,project)
def validate_plan(plan,project=ROOT):
 with metadata_context():return core.validate_plan(plan,project)
def seal_plan(path,project=ROOT):
 with metadata_context():return core.seal_plan(path,project)
def verify_completion(path,project=ROOT):
 with metadata_context():return core.verify_completion(path,project)
def _capsule_barrier():
 seal=byte.read(ROOT/'outputs/les/selection_seal.json');plan=byte.read(byte.checked(seal['plan'],ROOT));policy=byte.read(byte.checked(plan['byte_execution']['policy'],ROOT));value=policy['dispatch_factory'];path=ROOT.parent/value['path'];need(path==ROOT.parent/'control/final_guarded_dispatch_factory_v1.py'and record(path)=={k:value[k]for k in('sha256','bytes')},'Exact sealed operational capsule barrier source required')
 name='_final_guarded_dispatch_factory_v1'
 if name not in sys.modules:
  spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module)
 need(Path(sys.modules[name].__file__).resolve()==path.resolve(),'Unexpected capsule barrier module');return sys.modules[name].guard_current_job_capsule_barrier()
def execute(operation_id):
 with metadata_context():_capsule_barrier();return _EXECUTE_IMPL(operation_id)
def probe_real_spec(methods,plan_ref,project=ROOT):
 """Original metadata/known-source evidence only: no START/model/array load."""
 with metadata_context():
  value=real.real_spec(methods,plan_ref,project)
 return{'schema':'plume_wind_nine_native_role_metadata_probe_v1','status':'six_actual_learned_roles_and_three_cached_baselines_described','methods':[{'key':m['key'],'roles':m['roles'],'method_binding_sha256':m['method_binding_sha256']}for m in value['methods']],'baseline_branches':value['baseline_suboperations'],'input_binding':value['input_binding'],'source':reference(),'no_model_construction_or_forward_or_START':True,'real_spec':value}
def main(argv=None):
 ap=argparse.ArgumentParser(description=__doc__);group=ap.add_mutually_exclusive_group(required=True);group.add_argument('--operation-id');group.add_argument('--prepare');group.add_argument('--seal');group.add_argument('--verify-completion');ap.add_argument('--output');a=ap.parse_args(argv)
 if a.operation_id:value=execute(a.operation_id)
 elif a.prepare:need(a.output,'Fresh output required');value=prepare(core.runtime.read_json(a.prepare));core.grid.new_json(Path(a.output),value)
 elif a.seal:value=seal_plan(a.seal)
 else:value=verify_completion(a.verify_completion)
 print(json.dumps({'status':value.get('status'),'operations':len(value.get('operations',value.get('allowed_final_operations',{})))}),flush=True)
if __name__=='__main__':main()
