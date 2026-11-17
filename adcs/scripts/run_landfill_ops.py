"""매립지 20곳 운용 시연 (2026-11-16, 점수식: 김경은, 스케줄러: 여수환)

궤도: 500 km, 경사 40°, 위성 3기, epoch 2026-11-16, 7일 (레포 orbit 모듈로 매립지 20곳 관측창 계산)
점수: S = Q x D x P x A [kg/h] (src/priority.py). 위성은 관측창마다 기울임으로 D를 다시 계산해서
      '이번 통과에서 잡아낼 기대 배출량 합'이 최대인 경로를 고른다 (src/onboard.py PassOptimizer).

1) 첫 다표적 통과에서 규칙별 시연 (평소 / 구름 / 수리 통보 / 배터리 / 휠 / FOG 고장 / 오래된 구름 정보)
2) 같은 통과에서 최적 계획기 vs 예전 방식(점수 높은 것부터 하나씩)
3) 7일 연속 운용: 통과 → 메탄 판정(가상 정답) → 지상 점수 갱신 → 다음 업링크

가상 정답(시연용): 부산 964, 광주 908, 수도권 547 kg/h가 계속 샘. 대구는 지상이 모르는 300 kg/h 누출.
나머지는 깨끗함. 관측 기울임의 탐지 한계(100 kg/h x 화소 크기/25 m)보다 크면 검출.

Usage (adcs/ 에서):
    python -m scripts.run_landfill_ops --output outputs/landfill_ops_NEW
"""
import argparse
import copy
import csv
import json
import math
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.dynamics import Config, quat_rotate  # noqa: E402
from src.estimation import SensorConfig  # noqa: E402
from src.nullspace import NullspaceManager  # noqa: E402
from src.onboard import (CloudPolicy, FogPolicy, PowerPolicy, cloud_book_from_uplink, pass_report, plan_pass,  # noqa: E402
                         run_onboard_pass)
from src.priority import SHORT, detect_limit_kg_h, landfill_table, make_landfill_uplink  # noqa: E402

SINGLE_STARE = False    # main(--stare-s)에서 켬
RECORD_TOP = 0          # main(--record-routes)에서 켬: 발표용 후보 루트 기록 (실제 운영에서는 쓰지 않음, docs/ROUTE_RECORDS.md)
from scripts.run_selection_checks import setup  # noqa: E402

ORBIT_DIR = '../outputs/landfill20_orbit_500km_20261116_7d'
REQUEST = 'examples/landfill20/orbit_request.json'
TRUTH = {'lf-busan-saenggok': 964.0, 'lf-gwangju': 908.0, 'lf-sudokwon': 547.0, 'lf-daegu-bangcheon': 300.0}


def find_passes(orbit_dir, min_targets=3, gap_s=900.0):
    rows = list(csv.DictReader(open(Path(orbit_dir)/'observation_windows.csv', encoding='utf-8')))
    by = defaultdict(list)
    for r in rows:
        by[r['satellite_id']].append(r)
    out = []
    for sat, rs in by.items():
        rs.sort(key=lambda r: float(r['start_s']))
        cur = None
        for r in rs:
            a, b = float(r['start_s']), float(r['end_s'])
            if cur and a-cur['end'] < gap_s:
                cur['n'] += 1; cur['end'] = max(cur['end'], b)
            else:
                cur = {'sat': sat, 'start': a, 'end': b, 'n': 1}; out.append(cur)
    return sorted([p for p in out if p['n'] >= min_targets], key=lambda p: p['start'])


def pass_ctx(sat, pass_start):
    a = argparse.Namespace(orbit_dir=ORBIT_DIR, request=REQUEST, adcs_request='../outputs/design_500km_proposal/requests/adcs.json',
                           satellite=sat, pass_start=pass_start, lead_s=90.0, priority=[])
    mission, params, eph, targets, standby, t0, t1, sun = setup(a)
    refs = {t['id']: t['reference'] for t in targets}
    wins = [{'facility_id': t['id'], 'start_s': t['window'][0], 'end_s': t['window'][1]} for t in targets]
    return {'params': params, 'eph': eph, 'wins': wins, 'refs': refs, 'standby': standby, 'sun': sun, 'sat': sat}


