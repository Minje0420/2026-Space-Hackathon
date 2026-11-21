"""Replay new mass paths from one saved example; no neural weights or truth inputs."""
from pathlib import Path
from types import SimpleNamespace
import argparse
import csv
import json
import math
import sys

import numpy as np
import torch

PATHS = ('blend_cal', 'ime_p95_cal', 'direct_flux')
PREPARED = ('gate', 'detected', 'area', 'gated', 'mass_general', 'source', 'gsd')
TOLERANCES = (10, 15, 20, 25, 30, 40, 50)


def replay(root, example_npz, reference_csv, device='cpu'):
    """Only observation-derived prepared fields and predicted velocities feed mass."""
    root = Path(root).resolve()
    sys.path[:0] = [str(root/'model'), str(root/'interval/scripts')]
    import gpu_mass
    from evaluate_stage4 import new_emission_predictions
    torch.set_num_threads(1)
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    torch.set_float32_matmul_precision('highest')
    with Path(reference_csv).open(newline='', encoding='utf-8-sig') as stream:
        reference = {row['method']: row for row in csv.DictReader(stream)}
    rows = []
    # np.load opens only this one archive. True mass/velocity members are never
    # indexed; the reference truth scalar is used later solely to compare flags.
    with np.load(example_npz, allow_pickle=False) as saved:
        config = json.loads(str(saved['mass_emission_config_json'].item()))
        factors = json.loads(str(saved['mass_scalar_factors_json'].item()))
        engine = SimpleNamespace(mass=gpu_mass, ecfg=config, caps={
            'sealed_target': (None, {'scalar_factor': factors['blend_cal']}),
            'sealed_general': (None, {'scalar_factor': factors['ime_p95_cal']})})
        prepared = {key: torch.from_numpy(np.array(saved['prepared_'+key], copy=True))
                    .unsqueeze(0).to(device) for key in PREPARED}
        for seed in (7, 17, 27):
            field = torch.from_numpy(np.array(saved[f'predicted_velocity_seed{seed}'], copy=True)).unsqueeze(0).to(device)
            with torch.inference_mode(), torch.autocast(device_type=torch.device(device).type, enabled=False):
                predictions = new_emission_predictions(engine, field, prepared)
            for path in PATHS:
                method = f'seed{seed}_{path}'
                expected = reference[method]
                actual = float(predictions[path][0].cpu())
                authoritative = float(expected['emission_estimate_kgph'] or 'nan')
                truth = float(expected['emission_true_kgph'])
                if not math.isfinite(truth) or truth <= 0:
                    raise ValueError('Positive finite reference emission required')
                finite = math.isfinite(actual)
                if finite != math.isfinite(authoritative):
                    raise ValueError('Reference no-output pattern differs: '+method)
                relative_difference = abs(actual-authoritative)/max(abs(authoritative), 1e-12) if finite else None
                if relative_difference is not None and relative_difference > 1e-4:
                    raise ValueError('Stored-field replay exceeds relative1e-4: '+method)
                flags = {tol: finite and abs(actual-truth)/truth <= tol/100 for tol in TOLERANCES}
                reference_flags = {tol: math.isfinite(authoritative) and abs(authoritative-truth)/truth <= tol/100 for tol in TOLERANCES}
                if flags != reference_flags:
                    raise ValueError('Inclusive seven-tolerance flags differ: '+method)
                rows.append({'method': method, 'emission_estimate_kgph': actual,
                             'authoritative_estimate_kgph': authoritative,
                             'relative_difference': relative_difference,
                             'all7_flags_identical': True, 'finite_pattern_identical': True,
                             **{f'within_{tol}_pct': flags[tol] for tol in TOLERANCES}})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--example', type=Path, default=Path(__file__).resolve().with_name('complete_25m_example.npz'))
    parser.add_argument('--reference', type=Path, default=Path(__file__).resolve().with_name('predictions.csv'))
    parser.add_argument('--device', default='cpu')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    rows = replay(args.root, args.example, args.reference, args.device)
    if args.output:
        with args.output.open('x', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    print(json.dumps({'passed': True, 'replayed_new_method_rows': len(rows), 'device': args.device,
                      'neural_weights_loaded': False, 'true_arrays_used_for_mass': False,
                      'maximum_finite_relative_difference': max((row['relative_difference'] for row in rows
                          if row['relative_difference'] is not None), default=None),
                      'all7_flags_and_no_output_patterns_identical': True}))


if __name__ == '__main__':
    main()
