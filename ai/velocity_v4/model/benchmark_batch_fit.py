"""Largest-batch/packing qualification on accepted train sources only.

All optimiser steps and weights are discarded. GPU padding represents a full
4GiB resident field bank, so a small first accepted tracer cannot hide the
production memory requirement. No model/validation performance is selected.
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

for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'): os.environ[key] = '1'


def memory_used(device):
    index = device.split(':')[-1]
    return float(subprocess.check_output(['nvidia-smi', '--id='+index, '--query-gpu=memory.used',
                    '--format=csv,noheader,nounits'], text=True).strip())/1024


def worker(root, device, batch_size, packing, number, barrier, timed):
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
    job = f'v4_batchfit_b{batch_size}_p{packing}_w{number}'
    folder = root/'model/batch_fit_benchmark'
    def event(kind):
        with (root/'control/gpu_jobs.jsonl').open('a') as f:
            f.write(json.dumps({'event': kind, 'time_unix': time.time(), 'pid': os.getpid(),
                               'stage': 'eval', 'device': uuid, 'job_id': job})+'\n')
    record = {'batch_size': batch_size, 'packing': packing, 'worker': number, 'flow_updates': 12,
              'resident_field_limit_gib': 4., 'full_field_memory_padding': True,
              'source_role': 'train', 'calibration_or_validation_read': False,
              'weights_discarded': True, 'loss_validity': 'all3terms column*valid'}
    event('start')
    try:
        sampler = OnTheFlySampler(root, role='train', device=device, seed=9847+number, field_gib=4., new_only=True)
        # Use the largest currently accepted source; padding covers later larger
        # populations regardless of how many raw sources have arrived so far.
        largest = max(range(len(sampler.catalog.rows)), key=lambda i: sum(x['bytes'] for k, x in
                      sampler.catalog.rows[i].get('files', {}).items() if k in ('column.npy','flux_x.npy','flux_y.npy')))
        first = sampler.batch(batch_size, training=True, source_index=largest)
        pad_bytes = max(0, int(4*1024**3)-sampler.fields.bytes)
        padding = torch.empty(pad_bytes, dtype=torch.uint8, device=device)
        padding.zero_()
        model = VelocityFieldNet(flow_updates=12).to(device)
        model.load_raft_initialiser(root/'interval/capsules/selected_cc501528b6bb9755/weights/flow/best.pt')
        opt = torch.optim.AdamW(model.parameters(), lr=1e-5)
        def step():
            if (root/'control/STOP_GPU').exists() or (root/'STOP_GPU').exists(): raise RuntimeError('Whole-project GPU stop')
            batch = sampler.batch(batch_size, training=True, source_index=largest)
            opt.zero_grad(set_to_none=True)
            with torch.autocast(device_type='cuda', dtype=torch.bfloat16): prediction = model(batch['noisy'], batch['dt_s'], batch['gsd_m'])
            loss, _ = velocity_loss(prediction, batch)
            if not torch.isfinite(loss): raise RuntimeError('Nonfinite discarded training benchmark loss')
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
            opt.step()
        barrier.wait(timeout=180)
        for _ in range(2): step()
        torch.cuda.synchronize(device)
        barrier.wait(timeout=180)
        torch.cuda.reset_peak_memory_stats(device)
        start = time.time()
        for _ in range(timed): step()
        torch.cuda.synchronize(device)
        elapsed = time.time()-start
        record.update(status='PASS', seconds_per_step=elapsed/timed, sequences_per_second=batch_size*timed/elapsed,
                      peak_allocated_gib=torch.cuda.max_memory_allocated(device)/1024**3,
                      peak_reserved_gib=torch.cuda.max_memory_reserved(device)/1024**3,
                      field_padding_gib=pad_bytes/1024**3, source_id=sampler.catalog.rows[largest]['run_id'])
    except BaseException as exc:
        record.update(status='FAILED', exception=repr(exc), traceback=traceback.format_exc())
        raise
    finally:
        (folder/f'b{batch_size}_p{packing}_w{number}.json').write_text(json.dumps(record, indent=2)+'\n')
        event('end')


def group(root, device, batch, packing, timed, predicted_gib=None):
    folder = root/'model/batch_fit_benchmark'
    if predicted_gib is not None:
        used = memory_used(device)
        if predicted_gib > 75 or used+predicted_gib > 90:
            result = {'status': 'SKIPPED_MEMORY_FORECAST', 'batch_size': batch, 'packing': packing,
                      'predicted_owned_gib': predicted_gib, 'current_other_used_gib': used,
                      'owned_cap_gib': 75, 'total_admission_cap_gib': 90, 'no_oom_probe': True}
            (folder/f'b{batch}_p{packing}.json').write_text(json.dumps(result, indent=2)+'\n')
            print(json.dumps(result), flush=True)
            return result
    context = mp.get_context('spawn')
    barrier = context.Barrier(packing)
    processes = [context.Process(target=worker, args=(str(root), device, batch, packing, i, barrier, timed)) for i in range(packing)]
    for process in processes: process.start()
    for process in processes: process.join()
    records = [json.loads((folder/f'b{batch}_p{packing}_w{i}.json').read_text()) for i in range(packing)]
    if any(p.exitcode != 0 for p in processes): raise RuntimeError('Bounded training benchmark failed; preserve child logs')
    result = {'status': 'PASS', 'batch_size': batch, 'packing': packing, 'records': records,
              'aggregate_sequences_per_second': sum(r['sequences_per_second'] for r in records),
              'aggregate_optimizer_steps_per_second': sum(1/r['seconds_per_step'] for r in records),
              'owned_allocated_peak_sum_gib': sum(r['peak_allocated_gib'] for r in records),
              'owned_reserved_peak_sum_gib': sum(r['peak_reserved_gib'] for r in records)}
    result['three_seed_20k_card_hours_excluding_calibration'] = 60000/result['aggregate_optimizer_steps_per_second']/3600
    (folder/f'b{batch}_p{packing}.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result), flush=True)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--device', default='cuda:1')
    p.add_argument('--timed', type=int, default=5)
    a = p.parse_args()
    root = a.root.resolve()
    folder = root/'model/batch_fit_benchmark'
    folder.mkdir(exist_ok=False)
    if (root/'control/STOP_GPU').exists(): raise RuntimeError('Whole-project GPU stop')
    records = []
    # B16x3 control uses a conservative full4GiB bank, unlike the original
    # small-first-source measurement. All actual worker jobs use the same loss.
    control = group(root, a.device, 16, 1, a.timed)
    records.append(control)
    records.append(group(root, a.device, 16, 3, a.timed,
                         3*(max(r['peak_reserved_gib'] for r in control['records'])+.8)))
    for batch in (24, 32):
        single = group(root, a.device, batch, 1, a.timed)
        records.append(single)
        bound = max(r['peak_reserved_gib'] for r in single['records'])+.8
        for packing in (2, 3): records.append(group(root, a.device, batch, packing, a.timed, packing*bound))
    passed = [r for r in records if r['status'] == 'PASS']
    best = max(passed, key=lambda r: (r['aggregate_sequences_per_second'], r['batch_size']))
    result = {'status': 'complete', 'records': records, 'effective_best': best,
              'choice_rule': 'maximum aggregate sequence throughput among safely fitting batch/packing configurations',
              'before_cal2_scientific_model_choice': True, 'no_eval_data_or_model_choice': True,
              'field_limit_gib_for_production': 4, 'owned_vram_cap_gib': 75,
              'three_final_seeds_optimizer_steps_each': 20000}
    (folder/'COMPLETE.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps({'status': 'complete', 'recommended_batch': best['batch_size'], 'recommended_packing': best['packing'],
                      'aggregate_sequences_per_second': best['aggregate_sequences_per_second']}), flush=True)


if __name__ == '__main__': main()
