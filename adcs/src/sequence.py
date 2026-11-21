"""Continuous single-pass operation: standby -> select -> slew -> settle -> stare -> ...

One closed loop with ONE continuous state (q, w, h) from standby before the
pass until standby after it.  Nothing is reset between targets: the wheel
momentum left by one manoeuvre is the starting point of the next.

Target choice (simple on-board rule, proposal 3장 (3)): among targets not yet
observed whose window can still hold a full stare after an estimated slew,
pick the highest priority; ties broken by the smallest slew angle
(selection='priority_angle') or by the earliest window end, then angle
(selection='priority_deadline', earliest-deadline-first).  The slew
estimate is a crude linear model used only for selection; the actual slew is
simulated.  If a window closes before settling or during the stare the target
is recorded as missed (never silently counted).

Slew rate limiting (optional, max_slew_rate_deg_s): while slewing, the
controller is given a moving "carrot" attitude no more than theta_max ahead of
the current attitude along the shortest rotation to the target.  For the PD
law the cruise rate is about 2 kp sin(theta_max/2) / kd, so theta_max is chosen
from the desired rate.  This keeps the body rate under the star tracker's
tracking limit without changing src.dynamics.control.

Controller and plant are the existing src.dynamics.control / step (quaternion
PD + feedforward, rigid body + 4 wheels, torque/momentum clipping).  Attitude
knowledge is perfect in this module (MEKF effects are studied separately).
Disturbance torques are not modelled.
"""
import math

import numpy as np

from .dynamics import (State, control, quat_conjugate, quat_from_matrix, quat_from_rotvec, quat_log,
                       quat_multiply, quat_normalize, quat_rotate, step)


class NadirReference:
    """Standby attitude: +Z to nadir, +X along velocity (LVLH-like)."""

    def __init__(self, eph, start, end, step=.5):
        self.t = np.arange(start, end+step, step)
        r = eph.position(self.t)
        dt = 1e-2
        v = (eph.position(np.clip(self.t+dt, eph.t[0], eph.t[-1]))-eph.position(np.clip(self.t-dt, eph.t[0], eph.t[-1])))/(2*dt)
        q = []
        for ri, vi in zip(r, v):
            z = -ri/np.linalg.norm(ri)
            x = vi-z*(vi@z); x /= np.linalg.norm(x); y = np.cross(z, x)
            qi = quat_from_matrix(np.column_stack([x, y, z]))
            if q and np.dot(q[-1], qi) < 0:
                qi = -qi
            q.append(qi)
        self.q = np.array(q)
        w = np.array([quat_log(quat_multiply(self.q[i+1], quat_conjugate(self.q[i])))/(self.t[i+1]-self.t[i])
                      for i in range(len(q)-1)])
        self.omega = np.vstack([w[0], (w[:-1]+w[1:])/2, w[-1]])
        self.alpha = np.gradient(self.omega, self.t, axis=0)

    def __call__(self, t):
        i = int(np.clip(np.searchsorted(self.t, t)-1, 0, len(self.t)-2))
        f = float(np.clip((t-self.t[i])/(self.t[i+1]-self.t[i]), 0, 1))
        q = (1-f)*self.q[i]+f*self.q[i+1]; q /= np.linalg.norm(q)
        w = (1-f)*self.omega[i]+f*self.omega[i+1]; a = (1-f)*self.alpha[i]+f*self.alpha[i+1]
        return q, quat_rotate(quat_conjugate(q), w), quat_rotate(quat_conjugate(q), a)


