"""Synthetic2025 selector/plan tests; no production or holdout outcomes read."""
from pathlib import Path
from copy import deepcopy
import sys,unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
import constellation_finalists as finalist

def values():
    r={'year':2025,'latency_median_s':100.,'latency_p90_s':200.,'half_pass_count':500.}
    r.update({key:100. for key in finalist.WINTER});return r

def components(raw,point=2.3,passes=2.2):
    r={key:raw[key] for key in finalist.WINTER};r.update(ratio_point=point,ratio_pass=passes,site_days_two=10000.,
        negative_latency_median_s=-raw['latency_median_s'],negative_latency_p90_s=-raw['latency_p90_s'],half_pass_count=raw['half_pass_count']);return r

def original():
    n=values();m=values();mt=components(m);mt['ratio_point']=None;mt['ratio_pass']=None
    return {'nominal':n,'median30':m,'targets':{'components':components(n)},'median_targets':{'components':mt}}

def candidate(case_id='synthetic-A',kind='A',winter=1.,point=2.3,passes=2.2,latency=1.,half=1.):
    base=original();n,m=base['nominal'],base['median30']
    for raw in [n,m]:
        for key in finalist.WINTER:raw[key]*=winter
        raw['latency_median_s']/=latency;raw['latency_p90_s']/=latency;raw['half_pass_count']*=half
    mt=components(m);mt['ratio_point']=None;mt['ratio_pass']=None
    code=sum(ord(c) for c in case_id)%360
    return {'case_id':case_id,'candidate_class':kind,'year':2025,'archive_member':True,
        'spec':{'case_id':case_id,'candidate_class':kind,'architecture':{'id':case_id,'altitude_m':500000.,'inclination_deg':40. if kind=='A' else 39.5,
            'raan_deg':[0.,120.,240.],'u_deg':[float(code),10.,20.]},'perturbation':{}},
        'guard':{'nominal':{'status':'passed'},'median30':{'status':'passed','median_value_guards':{'status':'passed'},'matched_ratio_difference_guards':{'status':'passed'}}},
        'nominal':n,'median30':m,'targets':{'components':components(n,point,passes)},'median_targets':{'components':mt}}

class FinalistSelectorTests(unittest.TestCase):
    def test_three_primary_slots_choose_distinct_objectives(self):
        pool=[candidate('winter',winter=1.10,point=2.4,passes=2.3),candidate('ratio',winter=1.01,point=2.8,passes=2.7),
              candidate('latency',winter=1.001,latency=1.25,half=1.2)]
        selected=finalist.select_finalists(pool,original())['selected']
        self.assertEqual([(r['role'],r['case_id']) for r in selected],[('winter','winter'),('SSO_ratio','ratio'),('latency_strict_passes','latency')])
        self.assertTrue(all(r['selection_basis']=='primary_objective' for r in selected))
    def test_winter_uses_mean_of_componentwise_scope_minima(self):
        c=candidate();c['nominal'][finalist.WINTER[0]]=200.;c['median30'][finalist.WINTER[1]]=200.
        self.assertEqual(finalist.objectives(c,original())['winter'],1.)
    def test_classA_then_lexical_tie(self):
        a=candidate('a',winter=1.1);b=candidate('b',kind='B',winter=1.1)
        self.assertEqual(finalist.select_finalists([b,a],original())['selected'][0]['case_id'],'a')
        aa=candidate('a0',winter=1.1);zz=candidate('z0',winter=1.1)
        self.assertEqual(finalist.select_finalists([zz,aa],original())['selected'][0]['case_id'],'a0')
    def test_Cfuture_pending_and_nonarchive_excluded(self):
        c=candidate();c['candidate_class']='C_future';p=candidate('pending');p['guard']['median30']['matched_ratio_difference_guards']['status']='pending'
        p['guard']['median30']['status']='pending';q=candidate('dominated');q['archive_member']=False
        result=finalist.select_finalists([c,p,q],original())
        self.assertFalse(result['selected']);self.assertEqual(len(result['excluded']),3)
    def test_holdout_measurement_in_selection_rejected(self):
        c=candidate();c['nominal']['year']=2024
        with self.assertRaisesRegex(ValueError,'2025'):finalist.select_finalists([c],original())
    def test_fallback_requires_same_component_improvement_both_scopes(self):
        c=candidate(winter=.9);key=finalist.WINTER[0]
        c['nominal'][key]=101.;c['median30'][key]=101.
        c['targets']['components'][key]=101.;c['median_targets']['components'][key]=101.
        selected=finalist.select_finalists([c],original())['selected']
        self.assertEqual(len(selected),1);self.assertEqual(selected[0]['selection_basis'],'fallback_both_scope_component_improvements')
        c['median_targets']['components'][key]=99.
        self.assertFalse(finalist.select_finalists([c],original())['selected'])
    def test_no_eligible_pool_confirms_original_only(self):
        result=finalist.select_finalists([],original())
        self.assertEqual(result['status'],'no_eligible_qualifying_finalist_original_only');self.assertFalse(result['selected'])
    def test_unknown_latency_never_qualifies_that_objective(self):
        c=candidate();c['nominal']['latency_median_s']=None
        self.assertIsNone(finalist.objectives(c,original())['latency_strict_passes'])
    def test_nominal_extension_has_new_identity_and_all_site_views(self):
        source=candidate()['spec'];copy=deepcopy(source);new=finalist.nominal_spec(source,2024,'holdout')
        self.assertNotEqual(new['case_id'],source['case_id']);self.assertTrue(new['all_site_views'])
        self.assertEqual(source,copy);self.assertEqual(new['confirmation_year'],2024)
    def test_six_sensitivities_use_exact_spacing_rule(self):
        source=candidate()['spec']
        request={'mission':{'constraints':{'off_nadir_max_deg':30.,'min_sun_elevation_deg':30.},
            'satellites':[{'mass_kg':50.,'inclination_deg':40.,'altitude_m':500000.,'raan_deg':r,'argument_of_latitude_deg':u} for r,u in zip([350.,110.,230.],[10.,20.,30.])]}}
        result=finalist.sensitivity_specs(source,request);self.assertEqual(len(result),6)
        spacing=next(r for r in result if r['sensitivity']['parameter']=='spacing' and r['sensitivity']['offset']==5.)
        self.assertEqual(spacing['architecture']['raan_deg'],[350.,115.,240.])
        self.assertEqual(spacing['sensitivity']['tested_circular_gaps_deg'],[125.,125.,110.])
        self.assertTrue(all(not r['adoptable'] for r in result))
        request['mission']['satellites'][0]['altitude_m']=450000.
        for s in request['mission']['satellites']:s['altitude_m']=450000.
        outside=next(r for r in finalist.sensitivity_specs(source,request) if r['sensitivity']['parameter']=='altitude' and r['sensitivity']['offset']<0)
        self.assertEqual(outside['candidate_class'],'historical_reference_outside_search');self.assertTrue(outside['diagnostic_reference'])

if __name__=='__main__':unittest.main()
