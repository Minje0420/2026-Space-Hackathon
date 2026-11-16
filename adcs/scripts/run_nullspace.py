"""Null-space wheel speed management study (proposal 3(1)).

Cases (perfect attitude knowledge, so differences come from the wheels only):
  ideal         : frictionless wheels, no management (what all earlier studies assumed)
  friction      : wheel Coulomb + viscous friction, not compensated, wheels start at 0
  friction_null : same friction, null-space manager keeps every wheel >= h_bias

Runs one continuous pass over Korea (10 s stares) and the two scheduled 80 s
design stares.  Reports pointing error and smear rate during stares, wheel
zero crossings, wheel momentum and the (illustrative) model wheel power.

Usage (from adcs/):
    python -m scripts.run_nullspace --output outputs/nullspace_NEW
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import Config, bus_power  # noqa: E402
from src.geometry import Ephemeris, Reference  # noqa: E402
from src.nullspace import NullspaceManager, WheelFriction, null_vector, zero_crossings  # noqa: E402
from src.sequence import NadirReference, TiltLimitedReference, run_pass  # noqa: E402
from scripts.run_mekf_study import load_case  # noqa: E402
from scripts.run_selection_checks import setup  # noqa: E402

ARCSEC = math.pi/180/3600


def metrics(cfg, tr, ev):
    stare = np.array([m == 'stare' for m in tr['mode']])
    p = np.array([bus_power(cfg, u, h) for u, h in zip(tr['u'], tr['h'])])
    obs = [e for e in ev if e['event'] == 'observed']
    zc = zero_crossings(tr['h'], cfg.Js)
    zcs = zero_crossings(tr['h'][stare], cfg.Js) if stare.any() else [0]*cfg.A.shape[1]
    return {'observed': len(obs), 'order': [e['target'] for e in obs],
            'missed': [e for e in ev if e['event'] == 'missed'],
            'stare_pointing_rms_arcsec': float(np.sqrt(np.mean(tr['att_err'][stare]**2))/ARCSEC) if stare.any() else None,
            'stare_pointing_max_arcsec': float(tr['att_err'][stare].max()/ARCSEC) if stare.any() else None,
            'stare_rate_error_rms_arcsec_s': float(np.sqrt(np.mean(tr['rate_err'][stare]**2))/ARCSEC) if stare.any() else None,
            'stare_rate_error_p99_arcsec_s': float(np.percentile(tr['rate_err'][stare], 99)/ARCSEC) if stare.any() else None,
            'zero_crossings_per_wheel': zc, 'zero_crossings_during_stare': zcs,
            'min_abs_wheel_momentum_during_stare_nms': float(np.min(np.abs(tr['h'][stare]))) if stare.any() else None,
            'max_abs_wheel_momentum_nms': float(np.max(np.abs(tr['h']))),
            'model_wheel_power_mean_w': float(p.mean())}


def run_cases(params, targets, standby, t0, t1, stare_s, args, label):
    out, traces = {}, {}
    params = dict(params)
    params['wheel_inertia_kg_m2'] = args.wheel_inertia
    params['wheel_speed_limit_rad_s'] = 0.4/args.wheel_inertia*1.0001
    base = Config.from_parameters(params)
    n = null_vector(base.A)
    fr = WheelFriction(coulomb_nm=args.coulomb_mnm/1000)
    for case in ('ideal', 'friction', 'friction_null'):
        p = dict(params)
        mgr = None
        if case == 'friction_null':
            c0 = 2*args.h_bias          # start already biased (the manager holds this all the time)
            p['initial_wheel_momentum_nms'] = (np.asarray(base.h0)+c0*n).tolist()
        cfg = Config.from_parameters(p)
        if case == 'friction_null':
            mgr = NullspaceManager(cfg, h_bias_nms=args.h_bias)
        tr, ev, _ = run_pass(cfg, targets, standby, t0, t1, stare_s=stare_s, max_slew_rate_deg_s=2.0,
                             selection='priority_deadline', wheel_manager=mgr,
                             wheel_friction=None if case == 'ideal' else fr)
        out[case] = metrics(cfg, tr, ev); traces[case] = (cfg, tr)
        m = out[case]
        print(f"{label:16s} {case:14s} imaged {m['observed']} | stare pointing rms {m['stare_pointing_rms_arcsec']:.2f}\" max {m['stare_pointing_max_arcsec']:.2f}\" "
              f"| rate err p99 {m['stare_rate_error_p99_arcsec_s']:.2f}\"/s | zero crossings {m['zero_crossings_per_wheel']} (stare {m['zero_crossings_during_stare']}) "
              f"| min|h| stare {m['min_abs_wheel_momentum_during_stare_nms']:.4f} | max|h| {m['max_abs_wheel_momentum_nms']:.3f} | P {m['model_wheel_power_mean_w']:.3f} W", flush=True)
    return out, traces


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--design', default='../outputs/design_500km_proposal')
    ap.add_argument('--h-bias', type=float, default=0.04, help='minimum |h| per wheel [N m s] (10% of 0.4)')
    ap.add_argument('--coulomb-mnm', type=float, default=0.5, help='wheel Coulomb friction [mN m]')
    ap.add_argument('--wheel-inertia', type=float, default=6.4e-4,
                    help='wheel spin inertia [kg m^2]; 6.4e-4 = 0.4 N m s at ~6000 rpm (RW4-0.4 class). Repository default 1e-4 (38000 rpm) overstates speed-dependent power')
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    started = time.time()
    a = SimpleNamespace(request='examples/continuous_pass/orbit_request.json', adcs_request=str(Path(args.design)/'requests'/'adcs.json'),
                        orbit_dir='../outputs/continuous_pass_orbit_500km_20261115', satellite='sat-A', pass_start=18667,
                        lead_s=90., priority=['syn-pyeongtaek-lng=3', 'syn-incheon-landfill=2'])
    mission, params, eph, targets, standby, t0, t1, sun = setup(a)
    res = {'description': 'Null-space wheel speed management with an uncompensated wheel friction model',
           'h_bias_nms': args.h_bias, 'wheel_inertia_kg_m2': args.wheel_inertia, 'friction': {'coulomb_mNm': args.coulomb_mnm, 'viscous_Nm_per_rad_s': 1e-7, 'smoothing_rad_s': 2.0},
           'manager': 'null vector (+,-,+,-)/2; c target = 2(h_bias - min s_i p_i), capped at 0.9 x limit; gain 0.5/s, max 20 mN m null torque',
           'cases': {}}
    allt = {}
    res['cases']['continuous_pass_10s'], allt['continuous_pass_10s'] = run_cases(params, targets, standby, t0, t1, 10.0, args, 'pass 10 s')
    request, adcs, rows, _ = load_case(args.design)
    fac = {f['facility_id']: f for f in adcs['mission']['facilities']}
    for sc in request['scenarios']:
        e = Ephemeris(rows, sc['satellite_id'], 5.)
        s0, s1 = sc['start_s'], sc['end_s']
        ref = TiltLimitedReference(Reference(e, fac[sc['facility_id']], adcs['mission'], adcs['parameters'], time_range=(s0-121, s1+31)),
                                   e, math.radians(adcs['mission']['constraints']['off_nadir_max_deg']))
        tg = [{'id': sc['facility_id'], 'priority': 1.0, 'window': (s0, s1), 'reference': ref}]
        stby = NadirReference(e, s0-121, s1+31)
        key = f"design_{sc['case_id']}_stare{int(s1-s0-10)}s"
        res['cases'][key], allt[key] = run_cases(adcs['parameters'], tg, stby, s0-120, s1+30, s1-s0-10.0, args, key[:16])
    res['limitations'] = ['friction values illustrative (no wheel datasheet friction yet); real wheels with internal speed loops compensate part of it',
                          'perfect attitude knowledge; no other disturbance torques',
                          'model wheel power is the repository loss law (illustrative), not a datasheet map; see ADCS_POWER.md (biased wheels at 0.04-0.08 N m s ~ 0.5 W each steady per RW3-0.06 datasheet)',
                          'wheel spin inertia 6.4e-4 kg m^2 assumed here (repository default 1e-4 elsewhere; attitude results do not depend on it, power does)']
    res['elapsed_s'] = round(time.time()-started, 1)
    (out/'summary.json').write_text(json.dumps(res, indent=2, ensure_ascii=False, default=str), encoding='utf-8')
    plot(out, res, allt)
    print('wrote', out, res['elapsed_s'], 's')


def plot(out, res, allt):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    ink, ink2, surf = '#0b0b0b', '#52514e', '#fcfcfb'
    cols = {'ideal': '#a3a29e', 'friction': '#eb6834', 'friction_null': '#2a78d6'}
    labs = {'ideal': 'no friction (earlier studies; hidden under blue)', 'friction': 'friction, no null-space management', 'friction_null': 'friction + null-space management'}
    key = next(k for k in allt if k.startswith('design'))
    fig, ax = plt.subplots(3, 1, figsize=(10, 11), facecolor=surf)
    for a in ax:
        a.set_facecolor(surf); a.spines[['top', 'right']].set_visible(False); a.grid(alpha=.25)
    for i, case in enumerate(('friction', 'friction_null')):
        cfg, tr = allt[key][case]
        t = tr['t']-tr['t'][0]
        for w in range(tr['h'].shape[1]):
            ax[0].plot(t, tr['h'][:, w], color=cols[case], lw=1.1, alpha=.9, ls='-' if w % 2 == 0 else '--',
                       label=labs[case] if w == 0 else None)
    ax[0].axhline(0, color=ink, lw=.8)
    ax[0].set_ylabel('wheel momentum [N·m·s]', color=ink2); ax[0].legend(frameon=False, fontsize=8, loc='upper right')
    ax[0].set_title(f'1) Wheel momentum, {key.replace("_", " ")} (4 wheels, solid/dashed alternate)', loc='left', fontsize=11, color=ink)
    for case in ('ideal', 'friction', 'friction_null'):
        cfg, tr = allt[key][case]
        st = np.array([m == 'stare' for m in tr['mode']])
        t = tr['t']-tr['t'][0]
        y = np.where(st, tr['att_err']/ARCSEC, np.nan)
        ax[1].plot(t, y, color=cols[case], lw=1.2, label=labs[case])
    ax[1].set_ylabel('pointing error during stare [arcsec]', color=ink2); ax[1].legend(frameon=False, fontsize=8, loc='center right')
    ax[1].set_title('2) Pointing error during the stare (perfect knowledge: wheels are the only error source)', loc='left', fontsize=11, color=ink)
    keys = list(res['cases'])
    x = np.arange(len(keys)); w = .26
    for j, case in enumerate(('ideal', 'friction', 'friction_null')):
        v = [res['cases'][k][case]['stare_pointing_max_arcsec'] for k in keys]
        ax[2].bar(x+(j-1)*w, v, w, color=cols[case], edgecolor=surf, lw=2, label=labs[case])
        for xi, vi in zip(x+(j-1)*w, v):
            ax[2].text(xi, vi+.3, f'{vi:.1f}', ha='center', fontsize=8, color=ink2)
    ax[2].set_xticks(x, [k.replace('continuous_pass_10s', 'pass over Korea\n(10 s stares)').replace('design_', 'design ').replace('_stare', '\nstare ') for k in keys], fontsize=8)
    ax[2].set_ylabel('max pointing error in stares [arcsec]', color=ink2); ax[2].legend(frameon=False, fontsize=8, loc='upper center', ncol=3)
    ax[2].set_ylim(0, max(res['cases'][k]['friction']['stare_pointing_max_arcsec'] for k in keys)*1.3)
    ax[2].set_title('3) Worst pointing error during stares', loc='left', fontsize=11, color=ink)
    ax[1].set_xlabel('time [s]', color=ink2); ax[0].set_xlabel('time [s]', color=ink2)
    fig.suptitle(f"Null-space wheel speed management (bias {res['h_bias_nms']:g} N·m·s), wheel Coulomb friction {res['friction']['coulomb_mNm']:g} mN·m", fontsize=11, color=ink)
    fig.tight_layout(); fig.savefig(out/'nullspace.png', dpi=150); plt.close(fig)


if __name__ == '__main__':
    main()
