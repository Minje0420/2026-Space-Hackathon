"""Frozen detector -> common gate -> denoise -> observed velocity -> emission.

All accuracy uses unchanged V3 scoring. CAL_RB alone fits scalars; full VAL_RB
selects combinations elsewhere. Protected inference requires the final journal
and one exact presealed method. Oracle gates remain ineligible diagnostics.
"""
from __future__ import annotations
import argparse,copy,csv,hashlib,json,math,os,sys,threading,types,weakref
from pathlib import Path
from types import SimpleNamespace
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
import les_runtime as runtime
import les_velocity as velocity
import les_grid as grid
from plume_wind import nets,v3 as physics,localflux
from plume_wind.data import load_config
from plume_wind.detector import inside,record
from plume_wind.gating import plume_mass_loss
from plume_wind.input_pipeline import PlumeInputPipeline
from plume_wind.pipeline_estimation import estimate_case
from v3_velocity import digest_json,file_lock,safe_tag

FAMILY='les_pipeline_emission'
SPEC_SCHEMA='plume_wind_les_pipeline_spec_v1'
PROFILE_SCHEMA='plume_wind_les_pipeline_profile_v1'
BANK_SCHEMA='plume_wind_les_pipeline_calibration_v1'
METHOD_SCHEMA='plume_wind_les_pipeline_method_v1'
CONFIDENCE_POLICY='gated_background_v2'
ALPHA_CAL_FILES=('data/les/les_cal_rb_seq.npz','data/les/les_cal_rb_seq.meta.jsonl','data/les/generation/les_cal_rb.json')
CORE_SOURCES=('scripts/les_pipeline.py','scripts/les_runtime.py','scripts/les_velocity.py','scripts/les_grid.py',
 'scripts/v3_velocity.py','scripts/verify_les_inputs.py','scripts/verify_v3_inputs.py',
 'src/plume_wind/pipeline_estimation.py','src/plume_wind/input_pipeline.py','src/plume_wind/detector.py',
 'src/plume_wind/gating.py','src/plume_wind/nets.py','src/plume_wind/v3.py','src/plume_wind/geometry.py',
 'src/plume_wind/confidence.py','src/plume_wind/localflux.py','src/plume_wind/data.py',
 'src/plume_wind/v2.py','src/plume_wind/synth.py','src/plume_wind/pipeline.py',
 'src/plume_wind/raft_model.py','configs/v2.json')

# Process-local attestations only: these are never persisted in a profile or
# accepted as a capsule. Weak keys do not retain a completed model/session.
class _StateTicket:pass
_ISSUED_STATES=weakref.WeakKeyDictionary()

def _job_identity():
 return (os.getpid(),os.environ.get('PLUME_WIND_LES_JOB_ID'),os.environ.get('CUDA_VISIBLE_DEVICES'),os.environ.get('CUDA_DEVICE_ORDER'))

def _object_identity(value,seen=None):
 """Identity plus actual mutable inference configuration, including closures."""
 seen=set() if seen is None else seen
 if value is None or isinstance(value,(str,bool,int,float)):return value
 if isinstance(value,Path):return ('path',str(value.resolve()))
 if isinstance(value,np.ndarray):return ('array',id(value),value.shape,str(value.dtype),hashlib.sha256(value.tobytes()).hexdigest())
 if isinstance(value,__import__('torch').Tensor):
  raw=value.detach().contiguous().reshape(-1).view(__import__('torch').uint8).cpu().numpy().tobytes()
  return ('tensor',id(value),str(value.dtype),str(value.device),tuple(value.shape),hashlib.sha256(raw).hexdigest())
 if id(value) in seen:return ('reference',id(value))
 seen.add(id(value))
 if isinstance(value,dict):return ('dict',id(value),tuple((str(k),_object_identity(v,seen)) for k,v in sorted(value.items(),key=lambda p:str(p[0]))))
 if isinstance(value,(list,tuple)):return (type(value).__name__,id(value),tuple(_object_identity(v,seen) for v in value))
 if isinstance(value,SimpleNamespace):return ('namespace',id(value),_object_identity(vars(value),seen))
 if isinstance(value,types.FunctionType):
  return ('function',id(value),id(value.__code__),_object_identity(value.__defaults__,seen),_object_identity(value.__kwdefaults__,seen),
   tuple(_object_identity(c.cell_contents,seen) for c in value.__closure__ or ()))
 if isinstance(value,types.MethodType):return ('method',id(value.__func__),id(value.__func__.__code__),id(value.__self__))
 return ('object',id(value),type(value).__module__,type(value).__qualname__)

def _module_configuration(module):
 # Public module values are configuration, not the nn.Module private registries.
 # The only allowed public scratch here is this exact installed RAFT CorrBlock
 # correlation pyramid: it is rebuilt for every pair and contains no weights.
 values={}
 for name,value in vars(module).items():
  if name.startswith('_') or name=='training':continue
  if name=='corr_pyramid' and type(module).__module__=='torchvision.models.optical_flow.raft' and type(module).__qualname__=='CorrBlock':continue
  values[name]=_object_identity(value)
 hooks=tuple((name,_object_identity(getattr(module,name))) for name in ('_forward_hooks','_forward_pre_hooks'))
 return (tuple(sorted(values.items())),hooks)

