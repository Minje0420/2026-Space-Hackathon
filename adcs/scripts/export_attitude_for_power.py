"""Attitude history CSVs for the power team (sun vector in body axes during imaging).

Writes, for each scheduled 500 km design observation (stare with free roll) and
for one continuous pass over Korea (slews + 10 s stares + nadir standby):
  t_s, mode, target, q_w..q_z (body->GCRS, Hamilton), sun_body_x/y/z, eclipse,
  array_cos_drive_tracking = sqrt(sx^2+sz^2)  (best case: Y-axis drive turned to the Sun)
  array_cos_drive_0deg     = max(0, -sz)       (drive held at 0 deg, normal -Z)

Usage (from adcs/):
    python -m scripts.export_attitude_for_power --output outputs/attitude_for_power_NEW
"""
import argparse
import csv
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import Config, quat_conjugate, quat_rotate  # noqa: E402
from src.geometry import Ephemeris, Reference  # noqa: E402
from src.sequence import run_pass  # noqa: E402
from scripts.run_mekf_study import load_case, sun_directions  # noqa: E402
from scripts.run_selection_checks import setup  # noqa: E402

RE = 6378137.0


def rows_for(t, q, sun, pos, mode, target):
    s = sun(t); r = pos(t)
    sb = quat_rotate(quat_conjugate(q), s)
    ecl = bool(r@s < 0 and np.linalg.norm(r-(r@s)*s) < RE)
    return [f'{t:.2f}', mode, target, *[f'{x:.9f}' for x in q], *[f'{x:.6f}' for x in sb], int(ecl),
            f'{0.0 if ecl else math.hypot(sb[0], sb[2]):.5f}', f'{0.0 if ecl else max(0.0, -sb[2]):.5f}']


HEAD = ['t_s', 'mode', 'target', 'q_w', 'q_x', 'q_y', 'q_z', 'sun_body_x', 'sun_body_y', 'sun_body_z', 'eclipse',
        'array_cos_drive_tracking', 'array_cos_drive_0deg']


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--design', default='../outputs/design_500km_proposal')
    ap.add_argument('--step-s', type=float, default=1.0)
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    request, adcs, rows, _ = load_case(args.design)
    mission, params = adcs['mission'], adcs['parameters']
    fac = {f['facility_id']: f for f in mission['facilities']}
    summary = []
    for sc in request['scenarios']:
        eph = Ephemeris(rows, sc['satellite_id'], 5.)
        ref = Reference(eph, fac[sc['facility_id']], mission, params, time_range=(sc['start_s']-1, sc['end_s']+1))
        st, sv = sun_directions(mission['epoch_utc'], sc['start_s']-2, sc['end_s']+2)
        sun = lambda t: sv[int(np.clip(round(t-st[0]), 0, len(st)-1))]  # noqa: E731
        path = out/f"design_{sc['case_id']}_{sc['facility_id']}.csv"
        cos = []
        with open(path, 'w', newline='') as f:
            w = csv.writer(f); w.writerow(HEAD)
            for t in np.arange(sc['start_s'], sc['end_s']+1e-9, args.step_s):
                row = rows_for(t, ref(t)[0], sun, eph.position, 'stare', sc['facility_id']); w.writerow(row)
                cos.append((float(row[-2]), float(row[-1])))
        c = np.array(cos)
        summary.append((path.name, sc['end_s']-sc['start_s'], c[:, 0].mean(), c[:, 0].min(), c[:, 1].mean()))
    from types import SimpleNamespace
    a = SimpleNamespace(request='examples/continuous_pass/orbit_request.json', adcs_request=str(Path(args.design)/'requests'/'adcs.json'),
                        orbit_dir='../outputs/continuous_pass_orbit_500km_20261115', satellite='sat-A', pass_start=18667,
                        lead_s=90., priority=['syn-pyeongtaek-lng=3', 'syn-incheon-landfill=2'])
    mission2, params2, eph2, targets, standby, t0, t1, sun2 = setup(a)
    cfg = Config.from_parameters(params2)
    tr, ev, _ = run_pass(cfg, targets, standby, t0, t1, stare_s=10., max_slew_rate_deg_s=2., selection='priority_deadline')
    every = max(1, int(round(args.step_s/float(np.median(np.diff(tr['t']))))))
    path = out/'continuous_pass_stare10s.csv'; cos = []
    with open(path, 'w', newline='') as f:
        w = csv.writer(f); w.writerow(HEAD)
        for i in range(0, len(tr['t']), every):
            row = rows_for(float(tr['t'][i]), tr['q'][i], sun2, eph2.position, tr['mode'][i], tr['target'][i]); w.writerow(row)
            cos.append((float(row[-2]), float(row[-1])))
    c = np.array(cos)
    summary.append((path.name, t1-t0, c[:, 0].mean(), c[:, 0].min(), c[:, 1].mean()))
    with open(out/'README.txt', 'w', encoding='utf-8') as f:
        f.write('Attitude history for power analysis (ADCS, 2026-11-15)\n'
                'Body frame: +Z nadir/payload, -Z space (trackers), wings along +-Y, 1-axis drive about Y, 0 deg = normal -Z.\n'
                'q: body->GCRS (Hamilton wxyz). sun_body: unit Sun vector in body axes. eclipse: cylindrical shadow.\n'
                'array_cos_drive_tracking: cos(incidence) if the drive is turned to the Sun (best case for a Y-axis drive).\n'
                'array_cos_drive_0deg: cos(incidence) with the drive held at 0 deg.\n'
                'Design files: free-roll stares of the scheduled observations. continuous_pass: slews, 10 s stares, nadir standby (no yaw steering).\n\n'
                'file, duration_s, mean cos (tracking), min cos (tracking), mean cos (drive 0)\n')
        for s in summary:
            f.write(f'{s[0]}, {s[1]:.1f}, {s[2]:.3f}, {s[3]:.3f}, {s[4]:.3f}\n')
    for s in summary:
        print(s)


if __name__ == '__main__':
    main()
