"""Candidate: two original full CAL_RB300 nonfit waves, then exact parity.

The first predeclared gated_reference_raw profile is used, never a winner.
No calibration bank is created, fitted, changed or copied by this entry.
"""
from __future__ import annotations
import argparse
import csv
import datetime
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import traceback

ROOT = Path('/home/kimminje/SPACE_AI/runs/20261114_plume_wind_les')
PROJECT = ROOT/'plume_wind'
HELPER_SHA = '43df42645a4eae055848c122ca37ee3f8de1ef7067e153dbb1afc2af9bf0ee2f'
SCOPE_SHA = '19e63ac89d081d194871ae2b5d44e8435d4d47c2c7e2d515cf70e6969ba25e8a'
DETECTOR_SHA = '1e365aedf4cf42373a396deacff61c5cac17135c4ab244a3d05979fa71b8d1b7'
RAFT_PATH = 'outputs/v2/e06_large_data8000_plume09_30k/best.pt'
RAFT_SHA = '9e1cf33913e606e7482b22fd6912ebe35a684a111c9a816388dbba8d7f99ab44'
RECIPES = ('finetune','scratch','mixed')

def need(condition,message):
    if not condition: raise RuntimeError(message)
def sha(path):
    with Path(path).open('rb') as stream: return hashlib.file_digest(stream,'sha256').hexdigest()
def read(path): return json.loads(Path(path).read_text())
def ref(path): return {'path':str(path),'sha256':sha(path),'bytes':Path(path).stat().st_size}
def utc(): return datetime.datetime.now(datetime.timezone.utc).isoformat()
def new(path,value):
    path = Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x') as stream:
        json.dump(value,stream,sort_keys=True,indent=1,allow_nan=False);stream.write('\n');stream.flush();os.fsync(stream.fileno())

def checked(value,root=ROOT):
    path = Path(value['path'])
    if not path.is_absolute(): path = root/path
    need(path.resolve()==path and path.is_relative_to(root) and not path.is_symlink(),'Ordinary in-run evidence required')
    need(sha(path)==value['sha256'] and path.stat().st_size==value['bytes'],'Pinned evidence changed: '+str(path))
    return path

def load_helper():
    path = ROOT/'control/les_eval_byte_guard_v1.py'
    need(path.resolve()==path and not path.is_symlink() and sha(path)==HELPER_SHA,'Exact separately reviewed helper43df required')
    sys.path.insert(0,str(ROOT/'control')); helper=importlib.import_module('les_eval_byte_guard_v1')
    need(Path(helper.__file__).resolve()==path,'Helper import did not use reviewed ordinary file')
    return helper

def check_spec(spec,project=PROJECT):
    need(spec.get('schema')=='plume_wind_les_pipeline_spec_v1' and spec.get('mode')=='gated','First profile must retain canonical gated mode')
    flow=spec['flow']
    need(flow.get('method')=='raft' and flow.get('checkpoint')==RAFT_PATH and not flow.get('denoiser'),
         'Only the predeclared fixed E06 raw reference profile is eligible')
    need(flow.get('bin','none')=='none' and flow.get('speed_policy','none')=='none'
         and flow.get('raft_resize','checkpoint')=='checkpoint','Keep original native geometry/reference policies')
    need(flow.get('confidence')=={'policy':'gated_background_v2'},'RAW reference confidence has no DN alpha')
    need(spec.get('detector_seal')=='outputs/les/detector/selection_seal.json','Canonical detector is required')
    for field,prefix,task in (('mass_denoisers','DN','denoise'),('regressors','RG','regress')):
        expected={prefix+'_'+recipe:'outputs/les/pipeline_aux/m3_primary7_full12_v1_s7_gated_'+recipe+'_'+task+'/best.pt'
                  for recipe in RECIPES}
        need(spec.get(field)==expected,'Keep the full DN3/RG3 cross-recipe aliases: '+field)
    need(spec.get('sectional',True) is True,'All original sectional methods must remain enabled')

def original_dead(identity):
    path=Path('/proc')/str(identity['pid'])/'stat'
    try:parts=path.read_text().split(') ',1)[1].split()
    except FileNotFoundError:return True
    return int(parts[19])!=identity['start_ticks'] or parts[0] in ('Z','X')

