"""Hash-linked external comparison CLI implementation and standalone figures."""
from copy import deepcopy
from datetime import datetime, timezone
import html
import importlib.metadata
import json
from pathlib import Path
import platform
import sys
import time

from _interface.errors import InterfaceError
from _interface.runtime import load_inputs, write_artifact, write_json
from _interface.semantics import validate_relations
from _interface.validation import canonical_hash, contract_hash, file_hash, load_json
from src.model import run_model
from . import cp_solver, decimal_oracle
from .problem import audit, export_schedule, quantize, search
from .source_audit import audit_source

ROOT=Path(__file__).resolve().parents[2]


def versions():
    values={'python':platform.python_version()}
    for name in ('ortools','numpy','pandas','protobuf','absl-py','typing-extensions','immutabledict','python-dateutil','tzdata'):
        try: values[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError: values[name]=None
    return values


def figures(problem, methods, target):
    scale=max((float(result['objective'] or 0) for result in methods.values()),default=1) or 1
    bars=['<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="240"><rect width="100%" height="100%" fill="white"/>',
          '<text x="20" y="26" font-family="Arial" font-size="18">Identical quantized problem: integer reward</text>']
    colors={'cp_sat':'#267bb9','integer_exact':'#248b62','integer_beam':'#ce8a24'}
    for index,(name,result) in enumerate(methods.items()):
        y=55+index*52; score=result.get('objective'); width=0 if score is None else 550*score/scale
        bars.extend([f'<text x="20" y="{y+16}" font-family="Arial">{name}</text>',
            f'<rect x="160" y="{y}" width="{width:.4f}" height="24" fill="{colors[name]}"/>',
            f'<text x="{170+width:.4f}" y="{y+17}" font-family="Arial">{result["status"]}; reward={score}</text>'])
    bars.append('</svg>'); (target/'reward.svg').write_text('\n'.join(bars),encoding='utf-8')
    schedules=[(name,result.get('schedule') or []) for name,result in methods.items()]
    satellites=sorted({c['satellite_id'] for c in problem['candidates']}) or ['no eligible satellite']
    lanes=[(name,sat,rows) for name,rows in schedules for sat in satellites]
    minimum=min((c['earliest'] for c in problem['candidates']),default=0)
    maximum=max((c['latest_end'] for c in problem['candidates']),default=1); span=max(1,maximum-minimum)
    height=90+len(lanes)*40
    plot=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="{height}"><rect width="100%" height="100%" fill="white"/>',
          '<text x="20" y="26" font-family="Arial" font-size="18">Quantized candidate schedules; initial acquisition unassessed</text>',
          f'<text x="20" y="48" font-family="Arial" font-size="12">Time: integer ticks; {html.escape(problem["time_step_s"])} seconds per tick; span [{minimum},{maximum}]</text>']
    for index,(name,sat,rows) in enumerate(lanes):
        y=66+40*index
        plot.append(f'<text x="20" y="{y+17}" font-family="Arial" font-size="11">{html.escape(name+" / "+sat)}</text>')
        for row in rows:
            if row['satellite_id']!=sat: continue
            x=245+800*(row['start_tick']-minimum)/span; width=800*(row['end_tick']-row['start_tick'])/span
            plot.append(f'<rect x="{x:.5f}" y="{y}" width="{width:.5f}" height="23" fill="{colors[name]}"><title>{html.escape(row["window_id"])}, ticks {row["start_tick"]}–{row["end_tick"]}</title></rect>')
    plot.append('</svg>'); (target/'gantt.svg').write_text('\n'.join(plot),encoding='utf-8')


