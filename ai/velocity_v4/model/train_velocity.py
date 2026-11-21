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
from evaluate_velocity import FrozenVelocitySet, evaluate, aggregate, choice_key, split_metrics


def json_write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')


def atomic_save(path, checkpoint):
    temporary = path.with_suffix('.pending.pt')
    torch.save(checkpoint, temporary)
    temporary.replace(path)


def batch_draw_record(step, metadata, *, recording='observed_batch_metadata'):
    """Compact physical draws already made by the sampler; never draw randomness."""
    return {'schema': 'plume_wind_training_batch_draws_v1', 'recording': recording,
            'step': step, 'source_run_id': metadata[0]['run_id'], 'sample_count': len(metadata),
            'target_draw_count': sum(bool(row['target_draw']) for row in metadata),
            'low_emission_count_100_200': sum(100 <= row['emission_kgph'] <= 200 for row in metadata),
            'frame_indices': [row['les_output_index'] for row in metadata],
            'dt1_s': [row['dt1_s'] for row in metadata], 'dt2_s': [row['dt2_s'] for row in metadata],
            'gsd_m': [row['gsd_m'] for row in metadata],
            'target_draw': [bool(row['target_draw']) for row in metadata],
            'emission_kgph': [row['emission_kgph'] for row in metadata]}


def scientific_arguments(arguments):
    operational = {'root', 'output', 'device', 'resume'}
    return {key: str(value) if isinstance(value, Path) else value
            for key, value in vars(arguments).items() if key not in operational}


def select_frozen_source_rows(rows, pool):
    """An immutable pilot list fixes identity, order, and copied file bindings."""
    ids = pool.get('source_run_ids', [])
    if pool.get('role') != 'train' or pool.get('origin') != 'v4' or not ids or len(ids) != len(set(ids)):
        raise ValueError('Frozen pilot source list must contain unique new train tracers')
    available = {row['run_id']: row for row in rows}
    if not set(ids) <= set(available):
        raise ValueError('Frozen pilot source is absent from the current accepted catalog')
    selected = [available[key] for key in ids]
    if any(row.get('origin') != 'v4' or row.get('role') != 'train' or not row.get('accepted') for row in selected):
        raise ValueError('Frozen pilot source provenance changed')
    if {row.get('flow_run_id', row['run_id']) for row in selected} != set(pool.get('flow_run_ids', [])):
        raise ValueError('Frozen pilot physical-flow identities changed')
    if any(row.get('files') != pool.get('source_bindings', {}).get(row['run_id']) for row in selected):
        raise ValueError('Frozen pilot source file bindings changed')
    return selected


def training_contract(arguments, sampler, calibration):
    # These already frozen JSON records bind data without rehashing any arrays.
    return {'schema': 'plume_wind_exact_training_contract_v1',
            'scientific_arguments': scientific_arguments(arguments),
            'source_rows': sampler.catalog.rows,
            'background_records': sampler.backgrounds.records,
            'calibration_descriptor': calibration.info}


def capture_random_state(sampler, device):
    algorithm, keys, position, has_gauss, cached_gaussian = np.random.get_state()
    cuda = torch.device(device).type == 'cuda'
    return {'python': random.getstate(),
            'numpy_global': {'algorithm': algorithm, 'keys': keys.tolist(), 'position': position,
                             'has_gauss': has_gauss, 'cached_gaussian': cached_gaussian},
            'sampler_numpy': sampler.rng.bit_generator.state,
            'sampler_step': sampler.step, 'source_order': list(sampler.source_order),
            'sampler_torch': sampler.generator.get_state(), 'torch_cpu': torch.get_rng_state(),
            'torch_cuda_active': torch.cuda.get_rng_state(device) if cuda else None,
            'backend': {'matmul_allow_tf32': torch.backends.cuda.matmul.allow_tf32,
                        'cudnn_allow_tf32': torch.backends.cudnn.allow_tf32,
                        'matmul_precision': torch.get_float32_matmul_precision()}}


