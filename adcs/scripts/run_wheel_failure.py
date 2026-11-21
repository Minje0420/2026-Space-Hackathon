"""Single reaction-wheel failure study on the 500 km design (pyramid, 4 wheels).

Cases
  nominal         : 4 wheels
  fail_wK         : wheel K failed AND detected -> removed from the allocator (3 wheels)
  undetected_wK   : wheel K dead (torque 0) but the allocator still assumes 4 wheels

Parts
  1) capability: worst-direction body torque / momentum / steady-rate envelopes (exact LPs)
  2) stare: MEKF closed loop on the scheduled observations (pointing, wheel use, saturation)
  3) one continuous pass (stare 10/20/30 s): how many targets still fit

Usage (from adcs/):
    python -m scripts.run_wheel_failure --design ../outputs/design_500km_proposal --output outputs/wheel_fail_NEW
"""
import argparse
import contextlib
import io
import json
import math
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import Config  # noqa: E402
from src.estimation import SensorConfig  # noqa: E402
from src.geometry import Ephemeris, Reference  # noqa: E402
from src.qualification import wheel_rate_capacity_rad_s  # noqa: E402
from scripts.run_mekf_study import load_case, run_one, sun_directions  # noqa: E402

CTX = {}


def case_params(params, case):
    p = json.loads(json.dumps(params))
    n = len(p['wheel_axes_body'])
    if case == 'nominal':
        return p
    kind, w = case.split('_w'); k = int(w)-1
    if kind == 'fail':
        p['wheel_axes_body'] = [a for i, a in enumerate(p['wheel_axes_body']) if i != k]
        h0 = p.get('initial_wheel_momentum_nms', [0]*n)
        p['initial_wheel_momentum_nms'] = [x for i, x in enumerate(h0) if i != k]
        for key in ('wheel_inertia_kg_m2', 'wheel_torque_limit_nm', 'wheel_momentum_limit_nms', 'wheel_speed_limit_rad_s'):
            if isinstance(p.get(key), list):
                p[key] = [x for i, x in enumerate(p[key]) if i != k]
    elif kind == 'undetected':
        ul = p.get('wheel_torque_limit_nm', .05)
        ul = list(ul) if isinstance(ul, list) else [float(ul)]*n
        ul[k] = 0.0
        p['wheel_torque_limit_nm'] = ul
    return p


def fib(n=600):
    i = np.arange(n)+.5
    phi = np.arccos(1-2*i/n); th = np.pi*(1+5**.5)*i
    return np.column_stack([np.cos(th)*np.sin(phi), np.sin(th)*np.sin(phi), np.cos(phi)])


def envelope(A, lim, dirs):
    """min over directions of max s with A x = s d, |x_i| <= lim_i (exact LP per direction)."""
    from scipy.optimize import linprog
    n = A.shape[1]; worst = np.inf
    for d in dirs:
        r = linprog(np.r_[np.zeros(n), -1.], A_eq=np.hstack([A, -d[:, None]]), b_eq=np.zeros(3),
                    bounds=[(-l, l) for l in lim]+[(0, None)], method='highs')
        worst = min(worst, r.x[-1])
    return float(worst)


def pinv_envelope(A, lim, dirs):
    """Same, but with the controller's pseudo-inverse allocation (no re-optimisation)."""
    P = np.linalg.pinv(A)
    return float(min(np.min(lim/np.maximum(np.abs(P@d), 1e-15)) for d in dirs))


def capability(params, need_rate):
    cfg = Config.from_parameters(params)
    dirs = fib()
    t_lp = envelope(cfg.A, cfg.u_limit, dirs)
    t_pi = pinv_envelope(cfg.A, cfg.u_limit, dirs)
    h_lp = envelope(cfg.A, cfg.h_limit, dirs)
    rate, _ = wheel_rate_capacity_rad_s(cfg)
    Jmax = float(np.max(np.linalg.eigvalsh(cfg.J)))
    return {'wheels': int(cfg.A.shape[1]),
            'torque_envelope_nm': t_lp, 'torque_envelope_pinv_nm': t_pi,
            'momentum_envelope_nms': h_lp, 'steady_rate_capacity_deg_s': math.degrees(rate),
            'max_angular_accel_deg_s2': math.degrees(t_pi/Jmax),
            'rate_margin_vs_stare_target': rate/need_rate}


