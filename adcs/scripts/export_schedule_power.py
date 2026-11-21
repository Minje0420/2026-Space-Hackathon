"""스케줄러 결과 → 전력 계산용 부하 시간표 (2026-11-16, 여수환 → 전력 담당 조원)

매립지 20곳(김경은 목록·점수식) 7일 운용의 다표적 통과 6번(sat-B, epoch 2026-11-16, 최적 경로 계획기,
천리안 운량 업링크)을 돌리고,
통과마다 FOG를 켜는 순간부터 통과가 끝날 때까지 1초 간격으로 부하를 나눠 적는다.

부하 항목 (버스 측 W)
  base_w     대기 부하 18 W (자세제어 8(MEMS·별추적기 포함) + 컴퓨터 8 + 열 1 + S밴드 1)
  fog_w      FOG 7 W (첫 관측창 12분 전 ~ 통과 끝)
  cooling_w  검출기 냉각 12 W (첫 관측창 5분 전 ~ 통과 끝)
  payload_w  탑재체 20 W (응시 동안: 정밀 40 s / 신속 관측 1 s(사진 1장), 표적별 — 2026-11-16 오후 팀 결정)
  wheel_w    휠 추가 전력 (명제누나 tracking_power와 같은 식: 회전자 관성 6.4e-4, 효율 0.8, 회생 0, 마찰 0.5 mN·m,
             영공간 관리 켬). 시뮬레이션 구간 밖(FOG 예열 중 대기)은 0
  total_w    합계
자세: q_w..q_z (몸체→GCRS, 해밀턴 wxyz), sun_body_xyz (몸체 기준 태양 단위벡터)
      → 태양전지판 발전 계산에 사용 (패널 구동축 몸체 Y, 0°일 때 법선 −Z). 시뮬레이션 구간 밖은 빈칸(대기 자세).

Usage (adcs/ 에서):
    python -m scripts.export_schedule_power --output outputs/schedule_power_NEW
"""
import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import Config, quat_conjugate, quat_rotate  # noqa: E402
from src.nullspace import WheelFriction, null_vector  # noqa: E402
from src.onboard import FogPolicy, PowerPolicy  # noqa: E402
from src.priority import SHORT, landfill_table  # noqa: E402
from scripts import run_landfill_ops as L  # noqa: E402
from scripts.export_tracking_power import components  # noqa: E402