def restore_random_state(state, sampler, device):
    if not isinstance(state, dict):
        raise ValueError('Exact RNG/sampler state is required; legacy checkpoints cannot silently resume')
    order = state['source_order']
    if sorted(order) != list(range(len(sampler.catalog.rows))) or state['sampler_step'] < 0:
        raise ValueError('Saved sampler pool/order is invalid')
    random.setstate(state['python'])
    ng = state['numpy_global']
    np.random.set_state((ng['algorithm'], np.asarray(ng['keys'], dtype=np.uint32),
                         ng['position'], ng['has_gauss'], ng['cached_gaussian']))
    sampler.rng.bit_generator.state = state['sampler_numpy']
    sampler.step, sampler.source_order = state['sampler_step'], list(order)
    sampler.generator.set_state(state['sampler_torch'])
    torch.set_rng_state(state['torch_cpu'])
    if torch.device(device).type == 'cuda':
        if state['torch_cuda_active'] is None:
            raise ValueError('CUDA random state absent from the training checkpoint')
        torch.cuda.set_rng_state(state['torch_cuda_active'], device)
    backend = state['backend']
    torch.set_float32_matmul_precision(backend['matmul_precision'])
    torch.backends.cuda.matmul.allow_tf32 = backend['matmul_allow_tf32']
    torch.backends.cudnn.allow_tf32 = backend['cudnn_allow_tf32']


def validate_resume_contract(previous, contract, seed, model_config, steps, schedule):
    if (previous.get('seed') != seed or previous.get('model_config') != model_config
            or previous.get('steps_requested') != steps or previous.get('schedule') != schedule):
        raise ValueError('Resume must preserve exact own seed/model/schedule')
    if previous.get('training_contract') != contract:
        raise ValueError('Resume scientific arguments, source/background pool, or frozen cal2 binding changed')
    if not previous.get('random_state'):
        raise ValueError('Resume requires saved exact random/sampler state')
    completed = previous.get('optimizer_steps', -1)
    if not 0 <= completed <= steps or previous['random_state'].get('sampler_step') != completed:
        raise ValueError('Resume optimizer count and saved sampler exposure differ')


def early_final_admission(root, args):
    """Use the user's frozen 24-flow pool without claiming other LES roles done."""
    path = root / 'model/EARLY_FINAL_TRAINING_ADMISSION.json'
    if args.schedule != 'final' or not path.is_file():
        return None
    raw = path.read_bytes()
    admission = json.loads(raw)
    if admission.get('enabled') is not True:
        return None
    assert admission['schema'] == 'v4_early_final_training_admission_v1'
    assert admission['user_authorized'] is True
    assert admission['does_not_declare_les_stage_complete'] is True
    assert admission['final_train_runs'] == 24
    assert admission['seeds'] == [7, 17, 27] and args.seed in admission['seeds']
    assert admission['optimizer_steps_per_seed'] == args.steps == 24000
    assert admission['minimum_selectable_step'] == 20000
    assert admission['selection_set'] == 'cal2' and admission['selection_uses_emission'] is False
    assert admission['design'] == args.design
    for field, digest in (('train_pool', 'train_pool_sha256'),
                          ('calibration_descriptor', 'calibration_descriptor_sha256'),
                          ('design_choice', 'design_choice_sha256')):
        target = (root / admission[field]).resolve()
        assert target.is_relative_to(root)
        assert hashlib.sha256(target.read_bytes()).hexdigest() == admission[digest]
    pool = json.loads((root / admission['train_pool']).read_text())
    assert pool['role'] == 'train' and pool['origin'] == 'v4'
    assert len(set(pool['flow_run_ids'])) == 24 and len(set(pool['source_run_ids'])) == 72
    # The existing controller may later request the then-collected count. The
    # explicit user authorization keeps all three canonical finals on this pool.
    args.source_list, args.train_flow_limit = admission['train_pool'], None
    return {'path': str(path.relative_to(root)), 'sha256': hashlib.sha256(raw).hexdigest(),
            'train_pool': admission['train_pool'], 'train_pool_sha256': admission['train_pool_sha256'],
            'final_train_runs': 24, 'does_not_declare_les_stage_complete': True}


