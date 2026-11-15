"""Read-only reaggregation of eight prior AB cases and all five fixed site sets.

The prior run is data only: no imports, writes, or regenerated old outputs.
Run only after the new root's combined definitions have been frozen.
"""
from pathlib import Path
from datetime import datetime,timezone
import argparse
import csv
import hashlib
import json
import sys

ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT))
from tools.constellation_metrics import analyze_constellation


def load(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def write_csv(path,rows):
    rows=list(rows);fields=list(dict.fromkeys(k for row in rows for k in row))
    with Path(path).open('w',newline='',encoding='utf-8') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
        writer.writerows({k:json.dumps(v,ensure_ascii=False,separators=(',',':')) if isinstance(v,(list,dict)) else v for k,v in row.items()} for row in rows)


def comparison_class(architecture):
    if architecture=='inc40':return 'A_original','proposal_original'
    if architecture=='inc38':return 'B_reference','historical_comparison_not_search_candidate'
    if architecture=='inc45':return 'historical_reference_outside_search','historical_45deg_reference_not_search_candidate'
    if architecture.startswith('sso_'):return 'SSO_reference','comparison_not_search_candidate'
    if architecture=='redesign650_comparison_only':return '650_reference','comparison_not_search_candidate'
    raise ValueError('Unexpected prior architecture')


def _reproduction(scopes):
    lookup={(x['case_id'],x['site_set']):x for x in scopes};base='K68_origin_lat0.0_lon0.0'
    tests=[]
    def check(name,actual,expected,decimals=None):
        compared=round(actual,decimals) if actual is not None and decimals is not None else actual
        tests.append({'name':name,'actual':actual,'expected':expected,'decimal_rounding':decimals,
                      'match':compared==expected,'difference':actual-expected if actual is not None else None})
    original=lookup.get(('baseline__inc40',base))
    if original:
        stats=original['statistics'];any_pass=stats['year']['tiers']['any']['passes']
        check('Original annual any-site passes',any_pass['count'],1043)
        check('Original annual50percent passes',stats['year']['tiers']['50_percent']['passes']['count'],500)
        check('Original mean union-visible time',any_pass['visible_time_s']['mean'],102.5,1)
        check('Original median union-visible time',any_pass['visible_time_s']['median'],105.8,1)
        check('Original mean unique-site size',any_pass['unique_site_count']['mean'],33.0,1)
        check('Original days>=1pass',any_pass['days_at_least_one']['count'],354)
        check('Original days>=2passes',any_pass['days_at_least_two']['count'],291)
        check('Original days0passes',any_pass['daily_histogram']['0']['count'],11)
        check('Original longest zero run',any_pass['longest_zero_run_dates'],3)
        expected=[1.45,2.,3.,3.73,4.10,4.,3.84,3.87,3.57,2.48,1.37,.84]
        for month,value in enumerate(expected,1):check(f'Original month{month} passes/day',stats[f'm_{month:02d}']['tiers']['any']['passes']['per_day'],value,2)
    sso=lookup.get(('baseline__sso_one_1200',base))
    if sso:
        p=sso['statistics']['year']['tiers']['any']['passes']
        check('Noon same-plane SSO annual passes',p['count'],469)
        check('Noon same-plane SSO days>=2passes',p['days_at_least_two']['count'],137)
    high=lookup.get(('baseline__redesign650_comparison_only',base))
    if high:
        p=high['statistics']['year']['tiers']['any']['passes']
        check('650km reference annual passes',p['count'],1078)
        check('650km reference days0passes',p['daily_histogram']['0']['count'],190)
    return {'status':'passed' if len(tests)==25 and all(t['match'] for t in tests) else 'differences_found' if tests else 'not_run',
            'compared_values':len(tests),'tests':tests,
            'interpretation':'Exact integer counts and goal-stated decimal rounding; a difference is preserved, never fixed by changing definitions.'}


def run(source_root,new_root,output,*,definitions_path,case_ids=None):
    source=Path(source_root).resolve();root=Path(new_root).resolve();out=Path(output).resolve();definition=Path(definitions_path).resolve()
    if source==root or not out.is_relative_to(root) or out.is_relative_to(source):raise ValueError('Output must stay in the new run root')
    if out.exists():raise FileExistsError('Use a new Stage0 output directory')
    if not definition.is_relative_to(root):raise ValueError('New frozen definitions must be in the new root')
    definitions_hash=sha(definition)
    implementation={name:sha(ORBIT/'tools'/name) for name in ['constellation_metrics.py','constellation_stage0.py']}
    sidecar=definition.with_suffix('.sha256')
    if not sidecar.exists() or sidecar.read_text().split()[0]!=definitions_hash:raise ValueError('Frozen new-definition sidecar absent or mismatched')
    stage0_path=root/'control/STAGE0_METRIC_DEFINITIONS_PROPOSED.json';stage0=load(stage0_path)
    if sha(stage0_path)!=(root/'control/STAGE0_METRIC_DEFINITIONS_PROPOSED.sha256').read_text().split()[0]:raise ValueError('Stage0 definition proposal changed')
    previous_definition=source/'control/DEFINITIONS.json'
    if sha(previous_definition)!=stage0['previous_definitions_sha256']:raise ValueError('Prior frozen physics/definitions mismatch')
    plan=load(source/'control/RUN_PLAN.json')
    if plan['definitions_sha256']!=sha(previous_definition):raise ValueError('Prior plan/definition mismatch')
    solar=source/'control/initial_kst_day_solar_check.json'
    if sha(solar)!=stage0['latency']['first9h_no_access_source_sha256'] or not load(solar).get('no_access_possible_by_illumination'):raise ValueError('First9h no-access proof missing/mismatched')
    cases=[c for c in plan['cases'] if c['stage']=='AB' and (not case_ids or c['id'] in case_ids)]
    if case_ids and set(case_ids)-{c['id'] for c in cases}:raise ValueError('Requested case is not a prior AB case')
    cases.sort(key=lambda c:(c['id']!='baseline__inc40',c['id']))
    out.mkdir(parents=True);scopes=[];headline_rows=[];sources=[]
    for case in cases:
        folder=source/'runs'/case['id'];receipt=load(folder/'RUN_COMPLETED.json')
        request_path=source/'requests'/(case['id']+'.json');windows_path=folder/'windows.csv';statistics_path=folder/'statistics.json'
        request_sha=sha(request_path);window_sha=sha(windows_path);statistics_sha=sha(statistics_path)
        if receipt['case_id']!=case['id'] or receipt['definitions_sha256']!=sha(previous_definition):raise ValueError('Prior case lineage mismatch')
        if request_sha!=receipt['request_sha256'] or request_sha!=case['request_sha256'] or window_sha!=receipt['windows_sha256'] or statistics_sha!=receipt['statistics_sha256']:raise ValueError('Prior request/windows/statistics SHA256 mismatch')
        request=load(request_path);mission=request['mission'];classes,role=comparison_class(case['architecture'])
        facilities={f['facility_id']:f for f in mission['facilities']}
        with windows_path.open(encoding='utf-8-sig',newline='') as stream:windows=list(csv.DictReader(stream))
        if len(windows)!=receipt['windows']:raise ValueError('Raw window count differs from receipt')
        source_record={'case_id':case['id'],'source_request_run_id':request['run_id'],'candidate_class':classes,
                       'role':role,'request_sha256':request_sha,'windows_sha256':window_sha,'statistics_sha256':statistics_sha,
                       'source_root':str(source),'known_horizon_s':mission['duration_s']}
        sources.append(source_record)
        for site_set,ids in plan['site_sets'].items():
            chosen=[facilities[fid] for fid in ids]
            result=analyze_constellation(windows,chosen,mission['epoch_utc'],0.,365*86400.,calendar_year=2025,
                        available_end_s=mission['duration_s'],run_id=request['run_id'],site_set=site_set,
                        candidate_class=classes,known_no_access_intervals=[(-32400.,0.)])
            destination=out/'cases'/case['id']/site_set;destination.mkdir(parents=True)
            save(destination/'statistics.json',result['statistics'])
            for key,name in [('pass_rows','passes.csv'),('visit_rows','visits.csv'),('daily_rows','daily_counts.csv'),('latency_rows','latency.csv')]:
                write_csv(destination/name,[dict(row,source_case_id=case['id'],comparison_role=role,source_windows_sha256=window_sha) for row in result[key]])
            record=dict(source_record,site_set=site_set,site_count=len(chosen),definitions_sha256=definitions_hash,
                        implementation_sha256=implementation,
                        stage0_definitions_sha256=sha(stage0_path),statistics=result['statistics'],
                        artifacts=[{'path':p.relative_to(out).as_posix(),'sha256':sha(p)} for p in sorted(destination.iterdir()) if p.is_file()])
            save(destination/'SCOPE_COMPLETED.json',{k:v for k,v in record.items() if k!='statistics'})
            scopes.append(record)
            for period,stats in result['statistics'].items():
                for tier,metrics in stats['tiers'].items():
                    for kind in ['passes','visits']:
                        m=metrics[kind];latency=stats['latency']['pooled_equal_site_uniform_time']
                        headline_rows.append({'case_id':case['id'],'source_run_id':request['run_id'],'candidate_class':classes,'role':role,
                            'site_set':site_set,'site_count':len(chosen),'period':period,'tier':tier,'minimum_sites':metrics['minimum_sites'],
                            'kind':kind,'count':m['count'],'per_day':m['per_day'],'visible_mean_s':m['visible_time_s']['mean'],
                            'visible_median_s':m['visible_time_s']['median'],'unique_sites_mean':m['unique_site_count']['mean'],
                            'days_ge1':m['days_at_least_one']['count'],'days_ge1_percent':m['days_at_least_one']['percent'],
                            'days_ge2':m['days_at_least_two']['count'],'days_ge2_percent':m['days_at_least_two']['percent'],
                            'calendar_dates':m['days_at_least_one']['denominator'],'longest_zero_dates':m['longest_zero_run_dates'],
                            'latency_median_s':latency['median_s'],'latency_p90_s':latency['p90_s'],'latency_maximum_s':latency['maximum_s'],
                            'latency_right_censored_percent':latency['right_censored_percent']})
            primary=result['statistics']['year']['tiers']['any']['passes']
            print(json.dumps({'case_id':case['id'],'site_set':site_set,'passes':primary['count'],
                              'visible_mean_s':primary['visible_time_s']['mean'],'scope_complete':len(scopes)},ensure_ascii=False),flush=True)
    reproduction=_reproduction(scopes)
    if any(sha(ORBIT/'tools'/name)!=digest for name,digest in implementation.items()):raise RuntimeError('Stage0 implementation changed during execution')
    write_csv(out/'HEADLINES.csv',headline_rows);save(out/'CLAUDE_REPRODUCTION.json',reproduction)
    summary={'stage0_schema_version':'1.0','status':'completed' if len(scopes)==40 else 'partial',
             'created_at_utc':datetime.now(timezone.utc).isoformat(),'definitions_path':definition.relative_to(root).as_posix(),
             'definitions_sha256':definitions_hash,'stage0_definitions_sha256':sha(stage0_path),'source_previous_definitions_sha256':sha(previous_definition),
             'scope_count':len(scopes),'expected_scopes':40,'reproduction':reproduction,
             'processing':'Postprocess verified prior raw windows; no propagation, no imports or writes in prior root.',
             'implementation_sha256':implementation,'source_cases':sources,'scopes':[{k:v for k,v in x.items() if k!='statistics'} for x in scopes],
             'limitations':['Synthetic grid points and approximate N8; clear-sky assumption.','Unique targets are accumulated during a pass, not simultaneous or successfully inspected.','Capacity4to5/pass is only a proposal assumption.','Latency uses next P START, including active-access arrivals; right-censoring remains explicit.']}
    save(out/'SUMMARY.json',summary)
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root',required=True);parser.add_argument('--root',required=True)
    parser.add_argument('--output',required=True);parser.add_argument('--definitions',required=True)
    parser.add_argument('--case',action='append');args=parser.parse_args()
    result=run(args.source_root,args.root,args.output,definitions_path=args.definitions,case_ids=args.case)
    print(json.dumps({'status':result['status'],'scopes':result['scope_count'],'reproduction':result['reproduction']['status']}))
