"""Gain sweep in the MEKF closed loop: pointing, frame-to-frame LOS shift, smear.

kp = J wn^2, kd = 2 zeta J wn (per axis), optional rate-error low-pass tau.
Run on one scheduled observation of a design run (default: first).

Usage (from adcs/):
    python -m scripts.run_gain_study --design ../outputs/design_500km_proposal --output outputs/gain_NEW
"""
import argparse
import itertools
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
from scripts.run_frame_stability import tilt_and_roll  # noqa: E402
from scripts.run_mekf_study import load_case, run_one, sun_directions  # noqa: E402

ARCSEC = math.pi/180/3600
CTX = {}


def gains(J, wn, zeta):
    d = np.diag(J)
    return (d*wn**2).tolist(), (2*zeta*d*wn).tolist()


def setup(design, obs_index, warmup, sensors=None):
    request, adcs, rows, label = load_case(design)
    mission, params = adcs['mission'], adcs['parameters']
    sc = request['scenarios'][obs_index]
    eph = Ephemeris(rows, sc['satellite_id'], 5.)
    fac = {f['facility_id']: f for f in mission['facilities']}
    ref = Reference(eph, fac[sc['facility_id']], mission, params,
                    time_range=(sc['start_s']-warmup-1, sc['end_s']+1))
    sun = sun_directions(mission['epoch_utc'], sc['start_s']-warmup-2, sc['end_s']+2)
    CTX.update(params=params, sc=sc, eph=eph, ref=ref, sun=sun, warmup=warmup, sensors=sensors or {},
               ifov=25.0/float(mission['satellites'][0]['altitude_m']))


def one(job):
    wn, zeta, tau, arw, st_hz, seed = job
    p = dict(CTX['params'])
    J = Config.from_parameters(p).J
    p['kp_nm_rad'], p['kd_nms_rad'] = gains(J, wn, zeta)
    cfg = Config.from_parameters(p)
    sens = SensorConfig.from_parameters({'gyro_arw_rad_sqrt_s': arw*math.pi/180/60, 'tracker_period_s': 1/st_hz})
    m, tr = run_one(cfg, sens, CTX['ref'], CTX['eph'], CTX['sc'], 'mekf', 7000+seed,
                    CTX['warmup'], CTX['sun'], record=True, rate_filter_tau=tau)
    tilt, _ = tilt_and_roll(tr['q_true'], tr['q_ref'])
    dt = float(np.median(np.diff(tr['t']))); ifov = CTX['ifov']
    out = {'pointing_rms_arcsec': m['pointing_rms_arcsec'], 'pointing_max_arcsec': m['pointing_max_arcsec'],
           'knowledge_cross_rms_arcsec': m['knowledge_cross_rms_arcsec']}
    for d in (10, 30):
        k = int(round(d/dt)); s = np.linalg.norm(tilt[k:]-tilt[:-k], axis=1)/ifov
        out[f'shift{d}_rms_px'] = float(np.sqrt(np.mean(s**2))); out[f'shift{d}_max_px'] = float(s.max())
    sm = np.linalg.norm(np.diff(tilt, axis=0), axis=1)/dt
    out['smear_rms_arcsec_s'] = float(np.sqrt(np.mean(sm**2))/ARCSEC)
    out['smear_p99_arcsec_s'] = float(np.percentile(sm, 99)/ARCSEC)
    return (wn, zeta, tau, arw, st_hz), out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--design', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--obs', type=int, default=0)
    ap.add_argument('--seeds', type=int, default=6)
    ap.add_argument('--warmup-s', type=float, default=200.)
    ap.add_argument('--wn', type=float, nargs='+', default=[0.3, 0.5, 1.0, 1.5, 2.0, 3.0])
    ap.add_argument('--zeta', type=float, nargs='+', default=[0.7, 1.0])
    ap.add_argument('--tau', type=float, nargs='+', default=[0.0, 0.5])
    ap.add_argument('--procs', type=int, default=2)
    ap.add_argument('--arw', type=float, nargs='+', default=[0.005], help='gyro ARW [deg/sqrt(h)]')
    ap.add_argument('--st-hz', type=float, nargs='+', default=[2.0], help='star tracker update rate [Hz]')
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    t0 = time.time()
    jobs = [(wn, z, tau, arw, hz, s) for wn, z, tau, arw, hz in itertools.product(args.wn, args.zeta, args.tau, args.arw, args.st_hz)
            for s in range(args.seeds)]
    with Pool(args.procs, initializer=setup, initargs=(args.design, args.obs, args.warmup_s)) as pool:
        res = pool.map(one, jobs)
    table = {}
    for key, o in res:
        table.setdefault(key, []).append(o)
    rows = []
    for (wn, z, tau, arw, hz), lst in sorted(table.items()):
        row = {'wn_rad_s': wn, 'zeta': z, 'rate_filter_tau_s': tau, 'gyro_arw_deg_sqrt_h': arw, 'star_tracker_hz': hz,
               'runs': len(lst)}
        for k in lst[0]:
            v = np.array([x[k] for x in lst])
            row[k] = float(np.sqrt(np.mean(v**2)) if 'rms' in k else v.max())
        row['max_exposure_0p2px_s_p99'] = 0.2*10.31/row['smear_p99_arcsec_s']
        rows.append(row)
        print(f"arw {arw:<5} st {hz:<3} wn {wn:<4} z {z:<4} tau {tau:<4} | point rms {row['pointing_rms_arcsec']:6.1f}\" | shift10 rms {row['shift10_rms_px']:5.2f}px max {row['shift10_max_px']:5.2f} "
              f"| shift30 rms {row['shift30_rms_px']:5.2f} | smear rms {row['smear_rms_arcsec_s']:6.2f}\"/s p99 {row['smear_p99_arcsec_s']:6.2f} | know {row['knowledge_cross_rms_arcsec']:5.1f}", flush=True)
    (out/'gain_sweep.json').write_text(json.dumps({'design': args.design, 'obs_index': args.obs, 'seeds': args.seeds,
        'warmup_s': args.warmup_s, 'note': 'rms columns: RMS over runs of per-run RMS; max columns: max over runs',
        'rows': rows, 'elapsed_s': round(time.time()-t0, 1)}, indent=2), encoding='utf-8')
    print('wrote', out, round(time.time()-t0, 1), 's')


if __name__ == '__main__':
    main()
