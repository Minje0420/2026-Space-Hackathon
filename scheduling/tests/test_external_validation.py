"""External-validation correctness checks; OR-Tools tests skip if not installed."""
from copy import deepcopy
from importlib.util import find_spec
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import check_schema, load_json
from validation.ortools import cp_solver, decimal_oracle
from validation.ortools.problem import audit, quantize, search
from validation.ortools.source_audit import audit_source

HAS_ORTOOLS=find_spec('ortools') is not None


def fixture(name):
    path=ROOT/'validation/ortools/cases'/name/'plan_request.json'
    request=load_json(path); _,inputs,_=load_inputs(request,path)
    return request,inputs


class IntegerValidationTests(unittest.TestCase):
    def test_small_matches_original_decimal(self):
        r,i=fixture('small_exact'); q=quantize(r,i); result=search(q,exact=True)
        self.assertEqual('OPTIMAL',result['status'])
        self.assertEqual(9000000,result['objective'])
        self.assertEqual('9',decimal_oracle.solve(r,i)['objective'])
        self.assertEqual([],audit(q,result['schedule'])['violations'])
        self.assertEqual([],audit_source(r,i,q,result['schedule'])['violations'])

    def test_boundary_allows_same_facility_twice(self):
        r,i=fixture('maneuver_boundary'); q=quantize(r,i); result=search(q,exact=True)
        self.assertEqual(2,len(result['schedule']))
        rows=sorted(result['schedule'],key=lambda x:x['start_tick'])
        self.assertEqual(3,rows[1]['start_tick']-rows[0]['end_tick'])
        self.assertEqual([],audit_source(r,i,q,rows)['violations'])

    def test_quantized_boundary_is_conservative(self):
        r,i=fixture('maneuver_boundary')
        i['observation_windows'][1].update(start_s=10.49,end_s=10.699)
        i['tracking_capability'][1]['max_tracking_s']=0.2
        i['maneuver_estimates'][0]['duration_s']=0.29
        q=quantize(r,i)
        self.assertEqual(1,len(q['candidates']))
        self.assertEqual('2',decimal_oracle.solve(r,i)['objective'])
        self.assertEqual(1000000,search(q,exact=True)['objective'])

    def test_tracking_floor_excludes_fraction(self):
        r,i=fixture('maneuver_boundary'); i['tracking_capability'][0]['max_tracking_s']=0.19999
        q=quantize(r,i)
        self.assertNotIn('edge-a',{c['window_id'] for c in q['candidates']})

    def test_energy_snapshots_are_not_added(self):
        r,i=fixture('power_shortage'); q=quantize(r,i)
        self.assertEqual(5000,q['capacity']['sat-A'])
        self.assertEqual(0,search(q,exact=True)['objective'])
        rows=i['energy_budget']; i['energy_budget']=rows+[dict(rows[0],time_s=1),dict(rows[0],time_s=2)]
        self.assertEqual(q['capacity'],quantize(r,i)['capacity'])

    def test_round_energy_up_and_capacity_down(self):
        r,i=fixture('small_exact')
        for b in i['energy_budget']: b['usable_energy_wh']=1.9999
        r['parameters']['energy_reserve_wh']=0.0002
        q=quantize(r,i,dict(time_step_s=1,energy_step_wh=0.3,reward_scale=1000))
        self.assertEqual(6,q['capacity']['sat-A'])
        self.assertTrue(all(c['observation_energy']==4 for c in q['candidates']))
        self.assertTrue(all(m['energy']==1 for m in q['costs']))

    def test_adjacent_costs_only(self):
        r,i=fixture('adjacent_cost_only'); q=quantize(r,i); exact=search(q,exact=True)
        self.assertEqual(3,len(exact['schedule']))
        self.assertEqual([],audit(q,exact['schedule'])['violations'])
        self.assertEqual([],audit_source(r,i,q,exact['schedule'])['violations'])

    def test_missing_direction_forbidden(self):
        r,i=fixture('missing_direction'); q=quantize(r,i)
        self.assertEqual(1,len(search(q,exact=True)['schedule']))

    def test_reference_time_does_not_select_cost(self):
        r,i=fixture('small_exact'); first=quantize(r,i)
        for m in i['maneuver_estimates']: m['reference_time_s']=r['mission']['duration_s']
        self.assertEqual(first,quantize(r,i))

    def test_reward_rounding_is_declared_floor(self):
        r,i=fixture('small_exact'); r['parameters']['facility_priorities']['fa']['base_priority']=1.234567
        q=quantize(r,i,dict(time_step_s=0.1,energy_step_wh=0.0001,reward_scale=1000))
        a=next(c for c in q['candidates'] if c['window_id']=='a')
        self.assertEqual(1234,a['reward']); self.assertEqual('1.234567',a['original_reward'])

    def test_cloud_no_eligible_and_mandatory_are_distinct(self):
        r,i=fixture('cloud_exclusion'); q=quantize(r,i)
        self.assertNotIn('b',{c['window_id'] for c in q['candidates']})
        r,i=fixture('no_eligible'); empty=search(quantize(r,i),exact=True)
        self.assertEqual(('OPTIMAL',0,[]),(empty['status'],empty['objective'],empty['schedule']))
        mandatory=search(quantize(r,i,extra=dict(mandatory_window_ids=['a'])),exact=True)
        self.assertEqual('INFEASIBLE',mandatory['status']); self.assertIsNone(mandatory['objective'])

    def test_feedback_uses_artifact_type(self):
        r,i=fixture('small_exact')
        i['power_assessment']=dict(feasible=False,requires_replan=True,violations=[],note='Synthetic test')
        self.assertEqual([],quantize(r,i)['candidates'])

    def test_raw_checker_does_not_trust_quantized_cost(self):
        r,i=fixture('adjacent_cost_only'); q=quantize(r,i)
        result=search(q,exact=True)
        i['maneuver_estimates'][0]['duration_s']=1000
        errors=audit_source(r,i,q,result['schedule'])['violations']
        self.assertIn('RAW_MANEUVER_SETTLING',{x['code'] for x in errors})

    def test_audit_detects_mutated_schedule(self):
        r,i=fixture('small_exact'); q=quantize(r,i); result=search(q,exact=True)
        bad=deepcopy(result['schedule']); bad[1]['start_tick']=bad[0]['start_tick']
        self.assertTrue(audit(q,bad)['violations'])

    def test_exact_search_limit_is_unknown(self):
        r,i=fixture('small_exact'); q=quantize(r,i)
        self.assertEqual('UNKNOWN',search(q,exact=True,node_limit=1)['status'])
        self.assertEqual('NOT_RUN',search(q,exact=True,exact_max_windows=1)['status'])

    def test_unsupported_count_rejected(self):
        r,i=fixture('small_exact')
        with self.assertRaises(ValueError): quantize(r,i,extra=dict(minimum_observation_count=2))

    def test_genuine_v4_designs_separate(self):
        control,_=fixture('v4_control_500km'); design,_=fixture('v4_design_650km')
        self.assertEqual(500000,control['mission']['satellites'][0]['altitude_m'])
        self.assertEqual(650000,design['mission']['satellites'][0]['altitude_m'])
        self.assertNotEqual(control['run_id'],design['run_id'])
        self.assertEqual(105,design['parameters']['requested_duration_s'])


