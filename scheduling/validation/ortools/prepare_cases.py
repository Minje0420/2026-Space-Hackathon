"""Create separate external-validation cases, preserving all existing fixtures."""
from copy import deepcopy
import argparse
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from _interface.runtime import load_inputs, write_artifact, write_json
from _interface.validation import canonical_hash, contract_hash, file_hash, get_contract, load_json
from scripts.generate_synthetic import case, transition, window

BASE=Path(__file__).resolve().parent/'cases'


def write_synthetic(item, name=None, quantization=None, validation=None):
    name=name or item['name']; target=BASE/name; target.mkdir(parents=True,exist_ok=True)
    request=deepcopy(item['request']); request['inputs']={}
    for kind,rows in item['datasets'].items():
        path=target/get_contract()['artifacts'][kind]['filename']; write_artifact(path,kind,rows)
        alias='power_feedback' if kind=='power_assessment' else kind
        request['inputs'][alias]=dict(path=path.name,artifact_type=kind,source_kind='synthetic',sha256=file_hash(path),
            mission_sha256=canonical_hash(request['mission']),contract_sha256=contract_hash(),source_run_id=request['run_id'])
    path=target/'plan_request.json'; write_json(path,request); load_inputs(request,path)
    return wrapper(name,path,quantization=quantization,validation=validation,
                   lineage=dict(source_kind='synthetic',description=item['description']))


def wrapper(name,request_path,quantization=None,validation=None,lineage=None):
    request=load_json(request_path)
    value=dict(validation_schema_version='1.0',case_id=name,run_id=request['run_id'],
        plan_request=dict(path=request_path.name,sha256=file_hash(request_path)),
        quantization=quantization or dict(time_step_s=0.1,energy_step_wh=0.0001,reward_scale=1000000),
        solver=dict(time_limit_s=15,workers=1,random_seed=1729),
        validation={**dict(exact_max_windows_per_satellite=9,max_search_nodes=1000000,beam_width=128,
                        expected_cp_sat_status='OPTIMAL'),**(validation or {})},lineage=lineage or {})
    path=request_path.parent/'verification.json'; write_json(path,value)
    return dict(case_id=name,path=path.relative_to(BASE.parent).as_posix(),sha256=file_hash(path))


