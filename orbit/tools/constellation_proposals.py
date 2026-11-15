"""Sequential, measured-history proposals; no execution or stopping decision.

Only new design parameters vary. Thresholds/sites/seeds/SSO reference selection
are not proposal parameters. A returned proposal is not a completed experiment.
"""
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import math

FAMILIES=("inclination","altitude","spacing","node","phase","combined","C_future")
INCLINATIONS=tuple(37.+i*.25 for i in range(21))
ALTITUDES=tuple(float(450000+i*10000) for i in range(11))
SPACINGS=((0.,100.,230.),(0.,90.,225.),(0.,10.,190.),(0.,60.,240.),(0.,115.,245.),(0.,125.,235.))
NODES=(15.,30.,45.,60.,75.,90.,105.)
PHASES=((0.,120.,240.),(0.,60.,120.),(0.,240.,120.),(0.,180.,0.),(0.,0.,180.),(90.,90.,90.),(180.,180.,180.),(0.,30.,60.))
TARGETS=tuple(f"m_{month:02d}_{kind}_count" for month in (1,11,12) for kind in ("pass","point"))+("ratio_point","ratio_pass","site_days_two","negative_latency_median_s","negative_latency_p90_s","half_pass_count")
API_SAMPLE={
    "call":"next_proposal(history, frozen_defs)",
    "history_row":{
        "case_id":"actual executed case identity",
        "spec":"Previously returned complete proposal, including architecture/perturbation/family/starter_key.",
        "guard":{"status":"passed/failed/pending","checks":[{"guard":"name","actual":"measured numeric or null","threshold":"frozen threshold","comparison":">= or <=","status":"passed/failed/pending"}]},
        "targets":{"components":"constellation_score.target_vector(...)[components]"},
        "improved_components":"Optional list from actual score comparison, never fabricated by this module.",
        "execution_status":"Optional completed/passed; not_run/queued/running/blocked do not satisfy coverage."
    },
    "baseline":"Include actual A_original/original measurement if available. It supplies learning/reference but is not an extra search round.",
    "output":"One unexecuted spec accepted by constellation_case_engine.make_case, plus hypothesis, ancestry, evidence, physical-design hash and actual coverage masks.",
    "controller_owns":"Execution, scoring/acceptance, paired30phase checks,25+8 stopping, starter-coverage gate, holdout, physical validation."
}

def _hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def _angle(value):
    x=float(value)
    if not math.isfinite(x):raise ValueError("Nonfinite angle")
    x%=360.
    return 0. if x==0 else x

def _number(value):
    x=float(value)
    if not math.isfinite(x):raise ValueError("Nonfinite design parameter")
    return x

def _rules(frozen_defs):
    if "documents" in frozen_defs:
        rules=frozen_defs["documents"]["SEARCH_RULES_PROPOSED.json"]["content"]
    else:rules=frozen_defs
    fixed=rules["fixed"]
    if (fixed["satellites"],fixed["mass_kg_each"],fixed["off_nadir_max_deg"],fixed["sun_elevation_min_deg"])!=(3,50,30,30):
        raise ValueError("Frozen proposal guards cannot be changed by proposer")
    if rules["phase_seed"]!=20261114:raise ValueError("Frozen paired-phase seed cannot change")
    return rules

def _spec(inc=40.,alt=500000.,nodes=(0.,120.,240.),phases=(0.,0.,0.),kind=None):
    kind=kind or ("A" if inc==40. and alt==500000. else "B")
    return {"candidate_class":kind,"architecture":{"id":"sequential_design","altitude_m":float(alt),
            "inclination_deg":float(inc),"raan_deg":[float(x) for x in nodes],"u_deg":[float(x) for x in phases]},"perturbation":{}}