def _model_identity(model):
 """Hash loaded bytes as well as tensor IDs: .data writes bypass _version."""
 result=[]
 for name,module in model.named_modules():
  need(not module.training,'Reusable inference models must remain in eval mode')
  result.append(('module',name,id(module),type(module).__module__,type(module).__qualname__,
   _object_identity(module.forward),_module_configuration(module)))
 for kind,values in (('parameter',model.named_parameters()),('buffer',model.named_buffers())):
  for name,tensor in values:
   raw=tensor.detach().contiguous().reshape(-1).view(__import__('torch').uint8).cpu().numpy().tobytes()
   result.append((kind,name,id(tensor),str(tensor.dtype),str(tensor.device),tuple(tensor.shape),
    bool(tensor.requires_grad),tensor._version,hashlib.sha256(raw).hexdigest()))
 return tuple(result)

def _state_identity(state):
 pipeline=state['pipeline']
 pipeline_identity=(id(pipeline),_object_identity(pipeline.observe),_object_identity(pipeline.verify),
  tuple((name,_object_identity(getattr(pipeline,name,None))) for name in
   ('project','mode','device','profile','profile_sha256','parameters','seal','held')),
  id(getattr(pipeline,'model',None)),getattr(pipeline,'checkpoint',{}).get('context') if getattr(pipeline,'checkpoint',None) else None)
 return (id(state['profile']),state['profile_sha256'],digest_json(state['profile']),
  _object_identity(state['providers']),_object_identity(state['emission_config']),
  _object_identity(state['held']),str(state['spec_path']),str(state['project']),pipeline_identity,
  tuple((id(model),_model_identity(model)) for model in state['_reuse_models']))

def _issue_state(state,models,*,reusable=True):
 ticket=_StateTicket();state['_reuse_ticket']=ticket
 state['_reuse_models']=tuple(dict.fromkeys(model for model in models if model is not None))
 # Store only IDs/hashes, never strong model/state references, in the registry.
 _ISSUED_STATES[ticket]={'state_id':id(state),'job':_job_identity(),'reusable':reusable,'lock':threading.Lock(),
  'identity':_state_identity(state)}
 return state

def _check_reusable_state(state,args):
 need(isinstance(state,dict),'A reusable state must be issued by strict construct')
 ticket=state.get('_reuse_ticket');issued=_ISSUED_STATES.get(ticket) if isinstance(ticket,_StateTicket) else None
 need(issued is not None and issued['state_id']==id(state),'Copied, foreign or unissued inference state')
 need(issued['reusable'] and issued['job']==_job_identity(),'State belongs to another process/job/card or an alpha-fit session')
 need(not args.final and not getattr(args,'operation_id',None) and not runtime.protected(args.split),'Reusable state is only for nonprotected evaluation')
 need(Path(args.spec).resolve()==state['spec_path'] and Path(state['project']).resolve()==ROOT.resolve()
  and state['providers']['device']==args.device,'Reusable state has a different specification/project/device')
 need(state['profile_sha256']==digest_json(state['profile']),'Reusable profile was modified')
 runtime.assert_held(state['held']);state['pipeline'].verify()
 need(_state_identity(state)==issued['identity'],'Loaded pipeline/provider/configuration/weight identity changed')

def _enter_reusable_state(state,args):
 ticket=state.get('_reuse_ticket') if isinstance(state,dict) else None
 issued=_ISSUED_STATES.get(ticket) if isinstance(ticket,_StateTicket) else None
 need(issued is not None and issued['state_id']==id(state),'Copied, foreign or unissued inference state')
 need(issued['lock'].acquire(blocking=False),'State is already active or belongs to a failed attempt; construct a fresh state')
 # Any exception poisons this session. No implicit state retry after a partial
 # prediction/failed hold; a new job must perform strict construction again.
 _check_reusable_state(state,args)

def _release_reusable_state(state):
 _ISSUED_STATES[state['_reuse_ticket']]['lock'].release()

def need(condition,message):
 if not condition:raise ValueError(message)

def relative(path,project=ROOT):return Path(path).resolve().relative_to(Path(project).resolve()).as_posix()

def reference(path,project=ROOT):return {'path':relative(path,project),**record(path)}

def checked_ref(value,project=ROOT):
 path=inside(project,value['path']);need(record(path)=={k:value[k] for k in ('sha256','bytes')},'Bound pipeline artifact changed')
 return path

def new_json(path,value):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
 with path.open('x') as stream:json.dump(value,stream,sort_keys=True,indent=1,allow_nan=False);stream.write('\n');stream.flush();os.fsync(stream.fileno())

def auxiliary(path,task,pipeline,device,held,project):
 path=inside(project,path);completion=runtime.read_json(path.parent/'completion.json')
 if completion.get('schema')=='plume_wind_les_pipeline_aux_completion_v1':
  from plume_wind.pipeline_nets import load_pipeline_aux
  model,checkpoint,info=load_pipeline_aux(path,device=device,project=project)
  need(checkpoint.get('pipeline_profile_sha256')==pipeline.profile_sha256,'Downstream model was trained on a different frozen detector/gate branch')
 else:
  model,checkpoint,info=runtime.load_any_aux(path,device)
  need(pipeline.mode=='bypass','Legacy helpers may appear only in the explicit detector/gate bypass baseline')
 need(checkpoint.get('task')==task and checkpoint.get('_protocol_verified') is True,'Wrong or incomplete downstream task')
 need(bool(info.get('diagnostic_only',False))==bool(pipeline.profile['diagnostic_only']),'Oracle-trained models cannot enter an ordinary pipeline')
 velocity._hold_model(path,held)
 for name,expected in info.get('held_files',{}).items():held[str(inside(project,name))]=expected
 held[str(path)]=record(path)
 return model,{**info,'path':relative(path,project),'sha256':record(path)['sha256'],
  'completion_sha256':record(path.parent/'completion.json')['sha256']}

