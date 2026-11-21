"""SERVER-only artificial CPU fixtures; never LES/model accuracy evidence."""
import ast,copy,hashlib,json,os,sys
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest
import torch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'src'),str(Path(__file__).resolve().parents[1]/'scripts')]
import les_pipeline as runner
import les_pipeline_batch as batch
from test_les_pipeline import toy_state


def args_for(state,out,split='les_val_rb',**overrides):
 return SimpleNamespace(spec=str(state['spec_path']),split=split,device='cpu',fit=False,final=False,
  only=runner.method_keys(state['profile'])[0],output_dir=str(out),operation_id=None,stage='C',mask_stage='M4',**overrides)


def issued_toy(tmp_path,monkeypatch):
 project,state,split=toy_state(tmp_path,monkeypatch)
 model=torch.nn.Conv2d(3,3,1).eval()
 state['providers']['flow_denoiser']=model
 state['held'][str(state['spec_path'])]=runner.record(state['spec_path'])
 return project,runner._issue_state(state,[model]),split,model


@pytest.mark.parametrize('change',['copy','deepcopy','profile','profile_copy','config','provider','provider_dict','pipeline','spec','device','job','card','pid','train','weight_data','buffer','parameter','forward','stride','groups','held_file','held_expected','pipeline_method'])
def test_reused_state_rejects_foreign_or_changed_loaded_identity(tmp_path,monkeypatch,change):
 project,state,_,model=issued_toy(tmp_path,monkeypatch)
 args=args_for(state,project/'outputs/les/results/no_write')
 runner._check_reusable_state(state,args)
 if change=='copy':state=dict(state)
 elif change=='deepcopy':state=copy.deepcopy(state)
 elif change=='profile':state['profile']['tag']='changed'
 elif change=='profile_copy':state['profile']=copy.deepcopy(state['profile'])
 elif change=='config':state['emission_config']['mask_sigma']+=1
 elif change=='provider':state['providers']['velocity']=lambda *a:({},None)
 elif change=='provider_dict':state['providers']=dict(state['providers'])
 elif change=='pipeline':state['pipeline']=copy.copy(state['pipeline'])
 elif change=='spec':args.spec=str(project/'other.json')
 elif change=='device':args.device='cuda'
 elif change=='job':monkeypatch.setenv('PLUME_WIND_LES_JOB_ID','other-job')
 elif change=='card':monkeypatch.setenv('CUDA_VISIBLE_DEVICES','other-card')
 elif change=='pid':monkeypatch.setattr(runner.os,'getpid',lambda:-123)
 elif change=='train':model.train()
 elif change=='weight_data':model.weight.data.add_(1)
 elif change=='buffer':model.register_buffer('unexpected',torch.zeros(1))
 elif change=='parameter':model.weight=torch.nn.Parameter(model.weight.detach().clone())
 elif change=='forward':model.forward=lambda x:x
 elif change=='stride':model.stride=(2,2)
 elif change=='groups':model.groups=3
 elif change=='held_file':state['spec_path'].write_text('{"changed":true}')
 elif change=='held_expected':state['held'][str(state['spec_path'])]={'sha256':'0'*64,'bytes':1}
 elif change=='pipeline_method':state['pipeline'].observe=lambda *_a,**_kw:None
 with pytest.raises((ValueError,RuntimeError)):runner._check_reusable_state(state,args)
 assert not Path(args.output_dir).exists()


@pytest.mark.parametrize('split',['les_test_rb','les_ttest_rb_n025','gf5','test'])
def test_reuse_never_enters_protected_journal_or_prediction(tmp_path,monkeypatch,split):
 project,state,_,_=issued_toy(tmp_path,monkeypatch)
 args=args_for(state,project/'outputs/les/results/no_write',split)
 with pytest.raises(ValueError,match='nonprotected'):runner._check_reusable_state(state,args)