class YawSteeredNadirReference(NadirReference):
    """Standby attitude for a 1-axis solar array driven about body +Y.

    +Z to nadir; the body is yawed about Z so that the Sun lies in the body
    X-Z plane (body Y perpendicular to the Sun), letting the array drive alone
    track the Sun.  Rule (team decision 2026-11-15): yaw steering is used only
    when the orbit beta angle exceeds beta_min_deg (default 20 deg); below that
    the plain LVLH nadir attitude is kept (array loss <= 1-cos(beta) ~ 6%),
    because yaw would have to flip quickly near noon/midnight.  Steering is
    also frozen in eclipse.  beta is taken as constant over the reference span.
    """

    def __init__(self, eph, start, end, sun_fn, step=.5, beta_min_deg=20.0, earth_radius_m=6378137.0):
        self.t = np.arange(start, end+step, step)
        r = eph.position(self.t)
        dt = 1e-2
        v = (eph.position(np.clip(self.t+dt, eph.t[0], eph.t[-1]))-eph.position(np.clip(self.t-dt, eph.t[0], eph.t[-1])))/(2*dt)
        mid = len(self.t)//2
        h = np.cross(r[mid], v[mid]); h /= np.linalg.norm(h)
        self.beta_deg = float(np.degrees(np.arcsin(np.clip(h@sun_fn(self.t[mid]), -1, 1))))
        self.steering = abs(self.beta_deg) > beta_min_deg
        q, yprev = [], None
        for ti, ri, vi in zip(self.t, r, v):
            z = -ri/np.linalg.norm(ri)
            x0 = vi-z*(vi@z); x0 /= np.linalg.norm(x0); y0 = np.cross(z, x0)
            y = y0
            if self.steering:
                s = sun_fn(ti)
                lit = not (ri@s < 0 and np.linalg.norm(ri-(ri@s)*s) < earth_radius_m)
                if lit:
                    yc = np.cross(z, s)
                    if np.linalg.norm(yc) > 1e-9:
                        y = yc/np.linalg.norm(yc)
                elif yprev is not None:
                    y = yprev-z*(yprev@z); y /= np.linalg.norm(y)
                if yprev is not None and y@yprev < 0:
                    y = -y
            yprev = y
            x = np.cross(y, z)
            qi = quat_from_matrix(np.column_stack([x, y, z]))
            if q and np.dot(q[-1], qi) < 0:
                qi = -qi
            q.append(qi)
        self.q = np.array(q)
        w = np.array([quat_log(quat_multiply(self.q[i+1], quat_conjugate(self.q[i])))/(self.t[i+1]-self.t[i])
                      for i in range(len(q)-1)])
        self.omega = np.vstack([w[0], (w[:-1]+w[1:])/2, w[-1]])
        self.alpha = np.gradient(self.omega, self.t, axis=0)


class TiltLimitedReference:
    """Target tracking reference whose boresight never tilts more than max_tilt from nadir.

    Inside the observation window the target is within the limit and the
    original reference is returned unchanged.  Before the window opens the
    attitude is rotated toward nadir onto the limit cone, so the satellite
    waits at the edge of the 30 degree envelope instead of over-tilting.
    """

    def __init__(self, reference, eph, max_tilt_rad, boresight=(0, 0, 1)):
        self.ref, self.eph, self.max_tilt = reference, eph, float(max_tilt_rad)
        self.bore = np.asarray(boresight, dtype=float)

    def _q(self, t):
        q, w, a = self.ref(t)
        b = quat_rotate(q, self.bore)
        r = self.eph.position(t); n = -r/np.linalg.norm(r)
        ang = math.acos(float(np.clip(b@n, -1, 1)))
        if ang <= self.max_tilt:
            return q, w, a, False
        axis = np.cross(b, n); axis /= np.linalg.norm(axis)
        ql = quat_normalize(quat_multiply(quat_from_rotvec(axis*(ang-self.max_tilt)), q))
        return ql, w, a, True

    def __call__(self, t):
        q, w, a, limited = self._q(t)
        if not limited:
            return q, w, a
        h = .05
        q2 = self._q(t+h)[0]
        if np.dot(q2, q) < 0:
            q2 = -q2
        wi = quat_log(quat_multiply(q2, quat_conjugate(q)))/h          # inertial rate
        return q, quat_rotate(quat_conjugate(q), wi), np.zeros(3)


