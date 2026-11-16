"""Sun-pointing safe mode Monte Carlo on the 500 km design orbit (sat-A).

A) Entry after B-dot detumbling: random attitude, residual rate ~0.13 deg/s
   (B-dot floor, up to 0.5 deg/s), wheels at zero, random orbit phase.
B) Star tracker failure during a stare: start from the imaging attitude/rate of
   a scheduled 500 km observation, wheels carrying 0.06 N m s (typical after a
   pass), switch to safe mode immediately.

Usage (from adcs/):
    python -m scripts.run_safe_mode --design ../outputs/design_500km_proposal --output outputs/safe_NEW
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

from src.dynamics import Config  # noqa: E402
from src.geometry import Ephemeris, Reference  # noqa: E402
from src.estimation import SensorConfig  # noqa: E402
from src.safemode import SafeModeConfig, acquisition_time, in_eclipse, simulate_safe_mode  # noqa: E402
from scripts.run_mekf_study import read_ephemeris, sun_directions  # noqa: E402


def metrics(tr, threshold=10.0):
    """Acquisition is timed from the start of the sunlit arc in which it happens
    (a run that starts in eclipse cannot acquire before sunrise). Eclipse-exit
    drift only counts eclipses entered after the Sun was first acquired."""
    acq = acquisition_time(tr, threshold)
    lit = ~tr['eclipse']
    t = tr['t']
    seg_start = None
    if acq is not None:
        k = int(np.searchsorted(t, acq))
        while k > 0 and lit[k-1]:
            k -= 1
        seg_start = float(t[k])
    exits = np.flatnonzero(np.diff(tr['eclipse'].astype(int)) == -1)
    drift, reacq = [], []
    for e in exits:
        if acq is None or t[e+1] <= acq:
            continue
        drift.append(float(tr['angle'][e+1]))
        j = next((k for k in range(e+1, len(t)) if tr['angle'][k] <= threshold), None)
        reacq.append(None if j is None else float(t[j]-t[e+1]))
    after = lit & (t > (acq if acq is not None else np.inf))
    S = SensorConfig(); B = S.tracker_boresights_body
    half = math.degrees(math.asin(6378137.0/(6378137.0+500e3)))
    trk = {}
    if after.any():
        sa = np.degrees(np.arccos(np.clip(tr['sun_body'][after]@B.T, -1, 1)))
        ea = np.degrees(np.arccos(np.clip(tr['nadir_body'][after]@B.T, -1, 1)))-half
        bl = (sa < math.degrees(S.tracker_sun_exclusion_rad)) | (ea < math.degrees(S.tracker_earth_exclusion_rad))
        trk = {'trackers_none_available_fraction': float(np.mean(bl.all(1))),
               'trackers_both_available_fraction': float(np.mean(~bl.any(1))),
               'tracker_min_sun_angle_deg': float(sa.min())}
    return {**trk, 'acquired_s': acq, 'sunlit_arc_start_s': seg_start,
            'acquisition_after_sunlight_s': None if acq is None else acq-seg_start,
            'started_in_eclipse': bool(tr['eclipse'][0]),
            'mean_incidence_cos_sunlit_after_acq': float(np.mean(np.cos(np.radians(tr['angle'][after])))) if after.any() else None,
            'max_angle_sunlit_after_acq_deg': float(tr['angle'][after].max()) if after.any() else None,
            'eclipse_exit_drift_deg': drift, 'reacquire_after_eclipse_s': reacq,
            'max_rate_deg_s': float(np.degrees(tr['rate'].max())),
            'max_wheel_momentum_nms': float(np.abs(tr['h']).max()),
            'wheel_saturated_fraction': float(np.mean(tr['sat']))}


def summarize(runs):
    def vals(k):
        return [r[k] for r in runs if r.get(k) is not None]
    drift = [d for r in runs for d in r['eclipse_exit_drift_deg']]
    reacq = [d for r in runs for d in r['reacquire_after_eclipse_s'] if d is not None]
    acq = vals('acquisition_after_sunlight_s')
    return {'runs': len(runs), 'acquired': f"{len(vals('acquired_s'))}/{len(runs)}",
            'acquisition_after_sunlight_s': {'median': float(np.median(acq)), 'max': float(np.max(acq))} if acq else None,
            'mean_incidence_cos_sunlit': float(np.mean(vals('mean_incidence_cos_sunlit_after_acq'))),
            'eclipse_exit_drift_deg': {'median': float(np.median(drift)), 'max': float(np.max(drift))} if drift else None,
            'reacquire_after_eclipse_s': {'median': float(np.median(reacq)), 'max': float(np.max(reacq))} if reacq else None,
            'max_rate_deg_s': float(max(vals('max_rate_deg_s'))),
            'max_wheel_momentum_nms': float(max(vals('max_wheel_momentum_nms'))),
            'max_wheel_saturated_fraction': float(max(vals('wheel_saturated_fraction'))),
            'trackers_none_available_fraction_mean': float(np.mean(vals('trackers_none_available_fraction'))),
            'trackers_both_available_fraction_mean': float(np.mean(vals('trackers_both_available_fraction'))),
            'tracker_min_sun_angle_deg': float(min(vals('tracker_min_sun_angle_deg')))}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--design', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--runs', type=int, default=20)
    ap.add_argument('--orbits', type=float, default=1.5)
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    started = time.time()
    design = Path(args.design)
    adcs = json.loads((design/'requests'/'adcs.json').read_text(encoding='utf-8'))
    result = json.loads((design/'qualified_observation_result.json').read_text(encoding='utf-8'))
    mission, params = adcs['mission'], adcs['parameters']
    cfg = Config.from_parameters(params)
    eph = Ephemeris(read_ephemeris(adcs['inputs']['ephemeris']['path']), 'sat-A', 5.)
    period = 2*math.pi/math.sqrt(3.986004418e14/(6378137.0+float(mission['satellites'][0]['altitude_m']))**3)
    dur = args.orbits*period
    st, sv = sun_directions(mission['epoch_utc'], 0, float(eph.t[-1]))
    sun = lambda t: sv[int(np.clip(round(t-st[0]), 0, len(st)-1))]  # noqa: E731
    ecl = np.mean([in_eclipse(eph.position(t), sun(t)) for t in np.arange(0, period, 10)])
    sm = SafeModeConfig()
    res = {'description': 'Sun-pointing safe mode (coarse sun sensors + uncalibrated gyro + wheels, no star tracker)',
           'orbit': {'satellite': 'sat-A', 'period_s': period, 'eclipse_fraction': float(ecl), 'eclipse_min': float(ecl*period/60)},
           'safe_mode': {'panel_normal_body': list(sm.panel_normal_body), 'k_att_per_s': sm.k_att_per_s, 'k_rate_per_s': sm.k_rate_per_s,
                         'max_rate_deg_s': sm.max_rate_deg_s, 'css': '6 faces, cosine, 1% noise, no albedo',
                         'gyro': 'ARW 0.15 deg/sqrt(h), bias 5-10 deg/h NOT estimated',
                         'eclipse': 'cylindrical shadow; rate damping only'},
           'success_threshold_deg': 10.0,
           'star_trackers': 'not used by safe mode; availability reported for recovery (2x on -Z tilted +-50 deg toward +-Y; sun 34 deg, Earth limb +20 deg)',
           'limitations': ['Earth albedo on sun sensors not modelled', 'solar array: 1-axis drive about body Y locked at 0 deg (normal body -Z) in safe mode',
                           'no environmental torques; no momentum dumping during safe mode', 'cylindrical shadow, no penumbra'],
           'scenarios': {}}
    traces = {}
    rng0 = np.random.default_rng(2026)
    runsA, trA = [], []
    for i in range(args.runs):
        rng = np.random.default_rng(300+i)
        q = rng0.normal(size=4); q /= np.linalg.norm(q)
        d = rng0.normal(size=3); d /= np.linalg.norm(d)
        w0 = d*math.radians(rng0.uniform(0.1, 0.5))
        t0 = float(rng0.uniform(0, period))
        tr = simulate_safe_mode(cfg, sm, sun, eph.position, t0, dur, q, w0, np.zeros(cfg.A.shape[1]), rng)
        m = metrics(tr); m['start_s'] = t0; runsA.append(m); trA.append(tr)
    res['scenarios']['A_after_detumble'] = {**summarize(runsA), 'details': runsA}
    print('A', json.dumps({k: v for k, v in res['scenarios']['A_after_detumble'].items() if k != 'details'}), flush=True)
    fac = {f['facility_id']: f for f in mission['facilities']}
    runsB, trB = [], []
    for i in range(args.runs):
        rng = np.random.default_rng(600+i)
        obs = result['schedule'][i % len(result['schedule'])]
        t0 = float(rng0.uniform(obs['start_s'], obs['end_s']))
        ref = Reference(eph, fac[obs['facility_id']], mission, params, time_range=(t0-2, t0+2))
        q, w, _ = ref(t0)
        d = rng0.normal(size=3); d /= np.linalg.norm(d)
        h0 = np.linalg.pinv(cfg.A)@(0.06*d)
        tr = simulate_safe_mode(cfg, sm, sun, eph.position, t0, dur, q, w, h0, rng)
        m = metrics(tr); m['start_s'] = t0; m['observation'] = obs['observation_id']; runsB.append(m); trB.append(tr)
    res['scenarios']['B_star_tracker_fault_during_stare'] = {**summarize(runsB), 'details': runsB}
    print('B', json.dumps({k: v for k, v in res['scenarios']['B_star_tracker_fault_during_stare'].items() if k != 'details'}), flush=True)
    plot(out, trA[:10], trB[:10], period, res)
    res['elapsed_s'] = round(time.time()-started, 1)
    (out/'summary.json').write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding='utf-8')
    print('wrote', out)


def plot(out, trA, trB, period, res):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    ink, ink2, surf = '#0b0b0b', '#52514e', '#fcfcfb'
    fig, ax = plt.subplots(4, 1, figsize=(10, 12.5), facecolor=surf, gridspec_kw={'height_ratios': [1.2, 1.2, 1, 1]})
    for a in ax:
        a.set_facecolor(surf); a.spines[['top', 'right']].set_visible(False); a.grid(alpha=.25)
    for k, (trs, col, title) in enumerate([(trA, '#2a78d6', '1) Entry after B-dot detumbling (random attitude, 0.1–0.5°/s)'),
                                          (trB, '#eb6834', '2) Star tracker failure during a stare (imaging attitude, ~0.8°/s, wheels 0.06 N·m·s)')]):
        for j, tr in enumerate(trs):
            ax[k].plot(tr['t']/60, tr['angle'], color=col, lw=.9, alpha=.6, label='panel–Sun angle (10 runs)' if j == 0 else None)
            ec = tr['eclipse']
            if j == 0:
                ax[k].fill_between(tr['t']/60, 0, 1, where=ec, transform=ax[k].get_xaxis_transform(), color='0.85', lw=0)
                ax[k].add_patch(plt.Rectangle((0, 0), 0, 0, color='0.85', label='eclipse (first run; phase differs per run)'))
        ax[k].axhline(10, color=ink, ls=':', lw=1.2, label='10° (≥98.5% of full power)')
        ax[k].set_ylim(0, 185); ax[k].set_ylabel('deg', color=ink2)
        ax[k].legend(frameon=False, fontsize=8, loc='upper right'); ax[k].set_title(title, loc='left', fontsize=11, color=ink)
    for tr in trB:
        ax[2].plot(tr['t']/60, np.degrees(tr['rate']), color='#eb6834', lw=.8, alpha=.6)
    for tr in trA:
        ax[2].plot(tr['t']/60, np.degrees(tr['rate']), color='#2a78d6', lw=.8, alpha=.6)
    ax[2].axhline(res['safe_mode']['max_rate_deg_s'], color=ink, ls=':', lw=1, label='rate command limit 1°/s')
    ax[2].set_ylabel('°/s', color=ink2); ax[2].legend(frameon=False, fontsize=8, loc='upper right')
    ax[2].set_title('3) Body rate (blue: after detumble, orange: tracker fault)', loc='left', fontsize=11, color=ink)
    for tr in trB:
        ax[3].plot(tr['t']/60, np.abs(tr['h']).max(axis=1), color='#eb6834', lw=.8, alpha=.6)
    for tr in trA:
        ax[3].plot(tr['t']/60, np.abs(tr['h']).max(axis=1), color='#2a78d6', lw=.8, alpha=.6)
    ax[3].set_ylabel('N·m·s', color=ink2); ax[3].set_xlabel('time since safe-mode entry [min]', color=ink2)
    ax[3].set_title('4) Largest single-wheel momentum (limit 0.4 N·m·s)', loc='left', fontsize=11, color=ink)
    o = res['orbit']
    fig.suptitle(f"Sun-pointing safe mode, 500 km sat-A: coarse sun sensors + uncalibrated gyro, no star tracker (eclipse {o['eclipse_min']:.0f} min/orbit)",
                 fontsize=11, color=ink)
    fig.tight_layout(); fig.savefig(out/'safe_mode.png', dpi=150); plt.close(fig)


if __name__ == '__main__':
    main()
