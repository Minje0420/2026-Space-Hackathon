"""Pure proposal tests with synthetic measured histories; no orbit executions."""
from pathlib import Path
from copy import deepcopy
import sys,unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"tools"))
import constellation_proposals as proposal

def definitions():
    return {"fixed":{"satellites":3,"mass_kg_each":50,"off_nadir_max_deg":30,"sun_elevation_min_deg":30},"phase_seed":20261114}

def measured(spec,status="failed",components=None):
    return {"case_id":spec.get("case_id","unit-baseline"),"spec":spec,"year":2025,"execution_status":"completed",
            "guard":{"status":status,"checks":[{"guard":"synthetic_guard","actual":101. if status=="passed" else 99.,"threshold":100.,"comparison":">=","status":status}]},
            "targets":{"components":components or {"m_12_pass_count":26.,"negative_latency_median_s":-100.,"ratio_point":2.3}}}

class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.sso=patch.object(proposal,"_noon_sso",return_value=(97.4,280.));self.sso.start();self.addCleanup(self.sso.stop)
        self.defs=definitions()
    def collect(self,count=58):
        history=[]
        for i in range(count):
            spec=proposal.next_proposal(history,self.defs)
            self.assertIsNotNone(spec)
            history.append(measured(spec))
        return history
    def test_returns_one_spec_and_no_executed_coverage(self):
        spec=proposal.next_proposal([],self.defs)
        self.assertIsInstance(spec,dict);self.assertIn("architecture",spec)
        self.assertEqual(spec["coverage"]["completed_unique_physical_starters"],0)
        self.assertFalse(spec["learning"]["holdout_used_for_proposal"])
    def test_first21_interleave_every_family_and_C3(self):
        history=self.collect(21)
        counts={family:sum(r["spec"]["family"]==family for r in history) for family in proposal.FAMILIES}
        self.assertEqual(set(counts.values()),{3})
        coverage=proposal.coverage_mask(history,self.defs)
        self.assertTrue(all(v["completed"] for v in coverage["C_future"].values()))
    def test_all_starter_grids_and_classes_are_covered(self):
        history=self.collect();coverage=proposal.coverage_mask(history,self.defs)
        self.assertEqual(coverage["required_unique_physical_starters"],58)
        self.assertTrue(coverage["complete"])
        self.assertEqual([x["value_deg"] for x in coverage["inclination_values"]],list(proposal.INCLINATIONS))
        self.assertEqual([x["value_m"] for x in coverage["altitude_values"]],list(proposal.ALTITUDES))
        self.assertEqual(sum(x["status"]=="completed" for x in coverage["inclination_values"]),20)
        self.assertEqual(sum(x["status"]=="completed" for x in coverage["altitude_values"]),10)
    def test_no_duplicate_resolved_physical_designs(self):
        history=self.collect();hashes=[proposal.design_hash(r["spec"]) for r in history]
        self.assertEqual(len(hashes),len(set(hashes)))
        self.assertNotIn(proposal.design_hash(proposal._spec()),hashes)
    def test_inc_and_alt_starters_are_one_variable_scans(self):
        history=self.collect()
        for row in history:
            spec=row["spec"];arch=spec["architecture"]
            if spec["family"]=="inclination":
                self.assertEqual(arch["altitude_m"],500000.);self.assertEqual(arch["raan_deg"],[0.,120.,240.]);self.assertEqual(arch["u_deg"],[0.,0.,0.])
            if spec["family"]=="altitude":
                self.assertEqual(arch["inclination_deg"],40.);self.assertEqual(arch["raan_deg"],[0.,120.,240.]);self.assertEqual(arch["u_deg"],[0.,0.,0.])
    def test_no_25plus8_stopping_inside_proposer(self):
        history=self.collect(65)
        self.assertIsNotNone(proposal.next_proposal(history,self.defs))
        self.assertTrue(any(r["spec"].get("refinement") for r in history))
    def test_queued_proposal_deduplicated_but_never_counts_as_run(self):
        first=proposal.next_proposal([],self.defs)
        history=[{"case_id":first["case_id"],"spec":first,"execution_status":"queued"}]
        second=proposal.next_proposal(history,self.defs)
        self.assertNotEqual(first["canonical_design_sha256"],second["canonical_design_sha256"])
        self.assertEqual(second["coverage"]["completed_unique_physical_starters"],0)
    def test_pending_intent_without_numeric_evidence_does_not_cover(self):
        first=proposal.next_proposal([],self.defs)
        row={"spec":first,"guard":{"status":"pending","checks":[{"actual":None}]},"targets":{"components":{"ratio_point":None}}}
        self.assertEqual(proposal.coverage_mask([row],self.defs)["completed_unique_physical_starters"],0)
    def test_full_parameter_aliases_and_satellite_permutations_deduplicate(self):
        base=proposal._spec();alias=proposal._spec(nodes=(120.,240.,360.),phases=(360.,0.,-360.))
        self.assertEqual(proposal.design_hash(base),proposal.design_hash(alias))
        other=deepcopy(base);other["perturbation"]={"phase_offsets_deg":[0.,0.,360.]}
        self.assertEqual(proposal.design_hash(base),proposal.design_hash(other))
        other["perturbation"]["phase_offsets_deg"][2]=.000001
        self.assertNotEqual(proposal.design_hash(base),proposal.design_hash(other))
    def test_forbidden_condition_or_seed_changes_rejected(self):
        for field in ["off_nadir_max_deg","min_sun_elevation_deg","phase_seed","sites"]:
            bad=proposal._spec();bad["perturbation"]={field:20}
            with self.assertRaises(ValueError):proposal.design_hash(bad)
        bad=deepcopy(self.defs);bad["phase_seed"]=7
        with self.assertRaises(ValueError):proposal.next_proposal([],bad)
    def test_holdout_cannot_tune_next_candidate(self):
        row=measured(proposal._spec());row["year"]=2024
        with self.assertRaisesRegex(ValueError,"holdout"):proposal.next_proposal([row],self.defs)
    def test_measured_feasible_parent_and_weak_target_are_used(self):
        base=proposal._spec(kind="A_original");base["case_id"]="unit-original"
        baseline=measured(base,"passed",{"m_12_pass_count":26.,"negative_latency_median_s":-100.,"ratio_point":2.3})
        improved=proposal._spec(inc=39.75);improved.update(case_id="unit-improved",family="inclination")
        history=[baseline,measured(improved,"passed",{"m_12_pass_count":30.,"negative_latency_median_s":-90.,"ratio_point":2.4})]
        spec=proposal.next_proposal(history,self.defs)
        self.assertEqual(spec["parent_case_id"],"unit-improved")
        self.assertEqual(spec["learning"]["target_focus"],"ratio_point")
        self.assertIsNotNone(spec["learning"]["parent_measured_guard_minimum_fractional_margin"])
        self.assertIn("unit-improved",spec["hypothesis"])
    def test_C_fourth_is_future_only_and_different_count(self):
        values=[r["spec"] for r in self.collect(21) if r["spec"]["candidate_class"]=="C_future"]
        self.assertEqual(len(values),3)
        fourth=next(v for v in values if v["starter_key"]=="four_satellites")
        self.assertTrue(fourth["future_only"]);self.assertTrue(fourth["different_satellite_count"])
        self.assertEqual(len(proposal.canonical_design(fourth)["satellites"]),4)
        self.assertIn("cannot claim",fourth["comparison_limit"])
    def test_wrapped_frozen_definitions_supported(self):
        wrapped={"documents":{"SEARCH_RULES_PROPOSED.json":{"content":self.defs}}}
        self.assertIsNotNone(proposal.next_proposal([],wrapped))
    def test_baseline_duplicate_controls_explicit(self):
        plan=proposal.starter_plan(self.defs)
        self.assertEqual(plan["inclination_controls_excluded_as_original_duplicate"],[40.])
        self.assertEqual(plan["altitude_controls_excluded_as_original_duplicate"],[500000.])
        self.assertEqual(plan["common_node_alias_controls_excluded_deg"],[0.,120.,240.,360.])
    def test_fixed_mass_and_class_bounds(self):
        bad=proposal._spec(kind="C_future");bad["per_satellite_overrides"]=[{"mass_kg":49.}]
        with self.assertRaises(ValueError):proposal.design_hash(bad)
        for spec in [proposal._spec(inc=42.25),proposal._spec(alt=449999.),proposal._spec(kind="A",inc=39.75)]:
            with self.assertRaises(ValueError):proposal.design_hash(spec)

if __name__=="__main__":unittest.main()