def canonical_design(spec):
    """Full resolved physical parameters, invariant to metadata and sat labels.

    360-degree aliases and satellite permutations are the same constellation.
    No scientific decimal rounding, threshold or reference modification occurs.
    """
    arch=spec["architecture"];perturb=spec.get("perturbation",{})
    if set(arch)-{"id","altitude_m","inclination_deg","raan_deg","u_deg"}:raise ValueError("Non-design/SSO-reference field in candidate architecture")
    if set(perturb)-{"altitude_m","inclination_deg","phase_offsets_deg","raan_offset_deg","node_errors_deg"}:
        raise ValueError("Only physical design perturbations allowed; thresholds/sites/seeds are frozen")
    if len(arch["raan_deg"])!=3 or len(arch["u_deg"])!=3:raise ValueError("Base architecture requires3 initial satellites")
    phase=perturb.get("phase_offsets_deg",[0.,0.,0.]);errors=perturb.get("node_errors_deg",[0.,0.,0.])
    if len(phase)!=3 or len(errors)!=3:raise ValueError("Three phase/node offsets required")
    sats=[]
    for index in range(3):
        sats.append({"altitude_m":_number(perturb.get("altitude_m",arch.get("altitude_m",500000.))),
                     "inclination_deg":_number(perturb.get("inclination_deg",arch["inclination_deg"])),
                     "raan_deg":_angle(float(arch["raan_deg"][index])+float(perturb.get("raan_offset_deg",0))+float(errors[index])),
                     "argument_of_latitude_deg":_angle(float(arch["u_deg"][index])+float(phase[index])),"mass_kg":50.})
    for index,values in enumerate(spec.get("per_satellite_overrides",[])):
        if set(values)-{"altitude_m","inclination_deg","raan_deg","argument_of_latitude_deg","mass_kg","satellite_id"}:
            raise ValueError("Unknown satellite override")
        if index>=len(sats):sats.append(deepcopy(sats[0]))
        sats[index].update({k:(_angle(v) if k in {"raan_deg","argument_of_latitude_deg"} else _number(v)) for k,v in values.items() if k!="satellite_id"})
    kind=spec["candidate_class"]
    if kind not in {"A","A_original","B","C_future"}:raise ValueError("Search candidate class is explicit")
    if any(s["mass_kg"]!=50 for s in sats):raise ValueError("Mass is frozen50kg per satellite")
    if kind!="C_future":
        if len(sats)!=3 or len({s["inclination_deg"] for s in sats})!=1:raise ValueError("A/B retain3 satellites with common inclination")
        if len({s["raan_deg"] for s in sats})!=3:raise ValueError("A/B retain3 distinct planes")
        if kind in {"A","A_original"} and any(s["altitude_m"]!=500000. or s["inclination_deg"]!=40. for s in sats):raise ValueError("A retains500km/40degrees")
        if kind=="B" and any(not 450000<=s["altitude_m"]<=550000 or not 37<=s["inclination_deg"]<=42 for s in sats):raise ValueError("ClassB outside frozen envelope")
    return {"satellites":sorted(sats,key=lambda s:tuple(s[k] for k in sorted(s))),
            "off_nadir_max_deg":30.,"sun_elevation_min_deg":30.,"force":"frozen_j2","training_year":2025}

def design_hash(spec):return _hash(canonical_design(spec))

@lru_cache(maxsize=1)
def _noon_sso():
    # Reuse the unchanged NEW-copy reference coordinate convention, never an
    # arbitrary rotated/weakened SSO denominator. This is a candidate-only mix.
    from proposal_check import sso_planes
    return sso_planes("2025-01-01T00:00:00Z",500000.,12.,True)[0]

def starter_plan(frozen_defs):
    _rules(frozen_defs)
    return {"inclination_values_deg":list(INCLINATIONS),"inclination_controls_excluded_as_original_duplicate":[40.],
            "inclination_scan_fixed":{"altitude_m":500000.,"raan_deg":[0.,120.,240.],"u_deg":[0.,0.,0.]},
            "altitude_values_m":list(ALTITUDES),"altitude_controls_excluded_as_original_duplicate":[500000.],
            "altitude_scan_fixed":{"inclination_deg":40.,"raan_deg":[0.,120.,240.],"u_deg":[0.,0.,0.]},
            "spacing_raan_deg":[list(x) for x in SPACINGS],"common_node_rotation_deg":list(NODES),
            "common_node_alias_controls_excluded_deg":[0.,120.,240.,360.],
            "phase_triples_deg":[list(x) for x in PHASES],"combined_starter_templates":4,
            "C_future_diagnostics":["mixed_inclinations","one_noon_SSO_mixture","four_satellites"],
            "family_interleave":list(FAMILIES),"first21_policy":"Three cycles of7 families, subject only to physical duplicate exclusion; C3 and altitude/spacing cannot be starved by high-inclination rejections.",
            "after_starters":"Measured feasible-parent coordinate refinements, one new physical candidate per call.",
            "stopping":"No stopping decision here. Controller requires full starter coverage plus its frozen25+8 rule.",
            "reference_policy":"All four same-altitude fixed-LTAN SSO variants; candidate node/spacing is never applied to reference LTAN."}