def check_closed_rows(branch,document,end,dead=original_dead):
    need(document.get('status')=='branch_nine_models_complete' and document.get('branch')==branch
         and document.get('test_only') is False,'Original normal branch COMPLETE required')
    operations=document.get('external_operations')
    need(isinstance(operations,dict) and operations and all(value is False for value in operations.values()),'Unexpected external operation')
    expected={'m3_primary7_full12_v1_s7_'+branch+'_'+recipe+'_'+task:(recipe,task)
              for recipe in RECIPES for task in ('denoise','vel','regress')}
    rows=document['completed_this_execution']
    need(len(rows)==9 and {row['node']['name'] for row in rows}==set(expected),'All nine exact original models required per branch')
    for row in rows:
        need(row['node']['branch']==branch and (row['node']['recipe'],row['node']['task'])==expected[row['node']['name']]
             and row['node']['gpu']==(0 if branch=='gated' else 1)
             and row['status']=='complete' and row['backend']['returncode']==0
             and row['backend']['state']['status']=='complete' and row.get('actual_model'),
             'Failed/partial/foreign C18 model cannot enter parity')
    need(end['returncode']==0 and end['all_pins_unchanged'] is True and end['automatic_retry'] is False
         and end['launch']['branch']==branch and dead(end['launch']['process']),
         'Original supervisor normal END and dead original branch owner required')

def authority(path,expected,helper):
    path=Path(path);need(path.parent==ROOT/'control' and not path.is_symlink() and sha(path)==expected,'Exact Root parity GO required')
    value=read(path)
    need(value.get('schema')=='plume_wind_eval_byte_CAL_parity_GO_v1' and value.get('approved') is True
         and value.get('logical_profile')=='gated_reference_raw' and value.get('split')=='les_cal_rb'
         and value.get('samples')==300,'Full fixed first-profile CAL_RB300 parity only')
    need(all(value.get(key) is False for key in ('training_allowed','fit_allowed','protected_inference_allowed','new_data_allowed')),
         'No training, fit, protected inference or data generation')
    required={str(ROOT/name) for name in helper.REQUIRED_SOURCE_RELATIVES
              if name!='plume_wind/scripts/les_pipeline_guarded_batch_v1.py'}
    required|={str(PROJECT/'scripts/les_byte_guard_cal_parity_v1.py'),str(PROJECT/'src/plume_wind/v3.py')}
    need(required<=value['source_files'].keys(),'Explicit parity/helper/original producer/accessor source closure required')
    need(value['source_files'][str(ROOT/'control/les_eval_byte_guard_v1.py')]==HELPER_SHA,'Helper version changed')
    for source,digest in value['source_files'].items():
        p=Path(source);need(p.resolve()==p and p.is_relative_to(ROOT) and not p.is_symlink() and sha(p)==digest,'Source closure changed')
    scope=checked(value['scope']);need(sha(scope)==SCOPE_SHA,'Pre-outcome scope must remain fixed')
    scope_value=read(scope)
    need(scope_value['proposed_distinct_flow_profiles'][0]['logical_id']=='gated_reference_raw','The first predetermined profile changed')
    spec_path=checked(value['spec']);need(spec_path.is_relative_to(PROJECT/'configs'),'Actual spec must belong to this project')
    check_spec(read(spec_path))
    need(sha(PROJECT/'outputs/les/detector/selection_seal.json')==DETECTOR_SHA
         and sha(PROJECT/RAFT_PATH)==RAFT_SHA,'Canonical detector or fixed reference flow changed')
    for branch in ('gated','ungated'):
        refs=value['C18_branch_receipts'][branch]
        check_closed_rows(branch,read(checked(refs['complete'])),read(checked(refs['normal_END'])))
    need(value['device'] in ('cpu','cuda'),'Explicit device required')
    if value['device']=='cuda':need(os.environ.get('PLUME_WIND_LES_JOB_ID'),'Shared single-card backend is required')
    return value,spec_path

def weights(state):
    # Actual loaded values only; no model/data-provenance memoization.
    import torch
    result=[]
    for model in state['_reuse_models']:
        need(all(not layer.training for layer in model.modules()),'Every actual model must remain in eval mode')
        tensors=[]
        for kind,items in (('parameter',model.named_parameters()),('buffer',model.named_buffers())):
            for name,tensor in items:
                raw=tensor.detach().contiguous().reshape(-1).view(torch.uint8).cpu().numpy().tobytes()
                tensors.append({'kind':kind,'name':name,'dtype':str(tensor.dtype),'shape':list(tensor.shape),
                                'sha256':hashlib.sha256(raw).hexdigest()})
        result.append({'class':type(model).__module__+'.'+type(model).__qualname__,'tensors':tensors})
    return result