class SelectionChecks:
    """Proposal 3(3) onboard checks used when choosing the next target.

    wheel: predict reaction-wheel momentum over the slew (body rate up to the
    slew limit) and the whole stare from conservation of total angular
    momentum and the pseudo-inverse allocation actually used; reject the
    target if any wheel would exceed wheel_margin * limit.
    tracker: along the slew path (slerp) and through the stare, at least
    min_trackers star trackers must be clear of the Sun (exclusion cone, Sun
    ignored in eclipse) and of the Earth limb (+margin); otherwise reject.
    Either check is skipped when its inputs are None.
    """

    def __init__(self, *, wheel_margin=None, sun_fn=None, pos_fn=None, tracker_boresights_body=None,
                 sun_exclusion_rad=math.radians(34), earth_exclusion_rad=math.radians(20), min_trackers=1,
                 path_samples=10, stare_samples=6, recheck_s=2.0, earth_radius_m=6378137.0):
        self.wheel_margin = wheel_margin
        self.sun_fn, self.pos_fn = sun_fn, pos_fn
        self.B = None if tracker_boresights_body is None else np.asarray(tracker_boresights_body, dtype=float)
        self.sun_ex, self.earth_ex = float(sun_exclusion_rad), float(earth_exclusion_rad)
        self.min_trackers = int(min_trackers)
        self.path_samples, self.stare_samples = int(path_samples), int(stare_samples)
        self.recheck_s = float(recheck_s)
        self.Re = float(earth_radius_m)

    @property
    def trackers_on(self):
        return self.B is not None and self.sun_fn is not None and self.pos_fn is not None

    def trackers_available(self, q, t):
        r = self.pos_fn(t); s = self.sun_fn(t)
        nadir = -r/np.linalg.norm(r); half = math.asin(self.Re/np.linalg.norm(r))
        eclipse = r@s < 0 and np.linalg.norm(r-(r@s)*s) < self.Re
        n = 0
        for b in self.B:
            bi = quat_rotate(q, b)
            if not eclipse and math.acos(float(np.clip(bi@s, -1, 1))) < self.sun_ex:
                continue
            if math.acos(float(np.clip(bi@nadir, -1, 1))) < half+self.earth_ex:
                continue
            n += 1
        return n

    def wheel_peak_fraction(self, config, state, path, stare, slew_rate):
        """Largest |h_i|/limit predicted over slew samples and stare samples."""
        H = quat_rotate(state.q, config.J@state.w+config.A@state.h)        # inertial total momentum
        P = config.A_pinv
        worst = 0.0
        def frac(q, w_body):
            hb = quat_rotate(quat_conjugate(q), H)-config.J@w_body
            h = state.h+P@(hb-config.A@state.h)
            return float(np.max(np.abs(h)/config.h_limit))
        for q, axis in path:
            worst = max(worst, frac(q, axis*slew_rate), frac(q, -axis*slew_rate))
        for q, w in stare:
            worst = max(worst, frac(q, w))
        return worst


def _slerp(q0, q1, f):
    q1 = q1 if np.dot(q0, q1) >= 0 else -q1
    d = quat_log(quat_multiply(quat_conjugate(q0), q1))
    return quat_normalize(quat_multiply(q0, quat_from_rotvec(d*f))), d   # quat_log gives the full rotation vector


def attitude_angle(qa, qb):
    return float(np.linalg.norm(quat_log(quat_multiply(quat_conjugate(qa), qb))))