def test_unissued_state_and_pending_alpha_state_rejected(tmp_path,monkeypatch):
 project,state,_=toy_state(tmp_path,monkeypatch)
 args=args_for(state,project/'outputs/les/results/no_write')
 with pytest.raises(ValueError,match='unissued'):runner._check_reusable_state(state,args)
 runner._issue_state(state,[],reusable=False)
 with pytest.raises(ValueError,match='alpha-fit'):runner._check_reusable_state(state,args)


def test_mutation_during_prediction_fails_before_complete_manifest(tmp_path,monkeypatch):
 project,state,_,model=issued_toy(tmp_path,monkeypatch)
 original=runner.estimate_case
 def mutate(*a,**kw):
  result=original(*a,**kw);model.weight.data.add_(1);return result
 monkeypatch.setattr(runner,'estimate_case',mutate)
 out=project/'outputs/les/results/partial_preserved'
 with pytest.raises(ValueError,match='weight identity'):runner.execute(args_for(state,out),state)
 assert (out/'results.json').exists() and not (out/'run_manifest.json').exists()
 with pytest.raises(ValueError,match='failed attempt'):runner.execute(args_for(state,out.parent/'never_retry'),state)


def test_same_state_reentrant_concurrent_call_is_rejected_before_prediction(tmp_path,monkeypatch):
 project,state,_,_=issued_toy(tmp_path,monkeypatch)
 first=args_for(state,project/'outputs/les/results/first')
 second=args_for(state,project/'outputs/les/results/second')
 runner._enter_reusable_state(state,first)
 with pytest.raises(ValueError,match='already active'):runner.execute(second,state)
 assert not Path(second.output_dir).exists()
 runner._release_reusable_state(state)


@pytest.mark.parametrize('kind',['groupnorm_eps','batchnorm_eps','dropout_probability','pool_stride','namespace_closure'])
def test_non_tensor_arithmetic_configuration_is_frozen(tmp_path,monkeypatch,kind):
 project,state,_=toy_state(tmp_path,monkeypatch)
 if kind=='namespace_closure':
  cfg=SimpleNamespace(scale=2.,nested=SimpleNamespace(offset=1.))
  def infer(*a):return {'median|strict':[cfg.scale,cfg.nested.offset]},None
  state['providers']['velocity']=infer;models=[]
 else:
  model={'groupnorm_eps':torch.nn.GroupNorm(1,3),'batchnorm_eps':torch.nn.BatchNorm2d(3),
   'dropout_probability':torch.nn.Dropout(.2),'pool_stride':torch.nn.AvgPool2d(2)}[kind].eval()
  state['providers']['flow_denoiser']=model;models=[model]
 runner._issue_state(state,models);args=args_for(state,project/'outputs/les/results/none')
 runner._check_reusable_state(state,args)
 if kind=='namespace_closure':cfg.nested.offset=2.
 elif kind.endswith('_eps'):model.eps=.25
 elif kind=='dropout_probability':model.p=.7
 else:model.stride=3
 with pytest.raises(ValueError,match='identity'):runner._check_reusable_state(state,args)


@pytest.mark.parametrize('changed',['radius','num_levels'])
def test_actual_torchvision_corrblock_scratch_updates_allowed_and_geometry_frozen(changed):
 from torchvision.models.optical_flow.raft import CorrBlock
 corr=CorrBlock(num_levels=4,radius=4).eval()
 baseline=runner._model_identity(corr)
 rows,cols=torch.meshgrid(torch.arange(16,dtype=torch.float32),torch.arange(16,dtype=torch.float32),indexing='ij')
 coordinates=torch.stack((cols,rows))[None]
 for seed in (1901,1902):
  generator=torch.Generator().manual_seed(seed)
  a=torch.randn((1,8,16,16),generator=generator);b=torch.randn((1,8,16,16),generator=generator)
  corr.build_pyramid(a,b);result=corr.index_pyramid(coordinates)
  assert result.shape==(1,324,16,16) and torch.isfinite(result).all()
  assert runner._model_identity(corr)==baseline
 setattr(corr,changed,getattr(corr,changed)+1)
 assert runner._model_identity(corr)!=baseline


