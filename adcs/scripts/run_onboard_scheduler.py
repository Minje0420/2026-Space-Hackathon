"""위성 탑재 스케줄러 시연 (2026-11-16, 전력·스케줄링: 여수환)

1) 한 통과(sat-A, 18667 s, 표적 5곳)에서 판단 규칙을 하나씩 걸어 본다
   A 평소 / B 구름 / C FOG 늦게 켬 / D 배터리 낮음 / E 휠 운동량 쌓임 / F FOG 고장
2) 이틀 동안 다표적 통과 4번을 이어서 돌린다: 통과 후 보고 → 지상 점수 갱신 → 다음 업링크

Usage (adcs/ 에서):
    python -m scripts.run_onboard_scheduler --output outputs/onboard_scheduler_NEW
"""
import argparse
import copy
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
from src.nullspace import NullspaceManager  # noqa: E402
from src.onboard import (CloudPolicy, cloud_book_from_uplink, FogPolicy, GroundEntry, PowerPolicy, make_uplink,  # noqa: E402
                         pass_report, plan_pass, run_onboard_pass, update_ground_table)
from scripts.run_selection_checks import setup  # noqa: E402

SHORT = {'syn-incheon-landfill': '인천', 'syn-pyeongtaek-lng': '평택', 'syn-samcheok-lng': '삼척',
         'syn-tongyeong-lng': '통영', 'syn-jeju-lng': '제주', 'syn-daegu-landfill': '대구'}


def ground_table():
    """지상 초기 표: 평택 누출 경보(3), 인천 수리 확인(2), 나머지 평소(1). 촬영은 모두 점검 10 s."""
    t = {f: GroundEntry(f) for f in SHORT}
    t['syn-pyeongtaek-lng'].base_priority = 3.0
    t['syn-incheon-landfill'].base_priority = 2.0
    return t


def pass_setup(args, pass_start):
    a = copy.copy(args); a.pass_start = pass_start
    mission, params, eph, targets, standby, t0, t1, sun = setup(a)
    refs = {t['id']: t['reference'] for t in targets}
    wins = [{'facility_id': t['id'], 'start_s': t['window'][0], 'end_s': t['window'][1]} for t in targets]
    return params, eph, wins, refs, standby, sun


def base_checks(eph, sun, margin):
    S = SensorConfig()
    return dict(wheel_margin=margin, sun_fn=sun, pos_fn=eph.position, tracker_boresights_body=S.tracker_boresights_body,
                sun_exclusion_rad=S.tracker_sun_exclusion_rad, earth_exclusion_rad=S.tracker_earth_exclusion_rad, min_trackers=1)