def need_absent_bank(producer,profile_sha):
    path=producer.bank_path(profile_sha,PROJECT)
    need(not path.exists() and not path.with_name(path.name+'.lock').exists(),'CAL bank/fit lock must remain absent before and after each wave')

def one_wave(producer,spec,device,folder):
    state=producer.construct(spec,device);profile=state['profile'];profile_sha=state['profile_sha256']
    need(not profile['diagnostic_only'] and profile['specification']['mode']=='gated','Ordinary canonical profile required')
    need_absent_bank(producer,profile_sha);initial_weights=weights(state)
    args=SimpleNamespace(spec=str(spec),split='les_cal_rb',output_dir=str(folder),device=device,stage='C',
                         mask_stage='M3_byte_parity',fit=False,only=None,final=False,operation_id=None)
    producer.execute(args,preconstructed_state=state)
    need(weights(state)==initial_weights,'Actual loaded model tensors changed during original wave')
    facts=producer.runtime.FrozenSplit('les_cal_rb')
    need(len(facts)==300 and facts.binding['role']=='cal','Every ordered CAL sample is mandatory')
    validated=producer.validate_wave(folder,facts)
    expected=producer.method_keys(profile)
    need(len(validated)==len(expected) and [row['record']['key'] for row in validated]==list(expected),
         'Every raw full-grid method must be validated in original order')
    need_absent_bank(producer,profile_sha)
    return {'profile':profile,'profile_sha256':profile_sha,'loaded_weight_values':initial_weights,
            'binding':facts.binding,'truth':facts.truth,'methods':list(expected)}

def array_equal(left,right,label):
    import numpy as np
    need(left.dtype==right.dtype and left.shape==right.shape and np.array_equal(left,right,equal_nan=True),
         'Exact dtype/shape/equal_nan array parity failed: '+label)

