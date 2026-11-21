"""CPU-only scalar RNG/source-contract checks; no LES, images, model or data reads."""
import argparse
import copy
import importlib.util
from importlib.machinery import SourceFileLoader
import json
from pathlib import Path
import random
from types import SimpleNamespace

import numpy as np
import torch


def module(name, path):
    loader = SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    result = importlib.util.module_from_spec(spec)
    loader.exec_module(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--candidate', action='store_true')
    args = parser.parse_args()
    torch.set_num_threads(1)
    root = args.root
    suffix = '.candidate' if args.candidate else ''
    train = module('guard_train_candidate', root / ('model/train_velocity.py'+suffix))
    controller = module('guard_controller_candidate', root / ('model/orchestrate_stages2_3.py'+suffix))
    fixture = root / 'model/qualification/STAGE3_GUARD_FIXTURE'
    (fixture / 'model').mkdir(parents=True, exist_ok=True)
    pool_file = fixture / 'model/PILOT_SOURCE_POOL.json'
    if pool_file.exists():
        raise ValueError('Synthetic fixture already exists; preserve prior evidence')
    rows = [{'run_id': f'fake_flow{flow}_s{tracer}', 'flow_run_id': f'fake_flow{flow}',
             'tracer_id': f's{tracer}', 'role': 'train', 'origin': 'v4', 'accepted': True,
             'files': {'fake_metadata_only.npy': {'sha256': str(flow)*64, 'bytes': 8}}}
            for flow in (1, 2) for tracer in (1, 2, 3)]
    pool = controller.freeze_common_pilot_pool(fixture, rows)
    later = [dict(row, run_id=row['run_id'].replace('flow1', 'flow3'), flow_run_id='fake_flow3')
             for row in rows[:3]] + list(reversed(rows))
    assert controller.freeze_common_pilot_pool(fixture, later) == pool
    first = train.select_frozen_source_rows(rows, pool)
    second = train.select_frozen_source_rows(later, pool)
    assert first == second and [row['run_id'] for row in first] == pool['source_run_ids']
    altered = copy.deepcopy(later)
    next(row for row in altered if row['run_id'] == rows[0]['run_id'])['files']['fake_metadata_only.npy']['bytes'] = 9
    try:
        train.select_frozen_source_rows(altered, pool)
        raise AssertionError('Changed source binding accepted')
    except ValueError:
        pass
    random.seed(7); np.random.seed(7); torch.manual_seed(7)
    sampler = SimpleNamespace(catalog=SimpleNamespace(rows=first), backgrounds=SimpleNamespace(records=[{'fake': 1}]),
                              rng=np.random.default_rng(7), generator=torch.Generator().manual_seed(7),
                              source_order=[5, 2, 0, 3, 1, 4], step=37)
    arguments = SimpleNamespace(root=root, output='fake', device='cpu', resume=None,
                                seed=7, steps=20000, schedule='final', raft_lr=2e-5, source_list='fake-list')
    calibration = SimpleNamespace(info={'name': 'fake_cal2_metadata_only', 'frozen': True})
    contract = train.training_contract(arguments, sampler, calibration)
    state = train.capture_random_state(sampler, 'cpu')
    previous = {'seed': 7, 'model_config': {'fake': True}, 'steps_requested': 20000, 'schedule': 'final',
                'optimizer_steps': 37, 'training_contract': contract, 'random_state': state}
    torch.save(previous, fixture / 'synthetic_rng_state.pt')
    loaded = torch.load(fixture / 'synthetic_rng_state.pt', weights_only=True)
    train.validate_resume_contract(loaded, contract, 7, {'fake': True}, 20000, 'final')
    def draw():
        return (random.random(), np.random.random(), sampler.rng.random(),
                torch.rand(4), torch.rand(4, generator=sampler.generator))
    expected = draw()
    sampler.step, sampler.source_order = 999, list(range(6))
    draw()
    train.restore_random_state(loaded['random_state'], sampler, 'cpu')
    actual = draw()
    assert expected[:3] == actual[:3] and all(torch.equal(a, b) for a, b in zip(expected[3:], actual[3:]))
    assert sampler.step == 37 and sampler.source_order == [5, 2, 0, 3, 1, 4]
    for key, value in [('scientific_arguments', {**contract['scientific_arguments'], 'raft_lr': 9.}),
                       ('source_rows', first[:-1]), ('background_records', [{'fake': 2}]),
                       ('calibration_descriptor', {'name': 'another-cal'})]:
        bad = {**contract, key: value}
        try:
            train.validate_resume_contract(loaded, bad, 7, {'fake': True}, 20000, 'final')
            raise AssertionError('Changed training contract accepted: '+key)
        except ValueError:
            pass
    for altered in ({**loaded, 'schedule': 'pilot'}, {**loaded, 'optimizer_steps': 38},
                    {**loaded, 'random_state': None}):
        try:
            train.validate_resume_contract(altered, contract, 7, {'fake': True}, 20000, 'final')
            raise AssertionError('Changed schedule/step/missing RNG accepted')
        except ValueError:
            pass
    result = {'passed': True, 'source_pool_identity_order_hash_binding': True,
              'later_catalog_publication_cannot_change_pilots': True,
              'weights_only_checkpoint_load': True, 'python_numpy_sampler_torch_cpu_next_draws_identical': True,
              'sampler_step_and_order_restored': True, 'changed_scientific_data_schedule_step_contract_rejected': True,
              'device': 'cpu', 'CUDA_state_branch_executed': False, 'neural_inference': False,
              'real_image_LES_evaluation_or_checkpoint_payloads_read': False}
    (root / 'model/qualification/STAGE3_TRAINING_GUARDS.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
