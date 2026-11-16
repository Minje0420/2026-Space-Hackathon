"""Onboard target-selection checks (proposal 3(3)): wheel momentum and star tracker avoidance.

Runs one continuous pass over Korea (same setup as run_continuous_pass) with
the checks off and on, validates the wheel-momentum predictor against the
simulated wheels, and stresses each rule:
  * wheel: the pass starts with wheels already loaded (e.g. 0.30 N m s)
  * tracker: policy "both trackers required" (min_trackers=2), e.g. for the
    quantitative mode, since one tracker alone degrades knowledge ~1.5x

Usage (from adcs/):
    python -m scripts.run_selection_checks --output outputs/selection_NEW
"""
import argparse
import csv
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import Config  # noqa: E402
from src.estimation import SensorConfig  # noqa: E402
from src.geometry import Ephemeris, Reference  # noqa: E402
from src.sequence import NadirReference, SelectionChecks, TiltLimitedReference, run_pass  # noqa: E402
from scripts.run_continuous_pass import LABEL  # noqa: E402
from scripts.run_mekf_study import read_ephemeris, sun_directions  # noqa: E402


def setup(args):
    req = json.loads(Path(args.request).read_text(encoding='utf-8'))
    mission = req['mission']
    adcs = json.loads(Path(args.adcs_request).read_text(encoding='utf-8'))
    params = dict(adcs['parameters'])
    eph = Ephemeris(read_ephemeris(Path(args.orbit_dir)/'ephemeris.csv'), args.satellite, 5.)
    wins = [r for r in csv.DictReader(open(Path(args.orbit_dir)/'observation_windows.csv'))
            if r['satellite_id'] == args.satellite and abs(float(r['start_s'])-args.pass_start) < 600]
    wins.sort(key=lambda r: float(r['start_s']))
    prio = {p.split('=')[0]: float(p.split('=')[1]) for p in args.priority}
    fac = {f['facility_id']: f for f in mission['facilities']}
    t0 = min(float(w['start_s']) for w in wins)-args.lead_s
    t1 = max(float(w['end_s']) for w in wins)+90.0
    standby = NadirReference(eph, t0-1, t1+1)
    targets = []
    for w in wins:
        fid = w['facility_id']
        ref = TiltLimitedReference(Reference(eph, fac[fid], mission, params, time_range=(t0-1, t1+1)),
                                   eph, math.radians(mission['constraints']['off_nadir_max_deg']))
        targets.append({'id': fid, 'priority': prio.get(fid, 1.0), 'window': (float(w['start_s']), float(w['end_s'])), 'reference': ref})
    st, sv = sun_directions(mission['epoch_utc'], t0-5, t1+5)
    sun = lambda t: sv[int(np.clip(round(t-st[0]), 0, len(st)-1))]  # noqa: E731
    return mission, params, eph, targets, standby, t0, t1, sun