def confidence_option(flow,mode,*,for_fit=False):
 value=flow.get('confidence')
 if value is None:return None
 need(isinstance(value,dict) and set(value)<= {'policy','alpha_receipt'} and value.get('policy')==CONFIDENCE_POLICY,'Unknown explicit confidence policy')
 need(flow['method'] in ('raft','lk'),'Confidence adaptation requires actual pixel flow; no directVEL or stripe-only no-op candidates')
 need(mode in ('gated','ungated','oracle'),'Confidence adaptation belongs to matched detected-area branches, not the fixed bypass baseline')
 need(bool(flow.get('denoiser')) or not value.get('alpha_receipt'),'RAW confidence cannot hide a DN attenuation receipt')
 if flow.get('denoiser') and not for_fit:need(value.get('alpha_receipt'),'DN confidence needs a preexisting full-CAL fitted alpha receipt')
 if for_fit:need(flow.get('denoiser') and not value.get('alpha_receipt'),'Fit a new DN alpha with a fresh pending specification')
 return value

def load_confidence(value,pipeline,flow_record,held,project):
 from plume_wind import gated_confidence as confidence
 mode='denoised' if flow_record else 'rawG' if pipeline.profile['gate_enabled'] else 'raw'
 info={'policy':CONFIDENCE_POLICY,'mode':mode,'config':dict(confidence.CONFIG),'gate_enabled':pipeline.profile['gate_enabled']}
 receipt=None
 if mode=='denoised':
  from verify_les_inputs import verify_inputs
  verified=verify_inputs(project,required_splits=('les_cal_rb',),register=False)
  path=inside(project,value['alpha_receipt']);receipt=runtime.read_json(path)
  confidence.validate_alpha(receipt,verified['split_fingerprints']['les_cal_rb'],gate_enabled=pipeline.profile['gate_enabled'])
  bound=receipt.get('binding',{})
  need(bound.get('protocol_uid')==verified['protocol_uid'] and bound.get('split')=='les_cal_rb'
   and bound.get('gate_profile_sha256')==pipeline.profile_sha256,'Confidence coefficient belongs to another detector/G/CAL protocol')
  need(bound.get('flow_denoiser_sha256')==flow_record['sha256']
   and bound.get('flow_denoiser_completion_sha256')==flow_record['completion_sha256'],'Confidence attenuation belongs to another completed DN')
  need(receipt['evidence']['model']['sha256']==flow_record['sha256']
   and receipt['evidence']['gate']['sha256']==pipeline.profile_sha256,'Alpha model/G evidence differs from inference')
  expected={name:verified['fixed_files'][name] for name in ALPHA_CAL_FILES}
  need(receipt['evidence']['calibration_inputs']==expected,'Alpha used different actual CAL input bytes')
  dependencies=receipt.get('dependency_files',{})
  need(dependencies and all(record(inside(project,name))==expected for name,expected in dependencies.items()),'Alpha fitting dependencies changed or are missing')
  held.update({str(inside(project,name)):expected for name,expected in dependencies.items()})
  held[str(path)]=record(path)
  info.update(alpha_receipt=reference(path,project),alpha=receipt['alpha'],calibration_fingerprint=receipt['calibration_fingerprint'],
   ratios_used=receipt['ratios_used'],frames_total=receipt['frames_total'],DN_sha256=flow_record['sha256'],G_profile_sha256=pipeline.profile_sha256)
 return info,receipt

