"""Momentum dumping study on a design orbit (default sat-A, 500 km).

A) Dump-down: wheels start with |H_w| = 0.2 N m s (half the 0.4 limit) in a
   random direction while holding the nadir standby attitude; repeated for
   several directions/start times.
B) One day of environmental torques (residual magnetic dipole, gravity
   gradient, constant aero torque) holding nadir, dumping OFF vs ON.

Usage (from adcs/):
    python -m scripts.run_momentum_dump --design ../outputs/design_500km_proposal --output outputs/momentum_NEW
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.detumble import OrbitField  # noqa: E402
from src.dynamics import Config  # noqa: E402
from src.frames import FrameContext  # noqa: E402
from src.geometry import Ephemeris  # noqa: E402
from src.momentum import DumpConfig, simulate_hold, time_to_below  # noqa: E402
from src.sequence import NadirReference  # noqa: E402
from scripts.run_mekf_study import read_ephemeris  # noqa: E402

COL = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100']


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--design', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--satellite', default='sat-A')
    ap.add_argument('--runs', type=int, default=10)
    ap.add_argument('--h0', type=float, default=0.2, help='initial stored momentum |H_w| for scenario A [N m s]')
    ap.add_argument('--day-hours', type=float, default=24.0)
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    started = time.time()
    adcs = json.loads((Path(args.design)/'requests'/'adcs.json').read_text(encoding='utf-8'))
    mission, params = adcs['mission'], adcs['parameters']
    cfg = Config.from_parameters(params)
    eph = Ephemeris(read_ephemeris(adcs['inputs']['ephemeris']['path']), args.satellite, 5.)
    sat = next(s for s in mission['satellites'] if s['satellite_id'] == args.satellite)
    a = 6378137.0+float(sat['altitude_m']); period = 2*math.pi/math.sqrt(3.986004418e14/a**3)
    frames = FrameContext(mission['epoch_utc'])
    span = (0.0, float(eph.t[-1])-5)
    ref = NadirReference(eph, span[0], span[1], step=1.0)
    orbit = OrbitField(eph, frames, span[0], span[1], 1.0)
    dump = DumpConfig()
    res = {'description': 'Reaction-wheel momentum dumping with magnetorquers (cross-product law)',
           'orbit': {'satellite': args.satellite, 'altitude_km': a/1000-6378.137, 'period_s': period},
           'controller_gains': {'kp_nm_rad': cfg.kp.tolist(), 'kd_nms_rad': cfg.kd.tolist()},
           'wheel_momentum_limit_nms': float(cfg.h_limit[0]),
           'dump': {'law': 'm = k (H_w x B)/|B|^2, per-axis clip; tau = -k * (H_w perpendicular to B)',
                    'gain_per_s': dump.gain_per_s, 'dipole_limit_am2': dump.dipole_limit_am2,
                    'hysteresis_nms': [dump.start_nms, dump.stop_nms], 'command_rate_hz': 1.0,
                    'magnetometer_noise_nT': dump.magnetometer_noise_t*1e9},
           'environment': {'field': 'IGRF-14 2025 dipole', 'residual_dipole_am2': list(dump.residual_dipole_am2),
                           'aero_torque_nm_body': list(dump.aero_torque_nm), 'gravity_gradient': dump.gravity_gradient},
           'attitude': 'nadir standby hold with existing PD+FF wheels, perfect knowledge',
           'limitations': ['dipole field only', 'residual dipole and aero torque are constant assumed values',
                           'magnetometer read while torquers are on (no duty cycling)',
                           'nullspace wheel speed (+,-,+,- pattern on the pyramid) is not changed by dumping'],
           'scenarios': {}}
    rng0 = np.random.default_rng(42)
    runsA = []; keepA = []
    for i in range(args.runs):
        d = rng0.normal(size=3); d /= np.linalg.norm(d)
        h0 = np.linalg.pinv(cfg.A)@(args.h0*d)
        t0 = float(rng0.uniform(0, period))
        tr, _ = simulate_hold(cfg, ref, orbit, t0, 2.0*period, h0, dump, np.random.default_rng(100+i))
        t02 = time_to_below(tr, 0.02); t05 = time_to_below(tr, 0.05)
        runsA.append({'start_s': t0, 'direction_body': d.tolist(),
                      't_below_0p05_orbits': None if t05 is None else t05/period,
                      't_below_0p02_orbits': None if t02 is None else t02/period,
                      'final_H_nms': float(np.linalg.norm(tr['H'][-1])),
                      'max_attitude_error_arcsec': math.degrees(tr['max_attitude_error_rad'])*3600,
                      'wheel_saturated_fraction': tr['saturated_fraction'],
                      'torquer_saturated_fraction': float(np.mean(np.any(np.abs(tr['m']) >= dump.dipole_limit_am2-1e-9, axis=1)))})
        keepA.append(tr)
        print('A', i, {k: (round(v, 3) if isinstance(v, float) else None) for k, v in runsA[-1].items() if k not in ('direction_body',)}, flush=True)
    t02s = [r['t_below_0p02_orbits'] for r in runsA if r['t_below_0p02_orbits'] is not None]
    res['scenarios']['A_dump_down'] = {'initial_H_nms': args.h0, 'runs': len(runsA),
        'reached_0p02': f'{len(t02s)}/{len(runsA)}',
        't_below_0p02_orbits': {'median': float(np.median(t02s)) if t02s else None, 'max': float(np.max(t02s)) if t02s else None},
        'max_attitude_error_arcsec': float(max(r['max_attitude_error_arcsec'] for r in runsA)),
        'details': runsA}
    day = args.day_hours*3600
    trB = {}
    nominal_dip = np.asarray(dump.residual_dipole_am2)
    worst_dip = tuple((nominal_dip*0.2/np.linalg.norm(nominal_dip)).tolist())
    res['environment']['pessimistic_residual_dipole_am2'] = list(worst_dip)
    for label, enabled, dip in (('nominal_off', False, tuple(nominal_dip)), ('pessimistic_off', False, worst_dip),
                                ('pessimistic_on', True, worst_dip)):
        dc = DumpConfig(enabled=enabled, residual_dipole_am2=dip)
        tr, _ = simulate_hold(cfg, ref, orbit, 0.0, min(day, span[1]-10), np.zeros(cfg.A.shape[1]), dc,
                              np.random.default_rng(7), dt=0.25, log_every_s=30.0)
        Hn = np.linalg.norm(tr['H'], axis=1)
        trB[label] = tr
        res['scenarios'][f'B_one_day_dump_{label}'] = {'hours': day/3600, 'max_H_nms': float(Hn.max()), 'final_H_nms': float(Hn[-1]),
            'max_fraction_of_limit': float(Hn.max()/cfg.h_limit[0]),
            'max_attitude_error_arcsec': math.degrees(tr['max_attitude_error_rad'])*3600,
            'dumping_time_fraction': float(np.mean(tr['dumping']))}
        print('B', label, res['scenarios'][f'B_one_day_dump_{label}'], flush=True)
    plot(out, keepA, trB, period, res, cfg)
    res['elapsed_s'] = round(time.time()-started, 1)
    (out/'summary.json').write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding='utf-8')
    print('wrote', out)


def plot(out, keepA, trB, period, res, cfg):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    ink, ink2, surf = '#0b0b0b', '#52514e', '#fcfcfb'
    fig, ax = plt.subplots(4, 1, figsize=(10, 13), facecolor=surf, gridspec_kw={'height_ratios': [1.3, 1, 1, 1.2]})
    for a in ax:
        a.set_facecolor(surf); a.spines[['top', 'right']].set_visible(False); a.grid(alpha=.25)
    for j, tr in enumerate(keepA):
        ax[0].plot(tr['t']/period, np.linalg.norm(tr['H'], axis=1), color='#2a78d6', lw=.9, alpha=.6,
                   label='stored wheel momentum |H_w| (10 runs)' if j == 0 else None)
    d = res['dump']
    ax[0].axhline(d['hysteresis_nms'][0], color=ink2, ls='--', lw=1, label=f"dump start {d['hysteresis_nms'][0]:g} N·m·s")
    ax[0].axhline(d['hysteresis_nms'][1], color=ink, ls=':', lw=1.2, label=f"dump stop {d['hysteresis_nms'][1]:g} N·m·s")
    ax[0].set_ylabel('N·m·s', color=ink2); ax[0].legend(frameon=False, fontsize=8, loc='upper right')
    ax[0].set_title(f"1) Dump-down from {res['scenarios']['A_dump_down']['initial_H_nms']:g} N·m·s (half of the 0.4 wheel limit) while holding nadir", loc='left', fontsize=11, color=ink)
    tr = keepA[0]
    for j in range(tr['h'].shape[1]):
        ax[1].plot(tr['t']/period, tr['h'][:, j], color=COL[j], lw=1, label=f'wheel {j+1}')
    ax[1].set_ylabel('N·m·s', color=ink2); ax[1].legend(frameon=False, fontsize=8, ncol=4, loc='upper right')
    ax[1].set_title('2) One run: individual wheel momenta', loc='left', fontsize=11, color=ink)
    for j, lab in enumerate('xyz'):
        ax[2].plot(tr['t']/period, tr['m'][:, j], color=COL[j], lw=.8, label=f'm{lab}')
    lim = d['dipole_limit_am2']
    ax[2].axhline(lim, color=ink, ls=':', lw=1); ax[2].axhline(-lim, color=ink, ls=':', lw=1, label=f'torquer limit ±{lim:g} A·m²')
    ax[2].set_ylim(-lim*1.2, lim*1.7)
    ax[2].set_ylabel('A·m²', color=ink2); ax[2].legend(frameon=False, fontsize=8, ncol=4, loc='upper right')
    ax[2].set_xlabel('time [orbits]', color=ink2)
    ax[2].set_title('3) Same run: magnetorquer dipole (off after momentum is below the stop level)', loc='left', fontsize=11, color=ink)
    labs = {'nominal_off': ('residual dipole 0.05 A·m², no dumping', '#1baf7a', '-'),
            'pessimistic_off': ('residual dipole 0.20 A·m², no dumping', '#eb6834', '-'),
            'pessimistic_on': ('residual dipole 0.20 A·m², dumping ON', '#2a78d6', '-')}
    for label, (txt, col, ls) in labs.items():
        t = trB[label]
        ax[3].plot(t['t']/3600, np.linalg.norm(t['H'], axis=1), color=col, lw=1.4, ls=ls, label=txt)
    ax[3].axhline(d['hysteresis_nms'][0], color=ink2, ls='--', lw=1)
    ax[3].set_xlabel('time [hours]', color=ink2); ax[3].set_ylabel('|H_w| [N·m·s]', color=ink2)
    ax[3].legend(frameon=False, fontsize=9, loc='center left')
    env = res['environment']
    ax[3].set_title("4) One day of environmental torque (residual dipole + aero + gravity gradient), nadir hold",
                    loc='left', fontsize=11, color=ink)
    fig.suptitle(f"Momentum dumping, {res['orbit']['satellite']} {res['orbit']['altitude_km']:.0f} km, IGRF-14 dipole, cross-product law", fontsize=12, color=ink)
    fig.tight_layout(); fig.savefig(out/'momentum_dump.png', dpi=150); plt.close(fig)


if __name__ == '__main__':
    main()