def setup(design, warmup):
    request, adcs, rows, label = load_case(design)
    CTX.update(request=request, adcs=adcs, rows=rows, warmup=warmup, refs={})
    mission, params = adcs['mission'], adcs['parameters']
    fac = {f['facility_id']: f for f in mission['facilities']}
    for i, sc in enumerate(request['scenarios']):
        eph = Ephemeris(rows, sc['satellite_id'], 5.)
        ref = Reference(eph, fac[sc['facility_id']], mission, params, time_range=(sc['start_s']-warmup-1, sc['end_s']+1))
        sun = sun_directions(mission['epoch_utc'], sc['start_s']-warmup-2, sc['end_s']+2)
        CTX['refs'][i] = (sc, eph, ref, sun)


def one(job):
    case, obs, seed = job
    p = case_params(CTX['adcs']['parameters'], case)
    cfg = Config.from_parameters(p)
    sc, eph, ref, sun = CTX['refs'][obs]
    m, _ = run_one(cfg, SensorConfig.from_parameters({}), ref, eph, sc, 'mekf', 9100+seed, CTX['warmup'], sun)
    keep = ('pointing_rms_arcsec', 'pointing_max_arcsec', 'knowledge_cross_rms_arcsec',
            'wheel_momentum_max_nms', 'wheel_torque_cmd_max_nm', 'wheel_saturated_fraction')
    return case, obs, {k: m[k] for k in keep}


