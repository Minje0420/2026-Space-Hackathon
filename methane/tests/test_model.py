"""Analytical, metamorphic and independent synthetic tests of the actual model."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.errors import InterfaceError
from _interface.grid_geometry import pixel_center_m
from _interface.semantics import validate_relations
from _interface.validation import load_json, validate_artifact
from scripts.generate_synthetic import make_scene, mission, PARAMETERS
from scripts.validate_synthetic import assess, pixel_metrics
from src.model import run_model


def analytical():
    inputs=make_scene(dict(name="analytical",seed=1000,noise=0,signal=0),rows=16,columns=20)
    for cell in inputs["enhancement_grid"]:
        key=(cell["row"],cell["column"])
        cell["enhancement_ppm_m"]=100.0 if key in {(4,6),(4,7),(5,6),(5,7)} else 0.0
    for cell in inputs["reference_mask"]:
        cell["is_plume"]=(cell["row"],cell["column"]) in {(4,6),(4,7),(5,6),(5,7)}
    request=dict(schema_version="1.1.0",run_id="analytical-v1",module="methane",operation="detect",
                 mission=mission(),parameters=deepcopy(PARAMETERS),inputs={})
    return request,inputs


class ScientificModelTests(unittest.TestCase):
    def test_analytical_stats_centroid_area_and_exact_contract(self):
        req,inputs=analytical()
        result=run_model(req,inputs)
        self.assertEqual({"plume_candidates","plume_mask","detection_summary"},set(result))
        self.assertEqual(1,len(result["plume_candidates"]))
        candidate=result["plume_candidates"][0]
        self.assertEqual(4,candidate["pixel_count"])
        self.assertEqual(14400,candidate["area_m2"])
        self.assertEqual(4.5,candidate["centroid_row"])
        self.assertEqual(6.5,candidate["centroid_column"])
        self.assertEqual(100,candidate["mean_enhancement_ppm_m"])
        self.assertEqual(100,candidate["max_enhancement_ppm_m"])
        self.assertEqual((320420,3999700),pixel_center_m(inputs["grid_metadata"],4.5,6.5))
        self.assertEqual(dict(precision=1,recall=1,f1=1,iou=1),result["detection_summary"]["metrics"])
        self.assertEqual(320,len(result["plume_mask"]))
        for kind,data in result.items():
            validate_artifact(data,kind)
        validate_relations(req,{**inputs,**result})

    def test_reference_is_post_detection_only_and_inputs_unmodified(self):
        req,inputs=analytical()
        snapshot=deepcopy(inputs)
        a=run_model(req,inputs)
        flipped=deepcopy(inputs)
        for p in flipped["reference_mask"]:
            p["is_plume"]=not p["is_plume"]
        b=run_model(req,flipped)
        c=run_model(req,{k:v for k,v in inputs.items() if k!="reference_mask"})
        self.assertEqual(a["plume_mask"],b["plume_mask"])
        self.assertEqual(a["plume_candidates"],b["plume_candidates"])
        self.assertEqual(a["plume_mask"],c["plume_mask"])
        self.assertTrue(all(v is None for v in c["detection_summary"]["metrics"].values()))
        self.assertEqual(snapshot,inputs)

    def test_empty_prediction_and_empty_truth_denominators(self):
        req,inputs=analytical()
        for p in inputs["enhancement_grid"]:
            p["enhancement_ppm_m"]=0
        result=run_model(req,inputs)
        self.assertEqual([],result["plume_candidates"])
        self.assertEqual(dict(precision=None,recall=0,f1=0,iou=0),result["detection_summary"]["metrics"])
        for p in inputs["reference_mask"]:
            p["is_plume"]=False
        result=run_model(req,inputs)
        self.assertTrue(all(v is None for v in result["detection_summary"]["metrics"].values()))

    def test_empty_truth_with_nonempty_prediction(self):
        req,inputs=analytical()
        for p in inputs["reference_mask"]:
            p["is_plume"]=False
        result=run_model(req,inputs)
        self.assertEqual(dict(precision=0,recall=None,f1=0,iou=0),result["detection_summary"]["metrics"])

    def test_four_versus_eight_connectivity(self):
        req,inputs=analytical()
        for p in inputs["enhancement_grid"]:
            p["enhancement_ppm_m"]=100 if (p["row"],p["column"]) in {(3,3),(4,4),(5,5),(6,6)} else 0
        self.assertEqual(1,len(run_model(req,inputs)["plume_candidates"]))
        req["parameters"]["connectivity"]=4
        self.assertEqual([],run_model(req,inputs)["plume_candidates"])

    def test_single_row_supports_background_fit(self):
        req,_=analytical()
        inputs=make_scene(dict(name="single-row",seed=1,noise=0,signal=0),rows=1,columns=20)
        req["parameters"]["min_pixels"]=2
        for p in inputs["enhancement_grid"]:
            p["enhancement_ppm_m"]=p["column"]+ (100 if p["column"] in (5,6) else 0)
        result=run_model(req,inputs)
        self.assertEqual(1,len(result["plume_candidates"]))
        self.assertEqual(0,result["plume_candidates"][0]["centroid_row"])
        self.assertEqual(5.5,result["plume_candidates"][0]["centroid_column"])

    def test_invalid_model_parameters_are_rejected(self):
        for key,value in (("threshold_sigma",-1),("threshold_sigma",float("nan")),
                          ("min_pixels",0),("min_pixels",True),("connectivity",6),
                          ("background_iterations",101),("threshold_method","unknown")):
            with self.subTest(key=key,value=value):
                req,inputs=analytical()
                req["parameters"][key]=value
                with self.assertRaises(InterfaceError):
                    run_model(req,inputs)

    def test_nodata_preserves_indices_and_excludes_missing_truth(self):
        req,inputs=analytical()
        req["parameters"]["min_pixels"]=3
        for p in inputs["enhancement_grid"]:
            if (p["row"],p["column"])==(5,7):
                p["enhancement_ppm_m"]=None
        result=run_model(req,inputs)
        self.assertEqual(320,len(result["plume_mask"]))
        missing=next(p for p in result["plume_mask"] if (p["row"],p["column"])==(5,7))
        self.assertFalse(missing["is_plume"])
        candidate=result["plume_candidates"][0]
        self.assertEqual(3,candidate["pixel_count"])
        self.assertEqual(10800,candidate["area_m2"])
        self.assertAlmostEqual(13/3,candidate["centroid_row"])
        self.assertAlmostEqual(19/3,candidate["centroid_column"])
        self.assertEqual(1,result["detection_summary"]["metrics"]["recall"])

    def test_all_missing_is_valid_empty_mask(self):
        req,inputs=analytical()
        for p in inputs["enhancement_grid"]:
            p["enhancement_ppm_m"]=None
        result=run_model(req,inputs)
        self.assertEqual([],result["plume_candidates"])
        self.assertEqual(320,len(result["plume_mask"]))
        self.assertFalse(any(p["is_plume"] for p in result["plume_mask"]))
        self.assertTrue(all(v is None for v in result["detection_summary"]["metrics"].values()))

    def test_minimum_area_and_multiple_components(self):
        req,inputs=analytical()
        req["parameters"]["min_area_m2"]=14401
        self.assertEqual([],run_model(req,inputs)["plume_candidates"])
        req["parameters"]["min_area_m2"]=0
        for p in inputs["enhancement_grid"]:
            if p["row"] in (10,11) and p["column"] in (13,14):
                p["enhancement_ppm_m"]=80
        result=run_model(req,inputs)
        self.assertEqual(2,len(result["plume_candidates"]))
        self.assertEqual({4},set(p["pixel_count"] for p in result["plume_candidates"]))

    def test_plane_gradient_and_order_invariance(self):
        req,inputs=analytical()
        expected=run_model(req,inputs)["plume_mask"]
        for p in inputs["enhancement_grid"]:
            p["enhancement_ppm_m"]+=200+8*p["row"]-12*p["column"]
        inputs["enhancement_grid"].reverse()
        inputs["reference_mask"].reverse()
        result=run_model(req,inputs)
        self.assertEqual(expected,result["plume_mask"])
        self.assertEqual(1,result["detection_summary"]["metrics"]["iou"])

    def test_schedule_identity_mismatch_is_rejected(self):
        req,inputs=analytical()
        inputs["observation_schedule"]=[dict(observation_id="wrong-observation",facility_id="synthetic-facility",
            satellite_id="sat-A",window_id="synthetic-window",start_s=0,end_s=10,mode="inspection",priority_score=1)]
        with self.assertRaises(InterfaceError):
            run_model(req,inputs)
        inputs["observation_schedule"][0]["observation_id"]=inputs["grid_metadata"]["observation_id"]
        self.assertEqual(1,run_model(req,inputs)["detection_summary"]["candidate_count"])
        inputs["observation_schedule"][0]["facility_id"]="wrong-facility"
        with self.assertRaises(InterfaceError):
            run_model(req,inputs)

    def test_geographic_crs_rejected(self):
        req,inputs=analytical()
        inputs["grid_metadata"]["crs"]="EPSG:4326"
        with self.assertRaises(InterfaceError):
            run_model(req,inputs)

    def test_independent_evaluator_matches_model(self):
        for spec in (dict(name="heldout-check",seed=919,noise=25,signal=120,gradient=4,missing=.15),
                     dict(name="heldout-blank",seed=920,noise=20,signal=0)):
            req,_=analytical()
            inputs=make_scene(spec)
            result=run_model(req,inputs)
            self.assertEqual(assess(inputs,result["plume_mask"])["metrics"],result["detection_summary"]["metrics"])

    @unittest.skipUnless(importlib.util.find_spec("jsonschema"),"Optional independent jsonschema unavailable")
    def test_outputs_with_independent_draft202012_validator(self):
        import jsonschema
        req,inputs=analytical()
        for kind,data in run_model(req,inputs).items():
            suffix=".schema.json" if kind=="detection_summary" else ".rows.schema.json"
            jsonschema.Draft202012Validator(load_json(ROOT/"_interface/schemas"/(kind+suffix))).validate(data)


if __name__=="__main__":
    unittest.main()
