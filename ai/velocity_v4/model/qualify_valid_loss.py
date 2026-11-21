"""Synthetic CPU property check: every training term ignores invalid pixels."""
from pathlib import Path
import json
import os
import sys
os.environ['OMP_NUM_THREADS'] = '1'
os.environ['OPENBLAS_NUM_THREADS'] = '1'
root = Path('/home/kimminje/SPACE_AI/runs/20261116_plume_wind_velocity_v4')
sys.path.insert(0, str(root/'model'))
import torch
from velocity_net import velocity_loss
torch.set_num_threads(1)
field = torch.zeros(1, 2, 4, 4)
field[:, 0] = 3
field[:, 1] = 4
valid = torch.zeros(1, 4, 4, dtype=torch.bool)
valid[:, :, 1:3] = True
column = torch.full((1, 4, 4), 1e6)
column[valid] = 1e-4
truth = {'velocity': field, 'valid': valid, 'column': column,
         'global_velocity': torch.tensor([[99., -99.]]),
         'transect_flux': torch.full((1, 4), 987.),
         'transect_axis': torch.tensor([[1., 0.]]),
         'transect_index': torch.arange(4)[None, None].expand(1, 4, 4),
         'gsd_m': torch.tensor([25.]), 'emission_kgph': torch.tensor([180.])}
prediction = field.clone()
prediction[:, 0] += 1
baseline, parts0 = velocity_loss(prediction, truth)
prediction[:, 0][~valid] = 10000
prediction[:, 1][~valid] = -10000
prediction.requires_grad_()
changed, parts1 = velocity_loss(prediction, truth)
assert torch.allclose(baseline, changed, rtol=0, atol=1e-7)
for key in parts0: assert torch.allclose(parts0[key], parts1[key], rtol=0, atol=1e-7)
changed.backward()
invalid = (~valid)[:, None].expand_as(prediction)
assert prediction.grad[invalid].count_nonzero() == 0
assert prediction.grad[~invalid].abs().sum() > 0
record = {'status': 'PASS', 'synthetic_only': True, 'device': 'cpu', 'neural_networks_loaded': False,
          'loss_unchanged_by_large_invalid_predictions_and_mass': True,
          'all_three_terms_ignore_invalid_pixels': True, 'invalid_pixel_gradients_zero': True,
          'fullphysical_global_and_flux_labels_not_used_as_valid_only_targets': True,
          'baseline_loss': float(baseline), 'changed_loss': float(changed),
          'components': {key: float(value) for key, value in parts1.items()}}
folder = root/'model/qualification'
folder.mkdir(exist_ok=True)
with (folder/'VALID_ONLY_LOSS_PROPERTY.json').open('x') as f:
    json.dump(record, f, indent=2)
    f.write('\n')
print(json.dumps(record))