@unittest.skipUnless(HAS_ORTOOLS,'Use isolated .venv_ortools for external solver tests')
class ExternalCpSatTests(unittest.TestCase):
    def test_cp_sat_matches_integer_exact_cases(self):
        for name in ('small_exact','maneuver_boundary','power_shortage','cloud_exclusion',
                     'no_eligible','post_repair_priority','missing_direction','adjacent_cost_only'):
            with self.subTest(name=name):
                r,i=fixture(name); q=quantize(r,i); own=search(q,exact=True); external=cp_solver.solve(q)
                self.assertEqual('OPTIMAL',external['status'])
                self.assertEqual(own['objective'],external['objective'])
                self.assertEqual([],audit(q,external['schedule'])['violations'])
                self.assertEqual([],audit_source(r,i,q,external['schedule'])['violations'])

    def test_cp_sat_mandatory_infeasible(self):
        r,i=fixture('no_eligible'); q=quantize(r,i,extra=dict(mandatory_window_ids=['a']))
        result=cp_solver.solve(q)
        self.assertEqual('INFEASIBLE',result['status']); self.assertIsNone(result['objective'])

    def test_time_limit_unknown_does_not_claim_optimality(self):
        r,i=fixture('small_exact'); result=cp_solver.solve(quantize(r,i),dict(time_limit_s=0))
        self.assertEqual('UNKNOWN',result['status']); self.assertFalse(result['optimality_claim'])
        self.assertIsNone(result['schedule']); self.assertIsNone(result['objective'])

    def test_cli_summary_and_output_preservation(self):
        base=ROOT/'outputs/_external_tests'; target=base/uuid4().hex
        try:
            command=[sys.executable,'-B',str(ROOT/'validate_external.py'),'--input',
                str(ROOT/'validation/ortools/cases/small_exact/verification.json'),'--output',str(target)]
            first=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',timeout=60)
            self.assertEqual(0,first.returncode,first.stderr)
            summary=load_json(target/'validation_summary.json')
            check_schema(summary,load_json(ROOT/'validation/summary.schema.json'))
            self.assertEqual('passed',summary['status'])
            self.assertEqual('OPTIMAL',summary['metrics']['cp_sat_status'])
            second=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',timeout=60)
            self.assertEqual(2,second.returncode)
            self.assertIn('new or empty',second.stderr)
        finally:
            resolved=target.resolve()
            if not resolved.is_relative_to(base.resolve()) or resolved==base.resolve(): raise RuntimeError('Unsafe test cleanup')
            if target.exists(): shutil.rmtree(target)


if __name__=='__main__': unittest.main()
