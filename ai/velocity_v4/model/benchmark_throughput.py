"""Synthetic GPU architecture/packing benchmark; no scientific data or choice.

Synthetic optimiser steps are discarded. Design choice remains cal2 velocity
only; this tool measures feasibility, memory and simulated training throughput.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
from pathlib import Path
import time
import traceback

for name in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
    os.environ[name] = '1'


def worker(root, device, batch_size, updates, worker_index, run_name, barrier, warmup, timed):
    import torch
    from velocity_net import VelocityFieldNet, velocity_loss, predicted_flux
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.cuda.set_device(device)
    uuid = str(torch.cuda.get_device_properties(device).uuid)
    if not uuid.startswith('GPU-'):
        uuid = 'GPU-'+uuid
    root = Path(root)
    folder = root / 'model/throughput'
    folder.mkdir(exist_ok=True)
    ledger = root / 'control/gpu_jobs.jsonl'
    job = f'model_benchmark_{run_name}_w{worker_index}'
    def event(kind):
        with ledger.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'event': kind, 'time_unix': time.time(), 'pid': os.getpid(), 'stage': 'eval',
                               'device': uuid, 'job_id': job})+'\n')
    result = {'batch_size': batch_size, 'flow_updates': updates, 'worker_index': worker_index,
              'run_name': run_name, 'no_scientific_data': True, 'synthetic_optimizer_steps_discarded': True}
    event('start')
    try:
        torch.manual_seed(17290+worker_index)
        model = VelocityFieldNet(width=32, flow_updates=updates).to(device)
        optimizer = torch.optim.AdamW(model.parameters(), lr=1e-5)
        maps = torch.randn(batch_size, 3, 128, 128, device=device)*100
        dt = torch.ones(batch_size, 2, device=device)*20
        gsd = torch.ones(batch_size, device=device)*25
        target = torch.ones(batch_size, 2, 128, 128, device=device)*torch.tensor([3., 4.], device=device)[None, :, None, None]
        column = torch.ones(batch_size, 128, 128, device=device)*1e-4
        axis = torch.tensor([[.6, .8]], device=device).expand(batch_size, -1)
        index = torch.arange(128, device=device)[None, None].expand(batch_size, 128, 128).to(torch.int16)
        truth = {'velocity': target, 'column': column, 'valid': column > 0,
                 'global_velocity': torch.tensor([[3., 4.]], device=device).expand(batch_size, -1),
                 'transect_axis': axis, 'transect_index': index, 'gsd_m': gsd,
                 'emission_kgph': torch.ones(batch_size, device=device)*200}
        truth['transect_flux'] = predicted_flux(target, column, axis, index, gsd, 184)
        def step():
            optimizer.zero_grad(set_to_none=True)
            with torch.autocast(device_type='cuda', dtype=torch.bfloat16):
                prediction = model(maps, dt, gsd)
            loss, _ = velocity_loss(prediction, truth)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
            optimizer.step()
        barrier.wait(timeout=120)
        for _ in range(warmup):
            step()
        torch.cuda.synchronize(device)
        barrier.wait(timeout=120)
        torch.cuda.reset_peak_memory_stats(device)
        started = time.time()
        for _ in range(timed):
            step()
        torch.cuda.synchronize(device)
        elapsed = time.time()-started
        result.update(status='PASS', timed_steps=timed, elapsed_seconds=elapsed,
                      seconds_per_step=elapsed/timed, sequences_per_second=batch_size*timed/elapsed,
                      peak_allocated_gib=torch.cuda.max_memory_allocated(device)/1024**3,
                      peak_reserved_gib=torch.cuda.max_memory_reserved(device)/1024**3)
    except BaseException as exc:
        result.update(status='FAILED', exception=repr(exc), traceback=traceback.format_exc())
        raise
    finally:
        (folder / (run_name+f'_worker{worker_index}.json')).write_text(json.dumps(result, indent=2)+'\n')
        event('end')


def group(root, device, b, updates, count, name, warmup, timed):
    context = mp.get_context('spawn')
    barrier = context.Barrier(count)
    processes = [context.Process(target=worker, args=(str(root), device, b, updates, i, name, barrier, warmup, timed))
                 for i in range(count)]
    started = time.time()
    for process in processes:
        process.start()
    for process in processes:
        process.join()
    records = [json.loads((root / 'model/throughput' / (name+f'_worker{i}.json')).read_text()) for i in range(count)]
    result = {'name': name, 'workers_on_one_physical_card': count, 'batch_size': b, 'flow_updates': updates,
              'records': records, 'exitcodes': [p.exitcode for p in processes], 'elapsed_seconds_including_setup': time.time()-started}
    if all(r['status'] == 'PASS' for r in records):
        result['status'] = 'PASS'
        result['aggregate_sequences_per_second'] = sum(r['sequences_per_second'] for r in records)
        result['aggregate_optimizer_steps_per_second'] = sum(1/r['seconds_per_step'] for r in records)
        result['three_final_20k_seed_card_hours_forecast'] = 60000/result['aggregate_optimizer_steps_per_second']/3600
        result['three_final_plus_two_2k_checkpoint_card_hours_forecast'] = 64000/result['aggregate_optimizer_steps_per_second']/3600
        result['sum_peak_allocated_gib'] = sum(r['peak_allocated_gib'] for r in records)
    else:
        result['status'] = 'FAILED'
    (root / 'model/throughput' / (name+'.json')).write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result), flush=True)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--device', default='cuda:0')
    p.add_argument('--warmup', type=int, default=2)
    p.add_argument('--timed', type=int, default=3)
    a = p.parse_args()
    root = a.root.resolve()
    folder = root / 'model/throughput'
    folder.mkdir(exist_ok=True)
    if (folder / 'BENCHMARK_STARTED.json').exists():
        raise FileExistsError('Preserve previous synthetic benchmark evidence')
    (folder / 'BENCHMARK_STARTED.json').write_text(json.dumps({'unix': time.time(), 'device': a.device,
        'no_scientific_data': True, 'batch_sizes': [4, 8, 16], 'flow_updates': [4, 6, 12]})+'\n')
    records = []
    for updates in (4, 6, 12):
        for b in (4, 8, 16):
            records.append(group(root, a.device, b, updates, 1, f'b{b}_u{updates}_p1', a.warmup, a.timed))
    passing = [r for r in records if r['status'] == 'PASS' and r['sum_peak_allocated_gib']*3 <= 43.]
    if not passing:
        raise RuntimeError('No safe three-worker benchmark configuration')
    # Packing is a throughput experiment only; scientific design/model choice
    # still uses cal2. Use the largest measured batch that fits three workers,
    # then the most sequence-efficient update count within that batch.
    b = max(r['batch_size'] for r in passing)
    candidate = max((r for r in passing if r['batch_size'] == b), key=lambda r: r['aggregate_sequences_per_second'])
    for count in (2, 3):
        records.append(group(root, a.device, b, candidate['flow_updates'], count,
                             f'b{b}_u{candidate["flow_updates"]}_p{count}', a.warmup, a.timed))
    (folder / 'BENCHMARK_COMPLETE.json').write_text(json.dumps({'status': 'complete', 'records': records,
        'scientific_model_choice': 'cal2 velocity only; synthetic timings do not choose a scientific model',
        'forecasts_exclude_real_synthesis_calibration_and_LES_contention_changes': True}, indent=2)+'\n')


if __name__ == '__main__':
    main()