def construct(spec_path,device='cpu',project=ROOT,*,for_confidence_fit=False):
 project=Path(project).resolve();spec_path=Path(spec_path).resolve()
 need(spec_path.is_relative_to(project),'Pipeline specification must be returned inside the project')
 spec=runtime.read_json(spec_path)
 need(spec.get('schema')==SPEC_SCHEMA,'Unknown input-pipeline specification')
 safe_tag(spec['tag']);mode=spec['mode']
 pipeline=PlumeInputPipeline(mode=mode,project=project,
  detector_seal=None if not spec.get('detector_seal') else inside(project,spec['detector_seal']),device=device)
 held={str(spec_path):record(spec_path),**pipeline.held};cfg=load_config(project/'configs/v2.json')
 flow=spec['flow'];method=flow['method']
 confidence_value=confidence_option(flow,mode,for_fit=for_confidence_fit)
 if for_confidence_fit:need(confidence_value is not None,'Alpha fitting requires an explicit confidence hypothesis')
 need(method in ('raft','lk','velnet','none'),'Use an explicit supported observed-flow provider')
 need(flow.get('bin','none')=='none','This pipeline retains native observation geometry')
 model_records={};vel_model=None;bundle=None
 args=SimpleNamespace(method=method,checkpoint=None if not flow.get('checkpoint') else str(inside(project,flow['checkpoint'])),
  device=device,flow_filter='none',raft_resize=flow.get('raft_resize','checkpoint'),hybrid_mode='agree',
  velocity_aggregate='original',bin='none')
 need(args.raft_resize in ('checkpoint','min128'),'Unknown frozen RAFT input-resize policy')
 if method in ('raft','lk'):
  bundle=velocity.load_bundle(args,cfg);held.update(bundle['held']);model_records['flow']=bundle['checkpoint']
 elif method=='velnet':
  vel_model,model_records['flow']=auxiliary(flow['checkpoint'],'vel',pipeline,device,held,project)
 need(method!='none' or not flow.get('checkpoint'),'A stripe-only method must not hide a flow network')
 flow_dn=None
 if flow.get('denoiser'):
  flow_dn,model_records['flow_denoiser']=auxiliary(flow['denoiser'],'denoise',pipeline,device,held,project)
 confidence_info=confidence_receipt=None
 if confidence_value is not None and not for_confidence_fit:
  confidence_info,confidence_receipt=load_confidence(confidence_value,pipeline,model_records.get('flow_denoiser'),held,project)
 mass={'none':None}
 for name,path in spec.get('mass_denoisers',{}).items():
  safe_tag(name);need(name!='none','The raw mass-input name is reserved')
  mass[name],model_records['mass:'+name]=auxiliary(path,'denoise',pipeline,device,held,project)
 regressors={}
 for name,path in spec.get('regressors',{}).items():
  safe_tag(name);regressors[name],model_records['regress:'+name]=auxiliary(path,'regress',pipeline,device,held,project)
 speed_policy=flow.get('speed_policy','none')
 speed_rule,prior_held=velocity.speed_policy_binding(speed_policy,project=project)
 held.update(prior_held)
 def infer(frames,times,gsd):
  if method=='none':return {},None
  if method=='velnet':
   values,fields=velocity.infer_global_case(frames,times,gsd,vel_model,device,velocity.variant_rules('original'))
  else:
   values,fields=velocity.infer_flow_case(frames,times,gsd,bundle['flow_fn'])
  return velocity.apply_speed_policy(values,gsd,speed_policy),fields
 sources={name:record(project/name) for name in CORE_SOURCES}
 if confidence_value is not None:
  sources['src/plume_wind/gated_confidence.py']=record(project/'src/plume_wind/gated_confidence.py')
 if any(info and info.get('training_domain')=='les_pipeline_training' for info in model_records.values()):
  sources['src/plume_wind/pipeline_nets.py']=record(project/'src/plume_wind/pipeline_nets.py')
 need(sources['src/plume_wind/v3.py']['sha256']=='e0531642ad62547b222aef4bea621ebddc139d3913e0de4061363553b1d44382','Original scoring/physics changed')
 held.update({str(project/name):value for name,value in sources.items()})
 from verify_les_inputs import PROTOCOL_UID
 profile={'schema':PROFILE_SCHEMA,'protocol_uid':PROTOCOL_UID,'addendum_sha256':runtime.ADDENDUM_SHA256,
  'tag':spec['tag'],'spec':reference(spec_path,project),'specification':spec,'input_pipeline':pipeline.profile,
  'input_pipeline_profile_sha256':pipeline.profile_sha256,'models':model_records,'source_files':sources,
  'speed_policy':speed_rule,'diagnostic_only':mode=='oracle','noise_scale':1.,
  'dependency_files':{relative(path,project):value for path,value in held.items()},
  'calibration_domain':'les_cal_rb','final_emission_area':'common detected gate support, after denoising/velocity',
  'gate_ablation':'same detector/presence/final area; early gate only differs','sectional':spec.get('sectional',True)}
 if confidence_info is not None:profile['confidence']=confidence_info
 profile_sha=digest_json(profile)
 provider={'velocity':infer,'flow_denoiser':flow_dn,'mass_denoisers':mass,'regressors':regressors,
  'device':device,'sectional':spec.get('sectional',True)}
 if confidence_info is not None:
  from plume_wind import gated_confidence as confidence
  def infer_context(original_raw,frames,gate,times,gsd):
   # Capture actual fwd/bwd once. Discard legacy aggregation, never repeat NN calls.
   _,fields=velocity.infer_flow_case(frames,times,gsd,bundle['flow_fn'])
   context=confidence.signal_context(original_raw,fields['frames'],gate,mode=confidence_info['mode'],
    gate_enabled=pipeline.profile['gate_enabled'],alpha_receipt=confidence_receipt,
    calibration_fingerprint=None if confidence_receipt is None else confidence_receipt['calibration_fingerprint'])
   values=confidence.velocity_variants(context,fields,times,gsd)
   return velocity.apply_speed_policy(values,gsd,speed_policy),fields,context
  provider['velocity_context']=infer_context
 state={'profile':profile,'profile_sha256':profile_sha,'pipeline':pipeline,'providers':provider,'held':held,
  'emission_config':cfg['emission'],'spec_path':spec_path,'project':project}
 return _issue_state(state,[pipeline.model,vel_model,None if bundle is None else bundle['model'],flow_dn,
  *mass.values(),*regressors.values()],reusable=not for_confidence_fit)

def register_profile(state):
 project=state['project'];path=project/'outputs/les/pipeline/profiles'/(state['profile']['tag']+'.json')
 value={'schema':'plume_wind_les_registered_pipeline_v1','profile_sha256':state['profile_sha256'],'profile':state['profile']}
 with file_lock(str(path)+'.lock'):
  if path.exists():need(runtime.read_json(path)==value,'A registered pipeline tag cannot change')
  else:new_json(path,value)
 return reference(path,project)

def method_keys(profile):
 tag=profile['tag'];spec=profile['specification'];mass=['none',*spec.get('mass_denoisers',{})];keys=[]
 area='thresh' if spec.get('mode')=='bypass' else 'detected'
 rg_area='-' if spec.get('mode')=='bypass' else 'detected'
 if spec['flow']['method']!='none':
  for variant in velocity.variant_rules('original'):
   for name in mass:
    keys += [f'{tag}|{variant}|{name}|{area}|fb{fb}|{est}' for fb in (0,1) for est in physics.ESTIMATORS]
    keys += [f'{tag}|{variant}|{name}|{rg_area}|fb0|learned:{rg}' for rg in spec.get('regressors',{})]
 if spec.get('sectional',True):
  has_fields=spec['flow']['method'] in ('raft','lk')
  for level in tuple(physics.LEVELS) if has_fields else ('shape',):
   for name in mass:
    keys += [f'{tag}|sec|{level}|{name}|{area}|-|{est}' for est in localflux.LOCAL_ESTIMATORS if has_fields or est.startswith('stripe')]
 need(keys and len(keys)==len(set(keys)),'An inference profile needs distinct actual methods')
 return keys