def run_pass(config, targets, standby, start_s, end_s, *, stare_s, frames=3, attitude_tol=1e-3,
             rate_tol=5e-4, hold_s=2.0, slew_rate_est_rad_s=math.radians(1.85), slew_overhead_s=8.7,
             max_slew_rate_deg_s=None, selection='priority_angle', dt=None, checks=None,
             entry_settle_s=7.0, rate_limit_total=False,
             wheel_manager=None, wheel_friction=None, planner=None, frame_interval_s=None):
    """targets: list of dict(id, priority, window=(a,b), reference=callable).

    checks: optional SelectionChecks (wheel momentum / star tracker rules);
    rejections are logged once per target and reason as 'skip' events.
    wheel_manager: optional callable(config, state, u, dt) -> u (e.g. src.nullspace.NullspaceManager).
    wheel_friction: optional callable(config, state) -> per-wheel friction torque, applied but not compensated.

    Onboard scheduler extensions (2026-11-16, backward compatible):
    target['stare_options']: optional list of stare lengths [s] tried in order
      (e.g. [80, 10] = quantification, else inspection); default [stare_s].
    checks.extra(t, state, target, begin, stare_len, detail, events): optional
      hook called after the wheel/tracker rules pass; returns (reason, detail)
      with reason None to accept (cloud / battery / FOG rules live there).
    planner(t, state, candidates, events) -> ordered list of (target, begin, stare_len):
      optional whole-sequence planner; the first entry is tried (checks still
      applied). A rejected target is excluded and the planner is asked again,
      so the remaining targets are re-planned instead of falling back to the
      single-step priority rule.
    checks.on_arrival(t, target, events) (2026-11-16, optional): called once when
      the slew has settled on a target, just before the stare starts. Returns
      (reason, detail); a reason cancels the stare (e.g. the visible camera
      sees cloud on arrival) and the remaining targets are re-planned.
    frame_interval_s (2026-11-16, optional): frames every frame_interval_s from the stare start
      before the stare ends (e.g. 40 s stare, 16 s -> 0, 16, 32 s). An explicit
      target frame count caps that series. Default: `frames` evenly spaced.
      target['frame_interval_s'] (2026-11-16, optional) overrides it per target; None = `frames` evenly
      spaced, and target['frames'] overrides that count (e.g. a 1 s inspection target with frames=1 -> one
      photo at the stare start, while 40 s quantification targets use 16 s -> 0, 16, 32 s).

    Slew-time predictor (2026-11-17, fitted over every Korea pass of the day): stare start =
    t + slew_overhead_s + angle/slew_rate_est_rad_s; if that is before the window opens, the
    attitude waits on the tilt cone and starts entry_settle_s after it opens.
    rate_limit_total (2026-11-17): cap the whole body rate (target tracking + slew) at max_slew_rate_deg_s;
    recommended max_slew_rate_deg_s=2.5 with rate_limit_total=True (peak <= 2.45 deg/s, star tracker 3 deg/s).
    """
    dt = config.dt if dt is None else float(dt)
    q0, w0, _ = standby(start_s)
    s = State(q0.copy(), w0.copy(), config.h0.copy())
    remaining = {t['id']: t for t in targets}
    log = {k: [] for k in ('t', 'mode', 'target', 'att_err', 'rate_err', 'rate', 'h', 'u', 'sat', 'boresight', 'q')}
    events = []
    mode, cur, ref = 'standby', None, standby
    good_since = None; stare_start = None; slew_start = None; cur_stare = stare_s
    n = int(round((end_s-start_s)/dt))
    theta_max = None
    if max_slew_rate_deg_s:
        ratio = float(np.min(config.kd/np.maximum(config.kp, 1e-12)))
        lim = math.radians(max_slew_rate_deg_s)
        theta_max = 2*math.asin(min(1.0, math.radians(max_slew_rate_deg_s)*ratio/2))

    def command(t, q):
        qr, wr, ar = ref(t)
        if theta_max is None:
            return qr, wr, ar
        e = quat_log(quat_multiply(quat_conjugate(q), qr))
        ang = float(np.linalg.norm(e))
        th = theta_max
        if rate_limit_total:
            # the reference itself moves (target tracking ~0.8 deg/s); leave room for it so that
            # tracking rate + slew rate stays under the limit (2026-11-17: peaks reached 2.3-2.5 deg/s)
            allow = max(lim-float(np.linalg.norm(wr)), 0.25*lim)
            th = 2*math.asin(min(1.0, allow*ratio/2))
        if ang <= th:
            return qr, wr, ar
        qc = quat_multiply(q, quat_from_rotvec(e/ang*th))
        return quat_normalize(qc), quat_rotate(quat_multiply(quat_conjugate(qc), qr), wr), np.zeros(3)

    cache, skipped = {}, set()
    slew_rate_chk = math.radians(max_slew_rate_deg_s) if max_slew_rate_deg_s else slew_rate_est_rad_s

    def check(t, st, tg, begin, stare_len=stare_s):
        if checks is None:
            return None
        ckey = (tg['id'], stare_len)
        c = cache.get(ckey)
        if c is not None and t-c[0] < checks.recheck_s:
            return c[1]
        q0 = st.q; qb = tg['reference'](begin)[0]
        path = []
        for i in range(1, checks.path_samples+1):
            f = i/(checks.path_samples+1)
            qm, d = _slerp(q0, qb, f)
            ax = d/np.linalg.norm(d) if np.linalg.norm(d) > 1e-12 else np.zeros(3)
            path.append((qm, ax, t+f*(begin-t)))   # rotation about ax leaves ax fixed in the body
        stare = []
        for i in range(checks.stare_samples):
            ts = begin+stare_len*i/max(checks.stare_samples-1, 1)
            qr, wr, _ = tg['reference'](ts)
            stare.append((qr, np.asarray(wr, dtype=float), ts))
        reason, detail = None, {}
        if checks.wheel_margin is not None:
            fr = checks.wheel_peak_fraction(config, st, [(q, a) for q, a, _ in path], [(q, w) for q, w, _ in stare], slew_rate_chk)
            detail['predicted_wheel_fraction'] = fr
            if fr > checks.wheel_margin:
                reason = 'wheel momentum'
        if reason is None and checks.trackers_on:
            low = min([checks.trackers_available(q, ts) for q, _, ts in path]+[checks.trackers_available(q, ts) for q, _, ts in stare])
            detail['min_trackers_available'] = low
            if low < checks.min_trackers:
                reason = 'star tracker sun/earth avoidance'
        if reason is None and hasattr(checks, 'extra'):
            r2, d2 = checks.extra(t, st, tg, begin, stare_len, detail, events)
            detail.update(d2 or {})
            reason = r2
        cache[ckey] = (t, (reason, detail))
        return reason, detail

    def choose_planned(t, q):
        blocked = set()
        while True:
            cands = [tg for tg in remaining.values() if tg['id'] not in blocked]
            seq = planner(t, s, cands, events) if cands else []
            if not seq:
                return None
            tg, begin, so = seq[0]
            res = check(t, s, tg, begin, so)
            if res is not None and res[0] is not None:
                if (tg['id'], res[0]) not in skipped:
                    skipped.add((tg['id'], res[0]))
                    events.append({'event': 'skip', 't': t, 'target': tg['id'], 'reason': res[0], 'stare_s': so, **res[1]})
                blocked.add(tg['id'])
                continue
            ang = attitude_angle(q, tg['reference'](max(t, tg['window'][0]))[0])
            det = dict(res[1]) if res is not None else {}
            det['planned_sequence'] = [x[0]['id'] for x in seq]
            det['predicted_stare_start_s'] = begin
            return None, tg, begin-t, ang, det, so

    def choose(t, q):
        if planner is not None:
            return choose_planned(t, q)
        cands = []
        for tg in remaining.values():
            a, b = tg['window']
            ang = attitude_angle(q, tg['reference'](max(t, a))[0])
            est = slew_overhead_s+ang/slew_rate_est_rad_s
            # arriving before the window opens: the attitude waits on the tilt cone and
            # needs entry_settle_s after the window opens to settle on the target track
            begin = t+est if t+est >= a+entry_settle_s else a+entry_settle_s
            opts = [float(x) for x in (tg.get('stare_options') or [stare_s]) if begin+float(x) <= b]
            if not opts:
                continue
            key = (-tg['priority'], b, ang) if selection == 'priority_deadline' else (-tg['priority'], ang)
            cands.append((key, tg, est, ang, begin, opts))
        for key, tg, est, ang, begin, opts in sorted(cands, key=lambda c: c[0]):
            for so in opts:
                res = check(t, s, tg, begin, so)
                if res is not None and res[0] is not None:
                    if (tg['id'], res[0]) not in skipped:
                        skipped.add((tg['id'], res[0]))
                        events.append({'event': 'skip', 't': t, 'target': tg['id'], 'reason': res[0], 'stare_s': so, **res[1]})
                    continue
                det = dict(res[1]) if res is not None else {}
                det['predicted_stare_start_s'] = begin
                return key, tg, est, ang, det, so
        return None

    for k in range(n):
        t = start_s+k*dt
        # --- mode logic (before control) ---
        if mode == 'standby' and remaining:
            pick = choose(t, s.q)
            if pick is not None:
                _, tg, est, ang, detail, cur_stare = pick
                mode, cur, ref = 'slew', tg, tg['reference']
                slew_start = t; good_since = None
                events.append({'event': 'select', 't': t, 'target': tg['id'], 'slew_angle_deg': math.degrees(ang),
                               'estimated_slew_s': est, 'stare_s': cur_stare, **(detail or {})})
        if mode in ('slew', 'stare'):
            a, b = cur['window']
            late = (mode == 'slew' and t+cur_stare > b+1e-9) or (mode == 'stare' and t > b+1e-9)
            if late and mode == 'slew':
                # a longer stare option no longer fits: fall back to the next shorter option that still does
                shorter = [float(x) for x in (cur.get('stare_options') or []) if float(x) < cur_stare and t+float(x) <= b+1e-9]
                if shorter:
                    events.append({'event': 'downgrade', 't': t, 'target': cur['id'], 'from_stare_s': cur_stare,
                                   'stare_s': shorter[0], 'reason': 'window cannot hold the longer stare after slew'})
                    cur_stare = shorter[0]; late = False
            if late:
                events.append({'event': 'missed', 't': t, 'target': cur['id'],
                               'reason': 'window cannot hold the stare after slew' if mode == 'slew' else 'window closed'})
                remaining.pop(cur['id'], None); mode, cur, ref = 'standby', None, standby
        qr, wr, _ = ref(t)
        qe = quat_multiply(quat_conjugate(s.q), qr)
        att = float(np.linalg.norm(quat_log(qe)))
        rerr = float(np.linalg.norm(s.w-quat_rotate(qe, wr)))
        if mode == 'slew':
            ok = att <= attitude_tol and rerr <= rate_tol and t >= cur['window'][0]
            good_since = (good_since if good_since is not None else t) if ok else None
            if good_since is not None and t-good_since >= hold_s:
                events.append({'event': 'settled', 't': t, 'target': cur['id'], 'slew_s': t-slew_start})
                arrival = checks.on_arrival(t, cur, events) if hasattr(checks, 'on_arrival') else None
                if arrival is not None and arrival[0] is not None:
                    events.append({'event': 'skip', 't': t, 'target': cur['id'], 'reason': arrival[0],
                                   'by': 'arrival_check', 'stare_s': cur_stare, **(arrival[1] or {})})
                    remaining.pop(cur['id'], None); mode, cur, ref = 'standby', None, standby
                    qr, wr, _ = ref(t)
                    qe = quat_multiply(quat_conjugate(s.q), qr)
                    att = float(np.linalg.norm(quat_log(qe)))
                    rerr = float(np.linalg.norm(s.w-quat_rotate(qe, wr)))
                else:
                    mode = 'stare'; stare_start = t
        elif mode == 'stare':
            if att > attitude_tol or rerr > rate_tol:
                events.append({'event': 'missed', 't': t, 'target': cur['id'], 'reason': 'lost lock during stare'})
                remaining.pop(cur['id'], None); mode, cur, ref = 'standby', None, standby
            elif t-stare_start >= cur_stare-1e-9:
                fi = cur['frame_interval_s'] if 'frame_interval_s' in cur else frame_interval_s
                n_frames = int(cur.get('frames', frames))
                if fi:
                    count = n_frames if 'frames' in cur else math.ceil(cur_stare / fi)
                    cutoff = min(t, stare_start + cur_stare)
                    frames_t = [stare_start + i * fi for i in range(count) if stare_start + i * fi < cutoff]
                elif n_frames <= 1:
                    frames_t = [stare_start]
                else:
                    frames_t = [stare_start+i*cur_stare/(n_frames-1) for i in range(n_frames)]
                events.append({'event': 'observed', 't': t, 'target': cur['id'], 'stare_start': stare_start,
                               'stare_end': t, 'stare_s': cur_stare, 'frame_times': frames_t})
                remaining.pop(cur['id'], None)
                mode, cur, ref = 'standby', None, standby
        # --- control & plant ---
        u, sat, _, _ = control(config, s, command(t, s.q), dt)
        if wheel_manager is not None:
            u = wheel_manager(config, s, u, dt)
        u_act = u if wheel_friction is None else u+wheel_friction(config, s)   # friction is not compensated
        bore = quat_rotate(s.q, config.boresight)
        log['t'].append(t); log['mode'].append(mode); log['target'].append(cur['id'] if cur else '')
        log['att_err'].append(att); log['rate_err'].append(rerr); log['rate'].append(float(np.linalg.norm(s.w)))
        log['h'].append(s.h.copy()); log['u'].append(u.copy()); log['sat'].append(bool(sat))
        log['boresight'].append(bore); log['q'].append(s.q.copy())
        s = step(config, s, u_act, dt)
    out = {k: (np.asarray(v) if k not in ('mode', 'target') else v) for k, v in log.items()}
    return out, events, s
