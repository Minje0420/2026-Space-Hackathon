"""Additional conservative matched-phase preservation gate; frozen prelaunch."""
from statistics import median
import math

CRITERIA={"ratio_minimum":{"point_year":.98,"point_spring":.98,"point_summer":.98,"pass_year":.98},
          "N8_each_point_ratio_minimum":.95,
          "difference_minimum":{"days_one":-4,"days_two":-4,"dwell60_percent":-2},
          "difference_maximum":{"longest_zero":1}}

def finite(x):return isinstance(x,(int,float)) and math.isfinite(x)

def evaluate_paired_guards(candidates,originals,criteria=None):
    criteria=criteria or CRITERIA
    if criteria!=CRITERIA:raise ValueError('Matched-phase thresholds are frozen before production')
    if len(candidates)!=30 or len(originals)!=30:raise ValueError('Exactly30 matched phase realizations required')
    N8=set(originals[0]['N8'])
    if any(set(row['N8'])!=N8 for row in originals+candidates):raise ValueError('Matched phases must preserve every frozenN8 point')
    rows=[]
    for index,(candidate,original) in enumerate(zip(candidates,originals)):
        ratios={};differences={};inputs={}
        for key in criteria['ratio_minimum']:
            numerator,denominator=candidate.get(key),original.get(key)
            inputs[key]={'candidate':numerator,'original':denominator}
            ratios[key]=numerator/denominator if finite(numerator) and finite(denominator) and denominator>0 else None
        for fid in sorted(N8):
            numerator,denominator=candidate['N8'][fid],original['N8'][fid]
            inputs['N8:'+fid]={'candidate':numerator,'original':denominator}
            ratios['N8:'+fid]=numerator/denominator if finite(numerator) and finite(denominator) and denominator>0 else None
        for key in sorted(criteria['difference_minimum'].keys()|criteria['difference_maximum'].keys()):
            actual,reference=candidate.get(key),original.get(key);inputs[key]={'candidate':actual,'original':reference}
            differences[key]=actual-reference if finite(actual) and finite(reference) else None
        rows.append({'phase_index_one_based':index+1,'candidate_case_id':candidate['case_id'],'original_case_id':original['case_id'],
                     'inputs':inputs,'retention_ratios':ratios,'candidate_minus_original_differences':differences})
    checks=[]
    def add(kind,key,threshold,comparison):
        values=[r['retention_ratios' if kind=='ratio' else 'candidate_minus_original_differences'][key] for r in rows]
        complete=all(finite(x) for x in values);actual=median(values) if complete else None
        passed=complete and (actual>=threshold if comparison=='>=' else actual<=threshold)
        checks.append({'guard':'paired_median_'+kind+':'+key,'actual':actual,'threshold':threshold,'comparison':comparison,
                       'status':'passed' if passed else 'failed' if complete else 'pending','defined_pairs':sum(finite(x) for x in values),
                       'required_pairs':30,'minimum':min(values) if complete else None,'maximum':max(values) if complete else None})
    for key,threshold in criteria['ratio_minimum'].items():add('ratio',key,threshold,'>=')
    for fid in sorted(N8):add('ratio','N8:'+fid,criteria['N8_each_point_ratio_minimum'],'>=')
    for key,threshold in criteria['difference_minimum'].items():add('difference',key,threshold,'>=')
    for key,threshold in criteria['difference_maximum'].items():add('difference',key,threshold,'<=')
    failed=[c['guard'] for c in checks if c['status']=='failed'];pending=[c['guard'] for c in checks if c['status']=='pending']
    return {'status':'failed' if failed else 'pending' if pending else 'passed','checks':checks,'failed':failed,'pending':pending,
            'paired_rows':rows,'scope':'median of matched per-realization preservation ratios/differences; additional to existing median-value guard',
            'adoption_status':'not_adopted_pending_physical_holdout_Stage4'}

def combine_guards(median_values,matched):
    statuses=[median_values['status'],matched['status']]
    status='failed' if 'failed' in statuses else 'passed' if all(s=='passed' for s in statuses) else 'pending'
    return {'status':status,'checks':median_values['checks']+matched['checks'],
            'median_value_guards':median_values,'matched_ratio_difference_guards':matched,
            'scope':'both independent predeclared phase-preservation gates required',
            'adoption_status':'not_adopted_pending_physical_holdout_Stage4'}
