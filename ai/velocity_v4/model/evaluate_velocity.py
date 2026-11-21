"""Batched FP32 velocity-only evaluation; emits case CSVs and transparent subsets."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np
import torch
from velocity_net import VelocityFieldNet, velocity_case_metrics


class FrozenVelocitySet:
    def __init__(self, root, dataset, *, selection=False, sealed_final=None):
        self.root = Path(root).resolve()
        self.path = (self.root / dataset).resolve()
        if not self.path.is_relative_to(self.root):
            raise ValueError('Dataset escapes own v4 root')
        self.info = json.loads((self.path / 'DATASET.json').read_text(encoding='utf-8'))
        role = self.info['role']
        if self.info.get('source_origin') not in ('v4', 'main_validation_reporting_only'):
            raise ValueError('Unrecognised source provenance')
        if selection and (role != 'cal' or self.info['name'] != 'cal2' or not self.info['choice_eligible']):
            raise ValueError('Checkpoint/model choice uses the new cal2 only')
        if role == 'test':
            if self.info.get('source_origin') != 'v4' or not sealed_final:
                raise ValueError('Only new test2/ttest2 after final sealing is allowed')
            seal_path = (self.root / sealed_final).resolve()
            if not seal_path.is_relative_to(self.root) or not seal_path.is_file():
                raise ValueError('Final sealed configuration required before opening test arrays')
            seal = json.loads(seal_path.read_text(encoding='utf-8'))
            if seal.get('sealed') is not True or not seal.get('test_once', False):
                raise ValueError('Invalid final seal')
        self.meta = [json.loads(line) for line in (self.root / self.info['metadata']).read_text(encoding='utf-8').splitlines() if line]
        if len(self.meta) != self.info['samples'] or [r['index'] for r in self.meta] != list(range(len(self.meta))):
            raise ValueError('Fixed evaluation population/order differs')
        self.arrays = {}
        for key, relative in self.info['arrays'].items():
            if key == 'clean':
                continue
            path = (self.root / relative).resolve()
            if not path.is_relative_to(self.root):
                raise ValueError('Evaluation array escapes own v4 root')
            self.arrays[key] = np.load(path, mmap_mode='r', allow_pickle=False)
            if len(self.arrays[key]) != len(self.meta):
                raise ValueError('Evaluation array length differs')

    def __len__(self):
        return len(self.meta)

    def batch(self, start, stop, device):
        return {key: torch.from_numpy(np.array(value[start:stop], copy=True)).to(device)
                for key, value in self.arrays.items()}


@torch.no_grad()
def evaluate(model, dataset, *, device='cuda', batch_size=8, mixed=False):
    if mixed:
        raise ValueError('Final/calibration velocity metrics use FP32; AMP parity is a separate check')
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    torch.set_float32_matmul_precision('highest')
    was_training = model.training
    model.eval()
    cases = []
    for begin in range(0, len(dataset), batch_size):
        end = min(len(dataset), begin+batch_size)
        batch = dataset.batch(begin, end, device)
        with torch.autocast(device_type=torch.device(device).type, enabled=False):
            prediction = model(batch['noisy'].float(), batch['dt_s'].float(), batch['gsd_m'].float())
            metrics = {key: value.cpu().numpy() for key, value in velocity_case_metrics(prediction, batch).items()}
        for j, meta in enumerate(dataset.meta[begin:end]):
            record = {'index': begin+j, 'gsd_m': float(meta['gsd_m']),
                      'noise_sigma_ppm_m': float(meta['noise_sigma_ppm_m']),
                      'stability': meta.get('stability', meta.get('les_stability', 'unknown')),
                      'run_id': meta.get('run_id', meta.get('les_run_id'))}
            for key, values in metrics.items():
                value = values[j].item()
                record[key] = bool(value) if key.startswith('within_') else float(value)
            if not all(math.isfinite(v) for v in record.values() if isinstance(v, float)):
                raise ValueError('Nonfinite velocity prediction; do not silently drop a case')
            cases.append(record)
    model.train(was_training)
    return cases


def aggregate(cases):
    if not cases:
        return {'n': 0}
    n = len(cases)
    names = ('mass_weighted_vector_epe_mps', 'mass_weighted_speed_error_mps', 'direction_error_deg')
    return {'n': n, **{key+'_mean': float(np.mean([r[key] for r in cases])) for key in names},
            **{key+'_median': float(np.median([r[key] for r in cases])) for key in names},
            **{f'global_speed_within_{t}_pct': sum(r[f'within_{t}_pct'] for r in cases) for t in (10, 20, 30)}}


def split_metrics(cases):
    groups = {'all': aggregate(cases)}
    for g in sorted({r['gsd_m'] for r in cases}):
        groups[f'gsd_{g:g}m'] = aggregate([r for r in cases if r['gsd_m'] == g])
    for label, low, high in (('below2', 0, 2), ('2to4', 2, 4), ('4to7', 4, 7), ('above7', 7, math.inf)):
        groups['transport_'+label] = aggregate([r for r in cases if low <= r['global_speed_true_mps'] < high])
    for label in sorted({r['stability'] for r in cases}):
        groups['stability_'+label] = aggregate([r for r in cases if r['stability'] == label])
    for label, low, high in (('below50', 0, 50), ('50to100', 50, 100), ('100to200', 100, 200), ('200to400', 200, 400), ('400plus', 400, math.inf)):
        groups['noise_'+label] = aggregate([r for r in cases if low <= r['noise_sigma_ppm_m'] < high])
    return groups


def choice_key(metrics):
    """Velocity only: vector EPE, global20/10 counts, speed MAE, direction."""
    return (metrics['mass_weighted_vector_epe_mps_mean'], -metrics['global_speed_within_20_pct'],
            -metrics['global_speed_within_10_pct'], metrics['mass_weighted_speed_error_mps_mean'],
            metrics['direction_error_deg_mean'])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--dataset', required=True)
    p.add_argument('--checkpoint', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--sealed-final')
    p.add_argument('--device', default='cuda')
    p.add_argument('--batch-size', type=int, default=8)
    a = p.parse_args()
    root = a.root.resolve()
    output = (root / a.output).resolve()
    if not output.is_relative_to(root):
        p.error('Output must stay in own project')
    ck_path = (root / a.checkpoint).resolve()
    if not ck_path.is_relative_to(root):
        p.error('Checkpoint must stay in own project')
    ck = torch.load(ck_path, map_location='cpu', weights_only=True)
    if int(ck['optimizer_steps']) < 20000 and ck.get('schedule') == 'final':
        raise ValueError('Final model needs at least20,000optimizer steps')
    info_path = (root / a.dataset / 'DATASET.json').resolve()
    if not info_path.is_relative_to(root):
        p.error('Dataset metadata must stay in own project')
    info = json.loads(info_path.read_text())
    if info['role'] == 'test':
        if not a.sealed_final:
            raise ValueError('Final seal required before even opening new test arrays')
        seal_path = (root / a.sealed_final).resolve()
        if not seal_path.is_relative_to(root):
            raise ValueError('Final seal path escapes own project')
        seal = json.loads(seal_path.read_text())
        if seal.get('sealed') is not True or seal.get('test_once') is not True:
            raise ValueError('Final configuration is not sealed for once-only new test evaluation')
        if a.checkpoint not in seal.get('checkpoints', []):
            raise ValueError('Model is absent from final sealed checkpoint list')
    config = dict(ck['model_config'])
    constructors = ('width', 'flow_updates', 'input_upsample', 'design')
    descriptive = set(config)-set(constructors)
    if descriptive-set(('output_units', 'input_channels')):
        raise ValueError('Unknown scientific model config fields')
    if 'input_channels' in config and config['input_channels'] != 10:
        raise ValueError('Model descriptive channel count differs')
    if 'output_units' in config and config['output_units'] != 'east,north m/s at middle frame':
        raise ValueError('Model descriptive velocity units differ')
    dataset = FrozenVelocitySet(root, a.dataset, sealed_final=a.sealed_final)
    model = VelocityFieldNet(**{key: config[key] for key in constructors if key in config}).to(a.device)
    model.load_state_dict(ck['model'], strict=True)
    output.mkdir(parents=True, exist_ok=False)
    # A new test evaluation claims its one output directory once; no retry/overwrite.
    (output / 'START.json').write_text(json.dumps({'dataset': a.dataset, 'checkpoint': a.checkpoint,
        'role': dataset.info['role'], 'FP32': True, 'protected_main_inputs': False})+'\n')
    cases = evaluate(model, dataset, device=a.device, batch_size=a.batch_size)
    with (output / 'velocity_cases.csv').open('x', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(cases[0]))
        writer.writeheader()
        writer.writerows(cases)
    (output / 'velocity_results.json').write_text(json.dumps({'scope': 'simulation only; no satellite performance',
        'dataset': a.dataset, 'checkpoint': a.checkpoint, 'optimizer_steps': ck['optimizer_steps'],
        'seed': ck['seed'], 'FP32': True, 'subsets': split_metrics(cases),
        'parallax_modelled': False, 'registration_error_modelled': False}, indent=2)+'\n')
    print(json.dumps({'status': 'complete', 'set': dataset.info['name'], 'metrics': aggregate(cases)}), flush=True)


if __name__ == '__main__':
    main()