def normalized_execute(tree):
 function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='execute')
 function.args.args=function.args.args[:1];function.args.defaults=[]
 body=[]
 for node in function.body:
  if isinstance(node,ast.If) and ast.unparse(node.test)=='preconstructed_state is None':
   body.extend(node.body)
  elif isinstance(node,ast.If) and ast.unparse(node.test)=='preconstructed_state is not None':continue
  else:body.append(node)
 function.body=body
 return hashlib.sha256(ast.dump(function,include_attributes=False).encode()).hexdigest()


def test_default_execute_ast_matches_original_numerical_journal_and_scoring_path():
 # Populated from the actual immutable producer863 AST on SERVER before staging.
 expected='c80d6e67a6a02477cf7f8bd011fb5cedd18a8cb603924e0a0d9dc10f343941a4'
 assert normalized_execute(ast.parse(Path(runner.__file__).read_text()))==expected


@pytest.mark.parametrize('splits',[[],['les_val','les_val'],['les_test_rb'],['gf5'],['les_ttest_n025'],['aux_train_rb_000']])
def test_batch_bad_roles_or_duplicate_plan_fail_before_construct(tmp_path,monkeypatch,splits):
 monkeypatch.setattr(batch.producer,'construct',lambda *_a:pytest.fail('must reject before construct'))
 args=SimpleNamespace(spec='missing',split=splits,output_dir=str(tmp_path/'never'),device='cpu')
 with pytest.raises(ValueError):batch.run(args)
 assert not Path(args.output_dir).exists()


def test_batch_unregistered_input_fails_before_construct(tmp_path,monkeypatch):
 project=tmp_path/'p';project.mkdir();spec=project/'spec.json';spec.write_text('{"mode":"bypass"}')
 monkeypatch.setattr(batch,'ROOT',project)
 def not_ready(*a,**kw):raise ValueError('not registered')
 monkeypatch.setattr(batch,'verify_inputs',not_ready)
 monkeypatch.setattr(batch.producer,'construct',lambda *_a:pytest.fail('must reject before construct'))
 with pytest.raises(ValueError,match='not registered'):
  batch.run(SimpleNamespace(spec=str(spec),split=['les_val_rb'],device='cpu',output_dir=str(project/'outputs/les/results/no')))


def test_batch_constructs_once_preserves_order_and_stops_without_retry(tmp_path,monkeypatch):
 project=tmp_path/'p';project.mkdir();spec=project/'spec.json';spec.write_text('{}')
 monkeypatch.setattr(batch,'ROOT',project);calls=[];state={'profile_sha256':'toy'}
 bindings={name:{'split_fingerprint':name,'samples':300,'files':{}} for name in ['les_cal_rb','les_val_rb','les_tval_rb_n025']}
 monkeypatch.setattr(batch,'preflight',lambda _a:(list(bindings),bindings))
 monkeypatch.setattr(batch,'__file__',str(spec))
 monkeypatch.setattr(batch.producer,'construct',lambda *_a:(calls.append('construct') or state))
 def execute(args,preconstructed_state=None):
  assert preconstructed_state is state
  calls.append((args.split,args.fit,args.final))
  out=Path(args.output_dir);out.mkdir()
  if args.split=='les_tval_rb_n025':raise RuntimeError('preserved failure')
  (out/'run_manifest.json').write_text(json.dumps({'input_binding':{'split_fingerprint':args.split},'samples':300}))
 monkeypatch.setattr(batch.producer,'execute',execute)
 out=project/'outputs/les/results/one_attempt'
 args=SimpleNamespace(spec=str(spec),split=['les_val_rb','les_tval_rb_n025'],device='cpu',output_dir=str(out),only=None,stage='C',mask_stage='M3')
 with pytest.raises(RuntimeError,match='preserved failure'):batch.run(args)
 assert calls==['construct',('les_cal_rb',True,False),('les_val_rb',False,False),('les_tval_rb_n025',False,False)]
 status=batch.runtime.read_json(out/'batch_status.json')
 assert status['status']=='failed' and [x['split'] for x in status['completed']]==['les_cal_rb','les_val_rb']
 with pytest.raises(ValueError,match='prior attempts'):batch.run(args)


