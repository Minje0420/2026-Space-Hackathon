"""Combine immutable maintenance and actual nine-grid lifetime results."""
from pathlib import Path
import argparse
import json
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import constellation_gmat as g


def run(root,label='original'):
    root=g.verify_gates(root);g.configure_environment(root);base=root/'stage3'/label;cases=[];missing=[]
    for area in [.15,.25,.5]:
        for flux in [100,150,200]:
            path=base/'maintenance/365d'/f'A{area:g}_F{flux:g}'/'MAINTENANCE_COMPLETED.json'
            if not path.exists():missing.append(path.relative_to(root).as_posix());continue
            item=json.loads(path.read_text());checkpoint=json.loads((path.parent/'CHECKPOINT.json').read_text())
            if item['partial_duration_prototype'] or item['days']!=365:raise ValueError('Partial prototype cannot be an annual maintenance budget')
            impulses=checkpoint['maneuvers'];record=dict(item)
            record.update(summary_path=path.relative_to(root).as_posix(),summary_sha256=g.sha256(path),
                          constellation_delta_v_m_s=sum(item['delta_v_per_satellite_m_s'].values()),
                          impulsive_maneuver_count=len(impulses),largest_individual_impulse_m_s=max([v['delta_v_m_s'] for v in impulses],default=0.),
                          constellation_ideal5year_propellant_kg={str(isp):sum(v[str(isp)] for v in item['ideal5year_propellant_kg'].values()) for isp in [60,220,1000]})
            cases.append(record)
    complete=len(cases)==9 and not missing;status='not_run' if not complete else 'passed' if all(v['status']=='passed' for v in cases) else 'failed'
    summary={'status':status,'execution_status':'passed' if complete and all(v['execution_status']=='passed' for v in cases) else 'not_run',
             'design':label,'days':365,'expected_force_scenarios':9,'actual_completed_force_scenarios':len(cases),'cases':cases,'missing':missing,
             'all9_daily_mean_a_and_RAAN_holding_passed':all(v['controller_holding_passed'] for v in cases) if complete else None,
             'all9_actual_WGS84_height_guard_passed':all(v['geometric_450_550km_pass'] for v in cases) if complete else None,
             'force_mass_model':'50kg constant throughout actual maintenance propagation; no production tank depletion.',
             'ideal_fuel_model':'Per satellite m0=50kg INITIAL WET MASS; m_prop=m0*(1-exp(-5*annual_delta_v/(9.80665*Isp))). Not fuel additional to50kg dry mass, not an actual five-year mass-depleting run.',
             'phase_holding_tested':False,'minimum_delta_v_claim':False,'controller':'Demonstrated nonoptimal direct impulsive mean-a/RAAN feedback; hardware thrust and maneuver-time imaging availability not certified.',
             'upkeep_method_sha256':g.sha256(root/'control/UPKEEP_METHOD.json'),
             'implementation_addendum_sha256':g.sha256(root/'control/UPKEEP_IMPLEMENTATION_ADDENDUM.json'),
             'limitations':['RAAN spacing maintenance does not retain argument of latitude/along-track phase.',
                            'Free-J2 performance, free-full-force90day performance and controlled maintenance cost are separate traces.',
                            'Maintenance-band pass does not prove the geometric phase gain survives maneuvers.',
                            'Fixed9 weather/area scenarios are sensitivity cases, not probabilities or future-weather forecasts.']}
    if complete:
        summary['constellation_annual_delta_v_range_m_s']=[min(v['constellation_delta_v_m_s'] for v in cases),max(v['constellation_delta_v_m_s'] for v in cases)]
        summary['constellation_ideal5year_fuel_range_kg']={str(isp):[min(v['constellation_ideal5year_propellant_kg'][str(isp)] for v in cases),max(v['constellation_ideal5year_propellant_kg'][str(isp)] for v in cases)] for isp in [60,220,1000]}
    target=base/('MAINTENANCE_FULL_GRID_SUMMARY.json' if complete else 'MAINTENANCE_FULL_GRID_PENDING.json')
    if target.exists():
        if g.canonical(json.loads(target.read_text()))!=g.canonical(summary):raise ValueError('Existing maintenance summary differs; preserve the record')
    else:g.save_json(target,summary)
    life=base/'COAST_FULL_GRID_SUMMARY.json'
    if complete and life.exists():
        lifetime=json.loads(life.read_text());combined={'status':'passed' if status=='passed' and lifetime['status']=='passed' and lifetime['all9_25year_guard_passed'] else 'failed',
            'maintenance_summary':{'path':target.relative_to(root).as_posix(),'sha256':g.sha256(target),'status':status},
            'actual_lifetime_summary':{'path':life.relative_to(root).as_posix(),'sha256':g.sha256(life),'status':lifetime['status']},
            'maintenance_all9_holding_passed':summary['all9_daily_mean_a_and_RAAN_holding_passed'],
            'maintenance_all9_geodetic_height_passed':summary['all9_actual_WGS84_height_guard_passed'],
            'actual_lifetime_all9_25year_guard_passed':lifetime['all9_25year_guard_passed'],
            'actual_lifetime_all9_5year_benchmark_passed':lifetime['all9_5year_benchmark_passed'],
            'scope':'Actual representative-state no-thrust lifetime plus independent annual controlled-budget experiment; not a five-year maintained terminal-state disposal certification or controlled-access validation.'}
        result=base/'STAGE3_COMBINED_SUMMARY.json'
        if result.exists():
            if g.canonical(json.loads(result.read_text()))!=g.canonical(combined):raise ValueError('Existing combined summary differs')
        else:g.save_json(result,combined)
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True);p.add_argument('--label',default='original');a=p.parse_args();x=run(a.root,a.label);print(json.dumps({'status':x['status'],'completed':x['actual_completed_force_scenarios']}));raise SystemExit(0 if x['status']=='passed' else 1)
