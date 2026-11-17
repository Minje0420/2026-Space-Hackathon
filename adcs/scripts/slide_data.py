"""Re-run a few study cases with full time traces for presentation figures (same settings/seeds as the studies).

Usage (from adcs/):  python -m scripts.slide_data --output <dir>
Writes bdot.npz, safe.npz, stare.npz, nullspace.npz.
"""
import argparse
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
from src.estimation import SensorConfig  # noqa: E402
from src.geometry import Ephemeris, Reference  # noqa: E402

DEG = math.pi/180


def bdot(out, design, runs):
    from src.detumble import DetumbleConfig, OrbitField, simulate_detumble
    from src.frames import FrameContext
    from scripts.run_bdot_study import random_quat, random_unit
    from scripts.run_mekf_study import read_ephemeris
    adcs = json.loads((Path(design)/'requests'/'adcs.json').read_text(encoding='utf-8'))
    mission, params = adcs['mission'], adcs['parameters']
    sat = mission['satellites'][0]
    eph = Ephemeris(read_ephemeris(adcs['inputs']['ephemeris']['path']), 'sat-A', 5.)
    a = 6378137.0+float(sat['altitude_m']); n = math.sqrt(3.986004418e14/a**3); period = 2*math.pi/n
    incl = math.radians(float(sat['inclination_deg'])); duration = 3*period
    cfg = DetumbleConfig(J=Config.from_parameters(params).J, dipole_limit_am2=2.0, integration_step_s=1.0,
                         control_period_s=1.0, magnetometer_filter_tau_s=2.0)
    latest = float(eph.t[-1])-duration-10
    field = OrbitField(eph, FrameContext(mission['epoch_utc']), 0.0, min(latest, period)+duration+5, 1.0)
    T, R = None, []
    for s in range(runs):
        rng = np.random.default_rng(1000+s)
        start = float(rng.uniform(0, min(latest, period)))
        tr = simulate_detumble(cfg, field, random_quat(rng), 10*DEG*random_unit(rng), start, duration, rng, n, incl)
        T = tr['t']/period; R.append(np.degrees(tr['rate']))
    np.savez_compressed(out/'bdot.npz', t_orbits=T, rate_deg_s=np.array(R))


def safe(out, design, runs):
    from src.safemode import SafeModeConfig, simulate_safe_mode
    from scripts.run_mekf_study import read_ephemeris, sun_directions
    adcs = json.loads((Path(design)/'requests'/'adcs.json').read_text(encoding='utf-8'))
    mission, params = adcs['mission'], adcs['parameters']
    cfg = Config.from_parameters(params)
    eph = Ephemeris(read_ephemeris(adcs['inputs']['ephemeris']['path']), 'sat-A', 5.)
    period = 2*math.pi/math.sqrt(3.986004418e14/(6378137.0+float(mission['satellites'][0]['altitude_m']))**3)
    st, sv = sun_directions(mission['epoch_utc'], 0, float(eph.t[-1]))
    sun = lambda t: sv[int(np.clip(round(t-st[0]), 0, len(st)-1))]  # noqa: E731
    rng0 = np.random.default_rng(2026); sm = SafeModeConfig()
    A, E, T = [], [], None
    for i in range(runs):
        rng = np.random.default_rng(300+i)
        q = rng0.normal(size=4); q /= np.linalg.norm(q)
        d = rng0.normal(size=3); d /= np.linalg.norm(d)
        w0 = d*math.radians(rng0.uniform(0.1, 0.5)); t0 = float(rng0.uniform(0, period))
        tr = simulate_safe_mode(cfg, sm, sun, eph.position, t0, 1.5*period, q, w0, np.zeros(cfg.A.shape[1]), rng)
        T = tr['t']; A.append(tr['angle']); E.append(tr['eclipse'])
    np.savez_compressed(out/'safe.npz', t_s=T, angle_deg=np.array(A), eclipse=np.array(E), period_s=period)