def own_final_training(root, args):
    """One canonical seed trains; a later controller request joins without CUDA."""
    if args.schedule != 'final':
        return None, False
    import fcntl
    output = (root / args.output).resolve()
    assert output.is_relative_to(root)
    output.parent.mkdir(parents=True, exist_ok=True)
    lock = (output.parent / (output.name + '.training.lock')).open('a+b')
    joined = False
    began = time.time()
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        joined = True
        fcntl.flock(lock, fcntl.LOCK_EX)
    complete = output / 'COMPLETE.json'
    if complete.is_file():
        proof = json.loads(complete.read_text())
        assert proof['status'] == 'complete' and proof['seed'] == args.seed
        assert proof['schedule'] == 'final' and proof['optimizer_steps'] == args.steps
        assert proof['selection_set'] == 'cal2' and proof['selection_uses_emission'] is False
        config = json.loads((output / 'CONFIG.json').read_text())['arguments']
        for key in ('design', 'steps', 'seed', 'source_list', 'batch_size', 'flow_updates'):
            assert config.get(key) == getattr(args, key), ('Existing final differs', key)
        json_write(output.parent / (output.name + '.join.' + str(os.getpid()) + '.json'),
                   {'pid': os.getpid(), 'seed': args.seed, 'started_unix': began,
                    'ended_unix': time.time(), 'CUDA_initialized': False,
                    'GPU_work_started': False, 'outcome': 'joined existing canonical complete',
                    'complete': str(complete.relative_to(root))})
        print(json.dumps({'reused_canonical_final': str(complete.relative_to(root)),
                          'joined_existing_owner': joined, 'GPU_work_started': False}), flush=True)
        return lock, True
    if joined:
        raise RuntimeError('Canonical final owner ended without COMPLETE; no automatic duplicate/retry')
    if output.exists() and not args.resume:
        raise RuntimeError('Existing incomplete canonical final; inspect before any explicit resume')
    json_write(output.parent / (output.name + '.training_owner.json'),
               {'pid': os.getpid(), 'seed': args.seed, 'started_unix': time.time(),
                'output': args.output, 'single_canonical_training': True})
    return lock, False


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
    p.add_argument('--source-list', help='Frozen exact pilot tracer/flow list, shared by both designs')
    p.add_argument('--allow-reduced-final-budget', action='store_true')
    p.add_argument('--resume', help='Own training checkpoint only; does not change frozen data')
    a = p.parse_args()
    if a.steps <= 0 or a.eval_every <= 0 or a.batch_size <= 0 or (a.schedule == 'final' and a.steps < 20000):
        p.error('Positive schedules; final training is at least20,000steps')
    if a.source_list and a.train_flow_limit:
        p.error('Use one exact source list or one physical-flow limit')
    root = a.root.resolve()
    if root.name != '20261116_plume_wind_velocity_v4':
        p.error('Dedicated v4 project root required')
    early_admission = early_final_admission(root, a)
    final_lock, final_already_complete = own_final_training(root, a)
    if final_already_complete:
        return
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
    if a.source_list:
        pool = json.loads(inside(root, a.source_list).read_text(encoding='utf-8'))
        sampler.catalog.rows = select_frozen_source_rows(sampler.catalog.rows, pool)
    if a.train_flow_limit:
        ordered = list(dict.fromkeys(s.get('flow_run_id', s['run_id']) for s in sampler.catalog.rows if s.get('origin') == 'v4'))
        if len(ordered) < a.train_flow_limit:
            raise RuntimeError('Requested exact train-flow checkpoint pool not yet accepted')
        chosen = set(ordered[:a.train_flow_limit])
        sampler.catalog.rows = [s for s in sampler.catalog.rows if s.get('origin') != 'v4' or s.get('flow_run_id', s['run_id']) in chosen]
    # Catalogs can gain unrelated accepted rows between pilot admissions. Reset
    # only before training so common lists produce the same draws for either design.
    sampler.rng = np.random.default_rng(a.seed)
    sampler.generator.manual_seed(a.seed)
    sampler.source_order = sampler.rng.permutation(len(sampler.catalog.rows)).tolist()
    contract = training_contract(a, sampler, cal)
    new_flows = {s.get('flow_run_id', s['run_id']) for s in sampler.catalog.rows if s.get('origin') == 'v4'}
    minimum = {'pilot': 0, 'checkpoint24': 24, 'checkpoint48': 48, 'final': 48}[a.schedule]
    reduced_final = False
    if a.schedule == 'final' and len(new_flows) < 48 and a.allow_reduced_final_budget:
        marker = json.loads((root / 'les/FINAL_RUN_COUNT.json').read_text()) if (root / 'les/FINAL_RUN_COUNT.json').is_file() else {}
        if early_admission and len(new_flows) == early_admission['final_train_runs']:
            minimum, reduced_final = 24, True
        elif marker.get('les_stage_complete') and marker['final_train_runs'] == len(new_flows) >= 24 and 'budget' in marker['stop_reason'].lower():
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
    start_step, best_key, best_metrics, best_step, best_groups = 0, None, None, None, None
    if a.resume:
        resume_path = inside(root, a.resume)
        if resume_path.parent != output or not (output / 'CONFIG.json').is_file() or (output / 'COMPLETE.json').exists():
            raise ValueError('Resume stays in its original incomplete output; preserve the original CONFIG')
        previous = torch.load(resume_path, map_location='cpu', weights_only=True)
        validate_resume_contract(previous, contract, a.seed, model.config(), a.steps, a.schedule)
        model.load_state_dict(previous['model'])
        optimizer.load_state_dict(previous['optimizer'])
        scheduler.load_state_dict(previous['scheduler'])
        start_step = previous['optimizer_steps']
        best_key = tuple(previous['best_choice_key']) if previous.get('best_choice_key') else None
        best_metrics, best_step = previous.get('best_cal2_velocity_metrics'), previous.get('best_step')
        best_groups = previous.get('best_cal2_velocity_groups')
        restore_random_state(previous['random_state'], sampler, a.device)
    output.mkdir(parents=True, exist_ok=bool(a.resume))
    args_record = {key: str(value) if isinstance(value, Path) else value for key, value in vars(a).items()}
    json_write(output / ('RESUME_CONFIG.json' if a.resume else 'CONFIG.json'),
               {'arguments': args_record, 'model': model.config(), 'initialiser': init_info,
                'calibration_set': cal.info['name'], 'choice_rule': 'cal2 only: massweighted vectorEPE,global20/10,speedMAE,direction',
                'calibration_reporting': 'Persist existing cal2 evaluations by pixel size (25m separately), transport, stability and noise; aggregate-only choice unchanged',
                'batch_draw_recording': 'Observed existing sampler metadata in BATCH_DRAWS.jsonl; per-step spacing/geometry/Q, no images or added draws',
                'train_source_run_ids': [s['run_id'] for s in sampler.catalog.rows], 'new_train_flow_runs': len(new_flows),
                'budget_reduced_final_run_pool': reduced_final, 'normal_minimum48_new_train_runs_met': len(new_flows) >= 48,
                'early_final_training_admission': early_admission,
                'training_images_cached_npz': False, 'perpixel_truth': 'ratio of integrated middle-frame flux/column',
                'target_training_fraction_minimum': 'ceil(batch_size/3)/batch_size',
                'loss_validity': 'all3terms use column*valid,valid=column>1e-4peak; global/flux training truths re-integrated from exact valid middlefield; fullphysical reportedtruth unchanged',
                'cpu_workers': 0, 'created_utc': datetime.now(timezone.utc).isoformat()})
    started = time.time()
    log = (output / ('resume.log.jsonl' if a.resume else 'train.log.jsonl')).open('a' if a.resume else 'x', encoding='utf-8', buffering=1)
    draws_path = output / 'BATCH_DRAWS.jsonl'
    draws = draws_path.open('a' if a.resume else 'x', encoding='utf-8', buffering=1)
    model.train()
    def state(step):
        return {'schema': 'plume_wind_velocity_v4_checkpoint_v1', 'model': model.state_dict(),
                'model_config': model.config(), 'seed': a.seed, 'optimizer_steps': step,
                'steps_requested': a.steps, 'schedule': a.schedule,
                'optimizer': optimizer.state_dict(), 'scheduler': scheduler.state_dict(),
                'best_choice_key': list(best_key) if best_key else None, 'best_step': best_step,
                'best_cal2_velocity_metrics': best_metrics, 'best_cal2_velocity_groups': best_groups,
                'calibration_set': 'cal2',
                'training_roles': ['train'], 'evaluation_choice_roles': ['cal'],
                'training_contract': contract, 'random_state': capture_random_state(sampler, a.device),
                'batch_draws_file': str(draws_path.relative_to(root)),
                'batch_draws_attempt_started_unix': started, 'batch_draws_resume_from_step': start_step,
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
        draw_record = batch_draw_record(step, batch['metadata'])
        draw_record.update(attempt_started_unix=started, resume_from_optimizer_step=start_step)
        draws.write(json.dumps(draw_record, separators=(',', ':'), allow_nan=False)+'\n')
        if step == 1 or step % 25 == 0 or step == a.steps:
            record = {'step': step, 'seed': a.seed, 'elapsed_seconds': time.time()-started,
                      'source': batch['metadata'][0]['run_id'], 'grad_norm': float(grad_norm),
                      **{key: float(value) for key, value in pieces.items()}}
            if torch.device(a.device).type == 'cuda':
                record['memory_allocated_gib'] = torch.cuda.memory_allocated(a.device)/1024**3
                record['memory_reserved_gib'] = torch.cuda.memory_reserved(a.device)/1024**3
            log.write(json.dumps(record, allow_nan=False)+'\n')
            print(json.dumps(record, allow_nan=False), flush=True)
        if step % a.eval_every == 0 or step == a.steps:
            cases = evaluate(model, cal, device=a.device, batch_size=a.cal_batch_size)
            metrics = aggregate(cases)
            groups = split_metrics(cases)
            key = choice_key(metrics)
            eligible = a.schedule != 'final' or step >= 20000
            improved = eligible and (best_key is None or key < best_key)
            if improved:
                best_key, best_metrics, best_step, best_groups = key, metrics, step, groups
                # Checkpoint records its actual selected step, including if it is
                # early in a final20k schedule. Training still finishes all20k.
                atomic_save(output / 'best.pt', state(step))
            log.write(json.dumps({'step': step, 'cal2_velocity': metrics, 'cal2_velocity_groups': groups,
                                  'chosen_on_cal2': improved,
                                  'checkpoint_eligible_after_minimum_training': eligible,
                                  'choice_key': list(key), 'emission_choice': False})+'\n')
            atomic_save(output / 'last.pt', state(step))
            json_write(output / 'CURRENT_STATE.json', {'step': step, 'requested_steps': a.steps,
                       'best_step': best_step, 'best_cal2_velocity': best_metrics,
                       'best_cal2_velocity_groups': best_groups, 'elapsed_seconds': time.time()-started,
                       'status': 'training', 'seed': a.seed})
    log.close()
    draws.close()
    # Hash final selected weights once, after training is finished.
    with (output / 'best.pt').open('rb') as f:
        final_sha = hashlib.file_digest(f, 'sha256').hexdigest()
    json_write(output / 'COMPLETE.json', {'status': 'complete', 'seed': a.seed, 'schedule': a.schedule,
               'optimizer_steps': a.steps, 'selected_checkpoint_step': best_step, 'best_cal2_velocity': best_metrics,
               'best_cal2_velocity_groups': best_groups,
               'best_weight_sha256': final_sha, 'best_weight_bytes': (output / 'best.pt').stat().st_size,
               'elapsed_seconds': time.time()-started, 'new_train_flow_runs': len(new_flows),
               'budget_reduced_final_run_pool': reduced_final, 'normal_minimum48_new_train_runs_met': len(new_flows) >= 48,
               'early_final_training_admission': early_admission,
               'selection_set': 'cal2', 'selection_uses_emission': False, 'training_role': 'train',
               'training_source_run_ids': [s['run_id'] for s in sampler.catalog.rows],
               'source_list': a.source_list, 'exact_resume_state_saved': True,
               'batch_draws_file': str(draws_path.relative_to(root)), 'batch_draws_recording': 'observed_batch_metadata',
               'batch_draws_attempt_started_unix': started, 'batch_draws_resume_from_step': start_step,
               'batch_draws_resume_policy': 'Append preserves prior incomplete-attempt rows; latest attempt for each optimizer step represents the completed trajectory',
               'training_images_synthesised_on_gpu': torch.device(a.device).type == 'cuda', 'CPU_workers': 0})
    print(json.dumps({'status': 'complete', 'seed': a.seed, 'steps': a.steps, 'best_step': best_step,
                      'best_cal2': best_metrics, 'elapsed_seconds': time.time()-started}), flush=True)


if __name__ == '__main__':
    main()
