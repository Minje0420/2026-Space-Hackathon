"""2025-only immutable finalist selection and deterministic confirmation specs.

No function in the selection path opens a2024 outcome. Confirmation execution
is a different module and requires FINALISTS_FROZEN_2025.json first.
"""
from pathlib import Path
from copy import deepcopy
from statistics import mean
import hashlib,json,math
from constellation_search import ORBIT,ROOT_NAME,load,sha,exact,now,case_spec,phase_spec,median_target
from constellation_score import target_vector
from constellation_proposals import design_hash

METHOD_SHA='3bf979c44f5b99efd58227f943178f94ffa16b901cf16dc899f53fac499f3d01'
IMPLEMENTATION_SHA='6b053f1b13d4481f87ac4a89d8cfd04b4b68b80775b8a692e1fab3d2e4dd084b'
WINTER=tuple(f'm_{month:02d}_{kind}_count' for month in (1,11,12) for kind in ('pass','point'))
SLOTS=('winter','SSO_ratio','latency_strict_passes')

def new_root(value):
    lexical=Path(value).absolute()
    if lexical.is_symlink() or getattr(lexical,'is_junction',lambda:False)():raise ValueError('Study root may not be a symlink/junction')
    root=lexical.resolve()
    if root.name!=ROOT_NAME or any(part.casefold().startswith(('methane_project','20261114_orbit_proposal_check')) for part in root.parts):
        raise ValueError('Only NEW isolated study root is allowed; no original/predecessor writes')
    return root

def finite(x):return isinstance(x,(int,float)) and math.isfinite(x)
def ratio(a,b):return a/b if finite(a) and finite(b) and b>0 else None
def _both_targets(candidate):return candidate['targets']['components'],candidate['median_targets']['components']

def objectives(candidate,baseline):
    n,m=candidate['nominal'],candidate['median30'];bn,bm=baseline['nominal'],baseline['median30']
    winter_components={key:{'nominal_retention':ratio(n.get(key),bn.get(key)),
                            'median30_retention':ratio(m.get(key),bm.get(key))} for key in WINTER}
    winter=[]
    for value in winter_components.values():
        value['conservative_minimum']=min(value.values()) if all(finite(x) for x in value.values()) else None
        winter.append(value['conservative_minimum'])
    cn,cm=_both_targets(candidate);on,om=_both_targets(baseline)
    sso=[cn.get('ratio_point'),cn.get('ratio_pass')]
    latency_components={}
    for scope,current,original in [('nominal',n,bn),('median30',m,bm)]:
        latency_components[scope+':median_latency']=ratio(original.get('latency_median_s'),current.get('latency_median_s'))
        latency_components[scope+':p90_latency']=ratio(original.get('latency_p90_s'),current.get('latency_p90_s'))
        latency_components[scope+':half_pass_count']=ratio(current.get('half_pass_count'),original.get('half_pass_count'))
    paired_improved=[]
    for key in cn.keys()&cm.keys()&on.keys()&om.keys():
        values=[cn[key],cm[key],on[key],om[key]];epsilon=.01 if 'latency' in key else 1e-12
        if all(finite(x) for x in values) and cn[key]>on[key]+epsilon and cm[key]>om[key]+epsilon:paired_improved.append(key)
    return {'winter':mean(winter) if all(finite(x) for x in winter) else None,'winter_components':winter_components,
            'SSO_ratio':min(sso) if all(finite(x) for x in sso) else None,
            'SSO_original_minimum':min(on['ratio_point'],on['ratio_pass']) if finite(on.get('ratio_point')) and finite(on.get('ratio_pass')) else None,
            'latency_strict_passes':min(latency_components.values()) if all(finite(x) for x in latency_components.values()) else None,
            'latency_components':latency_components,'fallback_component_count':len(paired_improved),
            'fallback_components':sorted(paired_improved)}