def one(args, ctx, *, table, clouds=None, soc=0.85, decision_lead_s=None, fog=None, stored_H=None, pass_id='', optimize=True,
        cloud_age_s=420.0, param_overrides=None, wheel_friction=None, return_cfg=False):
    """clouds: 실제 운량(이번 시연에서는 천리안 2A가 그대로 맞게 본다고 가정).
    cloud_age_s: 첫 관측창 시각에 천리안 영상이 몇 초 지난 자료인가 (기본 7분 = 통과 3분 전 업링크 + 자료 4분)."""
    params, eph, wins, refs, standby, sun = ctx
    power, cloud = PowerPolicy(), CloudPolicy()
    fog = fog or FogPolicy()
    first = min(w['start_s'] for w in wins)
    now = first-(fog.lead_s if decision_lead_s is None else decision_lead_s)
    clouds = clouds or {}
    up = make_uplink(table, now, clouds=clouds, cloud_obs_s=first-cloud_age_s)
    plan = plan_pass(up, wins, refs, now_s=now, soc_now=soc, power=power, fog=fog)
    p = dict(params)
    p.update(param_overrides or {})
    if stored_H:
        cfg0 = Config.from_parameters(params)
        p['initial_wheel_momentum_nms'] = (np.linalg.pinv(cfg0.A)@np.array([stored_H, 0.0, 0.0])).tolist()
    cfg = Config.from_parameters(p)
    book = cloud_book_from_uplink(up)              # 위성의 구름 장부: 업링크 천리안 운량, 10분 지나면 모름
    cloud_fn = book.cloud_fn
    mgr = NullspaceManager(cfg) if args.nullspace else None
    tr, ev, _ = run_onboard_pass(cfg, plan, standby, power=power, cloud=cloud, cloud_fn=cloud_fn,
                                 base_checks=base_checks(eph, sun, args.wheel_margin), max_slew_rate_deg_s=args.max_slew_rate,
                                 wheel_manager=mgr, optimize=optimize, wheel_friction=wheel_friction)
    rep = pass_report(plan, ev, pass_id=pass_id)
    rep['uplink'] = up
    for o in rep['observed']:                      # 실제로 구름 낀 곳을 찍었나 (도착 후 확인이 없으면 생길 수 있음)
        o['true_cloud_fraction'] = clouds.get(o['facility_id'], 0.0)
        o['wasted_cloudy'] = o['true_cloud_fraction'] > cloud.max_cloud_fraction
    rep['inputs'] = {'soc_at_decision': soc, 'decision_s': now, 'clouds': clouds, 'cloud_age_at_first_window_s': cloud_age_s,
                     'stored_wheel_H_nms': stored_H,
                     'fog_failed': fog.failed, 'fog_lead_s': first-plan.fog_on_s if plan.fog_on_s is not None else None}
    if tr is not None:
        rep['peak_wheel_fraction'] = float(np.max(np.abs(tr['h'])/cfg.h_limit[None, :]))
        rep['planner_stats'] = tr.get('planner_stats')
        sc = {u['facility_id']: u['score'] for u in up}
        rep['score_sum'] = round(sum(sc[o['facility_id']] for o in rep['observed']), 4)
        win = {t['id']: t['window'] for t in plan.targets}
        rep['min_slack_s'] = round(min((win[o['facility_id']][1]-o['stare_end_s'] for o in rep['observed']), default=float('nan')), 2)
        rep['total_slew_deg'] = round(sum(e['slew_angle_deg'] for e in ev if e['event'] == 'select'), 1)
        rep['events'] = [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in e.items() if k != 'frame_times'} for e in ev]
    if return_cfg:
        return rep, tr, plan, cfg
    return rep, tr, plan


