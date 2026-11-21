"""Four hand-counted scalar cases; no image, model or real experiment data."""
from pathlib import Path
import csv
import importlib.util
import math

folder = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('stage5B_report_under_test', folder.parent/'report_interval_partB.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
path = folder/'CSV_RECOUNT_SYNTHETIC_BOUNDARIES.csv'
rows = [(5., 3., 110., .49), (25., 4., 120., .5), (25., 5., 150., 20.), (32.5, 5., math.nan, 20.01)]
metadata = [{'index': i, 'emission_mean_kgph': 100., 'gsd_m': g, 'snr': s, 'true_displacement_px_mean': d}
            for i, (g, s, _, d) in enumerate(rows)]
with path.open('w', newline='', encoding='utf-8') as f:
    writer = csv.writer(f)
    writer.writerow(['index', 'gsd_m', 'snr', 'emission_true_kgph', 'emission_estimate_kgph', 'relative_error'])
    for i, (g, s, estimate, _) in enumerate(rows): writer.writerow([i, g, s, 100., estimate, (estimate-100)/100])
def rec(n, reported, success):
    return {'n': n, 'reported': reported, 'no_output': n-reported,
            'success': dict(zip(('10','15','20','25','30','40','50'), success))}
overall = rec(4, 3, [1, 1, 2, 2, 2, 2, 3])
selected = rec(3, 2, [0, 0, 1, 1, 1, 1, 2])
empty = rec(0, 0, [0]*7)
stored = {'subsets': {'all': overall, 'gsd_ge10': selected, 'snr_ge4': selected, 'gsd_ge10_snr_ge4': selected},
          'per_pixel_size': {'5': rec(1, 1, [1]*7), '25': rec(2, 2, [0, 0, 1, 1, 1, 1, 2]), '32.5': rec(1, 0, [0]*7)},
          'per_displacement_bin': {'below_0.5': rec(1, 1, [1]*7), '0.5_to_1': rec(1, 1, [0, 0, 1, 1, 1, 1, 1]),
              '1_to_3': empty, '3_to_8': empty, '8_to_20': rec(1, 1, [0, 0, 0, 0, 0, 0, 1]), 'above_20': rec(1, 0, [0]*7)}}
assert module.csv_recount(path, metadata, stored) == 4
print('PASS: inclusive10/20/50percent, SNR4, GSD25, displacement0.5/20 boundaries andNaN no-output.')