def eligibility(candidate):
    if candidate.get('candidate_class') not in {'A','B'}:return False,'class_not_A_or_B'
    if not candidate.get('archive_member'):return False,'not_current_nondominated_archive'
    if candidate.get('year')!=2025 or (candidate.get('nominal') or {}).get('year')!=2025 or (candidate.get('median30') or {}).get('year')!=2025:
        raise ValueError('Selection may inspect only2025 measurements')
    guards=candidate['guard'];phase=guards['median30']
    if guards['nominal']['status']!='passed' or phase['status']!='passed':return False,'preservation_guard_not_passed'
    if phase.get('median_value_guards',{}).get('status')!='passed' or phase.get('matched_ratio_difference_guards',{}).get('status')!='passed':
        return False,'both_phase_gates_required'
    return True,'nominal_and_both_phase_gates_passed'

def select_finalists(candidates,baseline):
    """Pure deterministic selector; inputs are supplied2025 evidence only."""
    if baseline['nominal']['year']!=2025 or baseline['median30']['year']!=2025:raise ValueError('Original baseline must be2025')
    eligible=[];rejected=[];seen=set()
    for candidate in candidates:
        okay,reason=eligibility(candidate)
        if not okay:rejected.append({'case_id':candidate['case_id'],'reason':reason});continue
        digest=design_hash(candidate['spec'])
        if digest in seen:raise ValueError('Duplicate physical design in finalist pool')
        seen.add(digest)
        eligible.append(dict(candidate,objectives=objectives(candidate,baseline),physical_design_sha256=digest))
    selected=[];used=set();empty=[]
    def tie(row,score):return (-score,0 if row['candidate_class']=='A' else 1,row['case_id'])
    for slot in SLOTS:
        pool=[]
        for row in eligible:
            if row['case_id'] in used:continue
            score=row['objectives'][slot]
            threshold=row['objectives']['SSO_original_minimum'] if slot=='SSO_ratio' else 1.
            if finite(score) and finite(threshold) and score>threshold:pool.append(row)
        if pool:
            winner=min(pool,key=lambda r:tie(r,r['objectives'][slot]));used.add(winner['case_id'])
            selected.append({'case_id':winner['case_id'],'candidate_class':winner['candidate_class'],'role':slot,
                             'selection_basis':'primary_objective','score':winner['objectives'][slot],
                             'spec':deepcopy(winner['spec']),'objectives':winner['objectives']})
        else:empty.append(slot)
    for slot in empty:
        pool=[r for r in eligible if r['case_id'] not in used and r['objectives']['fallback_component_count']>=1]
        if not pool:continue
        def fallback_tie(row):
            score=row['objectives']['winter'];return (-row['objectives']['fallback_component_count'],-score if finite(score) else math.inf,
                                                      0 if row['candidate_class']=='A' else 1,row['case_id'])
        winner=min(pool,key=fallback_tie);used.add(winner['case_id'])
        selected.append({'case_id':winner['case_id'],'candidate_class':winner['candidate_class'],'role':slot,
                         'selection_basis':'fallback_both_scope_component_improvements','score':winner['objectives']['fallback_component_count'],
                         'spec':deepcopy(winner['spec']),'objectives':winner['objectives']})
    if len(selected)>3:raise AssertionError('At most3 distinct finalists')
    return {'status':'selected_provisional_not_adopted' if selected else 'no_eligible_qualifying_finalist_original_only',
            'selection_year':2025,'selected':selected,'eligible':eligible,'excluded':rejected,'baseline':baseline,
            'unfilled_slots':[slot for slot in SLOTS if slot not in {r['role'] for r in selected}],
            'adoption_status':'not_adopted_pending_confirmation','holdout_used_for_selection':False}

def _verify_files(root,files):
    for item in files:
        path=(root/item['path']).resolve()
        if not path.is_relative_to(root.resolve()) or '_2024' in item['path']:raise ValueError('Selection input path is not allowed2025 study evidence')
        if sha(path)!=item['sha256']:raise ValueError('Selection input artifact changed: '+item['path'])