def line(rep):
    obs = ' → '.join(SHORT[o['facility_id']]+('(정밀도↓)' if o['degraded_pointing'] else '')+('(구름 영상!)' if o.get('wasted_cloudy') else '')
                     for o in rep['observed'])
    no = ', '.join(f"{SHORT[s['facility_id']]}:{s['reason']}" for s in rep['not_observed'])
    return f"찍음 [{obs or '없음'}]  못 찍음 [{no or '없음'}]"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--orbit-dir', default='../outputs/continuous_pass_orbit_500km_20261115')
    ap.add_argument('--request', default='examples/continuous_pass/orbit_request.json')
    ap.add_argument('--adcs-request', default='../outputs/design_500km_proposal/requests/adcs.json')
    ap.add_argument('--satellite', default='sat-A')
    ap.add_argument('--lead-s', type=float, default=90.0)
    ap.add_argument('--max-slew-rate', type=float, default=2.5)   # 2026-11-17 팀 결정: 전체 각속도 2.5°/s
    ap.add_argument('--wheel-margin', type=float, default=0.9)
    ap.add_argument('--nullspace', action='store_true', default=True)
    ap.add_argument('--no-nullspace', dest='nullspace', action='store_false')
    ap.add_argument('--priority', nargs='*', default=[])
    ap.add_argument('--pass-start', type=float, default=18667)
    args = ap.parse_args(argv)
    out = Path(args.output); out.mkdir(parents=True, exist_ok=False)
    started = time.time()
    res = {'description': 'Onboard scheduler: ground uplinks list+score, satellite decides (wheel, tracker, cloud, FOG, battery)',
           'policies': {'power': PowerPolicy().__dict__, 'fog': FogPolicy().__dict__, 'cloud': CloudPolicy().__dict__},
           'rule_demos': {}, 'chain': []}
    traces = {}
    # ---- 1) 규칙별 시연
    ctx = pass_setup(args, args.pass_start)
    demos = [('A_nominal', {}),
             ('B_cloud', {'clouds': {'syn-incheon-landfill': 0.8, 'syn-daegu-landfill': 0.7}}),
             ('C_fog_late', {'decision_lead_s': 180.0}),
             ('D_low_battery', {'soc': 0.47}),
             ('E_wheels_loaded', {'stored_H': 0.55}),
             ('F_fog_failed', {'fog': FogPolicy(failed=True)}),
             ('G_cloud_data_stale', {'clouds': {'syn-incheon-landfill': 0.8, 'syn-daegu-landfill': 0.7}, 'cloud_age_s': 1200.0})]
    for name, kw in demos:
        rep, tr, plan = one(args, ctx, table=ground_table(), pass_id=f'{args.satellite}@{args.pass_start:.0f}', **kw)
        res['rule_demos'][name] = rep; traces[name] = (tr, plan)
        print(name, line(rep), flush=True)
    # ---- 2) 이틀, 다표적 통과 4번 이어서: 최적 계획기 vs 예전 방식(하나씩)
    chain = [(6718, {'syn-incheon-landfill': 0.8}), (18667, {'syn-pyeongtaek-lng': 0.9}),
             (91646, {}), (103596, {'syn-samcheok-lng': 0.6})]
    ctxs = {ps: pass_setup(args, ps) for ps, _ in chain}
    res['chain_greedy'] = []
    for opt, dest in ((True, res['chain']), (False, res['chain_greedy'])):
        table = ground_table()
        for ps, clouds in chain:
            rep, tr, plan = one(args, ctxs[ps], table=table, clouds=clouds, pass_id=f'{args.satellite}@{ps}', optimize=opt)
            update_ground_table(table, rep, plan.t_end)
            rep['ground_after'] = {f: {'consecutive_skips': e.consecutive_skips, 'last_skip_reason': e.last_skip_reason,
                                       'last_observed_s': e.last_observed_s} for f, e in table.items()}
            dest.append(rep)
            print('optimal' if opt else 'greedy ', f'pass {ps}', 'uplink', [(SHORT[u['facility_id']], u['score']) for u in rep['uplink']],
                  '|', line(rep), '| sum', rep['score_sum'], 'slack', rep['min_slack_s'], 'slew', rep['total_slew_deg'], flush=True)
    # 같은 통과·같은 점수에서 두 방식 비교 (규칙 시연 A, B)
    res['same_input_compare'] = {}
    for name, kw in demos[:2]:
        g, _, _ = one(args, ctx, table=ground_table(), pass_id='cmp', optimize=False, **kw)
        o = res['rule_demos'][name]
        res['same_input_compare'][name] = {k: {'order': [x['facility_id'] for x in r['observed']], 'score_sum': r['score_sum'],
                                               'min_slack_s': r['min_slack_s'], 'total_slew_deg': r['total_slew_deg']}
                                           for k, r in (('optimal', o), ('greedy', g))}
        print('compare', name, res['same_input_compare'][name], flush=True)
    res['limitations'] = [
        'run_pass 가정 그대로: 자세 완벽히 앎, 외란 토크 없음, 합성 표적, 한 위성',
        '구름은 표적별 운량을 통과 동안 일정하게 줌 (민제형 AI 출력 형식 확정 전 자리 표시)',
        '배터리는 판단 시점부터 발전 0 가정의 보수적 계산; 실제 SOC는 EPS 측정값으로 대체',
        'FOG 안정 시간 600 s는 가정 (제조사 확인 필요); 정량 80 s는 창이 82 s 이상일 때만 가능',
        '전력값은 전력_상황별_계산.md 가정값; power.verify 재실행을 대체하지 않음']
    res['elapsed_s'] = round(time.time()-started, 1)
    (out/'summary.json').write_text(json.dumps(res, indent=2, ensure_ascii=False, default=float), encoding='utf-8')
    plot(out, res, traces)
    print('wrote', out, res['elapsed_s'], 's')


