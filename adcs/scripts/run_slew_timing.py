"""Slew-time predictor check over every Korea pass of the day (sat-A, 500 km).

For each selected target: predicted stare start (what the chooser assumed) vs the
actual settled time, split into 'first target of the pass' (from nadir standby,
usually waiting on the 30 deg cone for the window to open) and 'target to target'.

Usage (from adcs/):  python -m scripts.run_slew_timing --output outputs/slew_timing_NEW [--predictor old|new]
"""
import argparse
import csv
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import Config  # noqa: E402
from src.sequence import run_pass  # noqa: E402
from scripts.run_selection_checks import setup  # noqa: E402

ORBIT = '../outputs/continuous_pass_orbit_500km_20261115'


def pass_starts(sat='sat-A'):
    w = sorted((float(r['start_s']), float(r['end_s'])) for r in csv.DictReader(open(Path(ORBIT)/'observation_windows.csv'))
               if r['satellite_id'] == sat)
    starts, last = [], -1e9
    for a, b in w:
        if a-last > 900:
            starts.append(a)
        last = max(last, b)
    return starts


def run(args, predictor):
    rows, summary = [], {}
    for ps in pass_starts():
        a = SimpleNamespace(request='examples/continuous_pass/orbit_request.json', adcs_request=str(Path(args.design)/'requests'/'adcs.json'),
                            orbit_dir=ORBIT, satellite='sat-A', pass_start=ps, lead_s=90.,
                            priority=['syn-pyeongtaek-lng=3', 'syn-incheon-landfill=2'])
        mission, params, eph, targets, standby, t0, t1, sun = setup(a)
        cfg = Config.from_parameters(params)
        win = {t['id']: t['window'] for t in targets}
        for stare in args.stare_s:
            kw = {'old': dict(max_slew_rate_deg_s=2.0, slew_rate_est_rad_s=math.radians(1.5), slew_overhead_s=8.0, entry_settle_s=0.0),
                  'new': dict(max_slew_rate_deg_s=2.0),
                  'recommended': dict(max_slew_rate_deg_s=2.5, rate_limit_total=True)}[predictor]
            tr, ev, _ = run_pass(cfg, targets, standby, t0, t1, stare_s=stare, selection='priority_deadline', **kw)
            summary.setdefault(f'peak_body_rate_deg_s', 0.0)
            summary['peak_body_rate_deg_s'] = max(summary['peak_body_rate_deg_s'], float(np.degrees(tr['rate'].max())))
            sel = [e for e in ev if e['event'] == 'select']
            for k, s in enumerate(sel):
                st = next((e for e in ev if e['event'] == 'settled' and e['target'] == s['target'] and e['t'] >= s['t']), None)
                pred = s.get('predicted_stare_start_s')
                rows.append({'pass_start_s': ps, 'stare_s': stare, 'target': s['target'], 'first_in_pass': k == 0,
                             'slew_angle_deg': s['slew_angle_deg'], 'window_open_s': win[s['target']][0],
                             'predicted_start_s': pred, 'actual_start_s': None if st is None else st['t'],
                             'late_s': None if (st is None or pred is None) else st['t']-pred})
            obs = [e for e in ev if e['event'] == 'observed']
            miss = [e for e in ev if e['event'] == 'missed']
            summary.setdefault(f'stare_{stare:g}s', {'observed': 0, 'missed_after_select': 0})
            summary[f'stare_{stare:g}s']['observed'] += len(obs)
            summary[f'stare_{stare:g}s']['missed_after_select'] += len(miss)
    return rows, summary


def stats(rows):
    out = {}
    for first in (True, False):
        v = [r['late_s'] for r in rows if r['first_in_pass'] == first and r['late_s'] is not None]
        if v:
            out['first_target' if first else 'target_to_target'] = {'n': len(v), 'late_mean_s': float(np.mean(v)),
                                                                  'late_min_s': float(np.min(v)), 'late_max_s': float(np.max(v))}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--design', default='../outputs/design_500km_proposal')
    ap.add_argument('--stare-s', type=float, nargs='+', default=[10.0, 30.0, 50.0])
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    res = {'passes': pass_starts(), 'note': 'late_s = actual settled time - predicted stare start (+ = later than predicted)',
           'settings': {'old': '2.0 deg/s slew cap on the slew part only; predictor 8 s + angle/1.5 deg/s, stare from window open',
                        'new': 'same limiter; predictor 8 s + angle/1.85 deg/s, first target +7 s after window open',
                        'recommended': 'whole body rate capped at 2.5 deg/s (tracking + slew); same new predictor'}}
    for pred in ('old', 'new', 'recommended'):
        rows, summ = run(args, pred)
        res[pred] = {'timing': stats(rows), 'counts': summ, 'rows': rows}
        print(pred, json.dumps(stats(rows)), json.dumps(summ), flush=True)
    (out/'summary.json').write_text(json.dumps(res, indent=2, ensure_ascii=False, default=float), encoding='utf-8')


if __name__ == '__main__':
    main()