def run_one(ctx, table, *, clouds=None, cloud_age_s=420.0, soc=0.85, decision_lead_s=None, fog=None, stored_H=None,
            optimize=True, param_overrides=None, wheel_friction=None):
    power, cloud = PowerPolicy(), CloudPolicy()
    fog = fog or FogPolicy()
    wins = ctx['wins']; first = min(w['start_s'] for w in wins)
    now = first-(fog.lead_s if decision_lead_s is None else decision_lead_s)
    clouds = clouds or {}
    up = make_landfill_uplink(table, now/86400.0, clouds=clouds, cloud_obs_s=first-cloud_age_s)
    if SINGLE_STARE:    # --stare-s 비교: 표적별 모드를 지우고 모든 표적을 같은 응시 시간으로
        up = [{k: v for k, v in u.items() if k not in ('mode', 'stare_s', 'frame_interval_s')} for u in up]
    plan = plan_pass(up, wins, ctx['refs'], now_s=now, soc_now=soc, power=power, fog=fog)
    p = dict(ctx['params']); p.update(param_overrides or {})
    if stored_H:
        p['initial_wheel_momentum_nms'] = (np.linalg.pinv(Config.from_parameters(ctx['params']).A)@np.array([stored_H, 0, 0])).tolist()
    cfg = Config.from_parameters(p)
    S = SensorConfig()
    base = dict(wheel_margin=0.9, sun_fn=ctx['sun'], pos_fn=ctx['eph'].position, tracker_boresights_body=S.tracker_boresights_body,
                sun_exclusion_rad=S.tracker_sun_exclusion_rad, earth_exclusion_rad=S.tracker_earth_exclusion_rad, min_trackers=1)
    t0c = time.time()
    tr, ev, _ = run_onboard_pass(cfg, plan, ctx['standby'], power=power, cloud=cloud, cloud_fn=cloud_book_from_uplink(up).cloud_fn,
                                 base_checks=base, max_slew_rate_deg_s=2.0, wheel_manager=NullspaceManager(cfg), optimize=optimize,
                                 wheel_friction=wheel_friction, record_top=RECORD_TOP)
    rep = pass_report(plan, ev, pass_id=f"{ctx['sat']}@{first:.0f}")
    if RECORD_TOP and tr is not None:
        rep['route_records'] = tr.get('route_records', [])
    rep['compute_s'] = round(time.time()-t0c, 1)
    upd = {u['facility_id']: u for u in up}
    total = 0.0
    for o in rep['observed']:                       # 실제 기울임과 그 관측창의 가치, 메탄 판정(가상 정답)
        tm = 0.5*(o['stare_start_s']+o['stare_end_s'])
        i = int(np.argmin(np.abs(tr['t']-tm)))
        r = ctx['eph'].position(tr['t'][i]); nadir = -r/np.linalg.norm(r)
        off = math.acos(float(np.clip(tr['boresight'][i]@nadir, -1, 1)))
        u = upd[o['facility_id']]
        lim = detect_limit_kg_h(off)
        o['off_nadir_deg'] = round(math.degrees(off), 1); o['detect_limit_kg_h'] = round(lim, 1)
        o['value_kg_h'] = round(u['q_kg_h']*min(1, u['q_kg_h']/lim)*u['p_leak']*u['a_gap'], 1)
        true_q = TRUTH.get(o['facility_id'], 0.0)
        o['true_cloud_fraction'] = clouds.get(o['facility_id'], 0.0)
        cloudy = o['true_cloud_fraction'] > cloud.max_cloud_fraction
        o['methane_result_kg_h'] = None if (cloudy or true_q < lim) else true_q
        o['wasted_cloudy'] = cloudy
        total += o['value_kg_h']
    rep['expected_kg_h_sum'] = round(total, 1)
    rep['uplink'] = up
    rep['inputs'] = {'soc': soc, 'clouds': clouds, 'cloud_age_s': cloud_age_s, 'stored_H': stored_H, 'fog_failed': fog.failed}
    if tr is not None:
        rep['peak_wheel_fraction'] = float(np.max(np.abs(tr['h'])/cfg.h_limit[None, :]))
        rep['events'] = [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in e.items() if k not in ('frame_times', 'planned_sequence')}
                         for e in ev]
    return rep, tr, plan, cfg


def apply_report(table, rep, day):
    for o in rep['observed']:
        if o.get('wasted_cloudy'):
            table[o['facility_id']].log.append((day, 'cloudy image'))
            continue
        table[o['facility_id']].record_observation(day, o['methane_result_kg_h'])
    for s in rep['not_observed']:
        table[s['facility_id']].log.append((day, s['reason']))


