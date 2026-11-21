"""최적 경로 계획기 vs 예전 방식(점수 높은 것부터 하나씩) 비교 (2026-11-16)

같은 통과 4개에 기본 우선순위를 무작위(1,1,1,2,3,5 중)로 12번 바꿔 두 방식을 돌린다.
Usage (adcs/ 에서): python -m scripts.compare_planners --output outputs/planner_compare_NEW
"""
import argparse
import json
import random
from pathlib import Path

import numpy as np

from scripts import run_onboard_scheduler as R
from src.onboard import GroundEntry


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--output', required=True)
    ap.add_argument('--cases', type=int, default=12)
    ap.add_argument('--seed', type=int, default=7)
    a = ap.parse_args(argv)
    out = Path(a.output); out.mkdir(parents=True, exist_ok=False)
    args = argparse.Namespace(orbit_dir='../outputs/continuous_pass_orbit_500km_20261115', request='examples/continuous_pass/orbit_request.json',
                              adcs_request='../outputs/design_500km_proposal/requests/adcs.json', satellite='sat-A', lead_s=90.0,
                              max_slew_rate=2.0, wheel_margin=0.9, nullspace=True, priority=[], pass_start=0)
    passes = [6718, 18667, 91646, 103596]
    ctxs = {ps: R.pass_setup(args, ps) for ps in passes}
    rng = random.Random(a.seed); rows = []
    for k in range(a.cases):
        ps = passes[k % 4]
        pr = {f: rng.choice([1, 1, 1, 2, 3, 5]) for f in R.SHORT}
        r = {'pass_s': ps, 'base_priority': {R.SHORT[f]: v for f, v in pr.items()}}
        for opt, name in ((False, 'greedy'), (True, 'optimal')):
            t = {f: GroundEntry(f, base_priority=pr[f]) for f in R.SHORT}
            rep, _, _ = R.one(args, ctxs[ps], table=t, pass_id='cmp', optimize=opt)
            r[name] = {'score_sum': rep['score_sum'], 'observed': len(rep['observed']), 'min_slack_s': rep['min_slack_s'],
                       'total_slew_deg': rep['total_slew_deg'], 'order': [R.SHORT[o['facility_id']] for o in rep['observed']]}
        rows.append(r); print(k, ps, r['greedy'], r['optimal'], flush=True)
    g = np.array([x['greedy']['score_sum'] for x in rows]); o = np.array([x['optimal']['score_sum'] for x in rows])
    summ = {'cases': len(rows), 'optimal_better': int((o > g+1e-9).sum()), 'equal': int((abs(o-g) <= 1e-9).sum()),
            'optimal_worse': int((o < g-1e-9).sum()),
            'score_sum_total': {'greedy': float(g.sum()), 'optimal': float(o.sum())},
            'targets_per_pass_mean': {k: float(np.mean([x[k]['observed'] for x in rows])) for k in ('greedy', 'optimal')},
            'min_slack_mean_s': {k: float(np.mean([x[k]['min_slack_s'] for x in rows])) for k in ('greedy', 'optimal')},
            'total_slew_mean_deg': {k: float(np.mean([x[k]['total_slew_deg'] for x in rows])) for k in ('greedy', 'optimal')}}
    (out/'summary.json').write_text(json.dumps({'summary': summ, 'cases': rows}, indent=1, ensure_ascii=False), encoding='utf-8')
    print(summ)


if __name__ == '__main__':
    main()