def summarize(config, tr, ev, chk):
    obs = [e for e in ev if e['event'] == 'observed']
    sel = [e for e in ev if e['event'] == 'select']
    # actual peak wheel fraction between each select and the end of its stare/miss
    ends = [e for e in ev if e['event'] in ('observed', 'missed')]
    seg = []
    for s in sel:
        e = next((x for x in ends if x['target'] == s['target'] and x['t'] >= s['t']), None)
        if e is None:
            continue
        m = (tr['t'] >= s['t']) & (tr['t'] <= e['t'])
        actual = float(np.max(np.abs(tr['h'][m])/config.h_limit)) if m.any() else None
        seg.append({'target': s['target'], 'predicted_wheel_fraction': s.get('predicted_wheel_fraction'),
                    'actual_wheel_fraction': actual, 'min_trackers_available_predicted': s.get('min_trackers_available')})
    stare = np.array([m == 'stare' for m in tr['mode']])
    return {'observed': len(obs), 'order': [e['target'] for e in obs],
            'skips': [{k: v for k, v in e.items() if k != 'event'} for e in ev if e['event'] == 'skip'],
            'missed': [{k: v for k, v in e.items() if k != 'event'} for e in ev if e['event'] == 'missed'],
            'segments': seg,
            'peak_wheel_fraction': float(np.max(np.abs(tr['h'])/config.h_limit[None, :])),
            'saturated_fraction': float(np.mean(tr['sat'])),
            'max_attitude_error_during_stare_arcsec': float(np.degrees(tr['att_err'][stare].max())*3600) if stare.any() else None}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--orbit-dir', default='../outputs/continuous_pass_orbit_500km_20261115')
    ap.add_argument('--request', default='examples/continuous_pass/orbit_request.json')
    ap.add_argument('--adcs-request', default='../outputs/design_500km_proposal/requests/adcs.json')
    ap.add_argument('--satellite', default='sat-A')
    ap.add_argument('--pass-start', type=float, default=18667)
    ap.add_argument('--lead-s', type=float, default=90.0)
    ap.add_argument('--stare-s', type=float, default=10.0)
    ap.add_argument('--max-slew-rate', type=float, default=2.0)
    ap.add_argument('--wheel-margin', type=float, default=0.9, help='predictor error is about +-0.06 of the limit')
    ap.add_argument('--stored-H', type=float, nargs='+', default=[0.35, 0.55, 0.65], help='body angular momentum already stored in the wheels [N m s], along body +X (worst axis found)')
    ap.add_argument('--priority', nargs='*', default=['syn-pyeongtaek-lng=3', 'syn-incheon-landfill=2'])
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    started = time.time()
    mission, params, eph, targets, standby, t0, t1, sun = setup(args)
    S = SensorConfig()

    def checks(wheel=True, trackers=True, min_trackers=1):
        return SelectionChecks(wheel_margin=args.wheel_margin if wheel else None,
                               sun_fn=sun if trackers else None, pos_fn=eph.position if trackers else None,
                               tracker_boresights_body=S.tracker_boresights_body if trackers else None,
                               sun_exclusion_rad=S.tracker_sun_exclusion_rad, earth_exclusion_rad=S.tracker_earth_exclusion_rad,
                               min_trackers=min_trackers)

    def run(cfg, chk):
        tr, ev, _ = run_pass(cfg, targets, standby, t0, t1, stare_s=args.stare_s,
                             max_slew_rate_deg_s=args.max_slew_rate, selection='priority_deadline', checks=chk)
        return tr, ev, summarize(cfg, tr, ev, chk)

    res = {'description': 'Onboard target selection checks: wheel momentum + star tracker Sun/Earth avoidance',
           'pass': {'satellite': args.satellite, 'span_s': [t0, t1], 'stare_s': args.stare_s,
                    'targets': [{'id': t['id'], 'label': LABEL.get(t['id'], t['id']), 'priority': t['priority'],
                                 'window_s': list(t['window'])} for t in targets]},
           'rules': {'wheel': f'reject if predicted |h_i| > {args.wheel_margin:g} x limit over slew (body rate up to {args.max_slew_rate:g} deg/s) and stare',
                     'tracker': 'reject if fewer than min_trackers trackers clear of Sun (34 deg, ignored in eclipse) and Earth limb (+20 deg) anywhere on the slew path (slerp) or stare',
                     'trackers': '2x on -Z tilted +-50 deg toward +-Y'},
           'rule_margin': args.wheel_margin,
           'scenarios': {}}
    traces = {}
    base = Config.from_parameters(params)
    for name, cfg, chk in [('nominal_checks_off', base, None), ('nominal_checks_on', base, checks())]:
        tr, ev, sm = run(cfg, chk); res['scenarios'][name] = sm; traces[name] = tr
        print(name, sm['observed'], sm['order'], 'skips', [(s['target'], s['reason']) for s in sm['skips']],
              'peak h', round(sm['peak_wheel_fraction'], 3), flush=True)
    # wheel stress: body momentum already stored in the wheels (e.g. disturbances, dumping overdue)
    for hl in args.stored_H:
        p = dict(params)
        p['initial_wheel_momentum_nms'] = (np.linalg.pinv(base.A)@np.array([hl, 0.0, 0.0])).tolist()
        cfg = Config.from_parameters(p)
        for tag, chk in (('off', None), ('on', checks())):
            name = f'wheel_loaded_{hl:g}nms_checks_{tag}'
            tr, ev, sm = run(cfg, chk); res['scenarios'][name] = sm; traces[name] = tr
            print(name, sm['observed'], sm['order'], 'skips', [(s['target'], s['reason'], round(s.get('predicted_wheel_fraction', 0), 2)) for s in sm['skips']],
                  'peak h', round(sm['peak_wheel_fraction'], 3), 'sat', round(sm['saturated_fraction'], 3),
                  'missed', [(m['target'], m['reason']) for m in sm['missed']], flush=True)
    # tracker policy stress: both trackers required
    tr, ev, sm = run(base, checks(min_trackers=2)); res['scenarios']['both_trackers_required'] = sm; traces['both_trackers_required'] = tr
    print('both_trackers_required', sm['observed'], sm['order'], 'skips', [(s['target'], s['reason'], s.get('min_trackers_available')) for s in sm['skips']], flush=True)
    seg = [x for s in res['scenarios'].values() for x in s['segments'] if x['predicted_wheel_fraction'] is not None and x['actual_wheel_fraction'] is not None]
    if seg:
        err = np.array([x['actual_wheel_fraction']-x['predicted_wheel_fraction'] for x in seg])
        res['wheel_predictor_check'] = {'segments': len(seg), 'actual_minus_predicted_fraction': {'mean': float(err.mean()), 'max': float(err.max()), 'min': float(err.min())}}
        print('predictor', res['wheel_predictor_check'], flush=True)
    res['limitations'] = ['perfect attitude knowledge, no disturbance torques (as in CONTINUOUS_PASS.md)',
                          'one pass, synthetic targets near named regions; clear sky; battery check is the power team\'s',
                          'tracker check uses a slerp slew path; the actual PD+FF path differs slightly',
                          'momentum predictor ignores transient overshoot; margin 0.8 covers it (see wheel_predictor_check)']
    res['elapsed_s'] = round(time.time()-started, 1)
    (out/'summary.json').write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding='utf-8')
    plot(out, res, traces, base, t0)
    print('wrote', out, res['elapsed_s'], 's')