def line(rep):
    obs = ' → '.join(f"{SHORT[o['facility_id']]}({o['value_kg_h']:.0f}{'' if o['methane_result_kg_h'] is None else ', 검출 '+str(int(o['methane_result_kg_h']))}"
                     f"{', 구름 영상!' if o.get('wasted_cloudy') else ''}{', 정밀도↓' if o['degraded_pointing'] else ''})" for o in rep['observed'])
    no = defaultdict(list)
    for s in rep['not_observed']:
        no[s['reason']].append(SHORT[s['facility_id']])
    nos = '; '.join(f"{k}: {','.join(v)}" for k, v in no.items())
    return f"기대 {rep['expected_kg_h_sum']} kg/h | 찍음 [{obs or '없음'}] | 못 찍음 [{nos or '없음'}]"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--stare-s', type=float, default=None,
                    help='비교용: 모든 표적을 이 응시 시간 하나로 (기본: 표적별 정밀 40 s / 신속 관측 1 s(사진 1장), 2026-11-16 오후 팀 결정)')
    ap.add_argument('--record-routes', type=int, default=0,
                    help='발표용: 계획마다 후보 루트 상위 N개와 탈락 이유를 route_records/에 저장 (기본 0 = 끔, 실제 운영에서는 쓰지 않음)')
    a = ap.parse_args(argv)
    global SINGLE_STARE, RECORD_TOP
    SINGLE_STARE = bool(a.stare_s)
    RECORD_TOP = int(a.record_routes)
    if a.stare_s:
        import src.onboard as O
        O.STARE_S = float(a.stare_s)
    out = Path(a.output); out.mkdir(parents=True, exist_ok=False)
    started = time.time()
    passes = find_passes(ORBIT_DIR)
    import src.onboard as O
    res = {'description': '매립지 20곳, 점수 S=QxDxPxA (김경은), 위성 탑재 최적 경로 계획',
           'stare_policy': (f'single {O.STARE_S:g} s' if SINGLE_STARE else
                            'per target: quantification 40 s (0/15/30 s) for active leaks and pending repairs, '
                            'inspection 1 s (one photo, methane concentration only) otherwise, quantification first'),
           'stare_s': O.STARE_S,
           'frame_interval_s': O.FRAME_INTERVAL_S, 'passes_found': passes,
           'truth_for_demo': TRUTH, 'rule_demos': {}, 'compare_same_pass': {}, 'chain': []}
    first = passes[0]
    ctx = pass_ctx(first['sat'], first['start'])
    # ---- 1) 규칙별 시연
    demos = [('A_nominal', {}, None),
             ('B_cloud', {'clouds': {'lf-busan-saenggok': 0.8, 'lf-sudokwon': 0.7}}, None),
             ('C_repair_notice', {}, 'lf-sudokwon'),
             ('D_low_battery', {'soc': 0.47}, None),
             ('E_wheels_loaded', {'stored_H': 0.55}, None),
             ('F_fog_failed', {'fog': FogPolicy(failed=True)}, None),
             ('G_cloud_data_stale', {'clouds': {'lf-busan-saenggok': 0.8, 'lf-sudokwon': 0.7}, 'cloud_age_s': 1200.0}, None)]
    for name, kw, repair in demos:
        t = landfill_table()
        if repair:
            t[repair].notify_repair()
        rep, tr, plan, _ = run_one(ctx, t, **kw)
        res['rule_demos'][name] = rep
        print(name, line(rep), f"({rep['compute_s']} s)", flush=True)
    # ---- 2) 같은 통과: 최적 vs 예전 방식
    for opt in (True, False):
        rep, _, _, _ = run_one(ctx, landfill_table(), optimize=opt)
        res['compare_same_pass']['optimal' if opt else 'greedy'] = {
            'expected_kg_h_sum': rep['expected_kg_h_sum'], 'observed': [(SHORT[o['facility_id']], o['value_kg_h'], o['off_nadir_deg']) for o in rep['observed']]}
        print('optimal' if opt else 'greedy ', line(rep), flush=True)
    # ---- 3) 7일 연속 운용 (흐린 날 몇 번 섞음)
    weather = {0: {}, 1: {'lf-gwangju': 0.9, 'lf-mokpo': 0.8, 'lf-yeonggwang': 0.8}, 2: {}, 3: {'lf-busan-saenggok': 0.7, 'lf-changwon': 0.7},
               4: {}, 5: {}}
    table = landfill_table()
    scores_by_day = []
    for k, ps in enumerate(passes):
        c = pass_ctx(ps['sat'], ps['start'])
        day0 = ps['start']/86400.0
        scores_by_day.append({'pass': k+1, 'day': round(day0, 2), 'scores': {SHORT[f]: round(e.score(day0), 1) for f, e in table.items()}})
        rep, tr, plan, _ = run_one(c, table, clouds=weather.get(k, {}))
        apply_report(table, rep, plan.t_end/86400.0)
        rep['ground_after'] = {SHORT[f]: {'q': round(e.q_hat(plan.t_end/86400), 1), 'p': round(e.p_leak(plan.t_end/86400), 3),
                                          'a': round(e.a_gap(plan.t_end/86400), 3)} for f, e in table.items()}
        res['chain'].append(rep)
        print(f"pass {k+1} {ps['sat']}@{ps['start']:.0f} (KST {((ps['start']/3600+9) % 24):.1f}h, 보이는 곳 {ps['n']})", line(rep), flush=True)
    res['scores_by_pass'] = scores_by_day
    seen = defaultdict(int)
    for rep in res['chain']:
        for o in rep['observed']:
            seen[SHORT[o['facility_id']]] += 1
    res['times_observed_7d'] = dict(sorted(seen.items(), key=lambda x: -x[1]))
    res['never_observed_7d'] = [SHORT[f] for f in SHORT if SHORT[f] not in seen]
    print('7일 관측 횟수', res['times_observed_7d'], '못 본 곳', res['never_observed_7d'])
    res['elapsed_s'] = round(time.time()-started, 1)
    if RECORD_TOP:   # 발표용 후보 루트 기록: summary.json에는 넣지 않고 통과마다 따로 저장
        from src.route_records import write_records
        for name, r in [(f'rule_{k}', v) for k, v in res['rule_demos'].items()]+[(f'pass{k+1:02d}', v) for k, v in enumerate(res['chain'])]:
            recs = r.pop('route_records', None)
            if recs:
                write_records(recs, out/'route_records'/name, names=SHORT)
        print('route records ->', out/'route_records')
    (out/'summary.json').write_text(json.dumps(res, indent=1, ensure_ascii=False, default=float), encoding='utf-8')
    plot(out, res)
    print('wrote', out, res['elapsed_s'], 's')


