"""One original protected/nonprotected operation with historical baseline RG CPU.

Scope this factory around ONE original execute call. Original execute performs
strict construction and its own protected BEGIN before any actual forward.
"""
from contextlib import ExitStack,contextmanager
from pathlib import Path
import hashlib,importlib

@contextmanager
def legacy_baseline_construct_factory(producer):
 path=Path(producer.ROOT)/'scripts/les_legacy_baseline_rg_cpu_v2.py'
 if hashlib.sha256(path.read_bytes()).hexdigest()!='9bb0b8f3feeed9df98fc2820bfd88a48df27b182e797bdee5de1e42739220f86':raise RuntimeError('Actual legacy CPU routing source changed')
 module=importlib.import_module('les_legacy_baseline_rg_cpu_v2')
 if Path(module.__file__).resolve()!=path.resolve():raise RuntimeError('Wrong CPU routing module loaded')
 original=producer.construct;reports=[];calls=0
 with ExitStack()as stack:
  def construct(*args,**kwargs):
   nonlocal calls
   if calls:raise RuntimeError('Use one original execute/strict construct per legacy CPU factory scope')
   calls+=1
   state=original(*args,**kwargs)
   spec=state['profile']['specification']
   if spec['mode']=='bypass'and spec['tag']=='e06_dn_prior1_fine':reports.append(stack.enter_context(module.legacy_baseline_rg_cpu(state)))
   return state
  producer.construct=construct
  try:
   yield reports
   if producer.construct is not construct:raise RuntimeError('CPU factory construct binding changed')
  finally:producer.construct=original