WEATHER = {1: {'lf-gwangju': 0.9, 'lf-mokpo': 0.8, 'lf-yeonggwang': 0.8}, 3: {'lf-busan-saenggok': 0.7, 'lf-changwon': 0.7}}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--wheel-inertia', type=float, default=6.4e-4)
    ap.add_argument('--regen', type=float, default=0.0)
    a = ap.parse_args(argv)
    out = Path(a.output); out.mkdir(parents=True, exist_ok=False)
    pw, fog = PowerPolicy(), FogPolicy()
    table = landfill_table()
    summ = {'description': '스케줄러 통과별 버스 부하 (전력 계산 입력)', 'assumptions': {
        'power_policy': pw.__dict__, 'fog_lead_s': fog.lead_s,
        'stare_s': 'per target: quantification 40 s (active leak / repair pending), inspection 1 s, one photo (others)', 'wheel_spin_inertia_kg_m2': a.wheel_inertia,
        'wheel_regen_efficiency': a.regen, 'wheel_friction_coulomb_nm': 5e-4, 'nullspace_management': True,
        'cloud': 'uplinked GK2A cloud fraction, 7 min old at first window, expires after 10 min',
        'generation': 'NOT included: compute from sun_body (or q) + panel model',
        'epoch_utc': '2026-11-16T00:00:00Z (t_s = seconds after epoch)'}, 'passes': []}
    for k, pp in enumerate(L.find_passes(L.ORBIT_DIR)):
        ps = round(pp['start'])
        ctx = L.pass_ctx(pp['sat'], pp['start'])
        params = ctx['params']; sun = ctx['sun']
        p = {'wheel_inertia_kg_m2': a.wheel_inertia, 'wheel_speed_limit_rad_s': 0.4/a.wheel_inertia*1.0001}
        n = null_vector(Config.from_parameters({**params, **p}).A)
        p['initial_wheel_momentum_nms'] = (0.08*n).tolist()
        rep, tr, plan, cfg = L.run_one(ctx, table, clouds=WEATHER.get(k, {}), param_overrides=p, wheel_friction=WheelFriction())
        L.apply_report(table, rep, plan.t_end/86400.0)
        # 휠 전력 (시뮬레이션 dt 간격) → 1 s 평균
        dt = float(np.median(np.diff(tr['t'])))
        pw_wheel = np.array([float(np.sum(sum(components(cfg, tr['u'][i], tr['h'][i], a.regen)))) for i in range(len(tr['t']))])
        stares = [(o['stare_start_s'], o['stare_end_s'], o['facility_id']) for o in rep['observed']]
        t_from, t_to = int(np.floor(plan.fog_on_s)), int(np.ceil(plan.t_end))
        rows = []
        E = dict(base=0.0, fog=0.0, cooling=0.0, payload=0.0, wheel=0.0)
        peak = (0.0, None)
        for t in range(t_from, t_to):
            m = (tr['t'] >= t) & (tr['t'] < t+1)
            wheel = float(pw_wheel[m].mean()) if m.any() else 0.0
            if m.any():
                i = int(np.argmax(m)); mode = tr['mode'][i]; tgt = tr['target'][i]; q = tr['q'][i]
            else:
                mode = 'standby_fog_warmup' if t < plan.t_start else 'standby'; tgt = ''; q = None
            fog_on = plan.fog_on_s is not None and plan.fog_on_s <= t < plan.t_end
            cool = plan.cooling_on_s <= t < plan.t_end
            pay = any(s0 <= t+0.5 < s1 for s0, s1, _ in stares)
            comp = dict(base=pw.standby_w, fog=pw.fog_w if fog_on else 0.0, cooling=pw.cooling_w if cool else 0.0,
                        payload=pw.payload_w if pay else 0.0, wheel=wheel)
            tot = sum(comp.values())
            for k in E:
                E[k] += comp[k]/3600
            if tot > peak[0]:
                peak = (tot, t)
            sb = quat_rotate(quat_conjugate(q), sun(t)) if q is not None else None
            rows.append([t, mode if not pay else 'stare', tgt, *[f'{comp[k]:.3f}' for k in ('base', 'fog', 'cooling', 'payload', 'wheel')],
                         f'{tot:.3f}', *([f'{x:.6f}' for x in q] if q is not None else ['', '', '', '']),
                         *([f'{x:.6f}' for x in sb] if sb is not None else ['', '', ''])])
        fn = f"power_timeline_{pp['sat']}_{ps}.csv"
        with open(out/fn, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['t_s', 'mode', 'target', 'base_w', 'fog_w', 'cooling_w', 'payload_w', 'wheel_w', 'total_w', 'q_w', 'q_x', 'q_y', 'q_z', 'sun_body_x', 'sun_body_y', 'sun_body_z'])
            w.writerows(rows)
        span_h = (t_to-t_from)/3600
        wheel_peak = float(pw_wheel.max())
        item = {'pass': f"{pp['sat']}@{ps}", 'file': fn, 'span_s': [t_from, t_to], 'fog_on_s': plan.fog_on_s, 'cooling_on_s': plan.cooling_on_s,
                'sim_start_s': plan.t_start, 'pass_end_s': plan.t_end,
                'observed': [SHORT[o['facility_id']] for o in rep['observed']],
                'not_observed_reasons': {r: [SHORT[s['facility_id']] for s in rep['not_observed'] if s['reason'] == r]
                                         for r in sorted({s['reason'] for s in rep['not_observed']})},
                'energy_wh': {k: round(v, 3) for k, v in E.items()}, 'energy_total_wh': round(sum(E.values()), 3),
                'energy_above_standby_wh': round(sum(E.values())-pw.standby_w*span_h, 3),
                'mean_w': round(sum(E.values())/span_h, 2), 'peak_total_w': round(peak[0], 2), 'peak_at_s': peak[1],
                'wheel_peak_instant_w': round(wheel_peak, 2), 'wheel_energy_wh': round(float(pw_wheel.sum()*dt/3600), 4)}
        summ['passes'].append(item)
        print(item, flush=True)
    (out/'summary.json').write_text(json.dumps(summ, indent=1, ensure_ascii=False), encoding='utf-8')
    plot(out, summ)
    print('wrote', out)


def plot(out, summ):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    for f in ('Noto Sans CJK JP', 'NanumGothic', 'Malgun Gothic'):
        if any(f == x.name for x in font_manager.fontManager.ttflist):
            plt.rcParams['font.family'] = f; break
    cols = [('base_w', '대기 18 W', '#a3a29e'), ('fog_w', 'FOG 7 W', '#6c8ebf'), ('cooling_w', '냉각 12 W', '#2a78d6'),
            ('payload_w', '탑재체 20 W', '#eb6834'), ('wheel_w', '휠', '#1baf7a')]
    fig, axs = plt.subplots(len(summ['passes']), 1, figsize=(11, 2.3*len(summ['passes'])), sharex=False)
    for ax, ps in zip(axs, summ['passes']):
        d = np.genfromtxt(out/ps['file'], delimiter=',', names=True, dtype=None, encoding='utf-8')
        t = d['t_s']-ps['span_s'][0]
        ax.stackplot(t, *[d[c] for c, _, _ in cols], colors=[c for _, _, c in cols], labels=[l for _, l, _ in cols], lw=0)
        ax.set_xlim(0, t[-1]); ax.set_ylim(0, 70); ax.set_ylabel('W')
        ax.set_title(f"{ps['pass']}: 찍음 {', '.join(ps['observed'])} | 합계 {ps['energy_total_wh']} Wh, 대기 대비 +{ps['energy_above_standby_wh']} Wh, 최대 {ps['peak_total_w']} W",
                     loc='left', fontsize=9)
        ax.spines[['top', 'right']].set_visible(False)
    axs[0].legend(ncol=5, fontsize=8, frameon=False, loc='upper left')
    axs[-1].set_xlabel('FOG 켠 뒤 시간 [s] (첫 관측창 = 720 s)')
    fig.tight_layout(); fig.savefig(out/'power_timeline.png', dpi=130); plt.close(fig)


if __name__ == '__main__':
    main()
