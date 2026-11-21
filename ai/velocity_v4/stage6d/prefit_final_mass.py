"""Bounded cal-only Stage6d work after all three final trainings finish.

This helper never opens reporting/test descriptors, creates Stage4 result
folders, chooses velocity checkpoints, or creates a parent/composite seal.
Deploy only after the scheduled root check authorizes this one task.
"""
from pathlib import Path
import argparse, fcntl, hashlib, json, os, sys, time, traceback


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def metadata_sha(path):
    path = Path(path)
    if path.suffix not in ('.json', '.py'):
        raise ValueError('Only small metadata/source hashes are permitted here')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def put(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(path.name + '.' + str(os.getpid()) + '.pending')
    pending.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
    pending.replace(path)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def own(root, relative):
    result = (root / relative).resolve()
    require(result.is_relative_to(root), 'Path escapes the own v4 root')
    return result


def preflight(root):
    """Read completion/binding metadata only, before any checkpoint loads."""
    require(root.name == '20261116_plume_wind_velocity_v4', 'Own v4 root required')
    require(not (root/'control/SEALED_FINAL.json').exists(), 'Parent seal already exists; use normal pipeline')
    require(not (root/'stage6d/NEW_MODEL_COMPOSITE_SEAL.json').exists(), 'Composite seal already exists; no new fit')
    claims = root/'control/stage4_test_once'
    require(not claims.exists() or not any(claims.glob('*.json')), 'Test claim already exists; no new fit')
    admission = read(root/'model/EARLY_FINAL_TRAINING_ADMISSION.json')
    require(admission['schema'] == 'v4_early_final_training_admission_v1'
            and admission['enabled'] is True and admission['user_authorized'] is True,
            'Explicit final-24 training authority required')
    require(admission['seeds'] == [7, 17, 27] and admission['optimizer_steps_per_seed'] == 24000,
            'Final replication/schedule differs')
    for path_key, sha_key in (('train_pool', 'train_pool_sha256'),
                              ('calibration_descriptor', 'calibration_descriptor_sha256'),
                              ('design_choice', 'design_choice_sha256')):
        require(metadata_sha(own(root, admission[path_key])) == admission[sha_key],
                'Frozen final admission binding changed: ' + path_key)
    pool = read(own(root, admission['train_pool']))
    require(pool['origin'] == 'v4' and pool['role'] == 'train'
            and len(pool['flow_run_ids']) == len(set(pool['flow_run_ids'])) == 24
            and len(pool['source_run_ids']) == len(set(pool['source_run_ids'])) == 72,
            'Exact frozen 24-flow/72-tracer pool required')
    calibration = read(own(root, admission['calibration_descriptor']))
    require(calibration['name'] == 'cal2' and calibration['role'] == 'cal'
            and calibration.get('choice_eligible') is True, 'Frozen cal2-only selection required')
    choice = read(own(root, admission['design_choice']))
    require(choice['choice_set'] == 'cal2' and choice['choice_uses_emission'] is False,
            'Velocity design selection changed')
    checkpoints = []
    for seed in (7, 17, 27):
        relative = f'model/final/seed{seed}/best.pt'
        path = own(root, relative)
        require(path.is_file() and path.parent.joinpath('COMPLETE.json').is_file(),
                'All three final trainings must be complete before calibration')
        completion = read(path.parent/'COMPLETE.json')
        config = read(path.parent/'CONFIG.json')
        require(completion['status'] == 'complete' and completion['seed'] == seed
                and completion['optimizer_steps'] == 24000
                and 20000 <= completion['selected_checkpoint_step'] <= 24000,
                'Full 24000-step final training and eligible selected step required')
        require(completion['selection_set'] == 'cal2'
                and completion['selection_uses_emission'] is False
                and completion['training_role'] == 'train', 'Final training/choice roles differ')
        require(completion['new_train_flow_runs'] == 24
                and completion['training_source_run_ids'] == pool['source_run_ids']
                and config['train_source_run_ids'] == pool['source_run_ids'],
                'Final training source identity/order differs from frozen 24 pool')
        arguments = config['arguments']
        require(arguments['schedule'] == 'final' and arguments['steps'] == 24000
                and arguments['seed'] == seed and arguments['source_list'] == admission['train_pool']
                and arguments['design'] == choice['chosen_design'], 'Final source-list/design arguments differ')
        require(path.stat().st_size == completion['best_weight_bytes'],
                'Selected weight stat differs from its existing once-only training hash binding')
        checkpoints.append((relative, completion, config))
    require(len({json.dumps(config['model'], sort_keys=True)
                 for _, _, config in checkpoints}) == 1, 'Three final configurations differ')
    return admission, pool, checkpoints


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--device', choices=('cuda:0', 'cuda:1'), default='cuda:1')
    parser.add_argument('--reserve-gib', type=float, default=24.)
    parser.add_argument('--native-peak-reserve-gib', type=float, required=True,
                        help='Root-reviewed sum of active LES projected staging peaks at admission')
    parser.add_argument('--expected-runtime-sha256', required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    folder = root/'control/final_mass_calibration'
    folder.mkdir(parents=True, exist_ok=True)
    singleton = (folder/'.helper.lock').open('a+b')
    try:
        fcntl.flock(singleton, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps({'status': 'existing_calibration_helper_owns_lock', 'no_duplicate_GPU_work': True}))
        return
    admission, pool, checkpoints = preflight(root)
    require(metadata_sha(root/'stage6d/runtime.py') == args.expected_runtime_sha256,
            'Reviewed shared-lock runtime source differs')
    if (folder/'COMPLETE.json').is_file():
        prior = read(folder/'COMPLETE.json')
        require(prior['status'] == 'complete', 'Prior calibration receipt is not complete')
        for relative, completion, _ in checkpoints:
            source = f"v4_seed{completion['seed']}"
            binding = prior['bundles'][source]['checkpoint']
            frozen = read(root/f'stage6d/new_models/{source}/FROZEN.json')
            require(binding == frozen['checkpoint'] and binding['checkpoint'] == relative
                    and binding['sha256'] == completion['best_weight_sha256']
                    and binding['bytes'] == completion['best_weight_bytes'],
                    'Existing calibration helper result binds different checkpoints')
            for name, record in frozen['files'].items():
                path = root/f'stage6d/new_models/{source}'/name
                require(path.stat().st_size == record['bytes'] and metadata_sha(path) == record['sha256'],
                        'Existing frozen calibration component differs')
        print(json.dumps({'status': 'complete_existing', 'no_duplicate_GPU_work': True}))
        return
    require(not (folder/'FAILED.json').exists(), 'Previous helper failure requires explicit root review; no silent retry')
    sys.path[:0] = [str(root/'model'), str(root/'interval/scripts'), str(root/'stage6d')]
    from orchestrate_stages2_3 import physical_card_hours
    require(physical_card_hours(root/'control/gpu_jobs.jsonl') + 1.0 < 80.,
            'Less than one remaining physical card-hour; root must review total budget before calibration')
    require(not (root/'control/STOP_GPU').exists() and not (root/'STOP_GPU').exists(),
            'Whole-project GPU stop is active')
    import torch
    from gpu_interval import initialize, BatchEngine, job_event
    from evaluate_stage4 import model_constructor_config, COMPARISONS
    from velocity_net import VelocityFieldNet
    from runtime import ensure_new_models
    require(getattr(ensure_new_models, '_shared_calibration_lock', False) is True,
            'Shared calibration lock wrapper must be deployed first')
    initialize(args.device)
    free_bytes, total_bytes = torch.cuda.mem_get_info(args.device)
    used_gib = (total_bytes-free_bytes)/1024**3
    require(args.reserve_gib >= 24. and used_gib+args.reserve_gib <= 90.,
            'GPU capacity cannot admit this bounded calibration task')
    require(args.native_peak_reserve_gib >= 0., 'Projected native staging peak cannot be negative')
    required_free_gib = 80. + args.native_peak_reserve_gib + .25
    require(__import__('shutil').disk_usage(root).free/1024**3 >= required_free_gib,
            'Preserve 80GiB plus active LES native staging peaks; root must recheck storage admission')
    job = 'stage4_calibration_prefit_' + str(os.getpid())
    started = time.time()
    job_event(root, 'start', job, stage='eval', device=args.device)
    try:
        models, sources = {}, []
        for relative, completion, _ in checkpoints:
            checkpoint = torch.load(own(root, relative), map_location='cpu', weights_only=True)
            seed = int(checkpoint['seed'])
            require(checkpoint['schedule'] == 'final'
                    and checkpoint['optimizer_steps'] == completion['selected_checkpoint_step']
                    and checkpoint['calibration_set'] == 'cal2'
                    and checkpoint['training_roles'] == ['train']
                    and checkpoint['evaluation_choice_roles'] == ['cal'], 'Selected checkpoint provenance differs')
            config = model_constructor_config(checkpoint['model_config'])
            model = VelocityFieldNet(**config).to(args.device)
            model.load_state_dict(checkpoint['model'], strict=True)
            models[seed] = model.eval()
            # Match production Stage4's exact binding object, including selected step.
            sources.append({'seed': seed, 'checkpoint': relative, 'model_config': config,
                            'optimizer_steps': checkpoint['optimizer_steps'],
                            'sha256': completion['best_weight_sha256'], 'bytes': completion['best_weight_bytes'],
                            'hash_source': 'single final hash in trainingCOMPLETE'})
        require(set(models) == {7, 17, 27}, 'All three final seeds required')
        sources.sort(key=lambda value: value['seed'])
        put(folder/'START.json', {'pid': os.getpid(), 'started_unix': started, 'device': args.device,
                                'checkpoint_sources': sources, 'roles': ['cal'],
                                'runtime_sha256': args.expected_runtime_sha256,
                                'admission_native_peak_reserve_gib': args.native_peak_reserve_gib,
                                'admission_required_free_gib': required_free_gib,
                                'train_pool_sha256': admission['train_pool_sha256'],
                                'calibration_descriptor_sha256': admission['calibration_descriptor_sha256'],
                                'no_Stage4_outputs_or_seals': True, 'test_data_read': False})
        engine = BatchEngine(root, args.device, COMPARISONS)
        bundles = ensure_new_models(models, engine, sources)
        require(set(bundles) == {'v4_seed7', 'v4_seed17', 'v4_seed27'}, 'Three frozen bundles required')
        put(folder/'COMPLETE.json', {'status': 'complete', 'pid': os.getpid(),
                                   'elapsed_seconds': time.time()-started, 'device': args.device,
                                   'bundles': {name: {'path': f'stage6d/new_models/{name}/FROZEN.json',
                                                      'checkpoint': value['checkpoint']}
                                               for name, value in bundles.items()},
                                   'selection_roles': ['cal'], 'velocity_selection_changed': False,
                                   'reporting_or_test_payloads_read': False,
                                   'Stage4_outputs_created': False, 'seals_created': False})
    except BaseException:
        put(folder/'FAILED.json', {'time_unix': time.time(), 'traceback': traceback.format_exc(),
                                 'no_automatic_retry': True})
        raise
    finally:
        job_event(root, 'end', job, stage='eval', device=args.device)


if __name__ == '__main__':
    main()