def continuous(out, adcs, cases, args):
    from scripts.run_continuous_pass import main as cp_main
    res = {}
    reqdir = out/'requests'; reqdir.mkdir()
    for case in cases:
        a = json.loads(json.dumps(adcs)); a['parameters'] = case_params(adcs['parameters'], case)
        path = reqdir/f'adcs_{case}.json'; path.write_text(json.dumps(a), encoding='utf-8')
        sub = out/f'continuous_{case}'
        with contextlib.redirect_stdout(io.StringIO()):
            cp_main(['--orbit-dir', args.orbit_dir, '--request', args.orbit_request, '--adcs-request', str(path),
                     '--output', str(sub), '--pass-start', str(args.pass_start), '--stare-s', '10', '20', '30'])
        s = json.loads((sub/'summary.json').read_text(encoding='utf-8'))
        res[case] = {k: {'observed': v['observed'],
                         'order': [e['target'] for e in v['events'] if e['event'] == 'observed'],
                         'slews': [(round(x['angle_deg'], 1), None if x['time_to_settle_s'] is None else round(x['time_to_settle_s'], 1)) for x in v['slews']],
                         'peak_wheel_momentum_nms': v['peak_wheel_momentum_nms'], 'saturated_fraction': v['saturated_fraction'],
                         'max_attitude_error_during_stare_arcsec': v['max_attitude_error_during_stare_arcsec']}
                     for k, v in s['runs'].items()}
        print('pass', case, {k: (v['observed'], v['order']) for k, v in res[case].items()}, flush=True)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--design', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--seeds', type=int, default=5)
    ap.add_argument('--warmup-s', type=float, default=200.)
    ap.add_argument('--procs', type=int, default=2)
    ap.add_argument('--orbit-dir', default='../outputs/continuous_pass_orbit_500km_20261115')
    ap.add_argument('--orbit-request', default='examples/continuous_pass/orbit_request.json')
    ap.add_argument('--pass-start', type=float, default=18667)
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    t0 = time.time()
    request, adcs, _, label = load_case(args.design)
    params = adcs['parameters']
    n = len(params['wheel_axes_body'])
    need = math.radians(float(adcs['mission']['constraints']['stare_peak_rate_target_deg_s']))
    fails = [f'fail_w{k}' for k in range(1, n+1)]
    undet = [f'undetected_w{k}' for k in range(1, n+1)]
    cap = {c: capability(case_params(params, c), need) for c in ['nominal']+fails}
    for c, v in cap.items():
        print('cap', c, {k: round(x, 4) for k, x in v.items()}, flush=True)
    cases = ['nominal']+fails+undet
    jobs = [(c, o, s) for c in cases for o in range(len(request['scenarios'])) for s in range(args.seeds)]
    with Pool(args.procs, initializer=setup, initargs=(args.design, args.warmup_s)) as pool:
        res = pool.map(one, jobs)
    stare = {}
    for c, o, m in res:
        stare.setdefault(c, {}).setdefault(f'obs_{o+1:03d}', []).append(m)
    stare_sum = {}
    for c, by in stare.items():
        stare_sum[c] = {}
        for o, lst in by.items():
            row = {}
            for k in lst[0]:
                v = np.array([x[k] for x in lst])
                row[k] = float(np.sqrt(np.mean(v**2))) if 'rms' in k else float(v.max())
            stare_sum[c][o] = row
        print('stare', c, {o: (round(r['pointing_rms_arcsec'], 1), round(r['pointing_max_arcsec'], 1), round(r['wheel_momentum_max_nms'], 4), round(r['wheel_saturated_fraction'], 3))
                           for o, r in stare_sum[c].items()}, flush=True)
    cp = continuous(out, adcs, ['nominal']+fails, args)
    result = {'description': 'Single reaction-wheel failure, 500 km design, 54.7 deg pyramid',
              'design': args.design, 'label': label, 'stare_rate_target_deg_s': math.degrees(need),
              'cases': {'nominal': '4 wheels', 'fail_wK': 'wheel K failed and detected: removed from allocation (3 wheels)',
                        'undetected_wK': 'wheel K dead (torque 0, momentum frozen) but allocator still uses 4-wheel pseudo-inverse'},
              'capability': cap,
              'capability_notes': {'torque_envelope_nm': 'worst-direction body torque, best allocation (LP)',
                                   'torque_envelope_pinv_nm': 'worst-direction body torque with the pseudo-inverse allocator actually used',
                                   'momentum_envelope_nms': 'worst-direction body momentum storage (LP, from zero)',
                                   'steady_rate_capacity_deg_s': 'worst-direction steady body rate the wheels can absorb (src.qualification)'},
              'stare_mekf': {'seeds': args.seeds, 'warmup_s': args.warmup_s,
                             'note': 'rms: RMS over runs of per-run RMS; max: max over runs; STIM300-class gyro, 2 star trackers',
                             'results': stare_sum},
              'continuous_pass': cp,
              'limitations': ['failure present for the whole run (no mid-stare transient / fault-detection delay)',
                              'failed wheel assumed to stop exerting torque cleanly (no bearing seizure torque)',
                              'no disturbance torques; perfect wheel tachometers',
                              'continuous pass: perfect attitude knowledge as in CONTINUOUS_PASS.md'],
              'elapsed_s': round(time.time()-t0, 1)}
    (out/'summary.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    plot(out, result)
    print('wrote', out, result['elapsed_s'], 's')


def plot(out, r):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    ink, ink2, surf = '#0b0b0b', '#52514e', '#fcfcfb'
    blue, orange, gray = '#2a78d6', '#eb6834', '#a3a29e'
    fig, ax = plt.subplots(3, 1, figsize=(10, 11), facecolor=surf)
    for a in ax:
        a.set_facecolor(surf); a.spines[['top', 'right']].set_visible(False); a.grid(axis='y', alpha=.25)
    cap = r['capability']; names = list(cap)
    lab = ['4 wheels' if c == 'nominal' else f'wheel {c[-1]} failed' for c in names]
    x = np.arange(len(names)); w = .38
    tq = [cap[c]['torque_envelope_pinv_nm']*1000 for c in names]
    rt = [cap[c]['steady_rate_capacity_deg_s'] for c in names]
    ax[0].bar(x, tq, .5, color=blue, label='worst-direction torque [mN·m] (actual allocator)', edgecolor=surf, lw=2)
    for xi, v in zip(x, tq):
        ax[0].text(xi, v+1, f'{v:.0f} mN·m', ha='center', fontsize=8, color=ink2)
    ax[0].set_xticks(x, lab); ax[0].set_ylabel('mN·m', color=ink2)
    ax[0].set_title('1) Worst-direction body torque available (bars) and steady rate capacity (labels)', loc='left', fontsize=11, color=ink)
    for xi, v, t in zip(x, rt, tq):
        ax[0].text(xi, t*0.45, f'rate cap.\n{v:.1f}°/s', ha='center', fontsize=8, color='white')
    ax[0].legend(frameon=False, fontsize=8, loc='upper right'); ax[0].set_ylim(0, max(tq)*1.25)
    st = r['stare_mekf']['results']
    obs = sorted(next(iter(st.values())))
    groups = [('nominal', '4 wheels')]+[(f'fail_w{k}', f'w{k} failed\n(detected)') for k in range(1, 5)]+[(f'undetected_w{k}', f'w{k} dead\n(NOT detected)') for k in range(1, 5)]
    xs = np.arange(len(groups))
    for j, o in enumerate(obs):
        vals = [st[g][o]['pointing_rms_arcsec'] for g, _ in groups]
        cols = [gray if g.startswith('undetected') else (blue if j == 0 else orange) for g, _ in groups]
        ax[1].bar(xs+(j-.5)*w, vals, w, color=cols, edgecolor=surf, lw=2, label=f'{o} pointing RMS' if True else None)
        for xi, v in zip(xs+(j-.5)*w, vals):
            ax[1].text(xi, v+1, f'{v:.0f}', ha='center', fontsize=7, color=ink2)
    ax[1].set_ylim(0, max(st[g][o]['pointing_rms_arcsec'] for g, _ in groups for o in obs)*1.25); ax[1].set_xticks(xs, [l for _, l in groups], fontsize=8)
    ax[1].set_ylabel('arcsec', color=ink2)
    from matplotlib.patches import Patch
    ax[1].legend(handles=[Patch(color=blue, label=f'{obs[0]}'), Patch(color=orange, label=f'{obs[1]}' if len(obs) > 1 else ''),
                          Patch(color=gray, label='undetected failure (both obs)')], frameon=False, fontsize=8, loc='upper left')
    ax[1].set_title('2) Stare pointing error RMS, MEKF closed loop (STIM300-class gyro)', loc='left', fontsize=11, color=ink)
    cp = r['continuous_pass']; cn = list(cp)
    for j, (k, col) in enumerate([('stare_10s', blue), ('stare_20s', orange), ('stare_30s', '#1f9e74')]):
        vals = [cp[c][k]['observed'] for c in cn]
        ax[2].bar(np.arange(len(cn))+(j-1)*.27, vals, .27, color=col, edgecolor=surf, lw=2, label=k.replace('stare_', 'stare '))
    ax[2].set_xticks(np.arange(len(cn)), ['4 wheels' if c == 'nominal' else f'wheel {c[-1]} failed' for c in cn])
    ax[2].set_ylabel('targets imaged', color=ink2); ax[2].set_ylim(0, 5.5)
    ax[2].legend(frameon=False, fontsize=8, loc='upper right', ncol=3)
    ax[2].set_title('3) One continuous pass over Korea: targets imaged (5 candidates)', loc='left', fontsize=11, color=ink)
    fig.suptitle('Single reaction-wheel failure, 500 km, 54.7° pyramid (detected = wheel removed from allocation)', fontsize=11, color=ink)
    fig.tight_layout(); fig.savefig(out/'wheel_failure.png', dpi=150); plt.close(fig)


if __name__ == '__main__':
    main()