def execute(input_path, output):
    input_path=Path(input_path).resolve(); output=Path(output).resolve()
    if not output.is_relative_to(ROOT): raise ValueError('All output must remain inside scheduling')
    if output.exists() and (not output.is_dir() or any(output.iterdir())): raise ValueError('Choose a new or empty output directory')
    verification=load_json(input_path)
    if verification.get('validation_schema_version')!='1.0': raise ValueError('validation_schema_version must be 1.0')
    for name in ('case_id','run_id','plan_request'):
        if not verification.get(name): raise ValueError(f'Missing {name}')
    reference=verification['plan_request']; plan_path=(input_path.parent/reference['path']).resolve()
    if file_hash(plan_path)!=reference['sha256']: raise ValueError('Plan request hash mismatch')
    request=load_json(plan_path)
    if verification['run_id']!=request['run_id']: raise ValueError('Verification run_id differs from plan request lineage')
    _,inputs,provenance=load_inputs(request,plan_path)
    # Existing production execution independently validates parameter semantics;
    # its results are preserved separately, never used as CP-SAT constraints.
    original={}
    for algorithm in ('fixed_order','greedy','transition_aware','exact'):
        trial=deepcopy(request); trial['parameters']['algorithm']=algorithm
        started=time.perf_counter()
        try:
            result=run_model(trial,deepcopy(inputs))
            original[algorithm]=dict(status='completed',elapsed_s=time.perf_counter()-started,
                objective=sum(r['priority_score'] for r in result['observation_schedule']),outputs=result)
        except InterfaceError as exc:
            if algorithm!='exact': raise
            original[algorithm]=dict(status='not_run',code=exc.code,message=str(exc),elapsed_s=time.perf_counter()-started)
    validation=verification.get('validation',{})
    problem=quantize(request,inputs,verification.get('quantization'),validation)
    max_windows=int(validation.get('exact_max_windows_per_satellite',9))
    node_limit=int(validation.get('max_search_nodes',1000000))
    beam_width=int(validation.get('beam_width',128))
    if not 1<=max_windows<=10 or not 1<=node_limit<=5000000 or not 1<=beam_width<=4096:
        raise ValueError('Invalid exact window limit, node limit or beam width')
    settings=verification.get('solver',{})
    if not 0<float(settings.get('time_limit_s',10))<=3600 or not 1<=int(settings.get('workers',1))<=64:
        raise ValueError('Solver time limit/workers outside supported validation bounds')
    external=cp_solver.solve(problem,settings)
    exact=search(problem,exact=True,node_limit=node_limit,exact_max_windows=max_windows)
    beam=search(problem,exact=False,beam_width=beam_width,node_limit=node_limit)
    methods=dict(cp_sat=external,integer_exact=exact,integer_beam=beam)
    audits={name:audit(problem,result.get('schedule')) for name,result in methods.items()}
    raw_audits={name:audit_source(request,inputs,problem,result.get('schedule')) for name,result in methods.items()}
    original_decimal=decimal_oracle.solve(request,inputs,max_windows=max_windows,max_permutations=node_limit)
    criteria=[]
    def criterion(name,passed,detail): criteria.append(dict(name=name,passed=passed,detail=detail))
    criterion('independent_integer_violations_zero',all(not a['violations'] for a in audits.values()),
              'Recomputed visibility/tracking/cloud/adjacent directed maneuver/energy/mandatory rules in integer units.')
    criterion('independent_raw_decimal_violations_zero',all(not a['violations'] for a in raw_audits.values()),
              'Separate Decimal raw-row checker verifies conservative integer schedules without relying on quantized eligibility/cost values.')
    criterion('objectives_independently_recomputed',all(result.get('schedule') is None or result['objective']==audits[name]['objective']
              for name,result in methods.items()),'Objective is recomputed from selected candidate integer rewards.')
    bounded=exact['status'] in ('OPTIMAL','INFEASIBLE')
    if bounded:
        criterion('bounded_external_status_proven',external['status'] in ('OPTIMAL','INFEASIBLE'),
                  'FEASIBLE or UNKNOWN does not establish optimality even if an incumbent matches.')
        criterion('external_matches_independent_integer_exact',
            (external['status']=='OPTIMAL' and exact['status']=='OPTIMAL' and external['objective']==exact['objective'])
             or external['status']==exact['status']=='INFEASIBLE',
            'Identical conservative integer problem; original Decimal optimum is a separate quantity.')
    if external['status']=='OPTIMAL' and beam.get('objective') is not None:
        criterion('beam_not_above_external_optimum',beam['objective']<=external['objective'],'Approximate beam result is not labeled optimal.')
    expected=validation.get('expected_cp_sat_status')
    if expected:
        criterion('expected_cp_sat_status',external['status']==expected,f'Predeclared expected status: {expected}')
    if original_decimal['status']=='OPTIMAL' and original.get('exact',{}).get('status')=='completed':
        criterion('original_exact_matches_original_decimal',
            abs(float(original_decimal['objective'])-original['exact']['objective'])<=1e-8,
            'Original production exact and separate unquantized Decimal oracle; no integer optimality transfer.')
    exported={}; export_checks={}
    for name,result in methods.items():
        rows=export_schedule(problem,result.get('schedule'))
        exported[name]=rows
        try:
            validate_relations(request,{**inputs,'observation_schedule':rows})
            export_checks[name]=dict(interface_relations_passed=True)
        except InterfaceError as exc:
            export_checks[name]=dict(interface_relations_passed=False,code=exc.code,message=str(exc),
                note='Integer ticks are authoritative; CSV float conversion or increased quantized duration can differ from original-duration interpretation.')
    available=external['status'] not in ('NOT_RUN','UNKNOWN')
    status='blocked' if not available else ('passed' if all(c['passed'] for c in criteria) else 'failed')
    if external['status']=='MODEL_INVALID': status='failed'
    output.mkdir(parents=True,exist_ok=True)
    write_json(output/'verification_snapshot.json',verification)
    write_json(output/'quantized_problem.json',problem)
    write_json(output/'result_details.json',dict(methods=methods,audits=audits,raw_source_audits=raw_audits,original_production=original,
        original_decimal=original_decimal,csv_export_checks=export_checks,
        quantized_objective_in_original_scale={name:None if result.get('objective') is None else result['objective']/problem['reward_scale']
                                             for name,result in methods.items()}))
    (output/'cp_sat_response.txt').write_text(external.get('response_stats',external.get('reason','No solver response')),encoding='utf-8')
    (output/'cp_sat_model_stats.txt').write_text(external.get('model_stats','No model'),encoding='utf-8')
    for name,rows in exported.items(): write_artifact(output/f'{name}_schedule.csv','observation_schedule',rows)
    for name,result in original.items():
        if result.get('outputs'): write_artifact(output/f'original_{name}_schedule.csv','observation_schedule',result['outputs']['observation_schedule'])
    figures(problem,methods,output)
    artifact_paths=[p for p in sorted(output.iterdir()) if p.is_file()]
    input_hashes=dict(verification_sha256=file_hash(input_path),plan_request_sha256=file_hash(plan_path),
        mission_sha256=canonical_hash(request['mission']),parameters_sha256=canonical_hash(request['parameters']),
        contract_sha256=contract_hash(),quantized_problem_sha256=canonical_hash(problem),
        artifacts={r['name']:r['sha256'] for r in provenance},
        implementation_sha256={p.relative_to(ROOT).as_posix():file_hash(p)
            for p in sorted(Path(__file__).parent.glob('*.py'))},
        production_model_sha256=file_hash(ROOT/'src/model.py'),
        external_requirements_sha256=file_hash(Path(__file__).with_name('requirements.txt')))
    limitations=[problem['scope'],problem['duplicate_policy'],
        'CP-SAT is an optimizer, not a spacecraft physics simulator. OPTIMAL applies only to this integer problem.',
        'Energy uses the global minimum sampled usable bus Wh minus reserve; it does not sum snapshots or re-charge baseline/generation.',
        'Initial acquisition, sub-sample SOC and attitude-dependent solar generation remain unassessed; every schedule needs physical replay.',
        'Integer units are authoritative. Exported CSV uses float seconds and its common-interface relation check is recorded separately.',
        'Original Decimal oracle uses original exact durations and rewards, not the integer rewards or validation-only mandatory constraints.']
    if problem['mandatory_window_ids']: limitations.append('mandatory_window_ids is an explicit validation-only extension, absent from the production scheduling contract.')
    if external['status']=='FEASIBLE': limitations.append('FEASIBLE is an incumbent without optimality proof; upper bound and gap remain visible.')
    if original_decimal['status']!='OPTIMAL': limitations.append('Original Decimal oracle was not completed; its status and reason are preserved.')
    metrics=dict(cp_sat_status=external['status'],cp_sat_objective=external.get('objective'),cp_sat_bound=external.get('bound'),
        cp_sat_gap=external.get('gap'),cp_sat_wall_time_s=external.get('wall_time_s'),
        independent_violation_count=sum(len(a['violations']) for a in audits.values())+sum(len(a['violations']) for a in raw_audits.values()),
        eligible_window_count=len(problem['candidates']),integer_exact_status=exact['status'],integer_exact_objective=exact.get('objective'),
        integer_beam_status=beam['status'],integer_beam_objective=beam.get('objective'),
        original_decimal_status=original_decimal['status'],original_decimal_objective=original_decimal.get('objective'),
        original_production_rewards={name:result.get('objective') for name,result in original.items()},
        physical_execution_status='not_run',quantization=verification.get('quantization',{}))
    summary=dict(validation_schema_version='1.0',module='scheduling',run_id=request['run_id'],case_id=verification['case_id'],
        status=status,tool_versions=versions(),input_hashes=input_hashes,criteria=criteria,metrics=metrics,
        artifacts={p.name:dict(path=p.name,sha256=file_hash(p)) for p in artifact_paths},limitations=limitations)
    write_json(output/'validation_summary.json',summary)
    return summary
