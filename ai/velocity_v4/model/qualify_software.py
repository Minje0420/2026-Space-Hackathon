"""Old-val read-only rendering parity plus wholly synthetic network shape/backward."""
from pathlib import Path
import argparse
import json
import math
import os
import sys
import time

for variable in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
    os.environ[variable] = '1'

import numpy as np
import torch


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--device', default='cuda:0')
    a = p.parse_args()
    root = a.root.resolve()
    sys.path[:0] = [str(root / 'data'), str(root / 'model'), str(root / 'interval/project/src')]
    from gpu_synthesis import render_batch, ResidentFields, PPM_M_TO_KG_M2
    from velocity_net import VelocityFieldNet, velocity_loss, velocity_case_metrics, predicted_flux
    from plume_wind.les import Run, render, _rotation, _coords, _pixel_operator
    from scipy.ndimage import gaussian_filter
    torch.set_num_threads(1)
    device = torch.device(a.device)
    uuid = str(torch.cuda.get_device_properties(device).uuid)
    if not uuid.startswith('GPU-'):
        uuid = 'GPU-' + uuid
    ledger = root / 'control/gpu_jobs.jsonl'
    ledger.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    def event(kind):
        with ledger.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'event': kind, 'time_unix': time.time(), 'pid': os.getpid(),
                               'stage': 'eval', 'device': uuid, 'job_id': 'synth_model_qualification'})+'\n')
    event('start')
    evidence = {'no_training': True, 'optimizer_steps': 0, 'old_validation_used_for_render_parity_only': True,
                'synthetic_backward_data': 'independent random noisy maps and artificial constant physical field'}
    try:
        runid = 'les_val_fine_neutral_w3p1_s19001'
        path = root / 'interval/input/les_runs' / runid
        run = Run(path)
        e, n = run.bulk()
        source = {**run.info, 'path': str(path.relative_to(root)), 'bulk_east_mps': e, 'bulk_north_mps': n}
        metas = [json.loads(line) for line in (root / 'interval/project/data/les/les_val_rb_seq.meta.jsonl').read_text().splitlines()]
        rows = [m for m in metas if m['les_run_id'] == runid][:3]
        bank = ResidentFields(root, device, max_gib=3.)
        fields, _ = bank.get(source)
        tick = time.time()
        actual = render_batch(fields, source, rows)
        torch.cuda.synchronize(device)
        elapsed = time.time()-tick
        checks = []
        for i, row in enumerate(rows):
            rot = _rotation(run, row['wind_toward_deg'])
            coords = _coords(run, rot, row['gsd_m'], 128, (row['source_row'], row['source_col']))
            op = _pixel_operator(run.column.shape[1:], coords, row['gsd_m']/run.dx, rot)
            columns, fxs, fys = [], [], []
            for t in row['les_output_index']:
                m, fx, fy = render(run, t, coords, rot, row['gsd_m']/run.dx, op)
                columns.append(m)
                fxs.append(fx)
                fys.append(fy)
            scale = row['emission_kgph']/(3600*run.q)
            clean = np.stack([gaussian_filter(m*(scale/PPM_M_TO_KG_M2), .7, mode='constant') for m in columns])
            middle = columns[1]*scale
            valid = middle > middle.max()*1e-4
            target = np.stack([fxs[1]*scale/np.maximum(middle, 1e-20), fys[1]*scale/np.maximum(middle, 1e-20)])
            gpu_clean = actual['clean'][i].cpu().numpy()
            gpu_v = actual['velocity'][i].cpu().numpy()
            relative_l1 = float(np.abs(clean-gpu_clean).sum()/np.abs(clean).sum())
            weighted_epe = float((np.linalg.norm(gpu_v-target, axis=0)*middle*valid).sum()/(middle*valid).sum())
            check = {'base_index': row['index'], 'gsd_m': row['gsd_m'],
                     'clean_relative_l1': relative_l1, 'mass_weighted_velocity_delta_mps': weighted_epe}
            if relative_l1 > 2e-4 or weighted_epe > 2e-3:
                raise RuntimeError('GPU pixel-area projection parity failed: '+json.dumps(check))
            checks.append(check)
        evidence['render_parity'] = checks
        evidence['gpu_render_seconds_for_3_cases'] = elapsed
        del actual, fields, bank
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats(device)
        model = VelocityFieldNet(width=32, flow_updates=12).to(device)
        torch.manual_seed(9187)
        maps = torch.randn(1, 3, 128, 128, device=device)*100
        dt = torch.tensor([[20., 16.]], device=device)
        gsd = torch.tensor([25.], device=device)
        truth_field = torch.ones(1, 2, 128, 128, device=device)*torch.tensor([3., 4.], device=device)[None, :, None, None]
        column = torch.ones(1, 128, 128, device=device)*1e-4
        axis = torch.tensor([[.6, .8]], device=device)
        index = torch.arange(128, device=device)[None, None].expand(1, 128, 128).to(torch.int16)
        truth = {'velocity': truth_field, 'column': column, 'valid': column > 0,
                 'global_velocity': torch.tensor([[3., 4.]], device=device), 'transect_axis': axis,
                 'transect_index': index, 'gsd_m': gsd, 'emission_kgph': torch.tensor([200.], device=device)}
        truth['transect_flux'] = predicted_flux(truth_field, column, axis, index, gsd, 184)
        perfect = velocity_case_metrics(truth_field, truth)
        if float(perfect['mass_weighted_vector_epe_mps']) > 1e-7 or not bool(perfect['within_10_pct'].all()):
            raise RuntimeError('Artificial exact truth metric did not pass')
        tick = time.time()
        with torch.autocast(device_type='cuda', dtype=torch.bfloat16):
            prediction = model(maps, dt, gsd)
        loss, pieces = velocity_loss(prediction, truth)
        loss.backward()
        torch.cuda.synchronize(device)
        if prediction.shape != (1, 2, 128, 128) or not torch.isfinite(loss):
            raise RuntimeError('Synthetic model forward/backward failed')
        gradient = sum(float(p.grad.abs().sum()) for p in model.parameters() if p.grad is not None)
        if not math.isfinite(gradient) or gradient <= 0:
            raise RuntimeError('Synthetic end-to-end gradients absent')
        evidence.update(model_shape=list(prediction.shape), synthetic_loss=float(loss), gradient_abs_sum=gradient,
                        fp32_loss_components={k: float(v) for k, v in pieces.items()},
                        model_forward_backward_seconds=time.time()-tick,
                        peak_allocated_gib=torch.cuda.max_memory_allocated(device)/1024**3,
                        status='PASS', device_uuid=uuid, elapsed_seconds=time.time()-started)
    except BaseException as exc:
        evidence.update(status='FAILED', exception=repr(exc), device_uuid=uuid, elapsed_seconds=time.time()-started)
        raise
    finally:
        folder = root / 'model/qualification'
        folder.mkdir(exist_ok=True)
        (folder / 'SOFTWARE_QUALIFICATION.json').write_text(json.dumps(evidence, indent=2)+'\n')
        event('end')
    print(json.dumps(evidence), flush=True)


if __name__ == '__main__':
    main()