def prepare(v4_snapshot=None):
    BASE.mkdir(parents=True,exist_ok=True); entries=[]
    w=[window('a','sat-A','fa',100,160),window('b','sat-A','fb',100,160),window('c','sat-A','fc',180,240)]
    small=case('small_exact',w)
    for fid,data in small['request']['parameters']['facility_priorities'].items(): data['base_priority']={'fa':3,'fb':5,'fc':4}[fid]
    small['description']='Independent small optional-window selection with overlapping alternatives and a directed transition.'
    entries.append(write_synthetic(small))
    w=[window('edge-a','sat-A','same-facility',10,10.21),window('edge-b','sat-A','same-facility',10.5,10.71)]
    boundary=case('maneuver_boundary',w,[transition(w[0],w[1],0.3,0.0001)],
                  parameters=dict(requested_duration_s=0.2,observation_extra_power_w=20))
    boundary['description']='Two distinct accesses to the same facility fit an exact 0.3 s gap; facility repetition remains allowed.'
    entries.append(write_synthetic(boundary))
    rounded=deepcopy(boundary); rounded['name']='conservative_rounding'; rounded['request']['run_id']='synthetic-conservative-rounding'
    rounded['datasets']['observation_windows'][1].update(start_s=10.49,end_s=10.699)
    rounded['datasets']['tracking_capability'][1]['max_tracking_s']=0.2
    rounded['datasets']['maneuver_estimates'][0]['duration_s']=0.29
    rounded['description']='Ceil-start/floor-end removes a near-boundary alternative; original Decimal and quantized optima are reported separately.'
    entries.append(write_synthetic(rounded))
    shortage=case('power_shortage',[window('p0','sat-A','f0',100,160),window('p1','sat-A','f1',200,260)],
                  capacity=0.5,parameters=dict(observation_extra_power_w=60))
    shortage['description']='Each exposure needs 1 Wh, capacity is 0.5 Wh; empty optional plan is OPTIMAL, not INFEASIBLE.'
    entries.append(write_synthetic(shortage))
    cloud=deepcopy(small); cloud['name']='cloud_exclusion'
    cloud['datasets']['observation_windows'][1]['cloud_fraction']=0.9
    cloud['description']='High-reward window excluded by the same available cloud information for every method.'
    entries.append(write_synthetic(cloud))
    none=deepcopy(small); none['name']='no_eligible'
    for row in none['datasets']['tracking_capability']: row['max_tracking_s']=0
    none['description']='No eligible exposure; zero-observation optional schedule is feasible and OPTIMAL.'
    entries.append(write_synthetic(none))
    impossible=deepcopy(none); impossible['name']='mandatory_infeasible'
    impossible['description']='Validation-only mandatory window a has zero tracking; genuinely INFEASIBLE, production has no mandatory constraint.'
    entries.append(write_synthetic(impossible,validation=dict(mandatory_window_ids=['a'],expected_cp_sat_status='INFEASIBLE')))
    repair=deepcopy(small); repair['name']='post_repair_priority'
    repair['request']['parameters'].update(replan_time_s=90)
    repair['request']['parameters']['facility_priorities']['fa']['repair_confirmation']=True
    repair['description']='Synthetic repair confirmation request revealed at90 s changes choice from base5 to base3+repair5.'
    entries.append(write_synthetic(repair))
    missing=deepcopy(small); missing['name']='missing_direction'
    missing['datasets']['maneuver_estimates']=[transition(w1,w0) for w0,w1 in
        [(missing['datasets']['observation_windows'][0],missing['datasets']['observation_windows'][2])]]
    missing['description']='Only reverse adjacency is evaluated; missing forward cost cannot be supplied by a nonadjacent pair or a dummy arc.'
    entries.append(write_synthetic(missing))
    unequal=deepcopy(small); unequal['name']='adjacent_cost_only'
    wa,wb,wc=unequal['datasets']['observation_windows']; wb.update(start_s=170,end_s=230); wc.update(start_s=240,end_s=300)
    unequal['datasets']['maneuver_estimates']=[transition(wa,wb,10,0.1),transition(wb,wc,10,0.1),transition(wa,wc,1000,9)]
    unequal['description']='a→c is expensive but nonadjacent when a,b,c are selected; only adjacent arcs charge maneuver time and energy.'
    entries.append(write_synthetic(unequal))
    # Genuine pinned v4 handoff: preserve original mission/run IDs and byte-copy
    # input artifacts; no synthetic substitutions for missing handoff data.
    snapshot=Path(v4_snapshot).resolve() if v4_snapshot else ROOT.parent/'outputs/qualified_design_isolated_v4/execution_snapshot_1/methane_project/outputs'
    for design in ('control_500km','design_650km'):
        name='v4_'+design; original=snapshot/design/'requests/scheduling.json'
        if not original.exists():
            entries.append(dict(case_id=name,status='not_run',reason='Pinned genuine v4 request missing',expected_path=str(original))); continue
        request=load_json(original); _,datasets,provenance=load_inputs(request,original)
        target=BASE/name; target.mkdir(parents=True,exist_ok=True)
        copied=deepcopy(request)
        for alias,reference in copied['inputs'].items():
            source=(original.parent/reference['path']).resolve(); path=target/source.name
            shutil.copyfile(source,path); reference['path']=path.name; reference['sha256']=file_hash(path)
        local=target/'plan_request.json'; write_json(local,copied); load_inputs(copied,local)
        entries.append(wrapper(name,local,lineage=dict(source_kind='derived',original_request_path=str(original),
            original_request_sha256=file_hash(original),mission_sha256=canonical_hash(request['mission']),
            design=design,original_inputs={r['name']:r['sha256'] for r in provenance},
            note='Genuine frozen v4 handoff; 500km control and 650km design are separate cases. Physical qualification is outside CP-SAT.')))
    path=BASE.parent/'suite.json'; write_json(path,dict(validation_schema_version='1.0',cases=entries,
        generator_sha256=file_hash(Path(__file__)),contract_sha256=contract_hash()))
    print(f'Prepared {len(entries)} cases: {path}')
    return path


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--v4-snapshot',type=Path,
        help='Read-only v4 outputs folder containing control_500km and design_650km; missing handoffs are reported not_run')
    prepare(parser.parse_args().v4_snapshot)