def method_signature(key,profile_sha,diagnostic=False):
 return {'schema':METHOD_SCHEMA,'family':FAMILY,'key':grid.raw_key(key),
  'pipeline_profile_sha256':profile_sha,'diagnostic_only':bool(diagnostic),
  'physics_sha256':'e0531642ad62547b222aef4bea621ebddc139d3913e0de4061363553b1d44382'}

def bank_path(profile_sha,project=ROOT):return Path(project)/'outputs/les/pipeline/calibration'/(profile_sha+'.json')

def load_bank(profile_sha,project=ROOT):
 path=bank_path(profile_sha,project)
 if not path.exists():return None
 value=runtime.read_json(path)
 need(value.get('schema')==BANK_SCHEMA and value.get('pipeline_profile_sha256')==profile_sha
  and value.get('fit_split')=='les_cal_rb' and value.get('samples')==300,'Invalid real-background-only scalar bank')
 from verify_les_inputs import verify_inputs
 verified=verify_inputs(project,required_splits=('les_cal_rb',),register=False)
 need(value.get('binding',{}).get('split_fingerprint')==verified['split_fingerprints']['les_cal_rb']
  and value['binding'].get('protocol_uid')==verified['protocol_uid'],'Scalar bank changed its frozen calibration population')
 return value

def fit_bank(state,split,columns):
 need(split.name=='les_cal_rb' and len(split)==300,'Only the complete real-background calibration set may fit scalars')
 path=bank_path(state['profile_sha256'],state['project'])
 with file_lock(str(path)+'.lock'):
  bank=load_bank(state['profile_sha256'],state['project']) or {'schema':BANK_SCHEMA,
   'pipeline_profile_sha256':state['profile_sha256'],'fit_split':'les_cal_rb','samples':300,'binding':split.binding,'entries':{}}
  need(bank['binding']==split.binding,'Scalar calibration population changed')
  for key,values in columns.items():
   signature=method_signature(key,state['profile_sha256'],state['profile']['diagnostic_only'])
   factor=float(physics.calibration_factor(values,split.truth))
   entry={'key':key,'raw_method_sha256':digest_json(signature),'factor':factor,'samples':300,
    'valid_positive_predictions':int(np.count_nonzero(np.isfinite(values)&(np.asarray(values)>0)))}
   need(math.isfinite(factor) and factor>0,'Nonfinite/nonpositive scalar coefficient')
   if key in bank['entries']:need(bank['entries'][key]==entry,'A fitted pipeline coefficient cannot change')
   else:bank['entries'][key]=entry
  runtime.atomic_json(path,bank)
 return bank

def calibrated_signature(key,signature,entry):
 return {'schema':'plume_wind_les_pipeline_calibrated_method_v1','key':key,'raw_method':signature,
  'calibration_split':'les_cal_rb','calibration_entry_sha256':digest_json(entry),'factor':entry['factor'],
  'diagnostic_only':signature['diagnostic_only']}

def final_signature(key,binding,method_sha,cal_sha=None):
 return {'family':FAMILY,'key':key,'protocol_uid':binding['protocol_uid'],'input_binding':binding,
  'method_binding_sha256':method_sha,'calibration_entry_sha256':cal_sha}

def final_arguments(method,split,operation_id,output):
 return ['--spec',str(ROOT/method['spec']['path']),'--split',split,'--only',method['key'],
  '--stage','comparison','--mask-stage','final','--final','--operation-id',operation_id,'--output-dir',str(output),'--device','cuda']

def resolve_final_method(item,project=ROOT):
 method=copy.deepcopy(item)
 need(method.get('family')==FAMILY and method.get('key'),'Unknown final pipeline method')
 profile_ref=method['profile'];value=runtime.read_json(checked_ref(profile_ref,project))
 profile=value['profile'];profile_sha=digest_json(profile)
 need(value['profile_sha256']==profile_sha and method.get('pipeline_profile_sha256')==profile_sha,'Final pipeline profile changed')
 need(not profile['diagnostic_only'],'True-area/oracle training is never a final method')
 for name,expected in profile['source_files'].items():need(record(inside(project,name))==expected,'Final pipeline runtime changed')
 checked_ref(profile['spec'],project)
 for info in profile['models'].values():
  if info is None:continue
  path=inside(project,info['path']);need(record(path)['sha256']==info['sha256'],'Final downstream weights changed')
  if info.get('completion_sha256'):need(record(path.parent/'completion.json')['sha256']==info['completion_sha256'],'Final downstream completion changed')
 key=method['key'];raw=grid.raw_key(key);need(raw in method_keys(profile),'Final key is absent from its actual profile')
 signature=method_signature(raw,profile_sha)
 cal_sha=None
 if grid.corrected(key):
  bank=load_bank(profile_sha,project);need(bank is not None and raw in bank['entries'],'Final coefficient is absent')
  entry=bank['entries'][raw];need(entry['raw_method_sha256']==digest_json(signature),'Coefficient belongs to another raw method')
  signature=calibrated_signature(key,signature,entry);cal_sha=digest_json(entry)
 need(method.get('method_signature')==signature and method.get('method_binding_sha256')==digest_json(signature)
  and method.get('calibration_entry_sha256')==cal_sha,'Final method coefficient/signature changed')
 held=dict(profile.get('dependency_files',{}))
 held[profile_ref['path']]={k:profile_ref[k] for k in ('sha256','bytes')}
 for name,expected in held.items():need(record(inside(project,name))==expected,'A final pipeline dependency changed')
 if grid.corrected(key):held[relative(bank_path(profile_sha,project),project)]=record(bank_path(profile_sha,project))
 method.update(spec=profile['spec'],held_files=held,preflight_no_prediction=True,velocity=None,
  execution_backend='gpu_evaluation' if (profile['input_pipeline']['detection_enabled'] or profile['models'] or profile['specification']['flow']['method']=='raft') else 'cpu',
  stage=method.get('stage','C'),detector_enabled=profile['input_pipeline']['detection_enabled'],
  gate_enabled=profile['input_pipeline']['gate_enabled'])
 return method