def plot(out, res, traces, cfg, t0):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    ink, ink2, surf = '#0b0b0b', '#52514e', '#fcfcfb'
    blue, orange, gray = '#2a78d6', '#eb6834', '#a3a29e'
    hl = [k for k in res['scenarios'] if k.startswith('wheel_loaded') and k.endswith('_off')]
    key = next((k for k in hl if '0.55' in k), hl[-1] if hl else None)
    fig, ax = plt.subplots(3, 1, figsize=(10, 10.5), facecolor=surf)
    for a in ax:
        a.set_facecolor(surf); a.spines[['top', 'right']].set_visible(False); a.grid(alpha=.25)
    if key:
        on = key.replace('_off', '_on')
        for k, col, lab in ((key, gray, 'rules OFF'), (on, blue, 'rules ON')):
            tr = traces[k]
            ax[0].plot((tr['t']-t0), np.abs(tr['h']).max(axis=1)/cfg.h_limit[0], color=col, lw=1.4, label=lab)
        ax[0].axhline(1.0, color=ink, ls='-', lw=1, label='wheel limit')
        ax[0].axhline(res['rule_margin'], color=ink, ls=':', lw=1, label=f"rule margin {res['rule_margin']:g}")
        ax[0].set_ylabel('largest |h| / limit', color=ink2); ax[0].legend(frameon=False, fontsize=8, loc='lower right')
        ax[0].set_title(f"1) {key.split('_')[2].replace('nms', ' N·m·s')} already stored in the wheels: largest wheel momentum during the pass", loc='left', fontsize=11, color=ink)
        for i, (k, col) in enumerate(((key, gray), (on, blue))):
            tr = traces[k]
            m = np.array([x == 'stare' for x in tr['mode']])
            ax[1].fill_between(tr['t']-t0, i-.35, i+.35, where=m, color=col, lw=0)
            for e in res['scenarios'][k]['skips']:
                ax[1].plot(e['t']-t0, i, marker='x', color=orange, ms=8)
            for e in res['scenarios'][k]['missed']:
                ax[1].plot(e['t']-t0, i, marker='v', color=ink, ms=7)
        ax[1].set_yticks([0, 1], ['rules OFF', 'rules ON']); ax[1].set_ylim(-.6, 1.6)
        ax[1].set_title('2) Stares (bars), first skip by the rule (×), missed / lost lock (▼)', loc='left', fontsize=11, color=ink)
    names = list(res['scenarios'])
    obs = [res['scenarios'][n]['observed'] for n in names]
    sat = [res['scenarios'][n]['saturated_fraction']*100 for n in names]
    def short(n):
        if n.startswith('nominal'):
            return 'nominal\nrules ' + n.split('_')[-1]
        if n.startswith('wheel_loaded'):
            return f"stored {n.split('_')[2].replace('nms', '')}\nrules {n.split('_')[-1]}"
        return 'both trackers\nrequired'
    lab = [short(n) for n in names]
    x = np.arange(len(names))
    ax[2].bar(x, obs, .55, color=[blue if ('_on' in n or 'both' in n) else gray for n in names], edgecolor=surf, lw=2)
    for xi, o, s in zip(x, obs, sat):
        ax[2].text(xi, o+.08, f'{o} imaged\nsat {s:.0f}%', ha='center', fontsize=8, color=ink2)
    ax[2].set_xticks(x, lab, fontsize=8); ax[2].set_ylim(0, max(obs)+1.2); ax[2].set_ylabel('targets imaged', color=ink2)
    ax[2].set_title('3) Targets imaged per scenario (gray: rules off, blue: rules on); sat = time with any wheel saturated', loc='left', fontsize=11, color=ink)
    ax[1].set_xlabel('time since pass start [s]', color=ink2); ax[0].set_xlabel('time since pass start [s]', color=ink2)
    fig.suptitle('Onboard target selection: wheel-momentum and star-tracker rules, 500 km pass over Korea (stare 10 s)', fontsize=11, color=ink)
    fig.tight_layout(); fig.savefig(out/'selection_checks.png', dpi=150); plt.close(fig)


if __name__ == '__main__':
    main()
