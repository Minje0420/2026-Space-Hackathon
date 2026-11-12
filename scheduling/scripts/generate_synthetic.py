"""Deterministic, explicitly synthetic scheduling cases; never alters examples.

Run from any directory with Python 3.11+: python scripts/generate_synthetic.py
Every request is standalone and carries hashes of the actual local bytes,
mission snapshot, and the unmodified 1.1.0 contract plus schemas.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from _interface.runtime import load_inputs, write_artifact, write_json
from _interface.validation import canonical_hash, contract_hash, file_hash, get_contract


def window(name, satellite, facility, start, end, cloud=0.1):
    return dict(window_id=name, satellite_id=satellite, facility_id=facility,
                start_s=start, end_s=end, off_nadir_max_deg=20,
                sun_elevation_min_deg=45, cloud_fraction=cloud)


def transition(source, destination, duration=20, energy=0.1):
    return dict(transition_id=f"move-{source['window_id']}-{destination['window_id']}",
                satellite_id=source['satellite_id'], from_window_id=source['window_id'],
                to_window_id=destination['window_id'], reference_time_s=source['start_s'],
                duration_s=duration, energy_wh=energy, peak_torque_nm=0.01,
                peak_momentum_nms=0.03)


def case(name, windows, transitions=None, capacity=10, parameters=None, tracking=None):
    satellites = sorted({w['satellite_id'] for w in windows})
    facilities = sorted({w['facility_id'] for w in windows})
    mission = dict(
        mission_id=f"synthetic-{name}", epoch_utc="2026-11-12T00:00:00Z",
        duration_s=1200, position_frame="GCRS", ground_frame="ITRS",
        quaternion_convention="Hamilton wxyz active body-to-GCRS right-handed",
        satellites=[dict(satellite_id=s, mass_kg=50, altitude_m=500000,
                         inclination_deg=40, raan_deg=i*120,
                         argument_of_latitude_deg=0) for i,s in enumerate(satellites)],
        facilities=[dict(facility_id=f, name=f"Synthetic facility {f}",
                         latitude_deg=36+i*0.01, longitude_deg=127,
                         altitude_m=0) for i,f in enumerate(facilities)],
        constraints=dict(off_nadir_max_deg=30, min_sun_elevation_deg=30,
                         stare_duration_target_s=60, stare_peak_rate_target_deg_s=0.8,
                         transition_time_target_s=[15,20], pixel_size_target_m=25),
        assumptions=dict(data="All geometry, capability, energy and risk rows are synthetic, not physical predictions.",
                         acquisition="Initial acquisition is unassessed; future suffix assumes acquisition is handled externally.",
                         energy="Budget snapshots represent baseline-only usable bus Wh; sampled minimum is used without recharge credit."))
    params = dict(algorithm="transition_aware", beam_width=128,
                  requested_duration_s=60, observation_mode="inspection",
                  observation_extra_power_w=60, max_cloud_fraction=0.5,
                  replan_time_s=0, age_scale_s=86400,
                  priority_weights=dict(base=1,risk=1,age=0,repair=5),
                  facility_priorities={f:dict(base_priority=1,risk_score=0,
                      last_observed_s=0,repair_confirmation=False) for f in facilities},
                  configuration_status="Synthetic durations, bus additional power and priorities; not validated hardware or risk data.")
    if parameters:
        params.update(deepcopy(parameters))
    if transitions is None:
        transitions = [transition(a,b) for a in windows for b in windows
                       if a['satellite_id']==b['satellite_id'] and a['window_id']!=b['window_id']]
    datasets = dict(observation_windows=windows,maneuver_estimates=transitions,
        tracking_capability=[dict(window_id=w['window_id'],
            max_tracking_s=min(60,w['end_s']-w['start_s']),pointing_error_rad=0.001,
            peak_rate_rad_s=0.01,peak_torque_nm=0.01,peak_momentum_nms=0.03) for w in windows],
        energy_budget=[dict(satellite_id=s,time_s=t,generation_w=80,
             baseline_load_w=25,soc_fraction=0.8,usable_energy_wh=capacity)
             for s in satellites for t in (0,400,800,1200)])
    if tracking is not None:
        datasets['tracking_capability']=tracking
    return dict(name=name,request=dict(schema_version="1.1.0",run_id=f"synthetic-{name}",
                module="scheduling",operation="plan",mission=mission,parameters=params,inputs={}),
                datasets=datasets, description="Synthetic contract-level scheduling case.")


def scenarios(seed=1729):
    """Data available to all algorithms is identical within every scenario."""
    rng = random.Random(seed)
    w = [window('a','sat-A','fa',100,160),window('b','sat-A','fb',100,160),
         window('c','sat-A','fc',180,240),window('d','sat-A','fd',260,320)]
    costs = [transition(w[1],w[2]),transition(w[2],w[3]),transition(w[1],w[3]),
             transition(w[0],w[2],200),transition(w[0],w[3],200)]
    trap=case('transition_trap',w,costs)
    for f,p in trap['request']['parameters']['facility_priorities'].items():
        p['base_priority']={'fa':12,'fb':4,'fc':4,'fd':1}[f]
        p['repair_confirmation']=f=='fd'
    trap['description']='Early reward 12 blocks later windows; b+c+d earn 14 including synthetic repair urgency.'
    yield trap

    w=[window(f'e{i}','sat-A',f'fe{i}',100+i*100,160+i*100) for i in range(3)]
    energy=case('energy_snapshots',w,capacity=3,
                parameters=dict(observation_extra_power_w=120))
    energy['description']='Each 60 s observation costs 2 Wh; repeated 3 Wh snapshots are never summed.'
    yield energy
    dense=deepcopy(energy)
    dense['name']='energy_snapshots_dense'
    dense['datasets']['energy_budget']=[dict(energy['datasets']['energy_budget'][0],time_s=t) for t in range(0,1201,10)]
    dense['description']='Same 3 Wh envelope and inputs, denser repeated snapshots; reward must match energy_snapshots.'
    yield dense

    w=[window(f'm{i}','sat-A',f'fm{i}',100+i*100,160+i*100) for i in range(3)]
    directional=case('missing_direction',w,[transition(w[1],w[0]),transition(w[1],w[2])])
    directional['description']='Reverse m1→m0 does not supply missing m0→m1; unevaluated costs forbid a sequence.'
    yield directional

    w=[window(f't{i}','sat-A',f'ft{i}',100+i*100,160+i*100) for i in range(4)]
    capability=case('tracking_modes',w)
    capability['datasets']['tracking_capability'][1]['max_tracking_s']=0
    capability['datasets']['tracking_capability'][2]['max_tracking_s']=30
    capability['request']['parameters']['window_parameters']={
        't3':dict(mode='quantification',requested_duration_s=45,observation_extra_power_w=80)}
    capability['description']='Zero and insufficient tracking are rejected; quantification is a declared 45 s synthetic request.'
    yield capability

    w=[]
    for s in ('sat-A','sat-B','sat-C'):
        for i in range(8):
            start=80+i*110+rng.randint(0,15)
            w.append(window(f'{s}-{i}',s,f'f-{s}-{i}',start,start+85,rng.choice([0.05,0.15,0.35,0.75])))
    multi=case('seeded_multisat',w,capacity=5.5)
    for f,p in multi['request']['parameters']['facility_priorities'].items():
        p.update(base_priority=rng.randint(1,8),risk_score=round(rng.random(),3),
                 repair_confirmation=rng.random()<0.2)
    multi['description']=f'Seed {seed}; 3 independent satellites × 8 windows, synthetic clouds/risk/repair requests and 5.5 Wh each.'
    yield multi

    w=[window(f'r{s[-1]}{i}',s,f'fr{s[-1]}{i}',150+i*120,210+i*120)
       for s in ('sat-A','sat-B') for i in range(5)]
    base=case('replan_base',w,capacity=6)
    for f,p in base['request']['parameters']['facility_priorities'].items():
        p['base_priority']=int(f[-1])+1
        p['repair_confirmation']=f.endswith('4')
    base['description']='Information snapshot before events; no future clouds/failures/SOC changes are supplied.'
    yield base
    for event in ('cloud','failure','soc','feedback'):
        updated=deepcopy(base)
        updated['name']=f'replan_{event}'
        updated['request']['parameters']['replan_time_s']=120
        updated['event']=dict(revealed_at_s=120,type=event,base_case='replan_base',
                              execution_scope='Future suffix only; no executed prefix or acquisition state is represented.')
        if event=='cloud':
            for row in updated['datasets']['observation_windows']:
                if row['window_id'] in ('rA4','rB3'):
                    row['cloud_fraction']=0.95
        elif event=='failure':
            updated['request']['parameters']['failed_window_ids']=['rA4','rB3']
        elif event=='soc':
            for row in updated['datasets']['energy_budget']:
                row['usable_energy_wh']=2.2 if row['satellite_id']=='sat-A' else 3.3
                row['soc_fraction']=0.3
        else:
            updated['datasets']['power_assessment']=dict(feasible=False,requires_replan=True,
                violations=[dict(satellite_id='sat-A',time_s=120,code='SYNTHETIC_SOC',
                    message='Synthetic failed power verify; no revised budget or successful verify is available.')],
                note='Synthetic feedback only, not a real power model result.')
        updated['description']=f'{event} information first revealed at 120 s to every algorithm; future suffix is recomputed.'
        yield updated

    w=[]
    for s in ('sat-A','sat-B','sat-C'):
        for i in range(40):
            start=100+i*110+rng.randint(0,20)
            w.append(window(f'stress-{s}-{i:02d}',s,f'sf-{s}-{i:02d}',
                            start,start+90,rng.choice([0.05,0.15,0.35,0.75])))
    stress=case('stress_120_windows',w,capacity=22)
    stress['request']['mission']['duration_s']=6000
    stress['datasets']['energy_budget']=[dict(satellite_id=s,time_s=t,generation_w=80,
             baseline_load_w=25,soc_fraction=0.8,usable_energy_wh=22)
             for s in ('sat-A','sat-B','sat-C') for t in range(0,6001,300)]
    for f,p in stress['request']['parameters']['facility_priorities'].items():
        p.update(base_priority=rng.randint(1,8),risk_score=round(rng.random(),3),
                 repair_confirmation=rng.random()<0.15)
    stress['algorithms']=['fixed_order','greedy','transition_aware']
    stress['description']=f'Seed {seed}; 120 windows, 4680 directed pair costs; approximate-method latency stress only, exact oracle deliberately skipped.'
    yield stress


def write_case(item, destination):
    target=destination/item['name']
    target.mkdir(parents=True,exist_ok=True)
    request=deepcopy(item['request'])
    request['run_id']=f"synthetic-{item['name']}"
    request['mission']['mission_id']=f"synthetic-{item['name']}"
    request['inputs']={}
    descriptors=get_contract()['artifacts']
    for artifact,data in item['datasets'].items():
        path=target/descriptors[artifact]['filename']
        write_artifact(path,artifact,data)
        alias='power_feedback' if artifact=='power_assessment' else artifact
        request['inputs'][alias]=dict(path=path.name,artifact_type=artifact,source_kind='synthetic',
            sha256=file_hash(path),mission_sha256=canonical_hash(request['mission']),
            contract_sha256=contract_hash(),source_run_id=request['run_id'])
    request_path=target/'request.json'
    write_json(request_path,request)
    load_inputs(request,request_path)
    return dict(name=item['name'],request=f"{item['name']}/request.json",
                request_sha256=file_hash(request_path),description=item['description'],
                event=item.get('event'),algorithms=item.get('algorithms',
                    ['fixed_order','greedy','transition_aware','exact']))


def generate(destination=ROOT/'synthetic',seed=1729):
    destination=Path(destination).resolve()
    if not destination.is_relative_to(ROOT):
        raise ValueError('Synthetic output must remain inside the scheduling folder')
    destination.mkdir(parents=True,exist_ok=True)
    entries=[write_case(item,destination) for item in scenarios(seed)]
    manifest=dict(schema_version='1.1.0',generator='scripts/generate_synthetic.py',
                  generator_sha256=file_hash(Path(__file__)),seed=seed,
                  contract_sha256=contract_hash(),source_kind='synthetic',cases=entries,
                  scope='Synthetic scheduling behavior only; geometry, physical success and power feasibility are unverified.')
    write_json(destination/'suite.json',manifest)
    return destination/'suite.json'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'synthetic')
    parser.add_argument('--seed',type=int,default=1729)
    args=parser.parse_args()
    path=generate(args.output,args.seed)
    print(f'Generated {path}')


if __name__=='__main__':
    main()