def plot(out, res, traces):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    for f in ('NanumGothic', 'Noto Sans CJK KR', 'Noto Sans CJK JP', 'Noto Serif CJK KR', 'Malgun Gothic'):
        if any(f == x.name for x in font_manager.fontManager.ttflist):
            plt.rcParams['font.family'] = f; break
    plt.rcParams['axes.unicode_minus'] = False
    ink, ink2, surf = '#0b0b0b', '#52514e', '#fcfcfb'
    blue = '#2a78d6'
    names = list(res['rule_demos'])
    title = {'A_nominal': 'A 평소', 'B_cloud': 'B 구름(인천 0.8, 대구 0.7)', 'C_fog_late': 'C FOG 3분 전에야 켬 (연하게: 정밀도↓)',
             'D_low_battery': 'D SOC 0.47', 'E_wheels_loaded': 'E 휠에 0.55 N·m·s', 'F_fog_failed': 'F FOG 고장 (연하게: 정밀도↓)',
             'G_cloud_data_stale': 'G 구름 정보 20분 전 것 (빨강: 구름 영상)'}
    fig, ax = plt.subplots(figsize=(11, 5.2), facecolor=surf)
    ax.set_facecolor(surf); ax.spines[['top', 'right', 'left']].set_visible(False)
    t0 = min(p.t_start for _, p in traces.values())
    for i, n in enumerate(names):
        rep = res['rule_demos'][n]; y = len(names)-1-i
        _, plan = traces[n]
        for tg in plan.targets:
            a, b = tg['window']
            ax.plot([a-t0, b-t0], [y+.28, y+.28], color='#d6d5d1', lw=2, solid_capstyle='butt')
        for o in rep['observed']:
            ax.barh(y, o['stare_end_s']-o['stare_start_s'], left=o['stare_start_s']-t0, height=.4,
                    color='#d03b3b' if o.get('wasted_cloudy') else blue, alpha=.45 if o['degraded_pointing'] else 1)
            ax.text((o['stare_start_s']+o['stare_end_s'])/2-t0, y-.38, SHORT[o['facility_id']], ha='center', fontsize=8, color=ink2)
        for e in rep.get('events', []):
            if e['event'] == 'skip':
                ax.plot(e['t']-t0, y, marker='x', color='#eb6834', ms=7)
        if not rep['go']:
            ax.text(5, y, '통과 전 판단: 배터리 부족 → 이번 통과 쉼 (충전)', va='center', fontsize=9, color='#eb6834')
        ax.text(-8, y, title[n], ha='right', va='center', fontsize=9, color=ink)
    ax.set_yticks([]); ax.set_xlim(-5, max(p.t_end for _, p in traces.values())-t0+5)
    ax.set_xlabel('통과 시작 후 시간 [s]   (회색 선: 관측창, 파랑: 점검 응시 10 s, ×: 규칙으로 건너뜀)', color=ink2)
    ax.set_title('위성 탑재 스케줄러: 같은 통과(sat-A, 표적 5곳)에서 규칙별 결과', loc='left', fontsize=11, color=ink)
    fig.tight_layout(); fig.savefig(out/'onboard_rules.png', dpi=150, bbox_inches='tight'); plt.close(fig)
    # 이틀 연속 운용: 통과마다 업링크 점수(막대 위 숫자)와 결과
    ch = res['chain']; fac = list(SHORT)
    fig, ax = plt.subplots(figsize=(11, 4.6), facecolor=surf)
    ax.set_facecolor(surf); ax.spines[['top', 'right']].set_visible(False)
    for i, rep in enumerate(ch):
        sc = {u['facility_id']: u['score'] for u in rep['uplink']}
        obs = {o['facility_id'] for o in rep['observed']}
        no = {s['facility_id']: s['reason'] for s in rep['not_observed']}
        for j, f in enumerate(fac):
            x = i*(len(fac)+1.5)+j
            c = blue if f in obs else ('#eb6834' if f in no else '#d6d5d1')
            ax.bar(x, sc[f], .8, color=c)
            ax.text(x, sc[f]+.06, f'{sc[f]:.1f}', ha='center', fontsize=7, color=ink2)
            ax.text(x, -.25, SHORT[f], ha='center', fontsize=7, color=ink2)
            if f in no:
                ax.text(x, sc[f]/2, {'cloud': '구름', 'no time left in window': '시간', 'window cannot hold the stare after slew': '시간'}.get(no[f], no[f][:4]),
                        ha='center', va='center', fontsize=6.5, color='white', rotation=90)
        ax.text(i*(len(fac)+1.5)+2.5, max(sc.values())+.55, f"통과 {i+1} ({rep['pass_id'].split('@')[1]} s)", ha='center', fontsize=9, color=ink)
    ax.set_xticks([]); ax.set_ylim(-.5, 5.6); ax.set_ylabel('업링크 점수', color=ink2)
    ax.set_title('이틀 연속 운용: 못 찍은 표적(주황)은 다음 통과 점수가 오른다  (파랑 찍음, 회색 이번 통과에 안 보임)', loc='left', fontsize=10, color=ink)
    fig.tight_layout(); fig.savefig(out/'onboard_chain.png', dpi=150, bbox_inches='tight'); plt.close(fig)


if __name__ == '__main__':
    main()
