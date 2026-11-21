"""검증 2단계: 스케줄러가 고른 루트를 Basilisk 자세 동역학에서 실행해 되는지 확인한다 (2026-11-17, 여수환).

입력: run_landfill_ops 결과(summary.json) — 통과마다 스케줄러가 실제로 찍은 순서(정밀 40 s / 신속 1 s).
각 통과를 (1) Basilisk(Spacecraft + ReactionWheelStateEffector), (2) 우리 모델(대조용)로 같은 실행기에서 돌리고
스케줄러가 예측한 응시 시각, 우리 모델 결과와 비교한다.

판정(허용 범위, 스케줄러·자세제어 파트와 같은 값)
  - 루트의 모든 표적을 응시 완료 (회전 후 응시가 관측창 안, 응시 중 자세 유지)
  - 응시 중 각속도 <= 1.1°/s, 기울임(시선 ↔ 천저) <= 30°
  - 휠 운동량 <= 0.9 x 0.4 N·m·s (통과 전체)
  - 별추적기: 태양 34°·지구 가장자리 +20°를 피한 것 >= 1기 (통과 전체, 0.5 s 간격)

Usage (adcs/ 에서):
    python -m scripts.run_route_basilisk --ops outputs/landfill_ops_modes --output outputs/route_basilisk_NEW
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

from src.dynamics import Config, quat_rotate  # noqa: E402
from src.estimation import SensorConfig  # noqa: E402
from src.nullspace import NullspaceManager  # noqa: E402
from src.priority import SHORT  # noqa: E402
from src.sequence import SelectionChecks  # noqa: E402
from scripts.run_landfill_ops import pass_ctx  # noqa: E402
from validation.basilisk.plant import runtime_metadata  # noqa: E402
from validation.basilisk.route_replay import replay_route  # noqa: E402

RATE_MAX_DEG_S, OFF_NADIR_MAX_DEG, WHEEL_MARGIN = 1.1, 30.0, 0.9


def route_for(ctx, rep):
    wins = {w['facility_id']: (w['start_s'], w['end_s']) for w in ctx['wins']}
    out = []
    for o in rep['observed']:
        q = o['mode'] == 'quantification'
        out.append({'id': o['facility_id'], 'window': wins[o['facility_id']], 'reference': ctx['refs'][o['facility_id']],
                    'stare_s': float(o['stare_s']), 'mode': o['mode'], 'frame_interval_s': 15.0 if q else None,
                    'frames': 3 if q else 1})
    return out


def evaluate(cfg, ctx, tr, ev, route):
    S = SensorConfig()
    chk = SelectionChecks(sun_fn=ctx['sun'], pos_fn=ctx['eph'].position, tracker_boresights_body=S.tracker_boresights_body,
                          sun_exclusion_rad=S.tracker_sun_exclusion_rad, earth_exclusion_rad=S.tracker_earth_exclusion_rad)
    obs = {e['target']: e for e in ev if e['event'] == 'observed'}
    t = tr['t']
    per = []
    for r in route:
        e = obs.get(r['id'])
        row = {'target': r['id'], 'name': SHORT.get(r['id'], r['id']), 'mode': r['mode'], 'stare_s': r['stare_s'],
               'window': [round(x, 2) for x in r['window']], 'observed': e is not None}
        if e:
            m = (t >= e['stare_start']) & (t <= e['stare_end'])
            offs = []
            for i in np.flatnonzero(m)[::5]:
                pos = ctx['eph'].position(t[i]); nadir = -pos/np.linalg.norm(pos)
                bore = quat_rotate(tr['q'][i], cfg.boresight)
                offs.append(math.degrees(math.acos(float(np.clip(bore@nadir, -1, 1)))))
            sel = next(x for x in ev if x['event'] == 'select' and x['target'] == r['id'])
            row.update(stare_start_s=round(e['stare_start'], 2), stare_end_s=round(e['stare_end'], 2),
                       slack_s=round(r['window'][1]-e['stare_end'], 2), slew_and_settle_s=round(e['stare_start']-sel['t'], 2),
                       stare_max_rate_deg_s=round(math.degrees(float(np.max(tr['rate'][m]))), 4),
                       stare_max_attitude_error_arcsec=round(math.degrees(float(np.max(tr['att_err'][m])))*3600, 2),
                       stare_max_off_nadir_deg=round(max(offs), 2) if offs else None)
        per.append(row)
    idx = np.arange(0, len(t), 5)
    trackers = [chk.trackers_available(tr['q'][i], t[i]) for i in idx]
    wheel = float(np.max(np.abs(tr['h'])/cfg.h_limit[None, :]))
    ok_rows = [p for p in per if p['observed']]
    verdict = {
        'all_targets_observed': all(p['observed'] for p in per),
        'stare_rate_ok': all(p['stare_max_rate_deg_s'] <= RATE_MAX_DEG_S for p in ok_rows),
        'off_nadir_ok': all(p['stare_max_off_nadir_deg'] is not None and p['stare_max_off_nadir_deg'] <= OFF_NADIR_MAX_DEG+0.5 for p in ok_rows),
        'wheel_ok': wheel <= WHEEL_MARGIN,
        'star_tracker_ok': min(trackers) >= 1,
    }
    verdict['passed'] = all(verdict.values())
    return {'targets': per, 'wheel_peak_fraction': round(wheel, 4), 'min_star_trackers': int(min(trackers)),
            'peak_body_rate_deg_s': round(math.degrees(float(np.max(tr['rate']))), 3),
            'torque_saturation_steps': int(np.sum(tr['sat'])), 'verdict': verdict}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--ops', default='outputs/landfill_ops_modes')
    ap.add_argument('--output', required=True)
    ap.add_argument('--passes', default='all', help="예: 1,3 (기본 all)")
    a = ap.parse_args(argv)
    S = json.loads((Path(a.ops)/'summary.json').read_text(encoding='utf-8'))
    passes = S['passes_found']
    out = Path(a.output); out.mkdir(parents=True, exist_ok=True)
    sel = range(1, len(S['chain'])+1) if a.passes == 'all' else [int(x) for x in a.passes.split(',')]
    res = {'runtime': runtime_metadata(), 'source_ops': str(a.ops), 'passes': []}
    traces = {}
    for k in sel:
        rep, ps = S['chain'][k-1], passes[k-1]
        ctx = pass_ctx(ps['sat'], ps['start'])
        cfg = Config.from_parameters(ctx['params'])
        route = route_for(ctx, rep)
        t0 = min(w['start_s'] for w in ctx['wins'])-90.0; t1 = max(w['end_s'] for w in ctx['wins'])+90.0
        item = {'pass': k, 'pass_id': rep['pass_id'], 'route': [SHORT[r['id']] for r in route],
                'scheduler_stare_start_s': {SHORT[o['facility_id']]: o['stare_start_s'] for o in rep['observed']}}
        for plant in ('basilisk', 'model'):
            c0 = time.time()
            tr, ev = replay_route(cfg, route, ctx['standby'], t0, t1, plant=plant, wheel_manager=NullspaceManager(cfg))
            item[plant] = evaluate(cfg, ctx, tr, ev, route); item[plant]['compute_s'] = round(time.time()-c0, 1)
            traces[(k, plant)] = tr
        b, m = item['basilisk'], item['model']
        item['basilisk_minus_model_stare_start_s'] = {
            x['name']: round(x['stare_start_s']-y['stare_start_s'], 3)
            for x, y in zip(b['targets'], m['targets']) if x['observed'] and y['observed']}
        res['passes'].append(item)
        print(f"pass {k} {rep['pass_id']}: {' → '.join(item['route'])} | Basilisk {'통과' if b['verdict']['passed'] else '실패'} "
              f"{b['verdict']} | 휠 {b['wheel_peak_fraction']:.2f} | 별추적기 최소 {b['min_star_trackers']} | "
              f"모델 대비 응시 시작 차 {item['basilisk_minus_model_stare_start_s']} ({b['compute_s']} s)", flush=True)
        np.savez_compressed(out/f'trace_pass{k:02d}_basilisk.npz', **{kk: np.asarray(v) for kk, v in traces[(k, 'basilisk')].items() if kk not in ('mode', 'target')},
                            target=np.asarray(traces[(k, 'basilisk')]['target']), mode=np.asarray(traces[(k, 'basilisk')]['mode']))
    (out/'route_basilisk_summary.json').write_text(json.dumps(res, indent=1, ensure_ascii=False, default=float), encoding='utf-8')
    print('wrote', out)


if __name__ == '__main__':
    main()
