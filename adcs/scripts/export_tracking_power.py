"""tracking_power_timeline (IR-04, proposed 1.2.0) for one continuous pass over Korea.

Time series of incremental wheel electrical power above the baseline (wheel idle
electronics are in the power team's baseline), with the adcs_electrical_policy
that defines it.  Pass: sat-A, 500 km design, 10 s stares, slew limit 2 deg/s,
null-space wheel management ON (bias 0.04 N m s), wheel friction 0.5 mN m.

The loss law is the repository's phenomenological model (src.dynamics.bus_power),
NOT a datasheet power map: re-run once the wheel product is chosen.

Usage (from adcs/):
    python -m scripts.export_tracking_power --output outputs/tracking_power_NEW
"""
import argparse
import csv
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import Config  # noqa: E402
from src.nullspace import NullspaceManager, WheelFriction, null_vector  # noqa: E402
from src.sequence import run_pass  # noqa: E402
from scripts.run_selection_checks import setup  # noqa: E402


def components(cfg, u, h, regen_eff):
    w = h/cfg.Js; w0 = cfg.h0/cfg.Js
    mech = u*w
    shaft = np.where(mech > 0, mech/cfg.motor_efficiency, mech*regen_eff)
    copper = cfg.torque_loss*u*u
    speed = cfg.speed_loss*np.maximum(w*w-w0*w0, 0)
    driver = cfg.active_driver_loss*(np.abs(u) > 1e-12)
    return shaft, copper, speed, driver


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--design', default='../outputs/design_500km_proposal')
    ap.add_argument('--wheel-inertia', type=float, default=6.4e-4)
    ap.add_argument('--regen', type=float, default=0.0, help='regeneration efficiency 0..1 (0 = no credit, conservative)')
    ap.add_argument('--step-s', type=float, default=0.1)
    ap.add_argument('--no-nullspace', action='store_true')
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    a = SimpleNamespace(request='examples/continuous_pass/orbit_request.json', adcs_request=str(Path(args.design)/'requests'/'adcs.json'),
                        orbit_dir='../outputs/continuous_pass_orbit_500km_20261115', satellite='sat-A', pass_start=18667,
                        lead_s=90., priority=['syn-pyeongtaek-lng=3', 'syn-incheon-landfill=2'])
    mission, params, eph, targets, standby, t0, t1, sun = setup(a)
    p = dict(params)
    p['wheel_inertia_kg_m2'] = args.wheel_inertia
    p['wheel_speed_limit_rad_s'] = 0.4/args.wheel_inertia*1.0001
    mgr = None
    if not args.no_nullspace:
        n = null_vector(Config.from_parameters(p).A)
        p['initial_wheel_momentum_nms'] = (0.08*n).tolist()
    cfg = Config.from_parameters(p)
    if not args.no_nullspace:
        mgr = NullspaceManager(cfg)
    tr, ev, _ = run_pass(cfg, targets, standby, t0, t1, stare_s=10., max_slew_rate_deg_s=2., selection='priority_deadline',
                         wheel_manager=mgr, wheel_friction=WheelFriction())
    dt = float(np.median(np.diff(tr['t'])))
    every = max(1, int(round(args.step_s/dt)))
    rows, tot = [], []
    for i in range(len(tr['t'])):
        sh, cu, sp, dr = components(cfg, tr['u'][i], tr['h'][i], args.regen)
        P = float(np.sum(sh+cu+sp+dr))
        tot.append((P, float(np.sum(sh)), float(np.sum(cu)), float(np.sum(sp+dr))))
        if i % every == 0:
            rows.append([f"{tr['t'][i]:.2f}", tr['mode'][i], tr['target'][i], f'{P:.4f}', f'{np.sum(sh):.4f}', f'{np.sum(cu):.4f}',
                         f'{np.sum(sp+dr):.4f}', *[f'{x:.3f}' for x in tr['h'][i]/cfg.Js*60/(2*np.pi)], *[f'{x*1000:.3f}' for x in tr['u'][i]]])
    with open(out/'tracking_power_timeline.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['t_s', 'mode', 'target', 'p_wheels_incremental_w', 'p_shaft_w', 'p_copper_w', 'p_speed_driver_w',
                    'rpm_w1', 'rpm_w2', 'rpm_w3', 'rpm_w4', 'torque_mnm_w1', 'torque_mnm_w2', 'torque_mnm_w3', 'torque_mnm_w4'])
        w.writerows(rows)
    T = np.array(tot)
    modes = np.array(tr['mode'])
    by_mode = {m: {'mean_w': float(T[modes == m, 0].mean()), 'max_w': float(T[modes == m, 0].max()),
                   'time_s': float(np.sum(modes == m)*dt)} for m in sorted(set(tr['mode']))}
    ipk = int(np.argmax(T[:, 0]))
    policy = {'adcs_electrical_policy': {
        'baseline_includes_wheel_idle': True,
        'motor_efficiency': cfg.motor_efficiency,
        'regeneration_efficiency': args.regen,
        'incremental_loss_model': 'repository phenomenological law (src.dynamics.bus_power): positive shaft work / efficiency + torque^2 copper/driver loss + speed^2 loss above initial speed; NOT a datasheet map',
        'loss_parameters': {'torque_loss_w_per_nm2': float(cfg.torque_loss[0]), 'speed_loss_w_per_rad_s2': float(cfg.speed_loss[0]),
                            'active_driver_loss_w': float(cfg.active_driver_loss[0])},
        'wheel': {'momentum_limit_nms': 0.4, 'torque_limit_nm': float(cfg.u_limit[0]), 'spin_inertia_kg_m2': args.wheel_inertia,
                  'note': 'RW4-0.4 class (0.4 N m s at ~6000 rpm); datasheet power is TBD'},
        'null_space_management': not args.no_nullspace,
        'tracking_power_timeline_file': 'tracking_power_timeline.csv',
        'applies_to': {'satellite': 'sat-A', 'span_s': [float(t0), float(t1)], 'epoch_utc': mission['epoch_utc']}},
        'summary': {'span_s': float(t1-t0), 'energy_wh': float(T[:, 0].sum()*dt/3600), 'mean_w': float(T[:, 0].mean()),
                    'peak_w': float(T[ipk, 0]), 'peak_at_s': float(tr['t'][ipk]), 'peak_mode': tr['mode'][ipk],
                    'peak_breakdown_w': {'shaft': T[ipk, 1], 'copper': T[ipk, 2], 'speed_driver': T[ipk, 3]},
                    'p99_w': float(np.percentile(T[:, 0], 99)), 'time_above_10w_s': float(np.sum(T[:, 0] > 10)*dt),
                    'by_mode': by_mode,
                    'observed': [e['target'] for e in ev if e['event'] == 'observed']},
        'notes': ['W above baseline; the power team adds bus voltage / other loads to get battery current',
                  'regeneration 0 by default: braking energy is not credited to the bus (conservative); rerun with --regen for a wheel that returns power',
                  'friction work (0.5 mN m Coulomb) is inside the shaft term through the motor torque that fights it']}
    (out/'adcs_electrical_policy.json').write_text(json.dumps(policy, indent=2, ensure_ascii=False), encoding='utf-8')
    s = policy['summary']
    print({k: (round(v, 3) if isinstance(v, float) else v) for k, v in s.items() if k not in ('by_mode', 'peak_breakdown_w')})
    print('peak breakdown', {k: round(v, 2) for k, v in s['peak_breakdown_w'].items()})
    print('by mode', {m: {k: round(v, 2) for k, v in d.items()} for m, d in by_mode.items()})


if __name__ == '__main__':
    main()
