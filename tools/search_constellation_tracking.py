"""Prescribed650km constellation screening with unchanged105s/rate criteria.

Kinematic screening and a resource-disjoint assignment are not substitutes for
the actual ADCS, scheduling and power-verify runs. No global optimality claim.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
import sys
import time

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from interface_sdk.runtime import write_json
from interface_sdk.validation import canonical_hash,contract_hash,file_hash,validate_json
from orbit.src.model import AccessAnalysis
from adcs.src.geometry import Ephemeris,Reference
from tools.search_qualified_designs import make_request,sparse_ephemeris,rate_runs

CONFIGURATIONS=[
    ('control_120deg',[0.,120.,240.],[0.,0.,0.]),
    ('same_plane_phased',[0.,0.,0.],[0.,120.,240.]),
    ('close_planes_1deg',[0.,1.,2.],[0.,0.,0.]),
    ('close_planes_3deg',[0.,3.,6.],[0.,0.,0.]),
    ('close_planes_5deg',[0.,5.,10.],[0.,0.,0.]),
    ('close_planes_15deg',[0.,15.,30.],[0.,0.,0.]),
]


def pack_two_per_facility(rows,exposure_s,guard_s=.02,transition_allowance_s=60.):
    """Find an example disjoint assignment, no completeness/optimality claim.

    Try earliest candidate exposure in each guarded qualifying interval. Keep
    60s between exposures on one satellite; actual transitions are not solved.
    """
    facilities=sorted({row['facility_id'] for row in rows})
    # Distinct temporal opportunities are facility union components. Different
    # satellites looking at the same target in the same pass are not two revisits.
    components={}
    for facility in facilities:
        number=-1;end=float('-inf')
        for row in sorted((r for r in rows if r['facility_id']==facility),key=lambda r:r['start_s']):
            if row['start_s']>end:
                number+=1;end=row['end_s']
            else:
                end=max(end,row['end_s'])
            components[row['window_id']]=f'{facility}:union-access-{number}'
    candidates=[]
    for row in rows:
        for a,b in row['rate_qualified_intervals_s']:
            a+=guard_s; b-=guard_s
            if b-a+1e-9>=exposure_s:
                candidates.append({'source_window_id':row['window_id'],'satellite_id':row['satellite_id'],
                    'facility_id':row['facility_id'],'start_s':a,'end_s':a+exposure_s,
                    'duration_s':exposure_s,'available_end_s':b,
                    'facility_access_component':components[row['window_id']],
                    'parent_conservative_peak_rate_deg_s':row['conservative_peak_rate_deg_s']})
    candidates.sort(key=lambda c:(c['start_s'],c['satellite_id'],c['facility_id']))
    byfac={facility:[r for r in candidates if r['facility_id']==facility] for facility in facilities}
    attempts=0
    def visit(index,chosen):
        nonlocal attempts
        attempts+=1
        if attempts>100000:return None
        if index==len(facilities):return chosen
        facility=facilities[index]
        for pair in combinations(byfac[facility],2):
            if pair[0]['facility_access_component']==pair[1]['facility_access_component']:continue
            trial=chosen+list(pair)
            grouped={}
            for item in trial:grouped.setdefault(item['satellite_id'],[]).append(item)
            valid=True
            for items in grouped.values():
                items.sort(key=lambda item:item['start_s'])
                if any(a['end_s']+transition_allowance_s>b['start_s'] for a,b in zip(items,items[1:])):
                    valid=False;break
            if valid:
                result=visit(index+1,trial)
                if result is not None:return result
        return None
    answer=visit(0,[])
    return {'found':answer is not None,'exposure_s':exposure_s,'target_per_facility':2,
       'transition_allowance_s':transition_allowance_s,'inside_geometry_edge_guard_s':guard_s,
       'search_nodes':attempts,'observations':sorted(answer or [],key=lambda o:o['start_s']),
       'scope':'Examplekinematic/resource-disjoint assignment using2distinctfacilityunionaccesscomponents; simultaneousduplicateviewsarenotrevisits. ActualADCS/transitions/powerandschedulerstillrequired. Earliest-slotsearchisnotaproofofinfeasibility.'}


def evaluate(name,raans,phases,output,reference_step):
    directory=output/name; directory.mkdir()
    request=make_request(650.,name+'-'+output.name)
    mission=request['mission']; mission['mission_id']='qualified-constellation-'+name+'-v1'
    for satellite,raan,phase in zip(mission['satellites'],raans,phases):
        satellite['raan_deg']=raan;satellite['argument_of_latitude_deg']=phase
    mission['assumptions']['constellation']=f'Declaredredesign650km;RAAN{raans};initialu{phases};same3satcount;notoriginal120degreearchitectureexceptcontrol.'
    mission['assumptions']['screening']='Strict0.8deg/s,safetyfactor1.15;105sexposureand80sfallback;kinematiconly.'
    validate_json(request,'request.schema.json');write_json(directory/'orbit_request.json',request)
    tick=time.perf_counter(); analysis=AccessAnalysis(request);windows=analysis.windows()
    satellites={s['satellite_id']:s for s in mission['satellites']}
    facilities={f['facility_id']:f for f in mission['facilities']}
    rows=[]
    for window in windows:
        sat=satellites[window['satellite_id']];fac=facilities[window['facility_id']]
        a,b=window['start_s'],window['end_s']
        eph=Ephemeris(sparse_ephemeris(analysis,sat,a,b),sat['satellite_id'])
        ref=Reference(eph,fac,mission,{'earth_rotation_model':'iau2006_2000a',
            'reference_step_s':reference_step,'frame_interpolation_step_s':10.,'roll_reference':'parallel_transport'},
            time_range=(max(float(eph.t[0]),a-.2),min(float(eph.t[-1]),b+.2)))
        mask=(ref.t>=a)&(ref.t<=b); times=np.unique(np.r_[a,ref.t[mask],b])
        rates=np.rad2deg(np.linalg.norm(np.vstack([ref(float(t))[1] for t in times]),axis=1))*1.15
        runs=rate_runs(times,rates,.8,reference_step)
        longest=max((end-start-.04 for start,end in runs),default=0.)
        rows.append({**window,'geometric_duration_s':b-a,'conservative_peak_rate_deg_s':float(rates.max()),
           'rate_qualified_intervals_s':runs,'longest_guarded_rate_qualified_s':max(0.,float(longest)),
           'kinematic_ge80s':bool(longest>=80.),'kinematic_ge105s':bool(longest>=105.)})
    sample_t=np.unique(np.r_[np.arange(0.,mission['duration_s'],60.),mission['duration_s']])
    states={sat['satellite_id']:analysis.propagator.state(sat,sample_t) for sat in mission['satellites']}
    pairs=[]
    for first,second in combinations(states,2):
        distance=np.linalg.norm(states[first][:,:3]-states[second][:,:3],axis=1)
        index=int(np.argmin(distance))
        relative_speed=np.linalg.norm(states[first][:,3:]-states[second][:,3:],axis=1)
        pairs.append({'satellite_pair':[first,second],'sampled_min_separation_m':float(distance[index]),
          'time_s_at_sampled_min':float(sample_t[index]),'sampled_max_relative_speed_m_s':float(relative_speed.max())})
    counts={fac:{sat:{'geometric':sum(r['facility_id']==fac and r['satellite_id']==sat for r in rows),
                     'kinematic_ge80s':sum(r['facility_id']==fac and r['satellite_id']==sat and r['kinematic_ge80s'] for r in rows),
                     'kinematic_ge105s':sum(r['facility_id']==fac and r['satellite_id']==sat and r['kinematic_ge105s'] for r in rows)}
                 for sat in satellites} for fac in facilities}
    result={'case':name,'request_sha256':file_hash(directory/'orbit_request.json'),
       'mission_sha256':canonical_hash(mission),'parameters_sha256':canonical_hash(request['parameters']),
       'contract_sha256':contract_hash(),'raans_deg':raans,'initial_phases_deg':phases,
       'geometric_window_count':len(windows),'per_facility_satellite_counts':counts,
       'kinematic_ge80_window_count':sum(r['kinematic_ge80s'] for r in rows),
       'kinematic_ge105_window_count':sum(r['kinematic_ge105s'] for r in rows),
       'sampled_separation':{'sample_step_s':60.,'pairs':pairs,
           'minimum_m':min((r['sampled_min_separation_m'] for r in pairs),default=None),
           'scope':'Samplednominal1dayseparationonly;notcontinuouscollision/conjunctionanalysis;noorbitcovariance,launchdispersion,stationkeepingorlongtermdrift.'},
       'example_105s_assignment':pack_two_per_facility(rows,105.),
       'example_80s_assignment':pack_two_per_facility(rows,80.),
       'windows':rows,'elapsed_s':time.perf_counter()-tick,
       'frames':analysis.frames.metadata(),'propagation':analysis.propagator.metadata()}
    write_json(directory/'screening.json',result)
    with (directory/'geometric_windows.csv').open('w',encoding='utf8',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=list(windows[0]) if windows else ['window_id']);writer.writeheader();writer.writerows(windows)
    print(f'{name}: windows{len(windows)},>=105s{result["kinematic_ge105_window_count"]},2perfacilityassignment={result["example_105s_assignment"]["found"]},sampledmin={result["sampled_separation"]["minimum_m"]:.1f}m,{result["elapsed_s"]:.2f}s',flush=True)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--reference-step-s',type=float,default=.1)
    args=parser.parse_args()
    if not 0<args.reference_step_s<=.2:raise ValueError('Reference step must be in(0,.2]')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    output=(ROOT/(args.output or Path('outputs')/('constellation_tracking_'+stamp))).resolve()
    if not output.is_relative_to(ROOT):raise ValueError('Output outsideproject')
    output.mkdir(parents=True,exist_ok=False)
    used=[Path(__file__),ROOT/'tools/search_qualified_designs.py',
          *[ROOT/'orbit/src'/name for name in ['model.py','dynamics.py','frames.py']],
          *[ROOT/'adcs/src'/name for name in ['geometry.py','dynamics.py','frames.py']]]
    source_hashes={p.relative_to(ROOT).as_posix():file_hash(p) for p in used}
    started=time.perf_counter();cases=[]
    for name,raans,phases in CONFIGURATIONS:
        cases.append(evaluate(name,raans,phases,output,args.reference_step_s))
        write_json(output/'summary.json',{'status':'running','cases':cases,'source_sha256':source_hashes})
    summary={'status':'completed','scope':'Prescribedconstellationkinematicscreen,notoptimizedglobalconstellationoractualtracking/schedulecertification',
       'altitude_km':650.,'satellites':3,'inclination_deg':40.,'rate_limit_deg_s':.8,'cost_safety_factor':1.15,
       'roll_reference':'parallel_transport','off_nadir_max_deg':30.,'min_sun_elevation_deg':30.,
       'duration_days':1.,'facility_source':'synthetic2targets','cases':cases,
       'source_sha256':source_hashes,'source_changed_during_run':[name for name,digest in source_hashes.items() if file_hash(ROOT/name)!=digest],
       'elapsed_s':time.perf_counter()-started,
       'tradeoffs':'650kmchangesoriginal500kmdesign;fixedopticsnadirpixelapproximately32.5m;parallelrollrequirespayloadfreedom;closeplanesrequiredeployment/conjunction/stationkeepinganalysis;nogeneral2perdayor2.5xSSOclaim.'}
    write_json(output/'summary.json',summary)
    flat=[]
    for case in cases:
        for facility,counts in case['per_facility_satellite_counts'].items():
            flat.append({'case':case['case'],'facility_id':facility,
                'geometric_windows':sum(c['geometric'] for c in counts.values()),
                'kinematic_ge80_windows':sum(c['kinematic_ge80s'] for c in counts.values()),
                'kinematic_ge105_windows':sum(c['kinematic_ge105s'] for c in counts.values()),
                'example_joint_2x105_per_facility':case['example_105s_assignment']['found'],
                'sampled_min_separation_m':case['sampled_separation']['minimum_m'],'elapsed_s':case['elapsed_s']})
    with (output/'summary.csv').open('w',encoding='utf8',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=list(flat[0]));writer.writeheader();writer.writerows(flat)
    print(f'Completed{len(cases)}declaredcases:{output}',flush=True)


if __name__=='__main__':main()