def _bank():
    result=[]
    def add(family,key,spec):
        result.append(dict(spec,family=family,starter_key=key))
    for value in INCLINATIONS:
        if value!=40.:add("inclination",f"inc_{value:g}",_spec(inc=value))
    for value in ALTITUDES:
        if value!=500000.:add("altitude",f"alt_{value:g}",_spec(alt=value))
    for i,nodes in enumerate(SPACINGS):add("spacing",f"spacing_{i}",_spec(nodes=nodes))
    for value in NODES:add("node",f"node_{value:g}",_spec(nodes=tuple(value+x for x in (0.,120.,240.))))
    for i,phases in enumerate(PHASES):add("phase",f"phase_{i}",_spec(phases=phases))
    combined=[_spec(39.5,510000.,(0.,100.,230.),(0.,120.,240.)),
              _spec(39.75,490000.,(0.,90.,225.),(0.,60.,120.)),
              _spec(40.,500000.,(0.,115.,245.),(90.,90.,90.)),
              _spec(40.25,520000.,(10.,122.,235.),(0.,90.,180.))]
    for i,spec in enumerate(combined):add("combined",f"combined_{i}",spec)
    mixed=_spec(kind="C_future");mixed["per_satellite_overrides"]=[{"inclination_deg":37.5},{},{"inclination_deg":42.}]
    mixed.update(future_only=True,proposal_guard_violations=["common_inclination"],different_satellite_count=False)
    add("C_future","mixed_inclinations",mixed)
    inc,node=_noon_sso();sso=_spec(kind="C_future");sso["per_satellite_overrides"]=[{"inclination_deg":float(inc),"raan_deg":float(node)}]
    sso.update(future_only=True,proposal_guard_violations=["common_inclination"],different_satellite_count=False)
    add("C_future","one_noon_SSO_mixture",sso)
    fourth=_spec(kind="C_future");fourth["per_satellite_overrides"]=[{},{},{},{"altitude_m":500000.,"inclination_deg":40.,"raan_deg":60.,"argument_of_latitude_deg":180.,"mass_kg":50.}]
    fourth.update(future_only=True,proposal_guard_violations=["satellite_count"],different_satellite_count=True,
                  comparison_limit="4sat future probe; cannot claim a3sat SSO ratio or pass primary stopping/adoption.")
    add("C_future","four_satellites",fourth)
    return result

def _history_spec(row):
    spec=row.get("spec",row.get("proposal",row))
    if "architecture" not in spec:return None
    return dict(spec,candidate_class=spec.get("candidate_class",row.get("candidate_class")))

def _executed(row):
    if row.get("execution_status") in {"not_run","queued","running","blocked"}:return False
    numeric_checks=any(isinstance(c.get("actual"),(int,float)) for c in row.get("guard",{}).get("checks",[]))
    numeric_targets=any(isinstance(v,(int,float)) for v in row.get("targets",{}).get("components",{}).values())
    return row.get("execution_status") in {"completed","passed","geometry_completed"} or numeric_checks or row.get("guard",{}).get("status") in {"passed","failed"} or numeric_targets

def _components(row):
    value=row.get("targets",row.get("target_vector",{}))
    return value.get("components",{})

def _guard_margin(row):
    margins=[]
    for check in row.get("guard",{}).get("checks",[]):
        actual,threshold=check.get("actual"),check.get("threshold")
        if not isinstance(actual,(int,float)) or not isinstance(threshold,(int,float)):continue
        margin=(actual-threshold) if check["comparison"]==">=" else (threshold-actual)
        margins.append(margin/max(abs(threshold),1.))
    return min(margins) if margins else None

def _learning(history):
    measured=[r for r in history if _executed(r)]
    original=next((r for r in measured if (_history_spec(r) or {}).get("candidate_class")=="A_original"),None)
    baseline=_components(original) if original else {}
    feasible=[r for r in measured if r.get("guard",{}).get("status")=="passed" and (_history_spec(r) or {}).get("candidate_class") in {"A","A_original","B"}]
    def utility(row):
        values=_components(row)
        gains=[(values[k]-baseline[k])/max(abs(baseline[k]),1.) for k in TARGETS if isinstance(values.get(k),(int,float)) and isinstance(baseline.get(k),(int,float))]
        return sum(gains) if gains else 0.
    parent=max(feasible,key=lambda r:(utility(r),_guard_margin(r) if _guard_margin(r) is not None else -math.inf,str(r.get("case_id","")))) if feasible else original
    gains={}
    for key in TARGETS:
        values=[_components(r).get(key) for r in feasible];values=[v for v in values if isinstance(v,(int,float))]
        if not values:continue
        if key.startswith("ratio_"):gains[key]=(max(values)-2.5)/2.5
        elif isinstance(baseline.get(key),(int,float)):gains[key]=(max(values)-baseline[key])/max(abs(baseline[key]),1.)
    focus=min(gains,key=lambda k:(gains[k],TARGETS.index(k))) if gains else "starter_coverage_without_target_measurements"
    return parent,focus,utility