def stare(out, design, seeds):
    from scripts.run_mekf_study import load_case, run_one, sun_directions
    request, adcs, rows, _ = load_case(design)
    mission, params = adcs['mission'], adcs['parameters']
    cfg = Config.from_parameters(params)
    fac = {f['facility_id']: f for f in mission['facilities']}
    data = {}
    for i, sc in enumerate(request['scenarios']):
        eph = Ephemeris(rows, sc['satellite_id'], 5.)
        ref = Reference(eph, fac[sc['facility_id']], mission, params, time_range=(sc['start_s']-301, sc['end_s']+1))
        sun = sun_directions(mission['epoch_utc'], sc['start_s']-302, sc['end_s']+2)
        tt = np.arange(sc['start_s'], sc['end_s'], 0.5)
        data[f'rate{i}'] = np.array([np.degrees(np.linalg.norm(ref(t)[1])) for t in tt])
        data[f'rate_t{i}'] = tt-sc['start_s']
        K, P = [], []
        for s in range(seeds):
            m, tr = run_one(cfg, SensorConfig.from_parameters({}), ref, eph, sc, 'mekf', 7000+s, 300., sun, record=True)
            K.append(tr['know_cross']/(DEG/3600)); P.append(tr['pointing']/(DEG/3600)); data[f't{i}'] = tr['t']
        data[f'know{i}'] = np.array(K); data[f'point{i}'] = np.array(P)
    np.savez_compressed(out/'stare.npz', **data)


def nullspace(out, design):
    from src.nullspace import NullspaceManager, WheelFriction, null_vector
    from src.sequence import NadirReference, TiltLimitedReference, run_pass
    from scripts.run_mekf_study import load_case
    request, adcs, rows, _ = load_case(design)
    sc = request['scenarios'][0]
    fac = {f['facility_id']: f for f in adcs['mission']['facilities']}
    e = Ephemeris(rows, sc['satellite_id'], 5.)
    s0, s1 = sc['start_s'], sc['end_s']
    ref = TiltLimitedReference(Reference(e, fac[sc['facility_id']], adcs['mission'], adcs['parameters'], time_range=(s0-121, s1+31)),
                               e, math.radians(30))
    tg = [{'id': sc['facility_id'], 'priority': 1.0, 'window': (s0, s1), 'reference': ref}]
    stby = NadirReference(e, s0-121, s1+31)
    p0 = dict(adcs['parameters']); p0['wheel_inertia_kg_m2'] = 6.4e-4; p0['wheel_speed_limit_rad_s'] = 0.4/6.4e-4*1.0001
    data = {}
    for case in ('ideal', 'friction', 'friction_null'):
        p = dict(p0); mgr = None
        if case == 'friction_null':
            p['initial_wheel_momentum_nms'] = (0.08*null_vector(Config.from_parameters(p0).A)).tolist()
        cfg = Config.from_parameters(p)
        if case == 'friction_null':
            mgr = NullspaceManager(cfg)
        tr, ev, _ = run_pass(cfg, tg, stby, s0-120, s1+30, stare_s=s1-s0-10, max_slew_rate_deg_s=2.0,
                             wheel_manager=mgr, wheel_friction=None if case == 'ideal' else WheelFriction())
        st = np.array([m == 'stare' for m in tr['mode']])
        data[f'{case}_t'] = tr['t'][st]-tr['t'][st][0]; data[f'{case}_err'] = tr['att_err'][st]/(DEG/3600)
        data[f'{case}_h'] = tr['h']; data[f'{case}_ht'] = tr['t']-tr['t'][0]
    np.savez_compressed(out/'nullspace.npz', **data)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--design', default='../outputs/design_500km_proposal')
    ap.add_argument('--parts', nargs='+', default=['bdot', 'safe', 'stare', 'nullspace'])
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=True)
    for part in args.parts:
        {'bdot': lambda: bdot(out, args.design, 12), 'safe': lambda: safe(out, args.design, 20),
         'stare': lambda: stare(out, args.design, 5), 'nullspace': lambda: nullspace(out, args.design)}[part]()
        print('done', part, flush=True)


if __name__ == '__main__':
    main()