def execute(args,preconstructed_state=None):
 need(args.split in runtime.COUNTS,'Use an existing complete registered population')
 runtime.require_split_policy(args.split,final=args.final,fit=args.fit)
 if args.fit:need(args.split=='les_cal_rb','Pipeline calibration uses real backgrounds only')
 if args.device=='cuda':need(bool(os.environ.get('PLUME_WIND_LES_JOB_ID')),'CUDA work requires the shared single-card LES job controller')
 split=(runtime.EmptySplit if args.split in runtime.EMPTY_SPLITS else runtime.FrozenSplit)(args.split)
 if preconstructed_state is None:state=construct(args.spec,args.device)
 else:
  _enter_reusable_state(preconstructed_state,args);state=preconstructed_state
 profile=state['profile'];profile_sha=state['profile_sha256']
 need(not profile['diagnostic_only'] or (not runtime.protected(args.split) and args.split not in runtime.EMPTY_SPLITS),'Oracle mode is a positive TRAIN/CAL/VAL diagnostic only')
 profile_ref=register_profile(state);keys=method_keys(profile);bank=load_bank(profile_sha)
 if args.only:need(grid.raw_key(args.only) in keys,'Exact selected method is absent from this pipeline')
 if args.final:need(args.only and not profile['diagnostic_only'] and not args.fit,'Final operation needs one exact ordinary method')
 out=Path(args.output_dir).resolve();need(out.is_relative_to(ROOT/'outputs/les/results'),'Keep all pipeline waves inside outputs/les/results')
 need(not out.exists(),'Preserve existing wave attempts; never overwrite evaluation results');out.mkdir(parents=True)
 selected=keys if args.only is None else [grid.raw_key(args.only)]
 columns={key:np.full(len(split),np.nan,dtype=np.float64) for key in selected}
 marker=None;operation=None
 if args.final:
  raw=grid.raw_key(args.only);signature=method_signature(raw,profile_sha)
  cal_sha=None
  if grid.corrected(args.only):
   need(bank is not None and raw in bank['entries'],'Final coefficient must preexist')
   entry=bank['entries'][raw];signature=calibrated_signature(args.only,signature,entry);cal_sha=digest_json(entry)
  signature=final_signature(args.only,split.binding,digest_json(signature),cal_sha)
  marker=runtime.begin_final(args.operation_id,args.split,signature)
  operation={'operation_id':args.operation_id,'marker_path':relative(marker)}
 detections=np.zeros(len(split),dtype=bool);losses=[];downstream=0
 for index,meta in enumerate(split.meta):
  source=(meta['source_row'],meta['source_col'])
  observe_args={} if profile['specification']['mode']!='oracle' else {'clean':split.clean[index],'role':split.binding['role']}
  original_raw=split.noisy_frames(index)
  observed=state['pipeline'].observe(original_raw,source,**observe_args)
  detections[index]=observed['detected']
  if args.split not in runtime.EMPTY_SPLITS and observed.get('area') is not None:
   losses.append(plume_mass_loss(split.clean[index],observed['gate']))
  known={'source_rc':source,'gsd_m':meta['gsd_m'],'frame_times_s':meta['frame_times_s']}
  suffix=None if args.only is None else grid.raw_key(args.only).split('|',1)[1]
  confidence_args={} if state['providers'].get('velocity_context') is None else {'original_raw':original_raw}
  result=estimate_case(observed,known,state['providers'],state['emission_config'],only=suffix,**confidence_args)
  downstream+=int(result['downstream_called'])
  for suffix,value in result['estimates'].items():
   key=profile['tag']+'|'+suffix
   if key in columns:columns[key][index]=value
  case=out/'observed_fields'/f'{index:04d}.npz';case.parent.mkdir(exist_ok=True)
  arrays={'gate':observed['gate'],'area':np.asarray(observed['area']) if observed['area'] is not None else np.ones_like(split.noisy_frames(index),dtype=bool)}
  if result['fields'] is not None:arrays.update(result['fields'])
  if result.get('confidence_context') is not None:
   context=result['confidence_context'];arrays.update(confidence_z=context['z'],confidence_valid=context['valid'])
   new_json(out/'confidence'/f'{index:04d}.json',{name:value for name,value in context.items() if name not in ('z','valid')})
  np.savez_compressed(case,**arrays)
  if index%25==0:print(json.dumps({'split':args.split,'completed':index+1,'total':len(split),'detected':int(detections[:index+1].sum())}),flush=True)
 if args.fit:bank=fit_bank(state,split,columns)
 records=[]
 for raw,values in columns.items():
  signature=method_signature(raw,profile_sha,profile['diagnostic_only'])
  variants=[(raw,values,signature,None)]
  if bank is not None and raw in bank['entries']:
   entry=bank['entries'][raw];need(entry['raw_method_sha256']==digest_json(signature),'Scalar entry refers to another pipeline method')
   variants.append((raw+'_cal',values*entry['factor'],calibrated_signature(raw+'_cal',signature,entry),digest_json(entry)))
  for key,predictions,binding,cal_sha in variants:
   if args.only is not None and key!=args.only:continue
   empty=args.split in runtime.EMPTY_SPLITS
   row=(runtime.make_empty_record(key,detections if profile['input_pipeline']['detection_enabled'] else None,split,predictions)
    if empty else {**runtime.make_record(key,predictions,split),'per_pixel_size':runtime.per_pixel_size(predictions,split)})
   row.update(method_signature=binding,method_binding_sha256=digest_json(binding),diagnostic_only=profile['diagnostic_only'],
    eligible_for_selection=(not empty and split.binding['role']=='val' and not profile['diagnostic_only']),
    calibration_entry_sha256=cal_sha,calibration_applied=cal_sha is not None)
   csv_path=out/'predictions'/(hashlib.sha256(key.encode()).hexdigest()[:20]+'.csv');csv_path.parent.mkdir(exist_ok=True)
   if empty:runtime.write_empty_predictions(csv_path,detections if profile['input_pipeline']['detection_enabled'] else None,split,predictions)
   else:runtime.write_predictions(csv_path,predictions,split)
   row['prediction_csv']=csv_path.relative_to(out).as_posix();records.append(row)
 need(records and (not args.final or len(records)==1),'Exact final method did not produce one complete record')
 np.save(out/'detections.npy',detections,allow_pickle=False)
 for name in profile['source_files']:
  destination=out/'source_snapshot'/name;destination.parent.mkdir(parents=True,exist_ok=True)
  destination.write_bytes((ROOT/name).read_bytes())
 processing={'n':len(split),'detected':int(detections.sum()),'rejected':int((~detections).sum()),
  'downstream_cases':downstream,'rejections_call_later_models':False,
  'detection_enabled':profile['input_pipeline']['detection_enabled'],
  'gate_mass_loss':None if not losses else {'n':len(losses),'median_fraction':float(np.median(losses)),
   'p95_fraction':float(np.percentile(losses,95)),'fractions':losses,'includes_no_detection_loss1':True,'soft_attenuation_included':True}}
 new_json(out/'processing.json',processing)
 document={'schema':'plume_wind_les_pipeline_results_v1','utc':runtime.now(),'family':FAMILY,
  'profile':profile_ref,'pipeline_profile_sha256':profile_sha,'input_binding':split.binding,
  'records':records,'final':args.final,'only':args.only,'final_operation':operation,
  'calibration_bank':None if bank is None else copy.deepcopy(bank)}
 new_json(out/'results.json',document)
 if preconstructed_state is not None:_check_reusable_state(state,args)
 runtime.assert_held(state['held']);split.verify_held();runtime.assert_scoring_unchanged()
 files={path.relative_to(out).as_posix():record(path) for path in out.rglob('*') if path.is_file()}
 manifest={'schema':grid.MANIFEST_SCHEMA,'status':'complete','family':FAMILY,'stage':args.stage,'mask_stage':args.mask_stage,
  'split':args.split,'samples':len(split),'protocol_uid':split.binding['protocol_uid'],'input_binding':split.binding,
  'hypothesis':False,'noise_scale':1.,'source_files':profile['source_files'],'records_files':['results.json'],
  'profile':profile_ref,'pipeline_profile_sha256':profile_sha,'only':args.only,'files':files,'combinations':len(records)}
 new_json(out/'run_manifest.json',manifest)
 if marker:runtime.end_final(marker,[out/'run_manifest.json',*[out/name for name in files]])
 print(json.dumps({'status':'complete','output':str(out),'records':len(records),'profile_sha256':profile_sha}))
 if preconstructed_state is not None:_release_reusable_state(state)