def test_driver_with_existing_frozen_cal_bank_never_refits_or_infers(tmp_path,monkeypatch):
 project=tmp_path/'p';project.mkdir();spec=project/'spec.json';spec.write_text('{}')
 monkeypatch.setattr(batch,'ROOT',project);monkeypatch.setattr(batch,'__file__',str(spec))
 monkeypatch.setattr(batch,'preflight',lambda _a:(['les_cal_rb','les_val_rb'],{}))
 monkeypatch.setattr(batch.producer,'construct',lambda *_a:{'profile_sha256':'existing'})
 monkeypatch.setattr(batch.producer,'execute',lambda *_a,**_kw:pytest.fail('CAL refit/inference forbidden'))
 bank=runner.bank_path('existing',project);bank.parent.mkdir(parents=True);bank.write_text('{"frozen":"actual_SHA_must_be_held_by_explicit_continuation"}')
 before=bank.read_bytes()
 args=SimpleNamespace(spec=str(spec),split=['les_val_rb'],device='cpu',output_dir=str(project/'outputs/les/results/new_attempt'),only=None,stage='C',mask_stage='M3')
 with pytest.raises(ValueError,match='never refit after VAL'):batch.run(args)
 assert bank.read_bytes()==before


def test_full_artificial_cal_fresh_vs_reuse_bitwise_probabilities_gate_dn_fields_missing_q_and_scalars(tmp_path,monkeypatch):
 """Actual CPU NN calls, G, four flow calls and original Q/scalar functions.

 All 300 rows are clearly synthetic unit fixtures, not physical LES or a
 checkpoint accuracy/production calibration result. Two subsequent rows prove
 reuse across a fresh VAL split without reconstructing the models.
 """
 from plume_wind.detector import probability_maps
 from plume_wind.input_pipeline import transform_probabilities
 from plume_wind import gating
 project,base,_=toy_state(tmp_path,monkeypatch)
 modes=[]
 class NeuralPipeline(type(base['pipeline'])):
  def observe(self,frames,source_rc,**kw):
   p=probability_maps(self.model,frames,context='three',device='cpu')
   value=transform_probabilities(frames,source_rc,p,mode='gated',gate_parameters=self.parameters)
   modes.append((p.copy(),value['gate'].copy()))
   return value
 class Split:
  def __init__(self,name):
   self.name=name;n=300 if name=='les_cal_rb' else 2
   self.clean=np.zeros((n,3,32,32),np.float32);self.clean[:,:,13:19,5:27]=100
   self.noisy=self.clean.copy()
   self.noisy[:,1]*=1.1;self.noisy[:,2]*=1.2;self.noisy[::10]=0
   self.truth=np.full(n,100.,np.float64)
   self.meta=[{'index':i,'source_row':16.,'source_col':5.,'gsd_m':5.,'frame_times_s':[0.,10.,20.],
    'emission_mean_kgph':100.,'snr':8.} for i in range(n)]
   self.subsets=runner.physics.subset_masks(self.meta)
   self.binding={'protocol_uid':'ARTIFICIAL_TEST_ONLY','split':name,'role':'cal' if n==300 else 'val',
    'samples':n,'split_fingerprint':'ARTIFICIAL_'+name}
  def __len__(self):return len(self.meta)
  def noisy_frames(self,i):return self.noisy[i]
  def verify_held(self):pass
 monkeypatch.setattr(runner.runtime,'FrozenSplit',Split)
 def load_bank(sha,project=project):
  path=runner.bank_path(sha,project)
  return runner.runtime.read_json(path) if path.exists() else None
 monkeypatch.setattr(runner,'load_bank',load_bank)
 builds=[]
 def construct(*_a):
  builds.append('strict_constructor_stub')
  pipe=NeuralPipeline(mode='bypass',project=base['pipeline'].project)
  pipe.mode='gated';pipe.device='cpu';pipe.parameters=gating.parameters()
  pipe.model=torch.nn.Conv2d(3,3,1).eval();pipe.checkpoint={'context':'three'}
  dn=torch.nn.Conv2d(3,3,1).eval();flow=torch.nn.Conv2d(1,2,1).eval()
  with torch.no_grad():
   pipe.model.weight.zero_();pipe.model.bias.fill_(-5)
   for i in range(3):pipe.model.weight[i,i,0,0]=20
   dn.weight.zero_();dn.bias.zero_()
   for i in range(3):dn.weight[i,i,0,0]=.1
   flow.weight.zero_();flow.bias.copy_(torch.tensor([2.,0.]))
  pipe.profile=copy.deepcopy(pipe.profile)
  pipe.profile.update(mode='gated',gate_enabled=True,detection_enabled=True)
  pipe.profile_sha256=runner.digest_json(pipe.profile)
  def flow_fn(a,b):
   sign=1. if np.mean(b)>np.mean(a) else -1.
   with torch.no_grad():f=flow(torch.from_numpy(np.asarray(a,np.float32))[None,None])[0].numpy()*sign
   return f,np.ones(a.shape,np.float32)
  def infer(frames,times,gsd):return runner.velocity.infer_flow_case(frames,times,gsd,flow_fn)
  p=copy.deepcopy(base['profile'])
  p.update(input_pipeline=pipe.profile,specification={'mode':'gated','flow':{'method':'lk'},'sectional':False})
  state={'project':project,'profile':p,'profile_sha256':runner.digest_json(p),'pipeline':pipe,
   'held':{str(base['spec_path']):runner.record(base['spec_path'])},'spec_path':base['spec_path'],
   'providers':{'device':'cpu','flow_denoiser':dn,'mass_denoisers':{'none':None},'regressors':{},
    'sectional':False,'velocity':infer},'emission_config':copy.deepcopy(base['emission_config'])}
  return runner._issue_state(state,[pipe.model,dn,flow])
 monkeypatch.setattr(runner,'construct',construct)
 outputs=[];traces=[]
 for mode in ('fresh','reuse'):
  state=construct() if mode=='reuse' else None
  mode_out=[];modes.clear()
  for split in ('les_cal_rb','les_val_rb'):
   out=project/'outputs/les/results'/mode/split
   key='toy_fixture|median|strict|none|detected|fb0|ime'
   args=SimpleNamespace(spec=str(base['spec_path']),split=split,device='cpu',fit=split=='les_cal_rb',final=False,
    only=key,output_dir=str(out),operation_id=None,stage='C',mask_stage='M3')
   runner.execute(args,preconstructed_state=state)
   mode_out.append(out)
  outputs.append(mode_out);traces.append([(p.copy(),g.copy()) for p,g in modes])
 assert len(builds)==3 and len(traces[0])==len(traces[1])==302
 for (p1,g1),(p2,g2) in zip(*traces):
  assert np.array_equal(p1,p2) and np.array_equal(g1,g2)
 for fresh,reuse in zip(*outputs):
  a=runner.runtime.read_json(fresh/'results.json');b=runner.runtime.read_json(reuse/'results.json')
  assert a['records']==b['records'] and a['calibration_bank']==b['calibration_bank']
  assert np.array_equal(np.load(fresh/'detections.npy'),np.load(reuse/'detections.npy'))
  for path in (fresh/'predictions').glob('*.csv'):
   assert path.read_bytes()==(reuse/'predictions'/path.name).read_bytes()
  for path in (fresh/'observed_fields').glob('*.npz'):
   with np.load(path) as x,np.load(reuse/'observed_fields'/path.name) as y:
    assert set(x.files)==set(y.files)
    assert all(np.array_equal(x[k],y[k],equal_nan=True) for k in x.files)
  assert a['records'][0]['subsets']['all']['n']==(300 if fresh.name=='les_cal_rb' else 2)
  assert a['records'][0]['subsets']['all']['reported']<a['records'][0]['subsets']['all']['n']
