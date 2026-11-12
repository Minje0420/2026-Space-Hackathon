"""Compare identical synthetic snapshots and independently audit schedules.

No result files are added to run_model's contract. This analysis script writes
its own JSON/CSV report and self-contained SVG figure under outputs/analysis.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import csv
from datetime import datetime, timezone
import html
import json
from pathlib import Path
import statistics
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.runtime import load_inputs, write_json
from _interface.validation import file_hash, load_json, validate_artifact
from _interface.semantics import validate_relations
from src.audit import audit_schedule
from src.model import run_model

ALGORITHMS=('fixed_order','greedy','transition_aware','exact')


def run_case(request_path,algorithms,repeats):
    request=load_json(request_path)
    _,inputs,_=load_inputs(request,request_path)
    rows=[]
    for algorithm in algorithms:
        trial=deepcopy(request)
        trial['parameters']['algorithm']=algorithm
        elapsed=[]
        output=None
        for _ in range(repeats):
            start=time.perf_counter_ns()
            current=run_model(deepcopy(trial),deepcopy(inputs))
            elapsed.append((time.perf_counter_ns()-start)/1e6)
            if output is not None and current!=output:
                raise RuntimeError(f'Non-deterministic {algorithm} output for {request_path}')
            output=current
        if set(output)!={'observation_schedule','scheduling_decisions'}:
            raise RuntimeError('Model returned undeclared artifacts')
        for artifact,data in output.items():
            validate_artifact(data,artifact)
        validate_relations(trial,{**inputs,**output})
        audit=audit_schedule(trial,inputs,output['observation_schedule'])
        metrics=audit['metrics']
        rows.append(dict(algorithm=algorithm,
            weighted_reward=metrics['weighted_reward'],
            scheduled_observation_count=metrics['scheduled_observation_count'],
            synthetic_conditional_success_count=metrics['scheduled_observation_count'] if not audit['violations'] else None,
            physically_successful_observation_count=None,
            urgent_requested_facilities=metrics['urgent_requested_facilities'],
            urgent_satisfied_facilities=metrics['urgent_satisfied_facilities'],
            urgent_revisit_completion=metrics['urgent_revisit_completion'],
            constraint_violation_count=len(audit['violations']),
            latency_median_ms=round(statistics.median(elapsed),6),
            latency_max_ms=round(max(elapsed),6),repeats=repeats,
            resource_energy_wh=metrics['energy_by_satellite_wh'],
            resource_capacity_wh=metrics['resource_capacity_by_satellite_wh'],
            selected_window_ids=[row['window_id'] for row in output['observation_schedule']],
            audit_violations=audit['violations'],
            decisions=output['scheduling_decisions']['decisions']))
    oracle=next((row['weighted_reward'] for row in rows if row['algorithm']=='exact'),None)
    for row in rows:
        row['exact_reward']=oracle
        row['reward_gap_to_exact']=None if oracle is None else round(oracle-row['weighted_reward'],10)
    return rows


def plot_svg(rows,path):
    cases=list(dict.fromkeys(row['case'] for row in rows))
    colors=dict(fixed_order='#697687',greedy='#d89532',transition_aware='#287fbc',exact='#32976a')
    max_reward=max((row['weighted_reward'] for row in rows),default=1) or 1
    height=130+len(cases)*112
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="{height}" viewBox="0 0 1100 {height}">',
       '<rect width="100%" height="100%" fill="white"/>',
       '<style>text{font-family:Arial,sans-serif;fill:#202b35} .small{font-size:12px}</style>',
       '<text x="24" y="30" font-size="22">Synthetic scheduling comparison: weighted reward</text>',
       '<text x="24" y="52" class="small">Identical information per case; physical success and full power/attitude feasibility are unverified.</text>']
    for i,(algorithm,color) in enumerate(colors.items()):
        x=24+i*225
        parts.extend([f'<rect x="{x}" y="69" width="15" height="15" fill="{color}"/>',
                      f'<text x="{x+21}" y="81" class="small">{algorithm}</text>'])
    for i,name in enumerate(cases):
        top=108+i*112
        parts.append(f'<text x="24" y="{top+15}" font-size="13">{html.escape(name)}</text>')
        for j,row in enumerate(r for r in rows if r['case']==name):
            y=top+j*23
            width=640*row['weighted_reward']/max_reward
            parts.append(f'<rect x="245" y="{y}" width="{width:.3f}" height="17" fill="{colors[row["algorithm"]]}"/>')
            parts.append(f'<text x="{250+width:.3f}" y="{y+13}" class="small">{row["weighted_reward"]:.3f}; {row["scheduled_observation_count"]} obs; {row["constraint_violation_count"]} violations</text>')
    parts.append('</svg>')
    path.write_text('\n'.join(parts)+'\n',encoding='utf-8')


def compare(suite_path,output,repeats=5):
    suite_path=Path(suite_path).resolve()
    output=Path(output).resolve()
    if not output.is_relative_to(ROOT):
        raise ValueError('Analysis output must remain inside the scheduling folder')
    if output.exists() and any(output.iterdir()):
        raise ValueError(f'Choose a new or empty output directory: {output}')
    suite=load_json(suite_path)
    rows=[]
    for item in suite['cases']:
        request_path=suite_path.parent/item['request']
        if file_hash(request_path)!=item['request_sha256']:
            raise ValueError(f'Suite request hash mismatch: {request_path}')
        results=run_case(request_path,item.get('algorithms',ALGORITHMS),repeats)
        for row in results:
            row.update(case=item['name'],stage='replan' if item.get('event') else 'initial',
                       event=item.get('event'),description=item['description'],
                       request_sha256=item['request_sha256'])
        rows.extend(results)
        print(f"{item['name']}: "+', '.join(f"{r['algorithm']}={r['weighted_reward']:.3f}" for r in results))
    checks=[]
    def check(name,passed,detail):
        checks.append(dict(name=name,passed=passed,detail=detail))
    check('all_independent_audits_pass',all(row['constraint_violation_count']==0 for row in rows),
          'Independent constraints and conservative bus additional energy check; no physical execution claim.')
    check('all_exact_bounds_respected',all(row['reward_gap_to_exact']>=-1e-7 for row in rows
              if row['reward_gap_to_exact'] is not None),
          'Exact enumeration applies only to these bounded synthetic problems and declared model assumptions.')
    for case_name in dict.fromkeys(row['case'] for row in rows):
        methods={row['algorithm']:row for row in rows if row['case']==case_name}
        for baseline in ('fixed_order','greedy'):
            if 'transition_aware' in methods and baseline in methods:
                check(f'baseline_guard_{case_name}_{baseline}',
                      methods['transition_aware']['weighted_reward'] + 1e-9 >= methods[baseline]['weighted_reward'],
                      f'Same-input feasible incumbent guard: transition_aware reward must be at least {baseline}; no optimality claim.')
    for alg in ALGORITHMS:
        sparse=next(r for r in rows if r['case']=='energy_snapshots' and r['algorithm']==alg)
        dense=next(r for r in rows if r['case']=='energy_snapshots_dense' and r['algorithm']==alg)
        check(f'snapshot_density_invariant_{alg}',sparse['weighted_reward']==dense['weighted_reward'],
              'Duplicating equal usable-energy snapshots does not create resource capacity.')
    trap={r['algorithm']:r for r in rows if r['case']=='transition_trap'}
    check('transition_aware_beats_greedy_on_designed_trap',trap['transition_aware']['weighted_reward']>trap['greedy']['weighted_reward'],
          'Designed adversarial example; does not establish average performance on operational workloads.')
    for row in [r for r in rows if r['case']=='replan_feedback']:
        check(f'failed_verify_satellite_deferred_{row["algorithm"]}',not any(w.startswith('rA') for w in row['selected_window_ids']),
              'Failed verification is unresolved; sat-A work is deferred, not marked power feasible.')
    output.mkdir(parents=True,exist_ok=True)
    source_files=['src/model.py','src/audit.py','scripts/generate_synthetic.py','scripts/compare.py']
    report=dict(schema_version='1.1.0',created_at_utc=datetime.now(timezone.utc).isoformat(),
        suite_path=str(suite_path.relative_to(ROOT)),suite_sha256=file_hash(suite_path),
        source_sha256={name:file_hash(ROOT/name) for name in source_files},
        contract_sha256=suite['contract_sha256'],seed=suite['seed'],
        python=sys.version,algorithms=list(ALGORITHMS),repeats=repeats,
        success_count_definition='Conditional synthetic count assumes every independently feasible scheduled observation succeeds. Actual physical success is null.',
        comparison_scope='Each algorithm sees the same request snapshot. Replan events are first revealed at 120 s. No future event is fed to replan_base. Replan outputs are candidate future suffixes; no executed prefix is simulated.',
        power_scope='Sampled global minimum usable bus Wh; baseline already represented by budget; observation and maneuver additional bus energy charged once. Fresh power verify still required.',
        exact_scope='Exact enumerator in the same production model is a bounded oracle, supplemented by independent audit and independent brute-force unit tests; not an external physical simulator.',
        checks=checks,rows=rows)
    write_json(output/'comparison.json',report)
    fields=['case','stage','algorithm','weighted_reward','exact_reward','reward_gap_to_exact',
            'scheduled_observation_count','synthetic_conditional_success_count',
            'physically_successful_observation_count','urgent_requested_facilities',
            'urgent_satisfied_facilities','urgent_revisit_completion','constraint_violation_count',
            'latency_median_ms','latency_max_ms','repeats']
    with (output/'comparison.csv').open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    plot_svg(rows,output/'comparison.svg')
    write_json(output/'checks.json',dict(passed=all(c['passed'] for c in checks),checks=checks))
    if not all(c['passed'] for c in checks):
        raise RuntimeError('Comparison checks failed; inspect checks.json')
    print(f'{len(rows)} algorithm/case rows; all comparison checks passed. Report: {output}')
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite',type=Path,default=ROOT/'synthetic/suite.json')
    parser.add_argument('--output',type=Path,default=ROOT/'outputs/analysis')
    parser.add_argument('--repeats',type=int,default=5)
    args=parser.parse_args()
    if args.repeats<1:
        parser.error('--repeats must be positive')
    compare(args.suite,args.output,args.repeats)


if __name__=='__main__':
    main()
