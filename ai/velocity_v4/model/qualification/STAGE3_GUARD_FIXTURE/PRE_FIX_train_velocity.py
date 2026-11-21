"""GPU-on-the-fly end-to-end velocity training, checkpoint choice on cal2 only."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import time

for variable in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
    os.environ[variable] = '1'

import numpy as np
import torch
from velocity_net import VelocityFieldNet, velocity_loss
from evaluate_velocity import FrozenVelocitySet, evaluate, aggregate, choice_key


def json_write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')


def atomic_save(path, checkpoint):
    temporary = path.with_suffix('.pending.pt')
    torch.save(checkpoint, temporary)
    temporary.replace(path)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--source-manifest', default='data/LES_SOURCES.json')
    p.add_argument('--background-manifest', default='data/BACKGROUND_SOURCES.json')
    p.add_argument('--calibration', default='data/evaluation/cal2')
    p.add_argument('--initialiser', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--seed', type=int, required=True)
    p.add_argument('--steps', type=int, required=True)
    p.add_argument('--schedule', choices=('pilot', 'checkpoint24', 'checkpoint48', 'final'), required=True)
    p.add_argument('--batch-size', type=int, default=8)
    p.add_argument('--cal-batch-size', type=int, default=8)
    p.add_argument('--eval-every', type=int, default=1000)
    p.add_argument('--raft-lr', type=float, default=2e-5)
    p.add_argument('--refine-lr', type=float, default=2e-4)
    p.add_argument('--width', type=int, default=32)
    p.add_argument('--flow-updates', type=int, default=12)
    p.add_argument('--design', choices=('middle_anchor', 'forward_pairs'), default='middle_anchor')
    p.add_argument('--field-gib', type=float, default=18.)
    p.add_argument('--statistical-fraction', type=float, default=.25)
    p.add_argument('--pixel-loss-weight', type=float, default=1.)
    p.add_argument('--global-loss-weight', type=float, default=1.)
    p.add_argument('--flux-loss-weight', type=float, default=.5)
    p.add_argument('--device', default='cuda')
    p.add_argument('--bf16', action='store_true')
    p.add_argument('--new-only', action='store_true')
    p.add_argument('--train-flow-limit', type=int, help='Exact first N new physical flows for24/48 checkpoints')
    p.add_argument('--allow-reduced-final-budget', action='store_true')
    p.add_argument('--resume', help='Own training checkpoint only; does not change frozen data')
    a = p.parse_args()
    if a.steps <= 0 or a.eval_every <= 0 or a.batch_size <= 0 or (a.schedule == 'final' and a.steps < 20000):
        p.error('Positive schedules; final training is at least20,000steps')
    root = a.root.resolve()
    if root.name != '20261116_plume_wind_velocity_v4':
        p.error('Dedicated v4 project root required')
    if (root / 'control/STOP_GPU').exists() or (root / 'STOP_GPU').exists():
        raise RuntimeError('Whole-project GPU budget stop is active; training not admitted')
    sys.path.insert(0, str(root / 'data'))
    from gpu_synthesis import OnTheFlySampler, inside
    output = inside(root, a.output)
    initialiser = inside(root, a.initialiser)
    random.seed(a.seed)
    np.random.seed(a.seed)
    torch.manual_seed(a.seed)
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(a.seed)
    cal = FrozenVelocitySet(root, a.calibration, selection=True)
    sampler = OnTheFlySampler(root, a.source_manifest, a.background_manifest, role='train', device=a.device,
                              seed=a.seed, field_gib=a.field_gib, new_only=a.new_only,
                              statistical_fraction=a.statistical_fraction)
    if a.train_flow_limit:
        ordered = list(dict.fromkeys(s.get('flow_run_id', s['run_id']) for s in sampler.catalog.rows if s.get('origin') == 'v4'))
        if len(ordered) < a.train_flow_limit:
            raise RuntimeError('Requested exact train-flow checkpoint pool not yet accepted')
        chosen = set(ordered[:a.train_flow_limit])
        sampler.catalog.rows = [s for s in sampler.catalog.rows if s.get('origin') != 'v4' or s.get('flow_run_id', s['run_id']) in chosen]
        sampler.source_order = sampler.rng.permutation(len(sampler.catalog.rows)).tolist()
    new_flows = {s.get('flow_run_id', s['run_id']) for s in sampler.catalog.rows if s.get('origin') == 'v4'}
    minimum = {'pilot': 0, 'checkpoint24': 24, 'checkpoint48': 48, 'final': 48}[a.schedule]
    reduced_final = False
    if a.schedule == 'final' and len(new_flows) < 48 and a.allow_reduced_final_budget:
        marker = json.loads((root / 'les/FINAL_RUN_COUNT.json').read_text())
        if marker.get('les_stage_complete') and marker['final_train_runs'] == len(new_flows) >= 24 and 'budget' in marker['stop_reason'].lower():
            minimum, reduced_final = 24, True
        else:
            raise ValueError('Reduced final pool requires the actual completed budget-stop checkpoint marker')
    if len(new_flows) < minimum:
        raise RuntimeError(f'{a.schedule} needs at least{minimum}new accepted train runs; available{len(new_flows)}')
    model = VelocityFieldNet(width=a.width, flow_updates=a.flow_updates, design=a.design).to(a.device)
    init_info = model.load_raft_initialiser(initialiser)
    optimizer = torch.optim.AdamW([{'params': model.raft.parameters(), 'lr': a.raft_lr},
                                  {'params': model.refinement.parameters(), 'lr': a.refine_lr}], weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.OneCycleLR(optimizer, max_lr=[a.raft_lr, a.refine_lr],
                                                   total_steps=a.steps, pct_start=.05, anneal_strategy='cos')
    start_step, best_key, best_metrics, best_step = 0, None, None, None
    if a.resume:
        previous = torch.load(inside(root, a.resume), map_location='cpu', weights_only=True)
        if previous['seed'] != a.seed or previous['model_config'] != model.config() or previous['steps_requested'] != a.steps:
            raise ValueError('Resume must preserve exact own seed/model/schedule')
        model.load_state_dict(previous['model'])
        optimizer.load_state_dict(previous['optimizer'])
        scheduler.load_state_dict(previous['scheduler'])
        start_step = previous['optimizer_steps']
        best_key = tuple(previous['best_choice_key']) if previous.get('best_choice_key') else None
        best_metrics, best_step = previous.get('best_cal2_velocity_metrics'), previous.get('best_step')
    output.mkdir(parents=True, exist_ok=bool(a.resume))
    args_record = {key: str(value) if isinstance(value, Path) else value for key, value in vars(a).items()}
    json_write(output / ('RESUME_CONFIG.json' if a.resume else 'CONFIG.json'),
               {'arguments': args_record, 'model': model.config(), 'initialiser': init_info,
                'calibration_set': cal.info['name'], 'choice_rule': 'cal2 only: massweighted vectorEPE,global20/10,speedMAE,direction',
                'train_source_run_ids': [s['run_id'] for s in sampler.catalog.rows], 'new_train_flow_runs': len(new_flows),
                'budget_reduced_final_run_pool': reduced_final, 'normal_minimum48_new_train_runs_met': len(new_flows) >= 48,
                'training_images_cached_npz': False, 'perpixel_truth': 'ratio of integrated middle-frame flux/column',
                'target_training_fraction_minimum': 'ceil(batch_size/3)/batch_size',
                'loss_validity': 'all3terms use column*valid,valid=column>1e-4peak; global/flux training truths re-integrated from exact valid middlefield; fullphysical reportedtruth unchanged',
                'cpu_workers': 0, 'created_utc': datetime.now(timezone.utc).isoformat()})
    started = time.time()
    log = (output / ('resume.log.jsonl' if a.resume else 'train.log.jsonl')).open('a' if a.resume else 'x', encoding='utf-8', buffering=1)
    model.train()
    def state(step):
        return {'schema': 'plume_wind_velocity_v4_checkpoint_v1', 'model': model.state_dict(),
                'model_config': model.config(), 'seed': a.seed, 'optimizer_steps': step,
                'steps_requested': a.steps, 'schedule': a.schedule,
                'optimizer': optimizer.state_dict(), 'scheduler': scheduler.state_dict(),
                'best_choice_key': list(best_key) if best_key else None, 'best_step': best_step,
                'best_cal2_velocity_metrics': best_metrics, 'calibration_set': 'cal2',
                'training_roles': ['train'], 'evaluation_choice_roles': ['cal'],
                'loss_validity': 'all3terms valid-only,column*valid; fullphysical reporttruth separate',
                'training_source_run_ids': [s['run_id'] for s in sampler.catalog.rows]}
    for step in range(start_step+1, a.steps+1):
        if (root / 'control/STOP_GPU').exists() or (root / 'STOP_GPU').exists():
            atomic_save(output / 'budget_stop.pt', state(step-1))
            json_write(output / 'BUDGET_STOP.json', {'status': 'incomplete budget stop', 'optimizer_steps': step-1,
                       'requested_steps': a.steps, 'scope_reduced': False})
            raise RuntimeError('Whole-project GPU budget stop; no completed final model claimed')
        batch = sampler.batch(a.batch_size, training=True)
        optimizer.zero_grad(set_to_none=True)
        with torch.autocast(device_type=torch.device(a.device).type, dtype=torch.bfloat16,
                            enabled=a.bf16 and torch.device(a.device).type == 'cuda'):
            prediction = model(batch['noisy'], batch['dt_s'], batch['gsd_m'])
        loss, pieces = velocity_loss(prediction, batch, pixel_weight=a.pixel_loss_weight,
                                    global_weight=a.global_loss_weight, flux_weight=a.flux_loss_weight)
        if not bool(torch.isfinite(loss)):
            raise RuntimeError('Nonfinite training loss; preserve log and fix numerical issue')
        loss.backward()
        grad_norm = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.)
        optimizer.step()
        scheduler.step()
        if step == 1 or step % 25 == 0:
            record = {'step': step, 'seed': a.seed, 'elapsed_seconds': time.time()-started,
                      'source': batch['metadata'][0]['run_id'], 'grad_norm': float(grad_norm),
                      **{key: float(value) for key, value in pieces.items()}}
            if torch.device(a.device).type == 'cuda':
                record['memory_allocated_gib'] = torch.cuda.memory_allocated()/1024**3
                record['memory_reserved_gib'] = torch.cuda.memory_reserved()/1024**3
            log.write(json.dumps(record, allow_nan=False)+'\n')
            print(json.dumps(record, allow_nan=False), flush=True)
        if step % a.eval_every == 0 or step == a.steps:
            cases = evaluate(model, cal, device=a.device, batch_size=a.cal_batch_size)
            metrics = aggregate(cases)
            key = choice_key(metrics)
            eligible = a.schedule != 'final' or step >= 20000
            improved = eligible and (best_key is None or key < best_key)
            if improved:
                best_key, best_metrics, best_step = key, metrics, step
                # Checkpoint records its actual selected step, including if it is
                # early in a final20k schedule. Training still finishes all20k.
                atomic_save(output / 'best.pt', state(step))
            log.write(json.dumps({'step': step, 'cal2_velocity': metrics, 'chosen_on_cal2': improved,
                                  'checkpoint_eligible_after_minimum_training': eligible,
                                  'choice_key': list(key), 'emission_choice': False})+'\n')
            atomic_save(output / 'last.pt', state(step))
            json_write(output / 'CURRENT_STATE.json', {'step': step, 'requested_steps': a.steps,
                       'best_step': best_step, 'best_cal2_velocity': best_metrics, 'elapsed_seconds': time.time()-started,
                       'status': 'training', 'seed': a.seed})
    log.close()
    # Hash final selected weights once, after training is finished.
    with (output / 'best.pt').open('rb') as f:
        final_sha = hashlib.file_digest(f, 'sha256').hexdigest()
    json_write(output / 'COMPLETE.json', {'status': 'complete', 'seed': a.seed, 'schedule': a.schedule,
               'optimizer_steps': a.steps, 'selected_checkpoint_step': best_step, 'best_cal2_velocity': best_metrics,
               'best_weight_sha256': final_sha, 'best_weight_bytes': (output / 'best.pt').stat().st_size,
               'elapsed_seconds': time.time()-started, 'new_train_flow_runs': len(new_flows),
               'budget_reduced_final_run_pool': reduced_final, 'normal_minimum48_new_train_runs_met': len(new_flows) >= 48,
               'selection_set': 'cal2', 'selection_uses_emission': False, 'training_role': 'train',
               'training_images_synthesised_on_gpu': torch.device(a.device).type == 'cuda', 'CPU_workers': 0})
    print(json.dumps({'status': 'complete', 'seed': a.seed, 'steps': a.steps, 'best_step': best_step,
                      'best_cal2': best_metrics, 'elapsed_seconds': time.time()-started}), flush=True)


if __name__ == '__main__':
    main()