def validate_wave(directory,facts,project=ROOT):
 """Recompute CSV scoring and verify actual model/profile/source/journal proofs."""
 directory=Path(directory).resolve();project=Path(project).resolve();manifest_path=directory/'run_manifest.json'
 before=record(manifest_path);manifest=runtime.read_json(manifest_path)
 need(manifest.get('schema')==grid.MANIFEST_SCHEMA and manifest.get('status')=='complete' and manifest.get('family')==FAMILY,'Invalid pipeline wave')
 need(manifest['input_binding']==facts.binding and manifest['samples']==len(facts),'Pipeline wave changed full-N/order/role')
 actual={p.relative_to(directory).as_posix() for p in directory.rglob('*') if p.is_file() and p!=manifest_path}
 need(actual==set(manifest['files']),'Pipeline member inventory differs')
 for name,expected in manifest['files'].items():need(record(inside(directory,name))==expected,'Pipeline member changed')
 document=runtime.read_json(directory/'results.json');profile_ref=document['profile'];registered=runtime.read_json(checked_ref(profile_ref,project))
 profile=registered['profile'];profile_sha=digest_json(profile)
 need(registered['profile_sha256']==profile_sha==manifest['pipeline_profile_sha256']==document['pipeline_profile_sha256'],'Pipeline profile fingerprint differs')
 need(document['input_binding']==facts.binding and document['family']==FAMILY,'Result cohort differs')
 need(manifest['source_files']==profile['source_files'],'Manifest source inventory differs from its actual pipeline profile')
 checked_ref(profile['spec'],project)
 for name,expected in profile['source_files'].items():need(record(inside(directory,'source_snapshot/'+name))==expected,'Pipeline source snapshot differs')
 need(profile['source_files']['src/plume_wind/v3.py']['sha256']=='e0531642ad62547b222aef4bea621ebddc139d3913e0de4061363553b1d44382','Pipeline scoring source changed')
 for info in profile['models'].values():
  if info is None:continue
  path=inside(project,info['path']);need(record(path)['sha256']==info['sha256'],'Used pipeline model changed')
  if info.get('completion_sha256'):need(record(path.parent/'completion.json')['sha256']==info['completion_sha256'],'Used pipeline completion changed')
 with (directory/'detections.npy').open('rb') as stream:detected=np.load(stream,allow_pickle=False)
 need(detected.shape==(len(facts),) and detected.dtype==np.bool_,'Truncated detector decisions')
 rows=document['records'];need(rows and len({row['key'] for row in rows})==len(rows),'Empty or duplicate pipeline methods')
 bank=document['calibration_bank'];items=[];empty=facts.name in runtime.EMPTY_SPLITS
 if bank is not None:need(bank['schema']==BANK_SCHEMA and bank['fit_split']=='les_cal_rb' and bank['samples']==300 and bank['pipeline_profile_sha256']==profile_sha,'Invalid calibration lineage')
 for row in rows:
  key=row['key'];raw=grid.raw_key(key);need(raw in method_keys(profile),'Unlisted pipeline method')
  signature=method_signature(raw,profile_sha,profile['diagnostic_only']);cal_sha=None
  if grid.corrected(key):
   need(bank is not None and raw in bank['entries'],'Missing used scalar')
   entry=bank['entries'][raw];need(entry['raw_method_sha256']==digest_json(signature),'Used coefficient has another raw method')
   signature=calibrated_signature(key,signature,entry);cal_sha=digest_json(entry)
   current=load_bank(profile_sha,project)
   need(current is not None and current['binding']==bank['binding'] and current['entries'].get(raw)==entry,'Used calibration entry changed')
  need(row['method_signature']==signature and row['method_binding_sha256']==digest_json(signature) and row['calibration_entry_sha256']==cal_sha,'Method lineage changed')
  need(row['calibration_applied']==(cal_sha is not None),'Calibration application flag differs')
  need(row['diagnostic_only']==profile['diagnostic_only'],'Oracle lineage hidden')
  with inside(directory,row['prediction_csv']).open(newline='') as stream:predictions=list(csv.DictReader(stream))
  need(len(predictions)==len(facts) and [int(p['index']) for p in predictions]==list(range(len(facts))),'Prediction population/order differs')
  values=np.asarray([float(p['emission_estimate_kgph']) for p in predictions],dtype=np.float64)
  need(all(float(p['gsd_m'])==float(facts.meta[i]['gsd_m']) for i,p in enumerate(predictions)),'Prediction sensor pixel sizes changed')
  if empty:
   expected=runtime.make_empty_record(key,detected if profile['input_pipeline']['detection_enabled'] else None,facts,values)
   need(all(row[name]==expected[name] for name in ('all','per_pixel_size','positive_q_success_applicable')),'False alarm record cannot be reproduced')
  else:
   need(all(float(p['emission_true_kgph'])==float(facts.truth[i]) and float(p['snr'])==float(facts.meta[i]['snr']) for i,p in enumerate(predictions)),'Prediction truth labels/noise regimes changed')
   expected=runtime.make_record(key,values,facts)
   need(row['subsets']==expected['subsets'] and row['per_pixel_size']==runtime.per_pixel_size(values,facts),'Original full-N scoring cannot be reproduced')
  eligible=not empty and facts.binding['role']=='val' and not profile['diagnostic_only']
  need(row['eligible_for_selection']==eligible,'Pipeline selection eligibility differs')
  if runtime.protected(facts.name):
   need(document['final'] is True and document['only']==key and len(rows)==1 and not profile['diagnostic_only'],'Protected pipeline contains an unsealed/extra method')
   operation=document['final_operation'];marker=runtime.read_json(inside(project,operation['marker_path']))
   need(marker['status']=='complete' and marker['signature']==final_signature(key,facts.binding,row['method_binding_sha256'],cal_sha),'Final pipeline journal differs')
   seal=runtime.read_json(project/'outputs/les/selection_seal.json');allowed=seal['allowed_final_operations'][operation['operation_id']]
   need(marker['selection_seal_sha256']==record(project/'outputs/les/selection_seal.json')['sha256'] and allowed['signature_sha256']==digest_json(marker['signature']),'Final pipeline operation was not preauthorized')
   for path in [manifest_path,*[directory/name for name in manifest['files']]]:
    need(marker['evidence'].get(relative(path,project))==record(path),'Final pipeline journal omitted an output')
  method={'family':FAMILY,'key':key,'profile':profile_ref,'spec':profile['spec'],'pipeline_profile_sha256':profile_sha,
   'method_signature':signature,'method_binding_sha256':digest_json(signature),'calibration_entry_sha256':cal_sha}
  items.append({'split':facts.name,'stage':manifest['stage'],'mask_stage':manifest.get('mask_stage'),'eligible':eligible,
   'record':row,'reference':{'wave':relative(directory,project),'file':'results.json','key':key,**reference(directory/'results.json',project)},'input_binding':facts.binding,
   'family':FAMILY,'method':method})
 need(record(manifest_path)==before,'Pipeline wave changed during verification')
 return items

def main(argv=None):
 ap=argparse.ArgumentParser(description=__doc__)
 ap.add_argument('--spec',required=True);ap.add_argument('--split',choices=list(runtime.COUNTS),required=True)
 ap.add_argument('--output-dir',required=True);ap.add_argument('--device',choices=('cpu','cuda'),default='cpu')
 ap.add_argument('--stage',choices=grid.STAGES,default='C');ap.add_argument('--mask-stage',default='M3')
 ap.add_argument('--fit',action='store_true');ap.add_argument('--only');ap.add_argument('--final',action='store_true');ap.add_argument('--operation-id')
 args=ap.parse_args(argv);need(bool(args.operation_id)==args.final,'Final operations alone need an operation ID');execute(args)

if __name__=='__main__':main()