def coverage_mask(history,frozen_defs):
    bank=_bank();required={p["starter_key"]:p for p in bank};hashes={design_hash(p):p["starter_key"] for p in bank}
    completed={};attempts={f:0 for f in FAMILIES};submitted=set();measured_seen=set()
    for row in history:
        spec=_history_spec(row)
        if not spec:continue
        try:digest=design_hash(spec)
        except (ValueError,KeyError):continue
        submitted.add(digest)
        if not _executed(row):continue
        if digest in measured_seen:continue
        measured_seen.add(digest)
        family=spec.get("family",row.get("family"))
        if family in attempts:attempts[family]+=1
        if digest in hashes:completed[hashes[digest]]=row.get("case_id",spec.get("case_id"))
    byfamily={family:{"required":len([p for p in bank if p["family"]==family]),
                      "completed":len([key for key in completed if required[key]["family"]==family]),
                      "completed_cases":{key:case for key,case in completed.items() if required[key]["family"]==family}} for family in FAMILIES}
    return {"complete":len(completed)==len(bank),"required_unique_physical_starters":len(bank),"completed_unique_physical_starters":len(completed),
            "remaining_keys":[p["starter_key"] for p in bank if p["starter_key"] not in completed],"by_family":byfamily,
            "family_measured_attempts":attempts,"inclination_values":[{"value_deg":v,"status":"original_control_not_new_round" if v==40. else "completed" if f"inc_{v:g}" in completed else "not_completed","case_id":completed.get(f"inc_{v:g}")} for v in INCLINATIONS],
            "altitude_values":[{"value_m":v,"status":"original_control_not_new_round" if v==500000. else "completed" if f"alt_{v:g}" in completed else "not_completed","case_id":completed.get(f"alt_{v:g}")} for v in ALTITUDES],
            "C_future":{key:{"completed":key in completed,"case_id":completed.get(key),"future_only":True} for key in ["mixed_inclinations","one_noon_SSO_mixture","four_satellites"]},
            "submitted_physical_designs":len(submitted),"definition_object_canonical_sha256":_hash(frozen_defs),"plan":starter_plan(frozen_defs)}

def _distance(a,b):
    aa=canonical_design(a)["satellites"];bb=canonical_design(b)["satellites"]
    if len(aa)!=len(bb):return 1e6
    total=0.
    for x,y in zip(aa,bb):
        total+=abs(x["altitude_m"]-y["altitude_m"])/10000.+abs(x["inclination_deg"]-y["inclination_deg"])/.25
        for key in ["raan_deg","argument_of_latitude_deg"]:
            d=abs(x[key]-y[key])%360.;total+=min(d,360.-d)/30.
    return total

def _select_with_learning(pool,history,parent,utility):
    family=pool[0]["family"]
    measured=[r for r in history if _executed(r) and (_history_spec(r) or {}).get("family")==family]
    good=[r for r in measured if r.get("guard",{}).get("status")=="passed"]
    reference=max(good,key=lambda r:(utility(r),_guard_margin(r) if _guard_margin(r) is not None else -math.inf)) if good else parent
    center=_history_spec(reference) if reference else _spec()
    if center is None or center["candidate_class"]=="C_future":center=_spec()
    def rank(spec):
        distance=_distance(spec,center)
        # A near failed design is lower priority only when a measured feasible
        # parent exists; this changes proposal order, never acceptance limits.
        failure_penalty=sum(1./(1.+_distance(spec,_history_spec(r))) for r in measured if r.get("guard",{}).get("status")=="failed") if reference else 0.
        return (distance+2.*failure_penalty,design_hash(spec))
    return min(pool,key=rank),reference