def freeze_finalists(root):
    """Freeze completed search choices. Never called while search is running."""
    root=new_root(root);control=root/'control';output=control/'FINALISTS_FROZEN_2025.json'
    if sha(control/'FINALIST_SELECTION_METHOD.json')!=METHOD_SHA or sha(control/'SELECTOR_METHOD_IMPLEMENTATION.json')!=IMPLEMENTATION_SHA:
        raise ValueError('Finalist objective definition changed after preselection freeze')
    if output.exists():
        record=load(output)
        if sha(output)!=(output.with_suffix('.sha256')).read_text().split()[0]:raise ValueError('Immutable finalist record changed')
        _verify_files(root,record['input_artifacts']);return record
    state_path=control/'SEARCH_STATE.json';state=load(state_path)
    if state['status']!='search_stopped_by_frozen_rule_confirmations_pending' or state.get('active') or len(state['history'])<25 or state['no_improvement_streak']<8 or not state['coverage']['complete']:
        raise RuntimeError('Search has not reached its frozen stopping/coverage gate; finalists not selected')
    for filename,digest in state['source_hashes'].items():
        if sha(ORBIT/'tools'/filename)!=digest:raise ValueError('Production search source changed before selection')
    for filename,digest in state['reference_hashes'].items():
        if sha(control/filename)!=digest:raise ValueError('Production reference changed before selection')
    nominal=load(control/'SEARCH_REFERENCES_NOMINAL.json');phases=load(control/'SEARCH_REFERENCES_PHASE30.json')
    original=next(r for r in nominal['measurements'] if r['candidate_class']=='A_original');SSO=[r for r in nominal['measurements'] if r['candidate_class']=='SSO_reference']
    baseline={'nominal':original,'median30':phases['median'],'targets':target_vector(original,SSO),'median_targets':median_target(phases['median'],SSO)}
    input_files=[{'path':str(p.relative_to(root)),'sha256':sha(p)} for p in [state_path,control/'SEARCH_REFERENCES_NOMINAL.json',control/'SEARCH_REFERENCES_PHASE30.json',control/'FINALIST_SELECTION_METHOD.json',control/'SELECTOR_METHOD_IMPLEMENTATION.json',control/'SEARCH_CACHE_REGISTRY.json']]
    history={r['case_id']:r for r in state['history']};pool=[]
    for archived in state['archive']:
        row=history[archived['case_id']];folder=control/'search_rounds'/f"{row['round_number']:04d}"
        result=load(folder/'RESULT.json');raw=load(folder/'MEASUREMENTS.json')
        if result!=row or sha(folder/'MEASUREMENTS.json')!=result['measurements_sha256']:raise ValueError('Round checkpoint/raw result mismatch before selection')
        _verify_files(root,result['artifacts'])
        artifacts=[{'path':str(p.relative_to(root)),'sha256':sha(p)} for p in [folder/'RESULT.json',folder/'MEASUREMENTS.json']]+result['artifacts']
        input_files.extend(artifacts)
        pool.append({'case_id':row['case_id'],'candidate_class':row['spec']['candidate_class'],'spec':row['spec'],
                     'year':row['year'],'archive_member':True,'guard':row['guard'],'nominal':raw['nominal'],'median30':raw['median30'],
                     'targets':row['targets'],'median_targets':row['median_targets'],'phase30_measurements_artifact':artifacts[1],
                     'artifacts':artifacts})
    record=select_finalists(pool,baseline)
    record.update(frozen_at_utc=now(),method_sha256=METHOD_SHA,implementation_sha256=IMPLEMENTATION_SHA,
                  selector_source_sha256=sha(Path(__file__)),search_state_sha256=sha(state_path),input_artifacts=input_files,
                  original_spec=case_spec(next(c for c in nominal['cases'] if c['candidate_class']=='A_original')),
                  confirmation_status='not_run',never_read2024_outcomes=True)
    exact(root,output,record)
    with output.with_suffix('.sha256').open('x',encoding='utf-8') as stream:stream.write(sha(output)+'  '+output.name+'\n')
    return record

