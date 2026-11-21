"""Push-broom scanning on top of a stare: can the wheels sweep the line of sight back and forth?

A scan angle theta(t) about a body axis is superimposed on the stare reference
(q_cmd = q_ref * rot(axis, theta)).  Velocity profile per half cycle: constant
sweep speed, then a linear (constant-acceleration) reversal of length t_turn.
Perfect attitude knowledge, so the result isolates what the wheels can do.

Usage (from adcs/):  python -m scripts.run_scan_study --output outputs/scan_NEW
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import Config, control, quat_conjugate, quat_from_rotvec, quat_multiply, quat_rotate, step  # noqa: E402
from src.geometry import Ephemeris, Reference  # noqa: E402
from src.model import acquired_state  # noqa: E402
from scripts.run_mekf_study import load_case  # noqa: E402

AS = math.pi/180/3600


def profile(width_deg, half_s, turn_s, dt, T, sine=False):
    """theta, theta_dot, theta_ddot [rad...] sampled every dt for T seconds; peak-to-peak = width."""
    t = np.arange(0, T+dt, dt)
    W = math.radians(width_deg)
    if sine:
        w = math.pi/half_s
        return t, W/2*np.sin(w*t), W/2*w*np.cos(w*t), -W/2*w*w*np.sin(w*t)
    ph = np.mod(t, 2*half_s)
    sgn = np.where(ph < half_s, 1.0, -1.0)
    p = np.mod(t, half_s)
    ramp = np.clip((p-(half_s-turn_s))/turn_s, 0, 1)        # 0 during sweep, 0->1 during turn
    v_shape = sgn*(1-2*ramp)
    disp = np.cumsum(v_shape)*dt
    v = W/(disp.max()-disp.min())                            # scale to the requested width
    th = v*disp; th -= (th.max()+th.min())/2
    thd = v*v_shape
    thdd = np.gradient(thd, dt)
    return t, th, thd, thdd


def simulate(cfg, ref, t0, prof, axis):
    t, th, thd, thdd = prof
    dt = float(t[1]-t[0])
    s = acquired_state(cfg, ref, t0)
    u_ax = np.asarray(axis, float)
    err, sat, rate, tq = [], [], [], []
    for k in range(len(t)):
        tt = t0+t[k]
        qr, wr, ar = ref(tt)
        qs = quat_from_rotvec(u_ax*th[k])
        qc = quat_multiply(qr, qs)
        wc = quat_rotate(quat_conjugate(qs), wr)+u_ax*thd[k]
        ac = quat_rotate(quat_conjugate(qs), ar)+u_ax*thdd[k]
        u, saturated = control(cfg, s, (qc, wc, ac), dt)[:2]
        b = quat_rotate(s.q, cfg.boresight); bc = quat_rotate(qc, cfg.boresight)
        err.append(math.atan2(np.linalg.norm(np.cross(b, bc)), b@bc)); sat.append(saturated)
        rate.append(np.linalg.norm(s.w)); tq.append(np.max(np.abs(u)))
        s = step(cfg, s, u, dt)
    return np.array(err)/AS, np.array(sat), np.degrees(np.array(rate)), np.array(tq)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--design', default='../outputs/design_500km_proposal')
    ap.add_argument('--duration', type=float, default=40.0)
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    request, adcs, rows, _ = load_case(args.design)
    mission, params = adcs['mission'], adcs['parameters']
    cfg = Config.from_parameters(params)
    sc = request['scenarios'][0]
    eph = Ephemeris(rows, sc['satellite_id'], 5.)
    fac = {f['facility_id']: f for f in mission['facilities']}
    t0 = sc['start_s']+5
    ref = Reference(eph, fac[sc['facility_id']], mission, params, time_range=(t0-1, t0+args.duration+2))
    J = np.diag(cfg.J)
    tau_env = 0.0667   # worst-direction body torque with the pinv allocator (wheel_failure study)
    cases = [('A 10 km, 2 s, turn 0.2 s (proposed)', 1.15, 2.0, 0.2, False),
             ('B 10 km, 2 s, turn 0.4 s', 1.15, 2.0, 0.4, False),
             ('C 10 km, 2 s, turn 0.8 s', 1.15, 2.0, 0.8, False),
             ('D 10 km, sine, 2 s per sweep', 1.15, 2.0, None, True),
             ('E 10 km, 4 s per sweep, turn 0.8 s', 1.15, 4.0, 0.8, False),
             ('F 3 km, 2 s, turn 0.2 s', 0.35, 2.0, 0.2, False),
             ('G 3 km, 2 s, turn 0.4 s', 0.35, 2.0, 0.4, False)]
    res = {'description': 'Push-broom scan superimposed on a stare (design obs_001), perfect knowledge',
           'limit_0p2px_arcsec': 2.06, 'body_inertia_kg_m2': J.tolist(), 'wheel_torque_limit_nm': float(cfg.u_limit[0]),
           'cases': {}}
    dt = 0.01
    for name, width, half, turn, sine in cases:
        prof = profile(width, half, turn if turn else 0.1, dt, args.duration, sine)
        t = prof[0]
        for axn, ax in (('X', (1, 0, 0)), ('Y', (0, 1, 0))):
            e, sat, rate, tq = simulate(cfg, ref, t0, prof, ax)
            acc_need = float(np.degrees(np.max(np.abs(prof[3]))))
            steady = t > 6.0                                   # after the first sweeps settle
            # error during sweeps only (exclude reversal windows)
            if sine:
                sweep = steady & (np.abs(prof[2]) > 0.7*np.max(np.abs(prof[2])))
            else:
                sweep = steady & (np.abs(prof[3]) < 1e-9)
            r = {'axis': axn, 'width_deg': width, 'sweep_half_period_s': half, 'turn_s': turn, 'sine': sine,
                 'required_accel_deg_s2': acc_need, 'available_accel_deg_s2_about_axis': float(np.degrees(tau_env/J['XY'.index(axn)])),
                 'peak_body_rate_deg_s': float(rate.max()),
                 'saturated_fraction': float(sat[steady].mean()),
                 'error_during_sweep_rms_arcsec': float(np.sqrt(np.mean(e[sweep]**2))),
                 'error_during_sweep_max_arcsec': float(e[sweep].max()),
                 'error_overall_max_arcsec': float(e[steady].max())}
            res['cases'][f'{name} | axis {axn}'] = r
            print(f"{name:38s} axis {axn} | need {acc_need:5.2f} deg/s2 (have ~{r['available_accel_deg_s2_about_axis']:.2f}) | sat {r['saturated_fraction']*100:4.0f}% "
                  f"| sweep err RMS {r['error_during_sweep_rms_arcsec']:7.1f}\" max {r['error_during_sweep_max_arcsec']:7.1f}\" | peak rate {r['peak_body_rate_deg_s']:.2f}", flush=True)
    (out/'summary.json').write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding='utf-8')


if __name__ == '__main__':
    main()