def _refinements(parent):
    source=_history_spec(parent) if parent else None
    if not source or source["candidate_class"]=="C_future":source=_spec()
    satellites=canonical_design(source)["satellites"]
    # Put resolved parameters directly in a3sat architecture, including any
    # inherited phase/node offsets; no hidden phase seed or condition edits.
    base=_spec(satellites[0]["inclination_deg"],satellites[0]["altitude_m"],
               tuple(s["raan_deg"] for s in satellites),tuple(s["argument_of_latitude_deg"] for s in satellites))
    candidates=[]
    for change,values in [("inclination_deg",[-.125,.125,-.25,.25]),("altitude_m",[-5000.,5000.,-10000.,10000.])]:
        for delta in values:
            new=deepcopy(base);new["architecture"][change]+=delta
            new["candidate_class"]="A" if new["architecture"]["altitude_m"]==500000. and new["architecture"]["inclination_deg"]==40. else "B"
            candidates.append(new)
    for delta in [-5.,5.,-10.,10.]:
        new=deepcopy(base);new["perturbation"]={"raan_offset_deg":delta};candidates.append(new)
    for sat in range(3):
        for delta in [-15.,15.,-30.,30.]:
            new=deepcopy(base);new["architecture"]["u_deg"][sat]+=delta;candidates.append(new)
        for delta in [-5.,5.]:
            new=deepcopy(base);new["architecture"]["raan_deg"][sat]+=delta;candidates.append(new)
    for candidate in candidates:
        try:canonical_design(candidate)
        except ValueError:continue
        yield dict(candidate,family="combined",starter_key=None,refinement=True)

def next_proposal(history,frozen_defs):
    """Return exactly one fresh candidate, orNone if finite neighbors exhausted.

    Coverage describes actual measured history BEFORE this proposal. Neither
    proposal count nor history length is used to claim an executed round.
    """
    _rules(frozen_defs);history=list(history)
    if any(row.get("year",(_history_spec(row) or {}).get("year",2025))!=2025 for row in history):raise ValueError("Only2025 training history may choose proposals;2024 holdout is forbidden")
    coverage=coverage_mask(history,frozen_defs)
    submitted={design_hash(_spec())}
    for row in history:
        spec=_history_spec(row)
        if spec:
            try:submitted.add(design_hash(spec))
            except (ValueError,KeyError):pass
    bank=[p for p in _bank() if design_hash(p) not in submitted]
    parent,focus,utility=_learning(history)
    if bank:
        counts=coverage["family_measured_attempts"]
        total=sum(counts.values())
        available={p["family"] for p in bank}
        if total<21:
            # Deficit round-robin remains interleaved even if a controller
            # preloaded references or had an explicitly blocked attempt.
            family=min(available,key=lambda f:(counts[f],FAMILIES.index(f)))
        else:
            family=min(available,key=lambda f:(coverage["by_family"][f]["completed"]/coverage["by_family"][f]["required"],counts[f],FAMILIES.index(f)))
        chosen,reference=_select_with_learning([p for p in bank if p["family"]==family],history,parent,utility)
    else:
        pool=[p for p in _refinements(parent) if design_hash(p) not in submitted]
        if not pool:return None
        chosen,reference=_select_with_learning(pool,history,parent,utility)
    chosen=deepcopy(chosen);digest=design_hash(chosen)
    ancestry=reference or parent
    parent_id=ancestry.get("case_id") if ancestry else "baseline__inc40"
    margin=_guard_margin(ancestry) if ancestry else None
    evidence="측정된 보존조건 여유와 목표 격차를 반영한 이웃" if ancestry else "측정 결과가 아직 없어 고정 starter 범위를 분산 탐색"
    future=" 미래 진단이며 제안서 설계로 채택하지 않는다." if chosen["candidate_class"]=="C_future" else ""
    chosen.update(case_id=f"search_{chosen['candidate_class'].lower()}_{chosen['family']}_{digest[:12]}",
        hypothesis=f"Class {chosen['candidate_class']}: {chosen['family']}의 {evidence}을 하나 시험한다. 부모={parent_id}, 목표={focus}.{future}",
        parent_case_id=parent_id,canonical_design_sha256=digest,coverage=coverage,
        learning={"target_focus":focus,"parent_measured_guard_minimum_fractional_margin":margin,
                  "parent_target_components":_components(ancestry) if ancestry else {},
                  "evidence_case_ids":[r.get("case_id") for r in history if _executed(r) and (_history_spec(r) or {}).get("family")==chosen["family"]],
                  "training_year":2025,"holdout_used_for_proposal":False},
        frozen_invariants={"mass_kg_each":50,"off_nadir_max_deg":30,"sun_elevation_min_deg":30,"phase_seed":20261114,
                           "site_coordinates_changed":False,"SSO_denominators_changed":False},
        reference_policy="Same-altitude/count fixed-LTAN fourSSO references; no candidate RAAN/spacing transfer; C4future has different_count.")
    return chosen
