"""Artificial SERVER CPU guards for the random-only capacity probe."""
import ast,copy,sys
from pathlib import Path
from types import SimpleNamespace
import pytest
import torch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import benchmark_les_batch as probe


def args(**kw):return SimpleNamespace(name='capacity_fixture',device='cuda',seed=7,**kw)


def test_production_cli_has_no_data_weights_training_precision_or_budget_override():
 p=probe.parser();a=p.parse_args(['--name','planned'])
 assert vars(a)=={'name':'planned','device':'cuda','seed':20261114}
 for option in ('--data','--checkpoint','--train-shards','--optimizer','--steps','--batch-size','--output','--amp','--warmup'):
  with pytest.raises(SystemExit):p.parse_args(['--name','planned',option,'anything'])
 assert probe.BATCHES==(32,64,128,256,512,1024) and probe.TASKS==('seg','denoise','vel','regress')
 assert probe.WARMUP==5 and probe.TIMED==20 and probe.CASE_SECONDS==10


@pytest.mark.parametrize('change',[{'device':'cpu'},{'device':'cuda:1'},{'name':'../escape'},{'seed':-1}])
def test_production_refuses_cpu_escape_and_invalid_seed(change):
 a=args();a.__dict__.update(change)
 with pytest.raises(ValueError):probe.validate(a,environ={'PLUME_WIND_LES_JOB_ID':'artificial','CUDA_VISIBLE_DEVICES':'GPU-fixture'})


def test_no_direct_gpu_admission_without_actual_controller_context():
 with pytest.raises(ValueError,match='controller'):probe.validate(args(),environ={})
 probe.validate(args(),environ={'PLUME_WIND_LES_JOB_ID':'fixture','CUDA_VISIBLE_DEVICES':'GPU-fixture'})


def test_source_has_no_optimizer_or_scientific_data_or_checkpoint_io():
 tree=ast.parse(Path(probe.__file__).read_text(encoding='utf-8'))
 for node in ast.walk(tree):
  if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute):
   assert node.func.attr not in {'step','load','save','load_state_dict','npz','DataLoader','Dataset','load_config','verify_inputs'}
  if isinstance(node,(ast.Import,ast.ImportFrom)):
   text=ast.unparse(node)
   assert 'torch.optim' not in text and 'FrozenSplit' not in text and 'ObservationCache' not in text
 assert probe.SOURCE_FILES[0]=='scripts/benchmark_les_batch.py'


class CpuTimer:
 def __init__(self,unused):pass
 def start(self):pass
 def finish(self):return .001


class Tiny(torch.nn.Module):
 def __init__(self,task):
  super().__init__();self.task=task
  c=2 if task=='vel' else 6 if task=='regress' else 3
  self.conv=torch.nn.Conv2d(c,3 if task in ('seg','denoise') else 2 if task=='vel' else 1,1)
 def forward(self,x):
  y=self.conv(x)
  return y if self.task in ('seg','denoise') else y.mean((2,3)) if self.task=='vel' else y.mean((1,2,3))


@pytest.mark.parametrize('task',probe.TASKS)
def test_random_forward_backward_does_not_read_data_create_optimizer_or_modify_weights(task,monkeypatch):
 def forbidden(*a,**kw):pytest.fail('Capacity probes must not read/write data/checkpoints or update optimizer')
 monkeypatch.setattr(torch,'load',forbidden);monkeypatch.setattr(torch,'save',forbidden)
 monkeypatch.setattr(torch.optim,'AdamW',forbidden);monkeypatch.setattr(torch.optim.Optimizer,'step',forbidden)
 import numpy as np
 monkeypatch.setattr(np,'load',forbidden)
 built=[]
 def build(t,arch,width):
  assert (arch,width)==('unet',32);m=Tiny(t);built.append(m);return m
 row=probe.run_case(torch,build,task,1,'cpu',7,timer_factory=CpuTimer,cuda=False,max_seconds=30)
 assert row['optimizer_created'] is False and row['optimizer_steps']==0
 assert row['status']=='complete' and row['warmup_completed']==5 and row['timed_steps_completed']==20
 assert row['finite_output_loss_grad'] and row['parameters_and_buffers_unchanged']
 assert row['gpu_samples_per_second']==pytest.approx(1000) and row['wall_samples_per_second']>0
 assert all(p.grad is None for p in built[0].parameters())
 assert row['peak_memory'] is None and row['memory_after_cleanup'] is None


def test_oom_recovery_is_tiny_random_case_and_never_recurses_on_B1_failure(monkeypatch):
 original=probe.one_step;calls=[]
 def artificial(torch_,model,task,x,y,support,timer):
  calls.append(x.shape[0])
  if x.shape[0]>1:raise torch.cuda.OutOfMemoryError('artificial fixture OOM')
  return original(torch_,model,task,x,y,support,timer)
 monkeypatch.setattr(probe,'one_step',artificial)
 row=probe.run_case(torch,lambda task,*_:Tiny(task),'vel',2,'cpu',7,timer_factory=CpuTimer,cuda=False,max_seconds=30)
 assert row['status']=='oom' and row['oom_recovery']['batch_size']==1 and row['oom_recovery']['parameters_and_buffers_unchanged']
 assert calls[0]==2 and set(calls[1:])=={1}
 monkeypatch.setattr(probe,'one_step',lambda *a:(_ for _ in ()).throw(torch.cuda.OutOfMemoryError('fixtureB1')))
 with pytest.raises(RuntimeError,match='recovery'):probe.run_case(torch,lambda task,*_:Tiny(task),'vel',2,'cpu',7,timer_factory=CpuTimer,cuda=False,max_seconds=30)


def test_nonfinite_grad_failure_is_never_reported_as_success_or_oom():
 class Bad(Tiny):
  def forward(self,x):return super().forward(x)*float('nan')
 with pytest.raises(RuntimeError):probe.run_case(torch,lambda task,*_:Bad(task),'regress',1,'cpu',7,timer_factory=CpuTimer,cuda=False,max_seconds=30)
