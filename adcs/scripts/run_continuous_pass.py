"""Continuous single-pass operation demo on the 500 km design orbit.

Usage (from adcs/):
    python -m scripts.run_continuous_pass --orbit-dir <orbit output> --request <orbit request.json> \
        --adcs-request ../outputs/design_500km_proposal/requests/adcs.json --output outputs/continuous_NEW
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
from src.geometry import Ephemeris, Reference  # noqa: E402
from src.sequence import NadirReference, TiltLimitedReference, run_pass  # noqa: E402
from scripts.run_mekf_study import read_ephemeris  # noqa: E402

LABEL = {'syn-incheon-landfill': 'Incheon area (landfill)', 'syn-pyeongtaek-lng': 'Pyeongtaek area (LNG)',
         'syn-samcheok-lng': 'Samcheok area (LNG)', 'syn-tongyeong-lng': 'Tongyeong area (LNG)',
         'syn-jeju-lng': 'Jeju area (LNG)', 'syn-daegu-landfill': 'Daegu area (landfill)'}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--orbit-dir', required=True)
    ap.add_argument('--request', required=True, help='orbit request with mission/facilities')
    ap.add_argument('--adcs-request', required=True, help='ADCS parameters source (500 km design)')
    ap.add_argument('--output', required=True)
    ap.add_argument('--satellite', default='sat-A')
    ap.add_argument('--pass-start', type=float, required=True, help='approx. first window start of the pass [s]')
    ap.add_argument('--stare-s', type=float, nargs='+', default=[10.0, 30.0])
    ap.add_argument('--lead-s', type=float, default=90.0)
    ap.add_argument('--unconstrained-compare', action='store_true',
                    help='also run without slew-rate limit and without the 30 deg tilt hold, for comparison only')
    ap.add_argument('--selection', choices=['priority_angle', 'priority_deadline'], default='priority_deadline')
    ap.add_argument('--max-slew-rate', type=float, default=2.0, help='deg/s; star tracker ST-16RT2-class tracks up to 3 deg/s')
    ap.add_argument('--priority', nargs='*', default=['syn-pyeongtaek-lng=3', 'syn-incheon-landfill=2'],
                    help='facility=priority (others 1)')
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    started = time.time()
    req = json.loads(Path(args.request).read_text(encoding='utf-8'))
    mission = req['mission']
    adcs = json.loads(Path(args.adcs_request).read_text(encoding='utf-8'))
    params = dict(adcs['parameters'])
    config = Config.from_parameters(params)
    rows = read_ephemeris(Path(args.orbit_dir)/'ephemeris.csv')
    eph = Ephemeris(rows, args.satellite, 5.)
    wins = [r for r in csv.DictReader(open(Path(args.orbit_dir)/'observation_windows.csv'))
            if r['satellite_id'] == args.satellite and abs(float(r['start_s'])-args.pass_start) < 600]
    wins.sort(key=lambda r: float(r['start_s']))
    prio = {p.split('=')[0]: float(p.split('=')[1]) for p in args.priority}
    facilities = {f['facility_id']: f for f in mission['facilities']}
    t0 = min(float(w['start_s']) for w in wins)-args.lead_s
    t1 = max(float(w['end_s']) for w in wins)+90.0
    standby = NadirReference(eph, t0-1, t1+1)
    targets = []
    for w in wins:
        fid = w['facility_id']
        ref = TiltLimitedReference(Reference(eph, facilities[fid], mission, params, time_range=(t0-1, t1+1)),
                                   eph, math.radians(mission['constraints']['off_nadir_max_deg']))
        targets.append({'id': fid, 'priority': prio.get(fid, 1.0), 'window': (float(w['start_s']), float(w['end_s'])),
                        'reference': ref, 'off_nadir_max_deg': float(w['off_nadir_max_deg'])})
    result = {'description': 'Continuous single-pass operation (one uninterrupted q/w/h state)',
              'satellite': args.satellite, 'epoch_utc': mission['epoch_utc'], 'pass_span_s': [t0, t1],
              'targets': [{'id': t['id'], 'label': LABEL.get(t['id'], t['id']), 'priority': t['priority'],
                           'window_s': list(t['window']), 'window_length_s': t['window'][1]-t['window'][0]} for t in targets],
              'controller': 'existing quaternion PD + full feedforward, gains unchanged; perfect attitude knowledge',
              'slew_rate_limit_deg_s': args.max_slew_rate,
              'wheel_limits': {'torque_nm': float(config.u_limit[0]), 'momentum_nms': float(config.h_limit[0])},
              'settle_rule': 'attitude error <= 0.001 rad and rate error <= 5e-4 rad/s held 2 s, inside the window',
              'selection_rule': args.selection+': highest priority first; ties by earliest window end (deadline) or smallest slew angle; must fit the full stare in the window after an estimated slew',
              'tilt_rule': 'before a window opens the target reference is held on the 30 deg off-nadir cone (TiltLimitedReference)',
              'limitations': ['no disturbance torques, no sensor noise (see MEKF/frame studies)',
                              'synthetic points near named regions, approximate coordinates, clear sky',
                              'no slew-path optimisation or star-tracker sun-avoidance path; plain PD+FF to the new target',
                              'single pass, single satellite; power coupling not re-verified'],
              'runs': {}}
    traces = {}
    for stare in args.stare_s:
        tr, ev, final = run_pass(config, targets, standby, t0, t1, stare_s=stare, max_slew_rate_deg_s=args.max_slew_rate,
                               selection=args.selection)
        observed = [e for e in ev if e['event'] == 'observed']
        settled = [e for e in ev if e['event'] == 'settled']
        sel = [e for e in ev if e['event'] == 'select']
        rpos = eph.position(tr['t'])
        nad = -rpos/np.linalg.norm(rpos, axis=1)[:, None]
        off = np.degrees(np.arccos(np.clip(np.sum(tr['boresight']*nad, axis=1), -1, 1)))
        stare_mask = np.array([m == 'stare' for m in tr['mode']])
        run = {'stare_s': stare, 'observed': len(observed), 'events': ev,
               'slews': [{'target': s['target'], 'angle_deg': s['slew_angle_deg'],
                          'time_to_settle_s': next((x['slew_s'] for x in settled if x['target'] == s['target'] and x['t'] >= s['t']), None)}
                         for s in sel],
               'peak_body_rate_deg_s': float(np.degrees(tr['rate'].max())),
               'peak_wheel_momentum_nms': float(np.abs(tr['h']).max()),
               'final_wheel_momentum_nms': final.h.tolist(),
               'momentum_margin_fraction': float(1-np.abs(tr['h']).max()/config.h_limit.max()),
               'saturated_fraction': float(np.mean(tr['sat'])),
               'max_off_nadir_during_stare_deg': float(off[stare_mask].max()) if stare_mask.any() else None,
               'max_attitude_error_during_stare_arcsec': float(np.degrees(tr['att_err'][stare_mask].max())*3600) if stare_mask.any() else None}
        result['runs'][f'stare_{stare:g}s'] = run
        traces[stare] = (tr, ev, off)
        print(f'stare {stare:g}s: observed {len(observed)} ->', [e['target'] for e in observed],
              '| slews', [(round(x['angle_deg'], 1), None if x['time_to_settle_s'] is None else round(x['time_to_settle_s'], 1)) for x in run['slews']],
              '| peak rate', round(run['peak_body_rate_deg_s'], 2), 'peak h', round(run['peak_wheel_momentum_nms'], 4),
              '| missed', [(e['target'], e['reason']) for e in ev if e['event'] == 'missed'], flush=True)
    if args.unconstrained_compare:
        raw = [dict(t, reference=t['reference'].ref) for t in targets]
        for stare in args.stare_s:
            tr, ev, final = run_pass(config, raw, standby, t0, t1, stare_s=stare, max_slew_rate_deg_s=None,
                                     selection=args.selection)
            rpos = eph.position(tr['t']); nad = -rpos/np.linalg.norm(rpos, axis=1)[:, None]
            off = np.degrees(np.arccos(np.clip(np.sum(tr['boresight']*nad, axis=1), -1, 1)))
            obs = [e['target'] for e in ev if e['event'] == 'observed']
            result['runs'][f'unconstrained_stare_{stare:g}s'] = {
                'comparison_only': 'no slew-rate limit, no 30 deg tilt hold; violates star tracker 3 deg/s and proposal 30 deg tilt',
                'stare_s': stare, 'observed': len(obs), 'order': obs,
                'peak_body_rate_deg_s': float(np.degrees(tr['rate'].max())), 'max_off_nadir_deg': float(off.max()),
                'peak_wheel_momentum_nms': float(np.abs(tr['h']).max())}
            print('unconstrained', stare, obs, round(float(np.degrees(tr['rate'].max())), 2), round(float(off.max()), 1), flush=True)
    plot(out, traces, targets, t0, result)
    plot_ground(out, traces, targets, eph, mission, result)
    result['elapsed_s'] = round(time.time()-started, 1)
    for r in result['runs'].values():
        for e in r.get('events', []):
            for k, v in list(e.items()):
                if isinstance(v, (np.floating,)):
                    e[k] = float(v)
    (out/'summary.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    print('wrote', out)


COL = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300']


def plot(out, traces, targets, t0, result):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    ink, ink2, surf = '#0b0b0b', '#52514e', '#fcfcfb'
    cmap = {t['id']: COL[i % len(COL)] for i, t in enumerate(targets)}
    for stare, (tr, ev, off) in traces.items():
        x = tr['t']-t0
        fig, ax = plt.subplots(5, 1, figsize=(11, 13), facecolor=surf, sharex=True,
                               gridspec_kw={'height_ratios': [1.4, 1, 1, 1, 1]})
        for a in ax:
            a.set_facecolor(surf); a.spines[['top', 'right']].set_visible(False); a.grid(alpha=.25)
        # timeline
        for i, tg in enumerate(targets):
            a, b = tg['window']
            ax[0].barh(i, b-a, left=a-t0, height=.5, color=cmap[tg['id']], alpha=.25)
            for e in ev:
                if e['event'] == 'observed' and e['target'] == tg['id']:
                    ax[0].barh(i, e['stare_end']-e['stare_start'], left=e['stare_start']-t0, height=.5, color=cmap[tg['id']])
                    for ft in e['frame_times']:
                        ax[0].plot(ft-t0, i, marker='v', color=ink, ms=6)
        ax[0].set_yticks(range(len(targets)), [f"{LABEL.get(t['id'], t['id'])} (P{t['priority']:g})" for t in targets], fontsize=9)
        ax[0].invert_yaxis()
        ax[0].set_title(f'1) Visibility windows (light) and executed stares (solid, ▼ = frames), stare {stare:g} s', loc='left', fontsize=11, color=ink)
        modes = tr['mode']
        for k, (m, lab) in enumerate([('slew', 'slew/settle'), ('stare', 'stare')]):
            mask = np.array([mm == m for mm in modes])
            for a in ax[1:]:
                a.fill_between(x, 0, 1, where=mask, transform=a.get_xaxis_transform(), color='#2a78d6' if m == 'stare' else '#eb6834',
                               alpha=.08, lw=0, label=lab if a is ax[1] else None)
        ax[1].semilogy(x, np.maximum(np.degrees(tr['att_err'])*3600, 1e-3), color=ink, lw=.8, label='attitude error')
        ax[1].axhline(206.3, color=ink2, ls=':', lw=1, label='settle tolerance 0.001 rad')
        ax[1].set_ylim(1e-3, 1e9)
        ax[1].set_ylabel('arcsec', color=ink2); ax[1].legend(frameon=False, fontsize=8, ncol=4, loc='upper right')
        ax[1].set_title('2) Attitude error to the current reference (orange = slewing/settling, blue = staring)', loc='left', fontsize=11, color=ink)
        ax[2].plot(x, np.degrees(tr['rate']), color='#2a78d6', lw=.9)
        ax[2].set_ylabel('°/s', color=ink2); ax[2].set_title('3) Body rate |ω|', loc='left', fontsize=11, color=ink)
        for j in range(tr['h'].shape[1]):
            ax[3].plot(x, tr['h'][:, j], lw=.9, color=COL[j], label=f'wheel {j+1}')
        hm = float(np.abs(tr['h']).max()); ax[3].set_ylim(-hm*1.2, hm*1.9)
        ax[3].set_ylabel('N·m·s', color=ink2); ax[3].legend(frameon=False, fontsize=8, ncol=4, loc='upper right')
        ax[3].set_title(f"4) Wheel momentum, carried through the whole pass (limit ±{result['wheel_limits']['momentum_nms']:g} N·m·s)", loc='left', fontsize=11, color=ink)
        ax[4].plot(x, off, color='#2a78d6', lw=.9); ax[4].axhline(30, color=ink2, ls=':', lw=1)
        ax[4].set_ylabel('deg', color=ink2); ax[4].set_xlabel('time since pass start [s]', color=ink2)
        ax[4].set_title('5) Boresight off-nadir angle (30° limit dotted)', loc='left', fontsize=11, color=ink)
        fig.suptitle(f"Continuous pass, {result['satellite']} 500 km, {len([e for e in ev if e['event']=='observed'])} targets observed (one uninterrupted q/ω/h state)", fontsize=12, color=ink)
        fig.tight_layout(); fig.savefig(out/f'continuous_pass_stare{stare:g}s.png', dpi=140); plt.close(fig)


def plot_ground(out, traces, targets, eph, mission, result):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from src.frames import FrameContext
    ink, ink2, surf = '#0b0b0b', '#52514e', '#fcfcfb'
    stare = min(traces); tr, ev, _ = traces[stare]
    fc = FrameContext(mission['epoch_utc'])
    t = tr['t'][::10]
    rot = fc.rotation(t)
    r = np.einsum('nij,nj->ni', rot, eph.position(t))
    lat = np.degrees(np.arctan2(r[:, 2], np.hypot(r[:, 0], r[:, 1]))); lon = np.degrees(np.arctan2(r[:, 1], r[:, 0]))
    fig, ax = plt.subplots(figsize=(7, 7), facecolor=surf); ax.set_facecolor(surf)
    ax.plot(lon, lat, color=ink2, lw=1.2, label=f"{result['satellite']} ground track")
    ax.annotate('', xy=(lon[-1], lat[-1]), xytext=(lon[-8], lat[-8]), arrowprops=dict(arrowstyle='->', color=ink2))
    fac = {f['facility_id']: f for f in mission['facilities']}
    order = [e['target'] for e in ev if e['event'] == 'observed']
    for i, tg in enumerate(targets):
        f = fac[tg['id']]
        done = tg['id'] in order
        ax.plot(f['longitude_deg'], f['latitude_deg'], marker='o' if done else 'x', ms=9, color=COL[i % len(COL)] if done else ink2,
                ls='none', label=f"{LABEL.get(tg['id'], tg['id'])}{' #' + str(order.index(tg['id'])+1) if done else ' (not observed)'}")
        ax.text(f['longitude_deg']+.12, f['latitude_deg']+.08, str(order.index(tg['id'])+1) if done else '', fontsize=11, color=ink)
    ax.set_xlim(124.5, 131); ax.set_ylim(32.5, 40.5); ax.set_aspect('equal')
    ax.set_xlabel('longitude [°E]', color=ink2); ax.set_ylabel('latitude [°N]', color=ink2)
    ax.grid(alpha=.25); ax.spines[['top', 'right']].set_visible(False)
    ax.legend(frameon=False, fontsize=8, loc='lower right')
    ax.set_title(f'Observation order in one pass (stare {stare:g} s); synthetic points near named regions', fontsize=10, color=ink, loc='left')
    fig.tight_layout(); fig.savefig(out/'continuous_pass_ground.png', dpi=150); plt.close(fig)


if __name__ == '__main__':
    main()
