"""스케줄러가 고른 루트를 Basilisk 강체·반작용 휠 모델에서 그대로 실행한다 (2026-11-17, 여수환).

검증 2단계: 1단계(스케줄링)가 고른 표적 순서를 넘기면, 회전·안정 판정·응시·관측창 확인을
명제누나 run_pass와 **같은 규칙**으로 하되 위성의 움직임은 우리 모델(src.dynamics.step) 대신
Basilisk(Spacecraft + ReactionWheelStateEffector)이 계산한다.

  - 제어기: 우리 쿼터니언 PD(src.dynamics.control) + 영공간 휠 관리(NullspaceManager) — run_pass와 같음
  - 회전 속도 제한: run_pass의 'carrot' 명령(theta_max)과 같음
  - 안정 판정: 자세 오차 <= 1e-3 rad, 각속도 오차 <= 5e-4 rad/s를 2 s 유지 + 관측창 시작 이후
  - 응시: 표적별 stare_s (정밀 40 s, 신속 1 s), 응시 중 자세를 놓치면 실패
  - 관측창: 회전이 끝나도 응시가 창에 안 들어가면 'missed'
plant='model'이면 같은 실행기를 우리 모델로 돌린다(두 모델 차이만 보려는 대조용).

한계(plant.py와 같음): 외란 토크·중력 경사 없음, 자세를 완벽히 안다고 가정, 휠 마찰·불평형 없음.
"""
from __future__ import annotations

import math

import numpy as np

from src.dynamics import (State, control, quat_conjugate, quat_from_rotvec, quat_log, quat_multiply,
                          quat_normalize, quat_rotate, step)
from validation.basilisk.plant import _mrp, _runtime


