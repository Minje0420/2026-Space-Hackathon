from pathlib import Path
import json
import os
import sys
import time
os.environ['OMP_NUM_THREADS'] = '1'
os.environ['OPENBLAS_NUM_THREADS'] = '1'
root = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
sys.path[:0] = [str(root/'data'), str(root/'interval/project/src')]
import numpy as np
import torch
from gpu_synthesis import ResidentFields, pair_transport_means
from plume_wind.les import Run
torch.set_num_threads(1)
device = 'cuda:0'
uuid = str(torch.cuda.get_device_properties(device).uuid)
if not uuid.startswith('GPU-'): uuid = 'GPU-'+uuid
def event(kind):
    with (root/'control/gpu_jobs.jsonl').open('a') as f:
        f.write(json.dumps({'event': kind, 'time_unix': time.time(), 'pid': os.getpid(),
                           'stage': 'eval', 'device': uuid, 'job_id': 'pair_truth_qualification'})+'\n')
event('start')
try:
    runid = 'les_val_fine_neutral_w3p1_s19001'
    path = root/'interval/input/les_runs'/runid
    run = Run(path)
    east, north = run.bulk()
    source = {**run.info, 'path': str(path.relative_to(root)), 'bulk_east_mps': east, 'bulk_north_mps': north}
    rows = [json.loads(line) for line in (root/'interval/project/data/les/les_val_rb_seq.meta.jsonl').read_text().splitlines()]
    rows = [row for row in rows if row['les_run_id'] == runid][:3]
    bank = ResidentFields(root, device, max_gib=3.)
    fields, _ = bank.get(source)
    start = time.time()
    actual = pair_transport_means(fields, source, rows).cpu().numpy()
    delta = np.abs(actual - np.array([row['plume_velocity_east_north_mps'] for row in rows]))
    if float(delta.max()) > 1e-4:
        raise RuntimeError('Pair transport GPU parity failed: '+str(delta))
    record = {'status': 'PASS', 'cases': len(rows), 'stored_indices': [row['index'] for row in rows],
              'pair_velocity_max_abs_delta_mps': float(delta.max()), 'elapsed_seconds': time.time()-start,
              'inclusive_both_endpoints': True, 'massweighted_spatial_ratio_before_temporal_mean': True,
              'old_validation_read_for_software_parity_only': True, 'model_execution': False, 'training': False}
    (root/'model/qualification/PAIR_TRUTH_GPU_PARITY.json').write_text(json.dumps(record, indent=2)+'\n')
    print(json.dumps(record), flush=True)
finally:
    event('end')