def load_frozen(root):
    root=new_root(root);path=root/'control/FINALISTS_FROZEN_2025.json'
    if not path.is_file():raise RuntimeError('No2024confirmation orcandidate selection before immutable FINALISTS_FROZEN_2025')
    if sha(path)!=path.with_suffix('.sha256').read_text().split()[0]:raise ValueError('Frozen finalist hash mismatch')
    record=load(path)
    if record['selection_year']!=2025 or record['method_sha256']!=METHOD_SHA or record['implementation_sha256']!=IMPLEMENTATION_SHA:raise ValueError('Unexpected finalist definition scope')
    if sha(root/'control/FINALIST_SELECTION_METHOD.json')!=METHOD_SHA or sha(root/'control/SELECTOR_METHOD_IMPLEMENTATION.json')!=IMPLEMENTATION_SHA:
        raise ValueError('Finalist criteria files changed after selection freeze')
    if sha(Path(__file__))!=record['selector_source_sha256']:raise ValueError('Selector implementation changed after immutable choices')
    _verify_files(root,record['input_artifacts'])
    return record

def nominal_spec(source,year,role,all_site_views=True):
    if year not in {2024,2025}:raise ValueError('Confirmation years are2025/2024')
    result=deepcopy(source);result['case_id']=f"confirm{year}_{source['case_id']}_allviews" if all_site_views else f"confirm{year}_{source['case_id']}_nominal"
    result.update(all_site_views=all_site_views,confirmation_parent_case_id=source['case_id'],confirmation_role=role,
                  role='confirmation_not_a_search_round',selection_year=2025,confirmation_year=year)
    return result

def sensitivity_specs(source,nominal_request):
    """Six exact one-parameter diagnostics; no random seed orthreshold changes."""
    mission=nominal_request['mission'];satellites=mission['satellites']
    if len(satellites)!=3 or any(s['mass_kg']!=50 for s in satellites) or mission['constraints']['off_nadir_max_deg']!=30 or mission['constraints']['min_sun_elevation_deg']!=30:
        raise ValueError('Sensitivity preserves3sat50kg/off30/Sun30')
    inc=satellites[0]['inclination_deg'];alt=satellites[0]['altitude_m']
    nodes=[s['raan_deg'] for s in satellites];phases=[s['argument_of_latitude_deg'] for s in satellites]
    output=[]
    for family,values in [('inclination',[-.25,.25]),('altitude',[-10000.,10000.]),('spacing',[-5.,5.])]:
        for delta in values:
            trial_inc=inc+delta if family=='inclination' else inc;trial_alt=alt+delta if family=='altitude' else alt
            trial_nodes=[(n+i*delta)%360. if family=='spacing' else n for i,n in enumerate(nodes)]
            within=37<=trial_inc<=42 and 450000<=trial_alt<=550000 and len(set(trial_nodes))==3
            kind=('A' if trial_inc==40 and trial_alt==500000 else 'B') if within else 'historical_reference_outside_search'
            key=('minus' if delta<0 else 'plus')+str(abs(delta)).replace('.','p')
            spec={'case_id':f"sensitivity2025_{source['case_id']}_{family}_{key}",'candidate_class':kind,
                  'architecture':{'id':'frozen_finalist_sensitivity','altitude_m':trial_alt,'inclination_deg':trial_inc,'raan_deg':trial_nodes,'u_deg':phases},'perturbation':{},
                  'all_site_views':False,'role':'confirmation_sensitivity_not_search_round','confirmation_parent_case_id':source['case_id'],
                  'parent_candidate_class':source['candidate_class'],'diagnostic_reference':not within,'adoptable':False,
                  'sensitivity':{'parameter':family,'offset':delta,'nominal_nodes_deg':nodes,'tested_nodes_deg':trial_nodes,
                      'nominal_circular_gaps_deg':[(nodes[(i+1)%3]-nodes[i])%360 for i in range(3)],
                      'tested_circular_gaps_deg':[(trial_nodes[(i+1)%3]-trial_nodes[i])%360 for i in range(3)]}}
            output.append(spec)
    return output