class _BasiliskPlant:
    """plant.run_plant와 같은 구성(잠긴 관성 매핑, BalancedWheels, 마찰 0)을 한 단계씩 진행한다."""

    def __init__(self, config, state, start_s, plant_step_s=0.01, mass_kg=50.0):
        (_, messaging, spacecraft, wheels, simulation, self.rbk, _) = _runtime()
        self.config, self.start = config, float(start_s)
        self.plant_ns = int(round(plant_step_s*1e9))
        n = len(config.Js); self.n = n
        locked = config.J+config.A@np.diag(config.Js)@config.A.T
        rel0 = state.h/config.Js-config.A.T@state.w
        sim = simulation.SimBaseClass()
        proc = sim.CreateNewProcess('routeDynamics')
        proc.addTask(sim.CreateNewTask('routePlant', self.plant_ns))
        sc = spacecraft.Spacecraft(); sc.ModelTag = 'routeSpacecraft'
        sc.hub.mHub = float(mass_kg); sc.hub.r_BcB_B = [[0.], [0.], [0.]]
        sc.hub.IHubPntBc_B = locked.tolist()
        sc.hub.sigma_BNInit = _mrp(state.q).reshape(3, 1).tolist()
        sc.hub.omega_BN_BInit = state.w.reshape(3, 1).tolist()
        sc.hub.r_CN_NInit = [[0.], [0.], [0.]]; sc.hub.v_CN_NInit = [[0.], [0.], [0.]]
        rw = wheels.ReactionWheelStateEffector(); rw.ModelTag = 'routeWheels'
        for i in range(n):
            it = wheels.RWConfigPayload()
            ax = np.asarray(config.A[:, i], dtype=float)
            c = np.cross(ax, [1., 0., 0.])
            if np.linalg.norm(c) < .01:
                c = np.cross(ax, [0., 1., 0.])
            c /= np.linalg.norm(c)
            it.RWModel = messaging.BalancedWheels
            it.gsHat_B = ax.reshape(3, 1).tolist(); it.w2Hat0_B = c.reshape(3, 1).tolist()
            it.w3Hat0_B = np.cross(ax, c).reshape(3, 1).tolist(); it.rWB_B = [[0.], [0.], [0.]]
            it.Js = float(config.Js[i]); it.Jt = float(config.Js[i]/2); it.Jg = float(config.Js[i]/2)
            it.Omega = float(rel0[i]); it.Omega_max = float(config.speed_limit[i])
            it.u_max = float(config.u_limit[i]) if config.u_limit[i] > 0 else 0.
            it.u_min = 0.; it.P_max = -1.
            it.fCoulomb = 0.; it.fStatic = 0.; it.cViscous = 0.; it.betaStatic = -1.
            it.U_s = 0.; it.U_d = 0.; it.theta = 0.; it.label = f'RW{i+1}'
            rw.addReactionWheel(it)
        sc.addStateEffector(rw)
        self.cmd = messaging.ArrayMotorTorqueMsg(); self.messaging = messaging
        p = messaging.ArrayMotorTorqueMsgPayload(); p.motorTorque = [0.]*n
        self.cmd.write(p, 0)
        rw.rwMotorCmdInMsg.subscribeTo(self.cmd)
        sim.AddModelToTask('routePlant', rw, 3); sim.AddModelToTask('routePlant', sc, 2)
        sim.InitializeSimulation(); sim.ConfigureStopTime(0); sim.ExecuteSimulation()
        self.sim, self.sc, self.rw = sim, sc, rw
        self.ns = 0; self.prev_q = state.q.copy()

    def state(self):
        m = self.sc.scStateOutMsg.read()
        q = quat_normalize(np.asarray(self.rbk.MRP2EP(m.sigma_BN), dtype=float))
        if np.dot(q, self.prev_q) < 0:
            q = -q
        self.prev_q = q
        w = np.asarray(m.omega_BN_B, dtype=float)
        om = np.asarray(self.rw.rwSpeedOutMsg.read().wheelSpeeds, dtype=float)[:self.n]
        return State(q, w, self.config.Js*(om+self.config.A.T@w))

    def advance(self, u, dt):
        p = self.messaging.ArrayMotorTorqueMsgPayload(); p.motorTorque = np.asarray(u, dtype=float).tolist()
        self.cmd.write(p, int(self.ns))
        self.ns += int(round(dt*1e9))
        self.sim.ConfigureStopTime(int(self.ns)); self.sim.ExecuteSimulation()


class _ModelPlant:
    def __init__(self, config, state):
        self.config, self.s = config, state.copy()

    def state(self):
        return self.s.copy()

    def advance(self, u, dt):
        self.s = step(self.config, self.s, u, dt)


