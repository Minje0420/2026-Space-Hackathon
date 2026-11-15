"""Nine full validation waves with an already frozen real-background CAL bank.

The original producer performs one strict construct and ordinary fit=False
execution. This additive driver never fits, selects, retries or reads TEST.
"""
from __future__ import annotations
import argparse, os, sys
from pathlib import Path
from types import SimpleNamespace

for _name in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
 os.environ[_name] = '1'
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src'), str(ROOT/'scripts')]
import les_pipeline as producer
import les_runtime as runtime
from plume_wind import detector
from verify_les_inputs import verify_inputs

SPLITS = ('les_val', *(f'les_tval_n{n:03d}' for n in (25,50,100,200)),
 *(f'les_tval_rb_n{n:03d}' for n in (25,50,100,200)))


def record(path):
 # Resolve the original byte accessor at call time; retain no late hook alias.
 return detector.record(path)


def run(args):
 project = ROOT.resolve()
 producer.need(args.device != 'cuda' or os.environ.get('PLUME_WIND_LES_JOB_ID'),
  'CUDA continuation requires its own registered controller job')
 spec = Path(args.spec).resolve()
 prior = Path(args.prior_batch).resolve()
 producer.need(spec.is_relative_to(project) and prior.is_relative_to(project/'outputs/les/results'),
  'Use the original in-project specification and completed original batch')
 status_path = prior/'batch_status.json'
 producer.need(record(status_path)['sha256'] == args.prior_status_sha256,
  'Original completed batch status changed')
 original_status = runtime.read_json(status_path)
 producer.need(original_status['status'] == 'complete' and
  [x['split'] for x in original_status['completed']] == ['les_cal_rb','les_val_rb'],
  'The original full CAL_RB300 and VAL_RB600 batch must complete first')
 held = {str(Path(__file__).resolve()): record(__file__), str(spec): record(spec),
  str(status_path): record(status_path)}
 for item in original_status['completed']:
  producer.checked_ref(item['manifest'], project)
  held[str(project/item['manifest']['path'])] = {
   key:item['manifest'][key] for key in ('sha256','bytes')}
 verified = verify_inputs(project, required_splits=('les_cal_rb', *SPLITS), register=False)
 producer.need(verified.get('status') == 'verified' and not verified.get('test_only'),
  'Complete production populations are required')
 bindings = {}
 for name in SPLITS:
  producer.need(not runtime.protected(name) and verified['counts'][name] == runtime.COUNTS[name],
   'Only the nine complete predeclared nonprotected populations may run')
  files = {relative:expected for relative,expected in verified['fixed_files'].items()
   if relative in (f'data/les/{name}_seq.npz', f'data/les/{name}_seq.meta.jsonl',
    f'data/les/generation/{name}.json')}
  producer.need(len(files) >= 2 and verified['split_fingerprints'][name], 'Incomplete population binding')
  bindings[name] = {'samples':verified['counts'][name],
   'split_fingerprint':verified['split_fingerprints'][name], 'files':files}
 out = Path(args.output_dir).resolve()
 producer.need(out.is_relative_to(project/'outputs/les/results') and not out.exists(),
  'Preserve prior outputs; continuation requires a fresh directory')
 out.mkdir(parents=True)
 plan = {'schema':'plume_wind_les_nonfit_continuation_plan_v1',
  'spec':producer.reference(spec, project), 'prior_batch_status':producer.reference(status_path,project),
  'splits':list(SPLITS), 'bindings':bindings, 'device':args.device, 'stage':'D', 'mask_stage':'M3',
  'fit':False, 'only':None, 'final':False, 'expected_bank_sha256':args.bank_sha256,
  'execution':'one original strict construct and ordinary full fit=False waves; no fitting or selection'}
 producer.new_json(out/'batch_plan.json', plan)
 held[str(out/'batch_plan.json')] = record(out/'batch_plan.json')
 status = {'schema':'plume_wind_les_pipeline_batch_status_v1', 'status':'running', 'completed':[],
  'plan_sha256':record(out/'batch_plan.json')['sha256'], 'job_id':os.environ.get('PLUME_WIND_LES_JOB_ID'),
  'fit':False, 'prior_batch_status':producer.reference(status_path,project)}
 runtime.atomic_json(out/'batch_status.json', status)
 try:
  state = producer.construct(spec, args.device)
  profile_sha = state['profile_sha256']
  producer.need(profile_sha == original_status['profile_sha256'], 'Continuation profile differs')
  bank = producer.bank_path(profile_sha, project)
  bank_record = record(bank)
  producer.need(bank_record['sha256'] == args.bank_sha256, 'Frozen CAL bank changed')
  frozen_bank = producer.load_bank(profile_sha, project)
  producer.need(frozen_bank is not None and record(bank) == bank_record, 'Full original CAL bank required')
  held[str(bank)] = bank_record
  status['profile_sha256'] = profile_sha
  status['calibration_bank'] = producer.reference(bank, project)
  runtime.atomic_json(out/'batch_status.json', status)
  for name in SPLITS:
   runtime.assert_held(held)
   producer.execute(SimpleNamespace(spec=str(spec), split=name, output_dir=str(out/name),
    device=args.device, stage='D', mask_stage='M3', fit=False, only=None, final=False, operation_id=None),
    preconstructed_state=state)
   manifest = runtime.read_json(out/name/'run_manifest.json')
   producer.need(manifest['input_binding']['split_fingerprint'] == bindings[name]['split_fingerprint']
    and manifest['samples'] == bindings[name]['samples'] and
    manifest['pipeline_profile_sha256'] == profile_sha, 'Complete unchanged wave binding required')
   runtime.assert_held(held)
   status['completed'].append({'split':name, 'manifest':producer.reference(out/name/'run_manifest.json',project)})
   runtime.atomic_json(out/'batch_status.json', status)
  producer.need(producer.load_bank(profile_sha,project) == frozen_bank,
   'Frozen calibration bank changed during continuation')
  for binding in bindings.values():
   runtime.assert_held({str(project/name):value for name,value in binding['files'].items()})
  runtime.assert_held(held)
  status['status'] = 'complete'
  runtime.atomic_json(out/'batch_status.json', status)
 except BaseException as exc:
  status.update(status='failed', error=type(exc).__name__+': '+str(exc))
  runtime.atomic_json(out/'batch_status.json',status)
  raise
 return status


def main(argv=None):
 parser = argparse.ArgumentParser(description=__doc__)
 parser.add_argument('--spec',required=True)
 parser.add_argument('--prior-batch',required=True)
 parser.add_argument('--prior-status-sha256',required=True)
 parser.add_argument('--bank-sha256',required=True)
 parser.add_argument('--output-dir',required=True)
 parser.add_argument('--device',choices=('cpu','cuda'),default='cpu')
 run(parser.parse_args(argv))


if __name__ == '__main__': main()