def plot(out, res):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    for f in ('Noto Sans CJK JP', 'NanumGothic', 'Malgun Gothic'):
        if any(f == x.name for x in font_manager.fontManager.ttflist):
            plt.rcParams['font.family'] = f; break
    names = list(SHORT.values())
    S = np.array([[d['scores'][n] for n in names] for d in res['scores_by_pass']])
    obs = np.zeros_like(S, dtype=bool); det = np.zeros_like(S, dtype=bool)
    for k, rep in enumerate(res['chain']):
        for o in rep['observed']:
            j = names.index(SHORT[o['facility_id']]); obs[k, j] = True; det[k, j] = o['methane_result_kg_h'] is not None
    fig, ax = plt.subplots(figsize=(12, 4.8))
    im = ax.imshow(S.T, aspect='auto', cmap='Greys', vmin=0, vmax=max(1, S.max()))
    for k in range(S.shape[0]):
        for j in range(S.shape[1]):
            ax.text(k, j, f'{S[k, j]:.0f}', ha='center', va='center', fontsize=7,
                    color='white' if S[k, j] > 0.55*S.max() else '#333')
            if obs[k, j]:
                ax.add_patch(plt.Rectangle((k-.48, j-.48), .96, .96, fill=False, ec='#d03b3b' if det[k, j] else '#2a78d6', lw=2))
    ax.set_yticks(range(len(names)), names, fontsize=8)
    ax.set_xticks(range(S.shape[0]), [f"통과 {d['pass']}\n{d['day']:.1f}일" for d in res['scores_by_pass']], fontsize=8)
    ax.set_title('7일 운용: 통과 직전 업링크 점수 [kg/h] (테두리: 찍음 — 빨강 메탄 검출, 파랑 깨끗)', loc='left', fontsize=10)
    fig.colorbar(im, ax=ax, fraction=.02)
    fig.tight_layout(); fig.savefig(out/'landfill_7day_scores.png', dpi=140); plt.close(fig)


if __name__ == '__main__':
    main()
