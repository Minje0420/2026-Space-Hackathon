"""Stage5B primary seed7, three observed-mass paths, explicit true-field diagnostics.

All inputs are separately frozen validation-only sensitivity datasets. The
parent's final configuration must be sealed before any neural inference here.
Only the predeclared primary seed7 is run; the other final seeds are bound by
the seal and evaluated for spread in Stage4, not selected using these curves.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time

import torch


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--sealed-final', required=True)
    p.add_argument('--batch-size', type=int, default=8)
    p.add_argument('--device', default='cuda:0')
    p.add_argument('--source-variant', choices=('all', 'old', 'new'), default='all')
    p.add_argument('--sets', help='Explicit optional subset; completion remains partial unless all154')
    a = p.parse_args()
    root = a.root.resolve()
    if root.name != '20261116_plume_wind_velocity_v4':
        p.error('Dedicated v4 root required')
    if (root/'control/STOP_GPU').exists() or (root/'STOP_GPU').exists():
        raise RuntimeError('Whole-project GPU budget stop prevents Stage5B inference')
    sys.path[:0] = [str(root/'model'), str(root/'interval/scripts')]
    from evaluate_stage4 import (bind_final_seal, model_constructor_config, evaluate_batch,
         new_emission_predictions, emission_records, velocity_record, velocity_subsets, write, write_csv, inside)
    from evaluate_velocity import FrozenVelocitySet
    from velocity_net import VelocityFieldNet
    from gpu_interval import initialize, BatchEngine
    from gpu_interval import success_record_gpu
    import numpy as np
    initialize(a.device)
    seal_path = inside(root, a.sealed_final)
    seal = json.loads(seal_path.read_text())
    checkpoints = seal.get('checkpoints', [])
    bind_final_seal(root, a.sealed_final, checkpoints, a.batch_size, verify_backend=True)
    primary = [path for path, record in seal['checkpoint_records'].items() if record['seed'] == 7]
    if len(primary) != 1:
        raise ValueError('Exactly one predeclared seed7 checkpoint must be sealed')
    primary = primary[0]
    ck = torch.load(inside(root, primary), map_location='cpu', weights_only=True)
    if ck['seed'] != 7 or ck['schedule'] != 'final' or ck['optimizer_steps'] < 20000:
        raise ValueError('Primary seed7 must complete at least20,000steps before Stage5B')
    if ck['calibration_set'] != 'cal2' or ck['training_roles'] != ['train'] or ck['evaluation_choice_roles'] != ['cal']:
        raise ValueError('Final training/choice role provenance differs')
    catalog_path = root/'interval/partB/ALL_SETS.json'
    catalog = json.loads(catalog_path.read_text())
    if catalog['total_sets'] != 154 or not (root/'interval/partB/DATA_COMPLETE.json').is_file():
        raise ValueError('Both old77 andnew77 sets must be frozen before Stage5B model inference')
    wanted = set(a.sets.split(',')) if a.sets else None
    chosen = [s for s in catalog['sets'] if (a.source_variant == 'all' or s['source_variant'] == a.source_variant)
              and (wanted is None or s['name'] in wanted)]
    if not chosen or (wanted and wanted != {s['name'] for s in chosen}):
        raise ValueError('Requested Stage5B dataset names are absent from frozen catalog')
    uuid = str(torch.cuda.get_device_properties(a.device).uuid)
    if not uuid.startswith('GPU-'): uuid = 'GPU-'+uuid
    job = 'stage5B_primary7_'+str(os.getpid())
    def event(kind):
        with (root/'control/gpu_jobs.jsonl').open('a') as f:
            f.write(json.dumps({'event': kind, 'time_unix': time.time(), 'pid': os.getpid(),
                               'stage': 'interval', 'device': uuid, 'job_id': job})+'\n')
    event('start')
    started = time.time()
    completed = []
    try:
        model = VelocityFieldNet(**model_constructor_config(ck['model_config'])).to(a.device)
        model.load_state_dict(ck['model'], strict=True)
        model.eval()
        engine = BatchEngine(root, a.device, methods={'sealed_target', 'sealed_general'})
        sys.path.insert(0,str(root/'stage6d'))
        from runtime import attach_model_route
        attach_model_route(model,7,root)
        for spec in chosen:
            if (root/'control/STOP_GPU').exists() or (root/'STOP_GPU').exists():
                raise RuntimeError('Whole-project GPU budget stop; Stage5B incomplete')
            data = FrozenVelocitySet(root, spec['dataset'])
            if data.info['role'] != 'val' or not data.info.get('sensitivity_only') or data.info.get('choice_eligible'):
                raise ValueError('Stage5B must be validation sensitivity only')
            output = root/'interval/partB/results'/data.info['name']
            output.mkdir(parents=True, exist_ok=False)
            write(output/'START.json', {'scope': 'validation-only simulation sensitivity; no selection',
                'checkpoint': primary, 'seed': 7, 'set': data.info['name'], 'FP32': True})
            predictions, velocity_cases = {}, []
            for begin in range(0, len(data), a.batch_size):
                if (root/'control/STOP_GPU').exists() or (root/'STOP_GPU').exists():
                    raise RuntimeError('Whole-project GPU budget stop; partial set preserved')
                stop = min(len(data), begin+a.batch_size)
                batch, rows = data.batch(begin, stop, a.device), data.meta[begin:stop]
                with torch.inference_mode(), torch.autocast(device_type='cuda', enabled=False):
                    result = evaluate_batch(model, engine, batch, rows)
                    for path, values in result['emissions'].items():
                        predictions.setdefault('seed7_'+path, []).extend(values.cpu().tolist())
                    diagnostics = new_emission_predictions(engine, batch['velocity'].float(), result['prepared'])
                    for path, values in diagnostics.items():
                        predictions.setdefault('true_field_'+path, []).extend(values.cpu().tolist())
                    velocity_cases.extend(velocity_record(result['velocity_metrics'], rows, begin))
            contexts = {method: {'key': method+'|observed_mass|detected|no_refit', 'diagnostic_only': method.startswith('true_field_'),
                         'sensitivity_only': True, 'selection_eligible': False, 'calibration_refit': False,
                         'velocity_source': 'exact stored middlefield; invalidtruthpixels zero; observedmassaggregation; nochoice' if method.startswith('true_field_') else 'sealed primaryseed7 newmiddlefield; observedmassaggregation'}
                        for method in predictions}
            for method,context in contexts.items():
                if method in {'seed7_mass_v1','seed7_mass_v1_recalibrated','seed7_mass_hybrid'}:
                    context.update(key=method+'|frozen_mass_v1|cal_only_source_noise_gsd',calibration_fitted_roles=['cal'],
                        velocity_specific_calibration=method!='seed7_mass_v1',calibration_bundle='stage6d/new_models/v4_seed7/FROZEN.json')
            records = emission_records(output, data.info, data.meta, predictions, a.device, contexts)
            displacement = np.asarray([row['true_displacement_px_mean'] for row in data.meta])
            masks = {'below_0.5': displacement < .5, '0.5_to_1': (displacement >= .5)&(displacement < 1),
                     '1_to_3': (displacement >= 1)&(displacement < 3), '3_to_8': (displacement >= 3)&(displacement < 8),
                     '8_to_20': (displacement >= 8)&(displacement <= 20), 'above_20': displacement > 20}
            truth = np.asarray([row['emission_mean_kgph'] for row in data.meta], dtype=np.float64)
            for method, values in predictions.items():
                records[method]['per_displacement_bin'] = success_record_gpu(values, truth, masks, a.device)
            write_csv(output/'velocity_cases.csv', velocity_cases, list(velocity_cases[0]))
            write(output/'results.json', {'schema': 'plume_wind_velocity_v4_stage5B_results_v1',
                'scope': 'simulation; validation-only interval sensitivity; no training/choice/protected test',
                'set': spec, 'samples': len(data), 'records': records, 'primary_seed': 7, 'checkpoint': primary,
                'diagnostic_methods': [m for m in records if m.startswith('true_field_')],
                'FP32': True, 'velocity_metrics': velocity_subsets(velocity_cases, a.device),
                'noise_coupling_is_assumed_sensor_law': spec['arm'] == 'B',
                'new_training_spacing_s': [2, 40], 'interval50_is_extrapolation': spec['interval_s'] > 40,
                'absolute_noise_above400_cases': sum(row['noise_sigma_ppm_m'] > 400 for row in data.meta),
                'simulation_only': True, 'parallax_modelled': False, 'registration_error_modelled': False,
                'satellite_performance': False, 'calibration_refit': False, 'selection_eligible': False})
            completed.append(spec['name'])
            print(json.dumps({'stage5B': spec['name'], 'N': len(data), 'methods': list(records), 'complete': True}), flush=True)
        all_completed = [s['name'] for s in catalog['sets'] if (root/'interval/partB/results'/s['name']/'results.json').is_file()]
        if len(all_completed) == 154:
            write(root/'interval/partB/RESULTS_COMPLETE.json', {'status': 'complete', 'datasets': 154,
                 'primary_seed': 7, 'requested_new_mass_paths_each': 3, 'explicit_true_field_diagnostics_each': 3,
                 'final_configuration_seal': a.sealed_final, 'checkpoint': primary,
                 'no_model_selection': True, 'no_test_data': True, 'elapsed_seconds_this_job': time.time()-started})
        else:
            write(root/'interval/partB'/('PARTIAL_'+str(os.getpid())+'.json'), {'status': 'partial', 'complete_sets': len(all_completed),
                'expected_sets': 154, 'completed_this_job': completed, 'primary_seed': 7})
    finally:
        event('end')


if __name__ == '__main__': main()
