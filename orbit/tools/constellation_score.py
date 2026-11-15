"""Explicit preservation guards and transparent target comparisons."""
from statistics import median
import math

PRIMARY='K68_origin_lat0.0_lon0.0'

def measurements(summary,quality,altitude):
    primary=summary['sites'][PRIMARY];annual=primary['point']['year'];const=primary['constellation']['year']
    passes=const['tiers']['any']['passes'];latency=const['latency']['pooled_equal_site_uniform_time']
    n8=summary['sites']['N8_sites']['point']['year']['per_site']
    values={'case_id':summary['case_id'],'candidate_class':summary['candidate_class'],'year':summary['year'],
        'satellite_count':summary.get('satellite_count',3) if summary['candidate_class']!='C_future' else summary['satellite_count'],
        'point_year':annual['aggregate']['p_mean_per_day'],'point_year_count':annual['aggregate']['p_count_total'],
        'site_days_two':annual['aggregate']['p_days_at_least_two']['count'],
        'point_spring':primary['point']['spring']['aggregate']['p_mean_per_day'],
        'point_summer':primary['point']['summer']['aggregate']['p_mean_per_day'],
        'pass_year':passes['per_day'],'pass_year_count':passes['count'],
        'days_one':passes['days_at_least_one']['count'],'days_two':passes['days_at_least_two']['count'],
        'longest_zero':passes['longest_zero_run_dates'],'mean_pass_visible_s':passes['visible_time_s']['mean'],
        'half_pass_count':const['tiers']['50_percent']['passes']['count'],
        'latency_median_s':latency['median_s'],'latency_p90_s':latency['p90_s'],'latency_max_s':latency['maximum_s'],
        'latency_status':latency['status'],'N8':{r['facility_id']:r['p_per_day'] for r in n8},
        'dwell60_percent':quality.get('K63_dwell_ge60_percent'),
        'peak_fixed_raw_deg_s':quality.get('maximum_raw_fixed_north_deg_s'),
        'altitude_min_m':altitude.get('guard_minimum_m'),'altitude_max_m':altitude.get('guard_maximum_m'),
        'altitude_status':altitude.get('status'),'source_quality':quality,'source_altitude':altitude}
    for month in [1,11,12]:
        name=f'm_{month:02d}'
        values[name+'_pass_count']=primary['constellation'][name]['tiers']['any']['passes']['count']
        values[name+'_point_count']=primary['point'][name]['aggregate']['p_count_total']
    return values

def median_measurements(values):
    values=list(values)
    if len(values)!=30:raise ValueError('Exactly30 paired phase results required')
    result={};skip={'case_id','candidate_class','year','N8','source_quality','source_altitude','latency_status','altitude_status'}
    for key in values[0]:
        if key in skip:continue
        group=[v.get(key) for v in values]
        result[key]=median(group) if all(isinstance(x,(int,float)) and math.isfinite(x) for x in group) else None
    result['N8']={fid:median(v['N8'][fid] for v in values) for fid in values[0]['N8']}
    result.update(case_id='median30',candidate_class=values[0]['candidate_class'],year=values[0]['year'],
        phase_cases=[v['case_id'] for v in values],latency_status='exact' if all(v['latency_status']=='exact' for v in values) else 'partly_censored',
        altitude_status='passed' if all(v['altitude_status']=='passed' for v in values) else 'review_required')
    return result

def preservation_guards(candidate,baseline,*,nominal_altitude_m,phase_median=False):
    checks=[]
    def add(name,actual,reference,threshold,op):
        known=actual is not None and threshold is not None
        passed=known and (actual>=threshold if op=='>=' else actual<=threshold)
        checks.append({'guard':name,'actual':actual,'baseline':reference,'threshold':threshold,'comparison':op,
            'status':'passed' if passed else 'failed' if known else 'pending'})
    for name in ['point_year','point_spring','point_summer','pass_year']:add(name,candidate.get(name),baseline[name],.98*baseline[name],'>=')
    for name in ['days_one','days_two']:add(name,candidate.get(name),baseline[name],baseline[name]-4,'>=')
    add('longest_zero',candidate.get('longest_zero'),baseline['longest_zero'],baseline['longest_zero']+1,'<=')
    add('mean_pass_visible_s',candidate.get('mean_pass_visible_s'),baseline['mean_pass_visible_s'],100.,'>=')
    for fid,value in baseline['N8'].items():add('N8:'+fid,candidate['N8'].get(fid),value,.95*value,'>=')
    add('dwell60_percent',candidate.get('dwell60_percent'),baseline['dwell60_percent'],baseline['dwell60_percent']-2.,'>=')
    add('peak_fixed_raw_deg_s',candidate.get('peak_fixed_raw_deg_s'),baseline.get('peak_fixed_raw_deg_s'),2.5,'<=')
    add('nominal_altitude_lower_m',nominal_altitude_m,None,450000.,'>=')
    add('nominal_altitude_upper_m',nominal_altitude_m,None,550000.,'<=')
    add('geometric_altitude_lower_m',candidate.get('altitude_min_m'),baseline.get('altitude_min_m'),449999.,'>=')
    add('geometric_altitude_upper_m',candidate.get('altitude_max_m'),baseline.get('altitude_max_m'),550001.,'<=')
    failed=[c['guard'] for c in checks if c['status']=='failed'];pending=[c['guard'] for c in checks if c['status']=='pending']
    return {'status':'failed' if failed else 'pending' if pending else 'passed','candidate_class':candidate['candidate_class'],
        'scope':f"median30_matched_phases_{candidate['year']}" if phase_median else f"nominal{candidate['year']}",'checks':checks,'failed':failed,'pending':pending,
        'lifetime_guard':'pending_Stage3_25year_check','adoption_status':'not_adopted_until_all_physical_and_holdout_checks'}

def target_vector(values,SSO):
    point=sorted(SSO,key=lambda s:(-s['point_year'],s['case_id']))[0]
    passes=sorted(SSO,key=lambda s:(-s['pass_year'],s['case_id']))[0]
    vector={key:float(values[key]) for month in [1,11,12] for key in [f'm_{month:02d}_pass_count',f'm_{month:02d}_point_count']}
    same_count=(values.get('satellite_count',3)==point.get('satellite_count',3)==passes.get('satellite_count',3))
    vector.update(ratio_point=values['point_year']/point['point_year'] if same_count and point['point_year'] else None,
        ratio_pass=values['pass_year']/passes['pass_year'] if same_count and passes['pass_year'] else None,
        site_days_two=values.get('site_days_two'),
        negative_latency_median_s=-values['latency_median_s'] if values.get('latency_median_s') is not None else None,
        negative_latency_p90_s=-values['latency_p90_s'] if values.get('latency_p90_s') is not None else None,
        half_pass_count=float(values['half_pass_count']))
    return {'components':vector,'candidate_class':values['candidate_class'],'case_id':values['case_id'],
        'ratio_comparability':'same_spacecraft_count' if same_count else 'different_spacecraft_count_no_T2_claim',
        'SSO_point_denominator':{'case_id':point['case_id'],'count':point.get('point_year_count'),'per_day':point['point_year']},
        'SSO_pass_denominator':{'case_id':passes['case_id'],'count':passes.get('pass_year_count'),'per_day':passes['pass_year']}}

def improves(vector,record):
    improved=[]
    for key,value in vector.items():
        if value is None:continue
        old=record.get(key)
        tolerance=.01 if 'latency' in key else 1e-12
        if old is None or value>old+tolerance:improved.append(key)
    return improved