def compare_waves(left,right,left_meta,right_meta,calibration_factor):
    import numpy as np
    need(left_meta['profile']==right_meta['profile'] and left_meta['profile_sha256']==right_meta['profile_sha256']
         and left_meta['binding']==right_meta['binding'] and left_meta['methods']==right_meta['methods'],
         'Actual profile/full population/order differs')
    need(left_meta['loaded_weight_values']==right_meta['loaded_weight_values'],'Actual loaded model values differ')
    array_equal(np.asarray(left_meta['truth']),np.asarray(right_meta['truth']),'CAL truth')
    left_doc,right_doc=read(left/'results.json'),read(right/'results.json')
    need(left_doc['calibration_bank'] is right_doc['calibration_bank'] is None,'No bank may be fitted or reused')
    need(left_doc['final'] is right_doc['final'] is False and left_doc['only'] is right_doc['only'] is None,
         'Raw all-method nonfinal evaluation only')
    need(left_doc['records']==right_doc['records'],'All Q records, counts, no-output, subsets/GSD and seven tolerances must match')
    need(read(left/'processing.json')==read(right/'processing.json'),'Detector/G/final area processing differs')
    for name in ('detections.npy',):
        array_equal(np.load(left/name,allow_pickle=False),np.load(right/name,allow_pickle=False),name)
    expected={f'{index:04d}.npz' for index in range(300)}
    need({p.name for p in (left/'observed_fields').glob('*.npz')}==expected
         =={p.name for p in (right/'observed_fields').glob('*.npz')},'Every full CAL observed-field output is required')
    arrays=0
    for name in sorted(expected):
        with np.load(left/'observed_fields'/name,allow_pickle=False) as a,np.load(right/'observed_fields'/name,allow_pickle=False) as b:
            need(set(a.files)==set(b.files),'Observed-field array inventory differs')
            for key in a.files:array_equal(a[key],b[key],name+':'+key);arrays+=1
    confidence={p.name for p in (left/'confidence').glob('*.json')}
    need(confidence=={p.name for p in (right/'confidence').glob('*.json')},'Confidence context population differs')
    for name in confidence:need(read(left/'confidence'/name)==read(right/'confidence'/name),'Confidence context differs')
    factors={}
    for record in left_doc['records']:
        csv_name=record['prediction_csv']
        with (left/csv_name).open(newline='') as stream:a=list(csv.DictReader(stream))
        with (right/csv_name).open(newline='') as stream:b=list(csv.DictReader(stream))
        need(a==b and len(a)==300 and [int(row['index']) for row in a]==list(range(300)),'Complete prediction CSV values/order differ')
        x=np.asarray([float(row['emission_estimate_kgph']) for row in a],dtype=np.float64)
        y=np.asarray([float(row['emission_estimate_kgph']) for row in b],dtype=np.float64)
        array_equal(x,y,record['key']); fa=float(calibration_factor(x,left_meta['truth']));fb=float(calibration_factor(y,right_meta['truth']))
        need(fa==fb and math.isfinite(fa) and fa>0,'Original full CAL calibration_factor differs or is unusable')
        factors[record['key']]={'factor':fa,'samples':300,'valid_positive_predictions':int(np.count_nonzero(np.isfinite(x)&(x>0)))}
    need(set(factors)==set(left_meta['methods']),'Every raw method coefficient must be compared')
    return {'samples':300,'methods':len(factors),'observed_arrays':arrays,'exact_equal_nan':True,
            'coefficients_computed_without_bank_publication':factors,'loaded_weight_values':left_meta['loaded_weight_values'],
            'profile_sha256':left_meta['profile_sha256'],'input_binding':left_meta['binding'],
            'tolerances':[.10,.15,.20,.25,.30,.40,.50],'all_methods_counts_no_output_and_subsets_equal':True}

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--go',required=True);parser.add_argument('--sha256',required=True)
    args=parser.parse_args(argv);helper=load_helper();go,spec=authority(args.go,args.sha256,helper)
    out=Path(go['output_directory']);receipt=ROOT/go['receipt_directory']
    need(out.resolve()==out and out.is_relative_to(PROJECT/'outputs/les/results') and not out.exists(),'Fresh ordinary output directory required')
    need(receipt.parent==ROOT/'control' and not receipt.exists(),'Fresh Root-reviewed parity receipt required')
    out.mkdir(parents=True);receipt.mkdir();session=None
    new(receipt/'START.json',{'utc':utc(),'GO':ref(args.go),'logical_profile':'gated_reference_raw','spec':ref(spec),
        'full_N':300,'fit':False,'final':False,'automatic_retry':False,'external_operations':{'training':False,'protected':False,'data_generation':False}})
    try:
        sys.path[:0]=[str(PROJECT/'src'),str(PROJECT/'scripts')]
        producer=importlib.import_module('les_pipeline')
        need(tuple(producer.physics.THRESHOLDS)==(.10,.15,.20,.25,.30,.40,.50),'Original seven tolerances changed')
        unguarded=one_wave(producer,spec,go['device'],out/'original')
        new(receipt/'ORIGINAL_WAVE_VALIDATED.json',{'utc':utc(),'manifest':ref(out/'original/run_manifest.json'),
            'profile_sha256':unguarded['profile_sha256'],'loaded_weight_values':unguarded['loaded_weight_values'],'full_N':300})
        authority(args.go,args.sha256,helper)
        session=helper.ByteSession(PROJECT,go['whitelist'])
        with session:guarded=one_wave(producer,spec,go['device'],out/'guarded')
        need(session.status=='verified' and session.restored,'Full byte-session original/FD END and alias restoration required')
        authority(args.go,args.sha256,helper)
        result=compare_waves(out/'original',out/'guarded',unguarded,guarded,producer.physics.calibration_factor)
        need_absent_bank(producer,result['profile_sha256']);authority(args.go,args.sha256,helper)
        new(receipt/'END_VERIFIED.json',{'utc':utc(),'status':'complete_exact_full_CAL_RB300_nonfit_parity',
            'GO':ref(args.go),'result':result,'byte_session':session.report(),
            'calibration_bank_created_or_changed':False,'external_operations':{'training':False,'protected':False,'data_generation':False},
            'original_manifest':ref(out/'original/run_manifest.json'),'guarded_manifest':ref(out/'guarded/run_manifest.json')})
    except BaseException as exc:
        new(receipt/'FAILED_PRESERVED.json',{'utc':utc(),'error':repr(exc),'traceback':traceback.format_exc(),
            'byte_session':None if session is None else session.report(),'automatic_retry':False})
        raise

if __name__=='__main__':main()
