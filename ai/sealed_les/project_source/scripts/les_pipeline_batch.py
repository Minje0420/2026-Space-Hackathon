"""One strictly loaded profile, sequential complete CAL/VAL/TVAL waves.

No training, protected final input, implicit retries, partial populations or
cross-process capsules. Each wave still executes the ordinary producer loop.
"""
from __future__ import annotations
import argparse,os,sys
from pathlib import Path
from types import SimpleNamespace

for _name in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS'):
 os.environ[_name]='1'
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'scripts')]
import les_pipeline as producer
import les_runtime as runtime
from plume_wind.detector import record
from verify_les_inputs import verify_inputs

ALLOWED_SPLITS=('les_val','les_val_rb','les_val_rb_native','les_val_empty',
 *tuple(f'les_tval_n{noise:03d}' for noise in (25,50,100,200)),
 *tuple(f'les_tval_rb_n{noise:03d}' for noise in (25,50,100,200)),'les_tval_rb_native')

def preflight(args):
 splits=list(args.split)
 producer.need(splits and len(splits)==len(set(splits)),'Explicit distinct VAL/TVAL splits are required')
 producer.need(all(name in ALLOWED_SPLITS and not runtime.protected(name) for name in splits),
  'Batch execution permits only explicit nonprotected VAL/TVAL splits')
 producer.need(not getattr(args,'final',False) and not getattr(args,'operation_id',None),
  'Batch execution cannot perform a final operation')
 if args.device=='cuda':producer.need(os.environ.get('PLUME_WIND_LES_JOB_ID'),'CUDA batch requires one shared controller job')
 project=ROOT.resolve();spec_path=Path(args.spec).resolve()
 producer.need(spec_path.is_relative_to(project),'Specification must belong to the current project')
 spec=runtime.read_json(spec_path)
 producer.need(not (spec.get('mode')=='oracle' and 'les_val_empty' in splits),'Oracle gate cannot process empty validation')
 names=['les_cal_rb',*splits]
 verified=verify_inputs(project,required_splits=tuple(names),register=False)
 producer.need(verified.get('status')=='verified' and not verified.get('test_only'),
  'Batch inputs must have complete production registration')
 bindings={}
 for name in names:
  producer.need(verified['counts'].get(name)==runtime.COUNTS[name] and verified['split_fingerprints'].get(name),
   'Requested population is not completely registered: '+name)
  files={relative:expected for relative,expected in verified['fixed_files'].items()
   if relative in (f'data/les/{name}_seq.npz',f'data/les/{name}_seq.meta.jsonl',f'data/les/generation/{name}.json')}
  producer.need(len(files)>=2,'Requested split lacks actual immutable input files: '+name)
  bindings[name]={'split_fingerprint':verified['split_fingerprints'][name],
   'samples':verified['counts'][name],'files':files}
 return names,bindings

def run(args):
 names,bindings=preflight(args)
 out=Path(args.output_dir).resolve()
 producer.need(out.is_relative_to(ROOT/'outputs/les/results') and not out.exists(),
  'Preserve prior attempts; use a fresh batch directory in outputs/les/results')
 driver=Path(__file__).resolve();held={str(driver):record(driver)}
 out.mkdir(parents=True)
 plan={'schema':'plume_wind_les_pipeline_batch_plan_v1','spec':producer.reference(args.spec,ROOT),
  'splits':names,'bindings':bindings,'device':args.device,'only':args.only,'stage':args.stage,
  'mask_stage':args.mask_stage,'driver':producer.reference(driver,ROOT),
  'execution':'one strict construct; sequential complete populations; no training or protected inference'}
 producer.new_json(out/'batch_plan.json',plan)
 held[str(out/'batch_plan.json')]=record(out/'batch_plan.json')
 status={'schema':'plume_wind_les_pipeline_batch_status_v1','status':'running','completed':[],
  'plan_sha256':record(out/'batch_plan.json')['sha256'],'job_id':os.environ.get('PLUME_WIND_LES_JOB_ID')}
 runtime.atomic_json(out/'batch_status.json',status)
 try:
  state=producer.construct(args.spec,args.device)
  producer.need(not producer.bank_path(state['profile_sha256'],ROOT).exists(),
   'Initial-fit batch only: a frozen CAL bank already exists. Continuation needs a reviewed ordinary fit=False job; never refit after VAL')
  status['profile_sha256']=state['profile_sha256'];runtime.atomic_json(out/'batch_status.json',status)
  for name in names:
   runtime.assert_held(held)
   wave_args=SimpleNamespace(spec=args.spec,split=name,output_dir=str(out/name),device=args.device,
    stage=args.stage,mask_stage=args.mask_stage,fit=name=='les_cal_rb',only=args.only,final=False,operation_id=None)
   producer.execute(wave_args,preconstructed_state=state)
   manifest=runtime.read_json(out/name/'run_manifest.json')
   producer.need(manifest['input_binding']['split_fingerprint']==bindings[name]['split_fingerprint']
    and manifest['samples']==bindings[name]['samples'],'Wave differs from the predeclared full input population')
   runtime.assert_held(held)
   status['completed'].append({'split':name,'manifest':producer.reference(out/name/'run_manifest.json',ROOT)})
   runtime.atomic_json(out/'batch_status.json',status)
  for binding in bindings.values():runtime.assert_held({str(ROOT/name):value for name,value in binding['files'].items()})
  runtime.assert_held(held);status.update(status='complete');runtime.atomic_json(out/'batch_status.json',status)
 except BaseException as exc:
  status.update(status='failed',error=type(exc).__name__+': '+str(exc));runtime.atomic_json(out/'batch_status.json',status)
  raise
 return status

def main(argv=None):
 ap=argparse.ArgumentParser(description=__doc__)
 ap.add_argument('--spec',required=True);ap.add_argument('--split',action='append',required=True,choices=ALLOWED_SPLITS)
 ap.add_argument('--output-dir',required=True);ap.add_argument('--device',choices=('cpu','cuda'),default='cpu')
 ap.add_argument('--stage',choices=producer.grid.STAGES,default='C');ap.add_argument('--mask-stage',default='M3')
 ap.add_argument('--only')
 run(ap.parse_args(argv))

if __name__=='__main__':main()
