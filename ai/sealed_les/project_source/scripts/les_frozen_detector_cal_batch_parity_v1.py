"""CAL-only inference batch equivalence diagnostic; no cache or model selection.

Run inside PROJECT/scripts through the normal shared evaluation backend, after
the exact own detector seal exists. Batch32 is eligible only if all300 presence,
common soft-gate and final-area arrays equal the unchanged per-case reference.
Differences are retained, not rounded, tuned, filtered or retried.
"""
from __future__ import annotations
import argparse, hashlib, json, os, sys, time
from pathlib import Path
for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
    os.environ[key] = '1'
PROJECT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT/'src'), str(PROJECT/'scripts')]
import numpy as np
import torch
import les_runtime as runtime
from plume_wind import detector
from plume_wind.input_pipeline import PlumeInputPipeline, transform_probabilities
import prepare_les_pipeline_cache_batched as producer

def need(ok, message):
    if not ok:
        raise ValueError(message)

def record(path):
    return runtime.file_record(Path(path))

def compare(frames, meta, first, second, parameters, start=0):
    need(first.shape == second.shape == frames.shape and frames.ndim == 4 and frames.shape[1] == 3,
         'Full ordered float32 observed triplets and matching probabilities required')
    need(len(meta) == len(frames) and all(x.dtype == np.float32 and np.isfinite(x).all() for x in (frames,first,second)),
         'Unrounded finite float32 reference and candidate required')
    rows=[]
    for i,m in enumerate(meta):
        a,b = [transform_probabilities(frames[i], (m['source_row'],m['source_col']), values[i],
                 mode='gated',gate_parameters=parameters) for values in (first,second)]
        rows.append({'index':start+i,'presence_identical':bool(a['detected']==b['detected']),
                     'common_gate_identical':bool(np.array_equal(a['gate'],b['gate'])),
                     'final_area_identical':bool(np.array_equal(a['area'],b['area'])),
                     'probability_max_abs_diff':float(np.max(np.abs(first[i]-second[i]))),
                     'common_gate_max_abs_diff':float(np.max(np.abs(a['gate']-b['gate'])))})
    return rows

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--detector-seal',required=True);p.add_argument('--seal-sha256',required=True)
    p.add_argument('--output',required=True);a=p.parse_args()
    need(os.environ.get('PLUME_WIND_LES_JOB_ID') and torch.cuda.is_available(),
         'Original shared GPU evaluation admission required')
    seal=Path(a.detector_seal)
    if not seal.is_absolute():seal=PROJECT/seal
    need(seal.is_file() and not seal.is_symlink() and seal.resolve().is_relative_to(PROJECT)
         and record(seal)['sha256']==a.seal_sha256,'Exact actual own frozen detector seal required')
    out=Path(a.output)
    need(out.is_absolute() and out.parent==PROJECT.parent/'control' and not out.exists(),
         'Fresh direct run CONTROL output only, never a scientific cache')
    sources={rel:record(PROJECT/rel) for rel in ('scripts/les_frozen_detector_cal_batch_parity_v1.py',
        'scripts/prepare_les_pipeline_cache_batched.py','scripts/prepare_les_pipeline_cache.py',
        'src/plume_wind/detector.py','src/plume_wind/nets.py','src/plume_wind/input_pipeline.py',
        'src/plume_wind/gating.py','scripts/les_runtime.py','scripts/verify_les_inputs.py')}
    out.mkdir();started=time.monotonic()
    runtime.atomic_json(out/'START.json',{'job_id':os.environ['PLUME_WIND_LES_JOB_ID'],
        'detector_seal':{'path':seal.relative_to(PROJECT).as_posix(),**record(seal)},
        'split':'les_cal_rb','full_count':300,'sources':sources,'optimizer_updates':0})
    data=runtime.FrozenSplit('les_cal_rb',PROJECT)
    need(len(data)==300 and data.binding['role']=='cal' and data.binding['samples']==300,
         'Only complete frozen CAL_RB300 is admitted')
    pipeline=PlumeInputPipeline(mode='gated',project=PROJECT,detector_seal=str(seal),device='cuda')
    need(pipeline.checkpoint['context']=='three','Actual frozen three-frame detector required')
    before={k:v.detach().cpu().clone() for k,v in pipeline.model.state_dict().items()}
    rows=[];reference_seconds=candidate_seconds=0.
    for start in range(0,300,32):
        end=min(start+32,300)
        frames=np.asarray([data.noisy_frames(i) for i in range(start,end)],dtype=np.float32)
        torch.cuda.synchronize();t=time.monotonic()
        first=np.stack([detector.probability_maps(pipeline.model,f,context='three',device='cuda') for f in frames])
        torch.cuda.synchronize();reference_seconds+=time.monotonic()-t;t=time.monotonic()
        second=producer.probability_batch(pipeline.model,frames,batch_size=32,context='three',device='cuda')
        torch.cuda.synchronize();candidate_seconds+=time.monotonic()-t
        rows.extend(compare(frames,data.meta[start:end],first,second,pipeline.parameters,start))
    need([r['index'] for r in rows]==list(range(300)),'Every original CAL index must be retained')
    need(all(torch.equal(v.detach().cpu(),before[k]) for k,v in pipeline.model.state_dict().items()),
         'Detector state changed during inference')
    data.verify_held();pipeline.verify()
    need(record(seal)['sha256']==a.seal_sha256 and all(record(PROJECT/rel)==expected for rel,expected in sources.items()),
         'Bound seal/source/input changed; no expected hash refresh')
    differing={key:sum(not row[key] for row in rows) for key in
        ('presence_identical','common_gate_identical','final_area_identical')}
    result={'schema':'plume_wind_actual_frozen_CAL_batch_parity_v1','status':'complete',
        'job_id':os.environ['PLUME_WIND_LES_JOB_ID'],'detector_seal':{'path':seal.relative_to(PROJECT).as_posix(),**record(seal)},
        'detector_profile':pipeline.profile,'input_binding':data.binding,'sources':sources,'full_count':300,
        'batch32_eligible':all(n==0 for n in differing.values()),'different_cases':differing,
        'if_ineligible':'Use original per-case batch1 in fresh canonical cache namespaces; never tune, round or filter probabilities.',
        'per_case':rows,'reference':'Original detector.probability_maps percase FP32',
        'candidate':'Reviewed original-normalization GroupNorm UNet32 batch32 FP32',
        'reference_forward_seconds':reference_seconds,'candidate_forward_seconds':candidate_seconds,
        'wall_seconds':time.monotonic()-started,'optimizer_updates':0,'labels_used_for_parity':False,
        'training_or_validation_selection':False,'scientific_cache_writes':0,'model_state_unchanged':True,
        'torch':str(torch.__version__),'AMP':False,'cudnn_allow_tf32':torch.backends.cudnn.allow_tf32,
        'matmul_allow_tf32':torch.backends.cuda.matmul.allow_tf32}
    runtime.atomic_json(out/'COMPLETE.json',result)
    print(json.dumps({'status':'complete','batch32_eligible':result['batch32_eligible'],
                      'different_cases':differing,'result':str(out/'COMPLETE.json'),'record':record(out/'COMPLETE.json')}),flush=True)

if __name__=='__main__':main()
