"""Actual GPU synthesis plus model training throughput on accepted train only.

Waits for the first accepted new train source. All benchmark weights are
discarded; this measures packing and is never a model-choice experiment.
"""
from __future__ import annotations
import argparse
import json
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
    os.environ[key] = '1'


def worker(root, device, number, group, barrier):
    import torch
    root = Path(root)
    sys.path.insert(0, str(root/'data'))
    from gpu_synthesis import OnTheFlySampler
    from velocity_net import VelocityFieldNet, velocity_loss
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.cuda.set_device(device)
    uuid = str(torch.cuda.get_device_properties(device).uuid)
    if not uuid.startswith('GPU-'): uuid = 'GPU-'+uuid
    job = f'actual_training_pipeline_p{group}_w{number}'
    ledger = root/'control/gpu_jobs.jsonl'
    def event(kind):
        with ledger.open('a') as f:
            f.write(json.dumps({'event': kind, 'time_unix': time.time(), 'pid': os.getpid(),
                               'stage': 'eval', 'device': uuid, 'job_id': job})+'\n')
    event('start')
    record = {'workers': group, 'worker': number, 'device': device, 'batch_size': 16, 'flow_updates': 12,
              'train_only': True, 'model_choice': False, 'benchmark_weights_discarded': True}
    try:
        sampler = OnTheFlySampler(root, role='train', device=device, seed=7917+number,
                                  field_gib=8, new_only=True, statistical_fraction=.25)
        model = VelocityFieldNet(flow_updates=12).to(device)
        model.load_raft_initialiser(root/'interval/capsules/selected_cc501528b6bb9755/weights/flow/best.pt')
        opt = torch.optim.AdamW(model.parameters(), lr=1e-5)
        def step():
            if (root/'control/STOP_GPU').exists() or (root/'STOP_GPU').exists():
                raise RuntimeError('Whole project budget stop')
            batch = sampler.batch(16, training=True)
            opt.zero_grad(set_to_none=True)
            with torch.autocast(device_type='cuda', dtype=torch.bfloat16):
                p = model(batch['noisy'], batch['dt_s'], batch['gsd_m'])
            loss, _ = velocity_loss(p, batch)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
            opt.step()
        barrier.wait(timeout=120)
        for _ in range(2): step()
        torch.cuda.synchronize(device)
        barrier.wait(timeout=120)
        torch.cuda.reset_peak_memory_stats(device)
        started = time.time()
        for _ in range(3): step()
        torch.cuda.synchronize(device)
        seconds = time.time()-started
        record.update(status='PASS', seconds_per_step=seconds/3, sequences_per_second=48/seconds,
                      peak_allocated_gib=torch.cuda.max_memory_allocated(device)/1024**3,
                      source_ids=[x['run_id'] for x in sampler.catalog.rows])
    except BaseException as exc:
        record.update(status='FAILED', error=repr(exc), traceback=traceback.format_exc())
        raise
    finally:
        (root/'model/pipeline_benchmark'/f'p{group}_w{number}.json').write_text(json.dumps(record, indent=2)+'\n')
        event('end')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--device', default='cuda:0')
    a = p.parse_args()
    root = a.root.resolve()
    folder = root/'model/pipeline_benchmark'
    folder.mkdir(exist_ok=False)
    while True:
        if (root/'control/STOP_GPU').exists() or (root/'STOP_GPU').exists():
            raise RuntimeError('Whole project budget stop; benchmark not admitted')
        manifest = root/'data/LES_SOURCES.json'
        sources = json.loads(manifest.read_text())['sources'] if manifest.is_file() else []
        if any(s['role'] == 'train' and s.get('accepted') and s.get('origin') == 'v4' for s in sources):
            break
        time.sleep(15)
    # This was separately admitted by the parent while Stage2/3 still waits for
    # six cal runs. Refuse if actual card memory has since filled above25GiB.
    physical = int(a.device.split(':')[-1])
    while True:
        used = float(subprocess.check_output(['nvidia-smi', f'--id={physical}', '--query-gpu=memory.used', '--format=csv,noheader,nounits'], text=True).strip())/1024
        if used <= 25: break
        if (root/'control/STOP_GPU').exists(): raise RuntimeError('GPU budget stop')
        time.sleep(15)
    context = mp.get_context('spawn')
    results = []
    for count in (1, 2, 3):
        barrier = context.Barrier(count)
        processes = [context.Process(target=worker, args=(str(root), a.device, i, count, barrier)) for i in range(count)]
        for process in processes: process.start()
        for process in processes: process.join()
        records = [json.loads((folder/f'p{count}_w{i}.json').read_text()) for i in range(count)]
        if any(p.exitcode != 0 for p in processes):
            raise RuntimeError('Actual training pipeline benchmark failed; see child traceback')
        result = {'workers': count, 'records': records,
                  'aggregate_sequences_per_second': sum(r['sequences_per_second'] for r in records),
                  'aggregate_optimizer_steps_per_second': sum(1/r['seconds_per_step'] for r in records)}
        result['three_final_20k_seed_card_hours_excluding_calibration'] = 60000/result['aggregate_optimizer_steps_per_second']/3600
        results.append(result)
        print(json.dumps(result), flush=True)
    (folder/'COMPLETE.json').write_text(json.dumps({'status': 'complete', 'results': results,
        'cal2_or_val2_or_test2_used': False, 'choice_uses_benchmark': False}, indent=2)+'\n')


if __name__ == '__main__': main()