def replay_route(config, route, standby, start_s, end_s, *, plant='basilisk', wheel_manager=None,
                 max_slew_rate_deg_s=2.5, attitude_tol=1e-3, rate_tol=5e-4, hold_s=2.0, plant_step_s=0.01,
                 rate_limit_total=True):
    """route: 순서대로 [{id, window=(a,b), reference, stare_s, mode, frame_interval_s, frames}].
    반환: (trace, events). 표적 선택은 하지 않고 넘겨받은 순서를 그대로 따른다."""
    dt = float(config.dt)
    q0, w0, _ = standby(start_s)
    s0 = State(np.asarray(q0, dtype=float), np.asarray(w0, dtype=float), config.h0.copy())
    P = _BasiliskPlant(config, s0, start_s, plant_step_s) if plant == 'basilisk' else _ModelPlant(config, s0)
    ratio = float(np.min(config.kd/np.maximum(config.kp, 1e-12)))
    theta_max = 2*math.asin(min(1.0, math.radians(max_slew_rate_deg_s)*ratio/2))
    lim = math.radians(max_slew_rate_deg_s)
    queue = list(route)
    mode, cur, ref = 'standby', None, standby
    good_since = stare_start = slew_start = None
    log = {k: [] for k in ('t', 'mode', 'target', 'att_err', 'rate_err', 'rate', 'h', 'q', 'u', 'sat')}
    events = []

    def command(t, q):
        qr, wr, ar = ref(t)
        e = quat_log(quat_multiply(quat_conjugate(q), qr)); ang = float(np.linalg.norm(e))
        th = theta_max
        if rate_limit_total:   # src/sequence.run_pass와 같은 규칙 (2026-11-17): 추적 + 회전 합계를 제한
            allow = max(lim-float(np.linalg.norm(wr)), 0.25*lim)
            th = 2*math.asin(min(1.0, allow*ratio/2))
        if ang <= th:
            return qr, wr, ar
        qc = quat_multiply(q, quat_from_rotvec(e/ang*th))
        return quat_normalize(qc), quat_rotate(quat_multiply(quat_conjugate(qc), qr), wr), np.zeros(3)

    n = int(round((end_s-start_s)/dt))
    for k in range(n):
        t = start_s+k*dt
        s = P.state()
        if mode == 'standby' and queue:
            cur = queue.pop(0); mode, ref = 'slew', cur['reference']; slew_start = t; good_since = None
            events.append({'event': 'select', 't': t, 'target': cur['id']})
        if mode in ('slew', 'stare'):
            a, b = cur['window']
            late = (mode == 'slew' and t+cur['stare_s'] > b+1e-9) or (mode == 'stare' and t > b+1e-9)
            if late:
                events.append({'event': 'missed', 't': t, 'target': cur['id'],
                               'reason': 'window cannot hold the stare after slew' if mode == 'slew' else 'window closed'})
                mode, cur, ref = 'standby', None, standby
                if queue:
                    cur = queue.pop(0); mode, ref = 'slew', cur['reference']; slew_start = t; good_since = None
                    events.append({'event': 'select', 't': t, 'target': cur['id']})
        qr, wr, _ = ref(t)
        qe = quat_multiply(quat_conjugate(s.q), qr)
        att = float(np.linalg.norm(quat_log(qe))); rerr = float(np.linalg.norm(s.w-quat_rotate(qe, wr)))
        if mode == 'slew':
            ok = att <= attitude_tol and rerr <= rate_tol and t >= cur['window'][0]
            good_since = (good_since if good_since is not None else t) if ok else None
            if good_since is not None and t-good_since >= hold_s:
                events.append({'event': 'settled', 't': t, 'target': cur['id'], 'slew_s': t-slew_start})
                mode, stare_start = 'stare', t
        elif mode == 'stare':
            if att > attitude_tol or rerr > rate_tol:
                events.append({'event': 'missed', 't': t, 'target': cur['id'], 'reason': 'lost lock during stare'})
                mode, cur, ref = 'standby', None, standby
            elif t-stare_start >= cur['stare_s']-1e-9:
                fi = cur.get('frame_interval_s'); nf = int(cur.get('frames', 3))
                fr = ([stare_start+i*fi for i in range(int(cur['stare_s']/fi+1e-9)+1)] if fi else
                      [stare_start] if nf <= 1 else [stare_start+i*cur['stare_s']/(nf-1) for i in range(nf)])
                events.append({'event': 'observed', 't': t, 'target': cur['id'], 'mode': cur.get('mode'),
                               'stare_start': stare_start, 'stare_end': t, 'stare_s': cur['stare_s'], 'frame_times': fr})
                mode, cur, ref = 'standby', None, standby
        u, sat, _, _ = control(config, s, command(t, s.q), dt)
        if wheel_manager is not None:
            u = wheel_manager(config, s, u, dt)
        for key, v in (('t', t), ('mode', mode), ('target', cur['id'] if cur else ''), ('att_err', att), ('rate_err', rerr),
                       ('rate', float(np.linalg.norm(s.w))), ('h', s.h.copy()), ('q', s.q.copy()), ('u', np.asarray(u).copy()),
                       ('sat', bool(sat))):
            log[key].append(v)
        P.advance(u, dt)
    return {k: (np.asarray(v) if k not in ('mode', 'target') else v) for k, v in log.items()}, events
