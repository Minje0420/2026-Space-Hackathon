"""Access geometry, event boundaries, finite-horizon metrics and model CLI."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from uuid import uuid4

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.model import AccessAnalysis, continuous_windows, run_model
from src.metrics import facility_metrics, union_intervals
from src.dynamics import analytic_circular_state
from _interface.validation import canonical_hash, contract_hash, file_hash, read_artifact, validate_artifact


def request_for_test(duration=86400.):
    request=json.loads((ROOT/"examples/request.json").read_text(encoding="utf-8-sig"))
    request["run_id"]="science-test"
    request["mission"]["epoch_utc"]="2025-06-21T00:00:00Z"
    request["mission"]["duration_s"]=float(duration)
    request["parameters"]={"force_model":"j2","event_step_s":60.,"ephemeris_step_s":120.,"event_tolerance_s":0.001}
    return request


class BoundaryTests(unittest.TestCase):
    def test_refines_roots_instead_of_counting_samples(self):
        times=np.arange(0,121,20.)
        evaluate=lambda t: 1-((t-43.)/7.)**2
        windows=continuous_windows(times,evaluate(times),evaluate)
        self.assertEqual(len(windows),1)
        self.assertAlmostEqual(windows[0][0],36.,places=3)
        self.assertAlmostEqual(windows[0][1],50.,places=3)

    def test_negative_sampled_grazing_pass(self):
        times=np.array([0.,60.,120.,180.])
        evaluate=lambda t: 0.01-((t-80.)/100.)**2
        self.assertTrue(np.all(evaluate(times)<0))
        windows=continuous_windows(times,evaluate(times),evaluate)
        self.assertEqual(len(windows),1)
        self.assertAlmostEqual(windows[0][0],70.,places=3)
        self.assertAlmostEqual(windows[0][1],90.,places=3)

    def test_grazing_pass_in_first_and_last_brackets(self):
        times=np.array([0.,60.,120.])
        for peak in (10.,110.):
            with self.subTest(peak=peak):
                evaluate=lambda t: 0.005-((t-peak)/100.)**2
                self.assertTrue(np.all(evaluate(times)<0))
                windows=continuous_windows(times,evaluate(times),evaluate)
                self.assertEqual(len(windows),1)
                self.assertAlmostEqual(windows[0][0],peak-np.sqrt(.005)*100,places=3)
                self.assertAlmostEqual(windows[0][1],peak+np.sqrt(.005)*100,places=3)

    def test_mission_boundary_clipping(self):
        times=np.array([0.,20.,40.])
        for evaluate,expected in ((lambda t: 10.-t,(0.,10.)),(lambda t:t-30.,(30.,40.))):
            with self.subTest(expected=expected):
                windows=continuous_windows(times,evaluate(times),evaluate)
                self.assertEqual(len(windows),1)
                np.testing.assert_allclose(windows[0],expected,atol=.001)

    def test_zero_duration_tangency_and_no_access(self):
        times=np.array([0.,20.,40.])
        for evaluate in (lambda t:-(t-20.)**2,lambda t: -np.ones_like(t)):
            self.assertEqual(continuous_windows(times,evaluate(times),evaluate),[])


class GeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request=request_for_test()
        cls.analysis=AccessAnalysis(cls.request)
        cls.windows=cls.analysis.windows()

    def test_day_night_and_earth_occultation(self):
        facility={"facility_id":"synthetic-equator","name":"Synthetic test","latitude_deg":0.,"longitude_deg":0.,"altitude_m":0.}
        request=request_for_test(1.)
        request["mission"]["facilities"]=[facility]
        analysis=AccessAnalysis(request)
        ground,up=analysis.frames.ground(facility)
        position=ground+500000.*up
        au=149597870700.
        margin,off,sunel=analysis.geometry(position,ground+au*up,facility)
        self.assertGreater(float(margin),0)
        self.assertAlmostEqual(float(off),0.,places=6)
        self.assertAlmostEqual(float(sunel),90.,places=6)
        night=analysis.geometry(position,ground-au*up,facility)
        self.assertLess(float(night[0]),0)
        self.assertAlmostEqual(float(night[2]),-90.,places=6)
        occulted=analysis.geometry(-position,ground+au*up,facility)
        self.assertLess(float(occulted[0]),0)
        self.assertAlmostEqual(float(occulted[1]),0.,places=6)

    def test_one_day_real_model_windows_satisfy_constraints(self):
        windows=self.windows
        self.assertGreater(len(windows),0,"Summer baseline should provide at least one access for the two synthetic targets")
        facilities={f["facility_id"]:f for f in self.request["mission"]["facilities"]}
        for window in windows:
            self.assertGreater(window["end_s"],window["start_s"])
            self.assertGreaterEqual(window["start_s"],0)
            self.assertLessEqual(window["end_s"],86400)
            probes=np.linspace(window["start_s"],window["end_s"],17)[1:-1]
            state=self.analysis.propagator.state(window["satellite_id"],probes)
            pos=np.einsum("nij,nj->ni",self.analysis.frames.rotation(probes),state[:,:3])
            margin,off,sunel=self.analysis.geometry(pos,self.analysis.frames.sun_itrs(probes),facilities[window["facility_id"]])
            self.assertGreaterEqual(float(np.min(margin)),-1e-8)
            self.assertLessEqual(float(np.max(off)),30.0001)
            self.assertGreaterEqual(float(np.min(sunel)),29.9999)
            self.assertEqual(window["cloud_fraction"],0)
        validate_artifact(windows,"observation_windows")

    def test_frame_and_sun_interpolation_at_random_midpoints(self):
        # Include boundary knot intervals where not-a-knot splines have the
        # largest expected error, plus reproducible random interior midpoints.
        rng=np.random.default_rng(726)
        times=np.r_[.5,30.,86370.,86399.5,rng.uniform(0,86400,128)]
        direct=self.analysis.frames.rotation(times)
        interpolated=self.analysis.rotation_at(times)
        probes=np.array([[7000000.,-2000000.,3000000.],self.analysis.frames.ground(self.request["mission"]["facilities"][0])[0]])
        position_errors=np.einsum("nij,kj->nki",direct-interpolated,probes)
        self.assertLess(float(np.max(np.linalg.norm(position_errors,axis=-1))),.002)
        direct_sun=self.analysis.frames.sun_itrs(times)
        sun_error=np.linalg.norm(direct_sun-self.analysis.sun_at(times),axis=1)
        self.assertLess(float(np.max(sun_error)),30.)
        self.assertLess(float(np.max(sun_error/np.linalg.norm(direct_sun,axis=1))),2e-10)

    def test_refined_boundaries_against_direct_frames(self):
        facilities={f["facility_id"]:f for f in self.request["mission"]["facilities"]}
        for window in self.windows:
            facility=facilities[window["facility_id"]]
            for t in (window["start_s"],window["end_s"]):
                if t<=.1 or t>=86400-.1:
                    continue
                probes=np.array([t-.01,t,t+.01])
                state=self.analysis.propagator.state(window["satellite_id"],probes)
                pos=np.einsum("nij,nj->ni",self.analysis.frames.rotation(probes),state[:,:3])
                residual=self.analysis.geometry(pos,self.analysis.frames.sun_itrs(probes),facility)[0]
                slope=(residual[2]-residual[0])/.02
                self.assertGreater(abs(float(slope)),1e-9)
                self.assertLess(abs(float(residual[1]/slope)),.001,
                                "Direct-frame time-equivalent root residual exceeds event tolerance")

    def test_polar_facility_has_zero_opportunities(self):
        request=request_for_test(6000)
        request["mission"]["satellites"]=request["mission"]["satellites"][:1]
        request["mission"]["facilities"]=[{"facility_id":"synthetic-north-pole","name":"Synthetic north pole", "latitude_deg":90.,"longitude_deg":0.,"altitude_m":0.}]
        outputs=run_model(request,{})
        self.assertEqual(set(outputs),{"ephemeris","observation_windows"})
        self.assertEqual(outputs["observation_windows"],[])
        self.assertGreater(len(outputs["ephemeris"]),0)
        validate_artifact(outputs["ephemeris"],"ephemeris")

    def test_elevated_target_exact_wgs84_tangent_limb(self):
        radius=6378137.
        facility={"facility_id":"synthetic-elevated-equator","name":"Synthetic elevated limb test",
                  "latitude_deg":0.,"longitude_deg":0.,"altitude_m":1000.}
        request=request_for_test(1.)
        request["mission"]["facilities"]=[facility]
        request["mission"]["constraints"]["off_nadir_max_deg"]=90.
        analysis=AccessAnalysis(request)
        ground,up=analysis.frames.ground(facility)
        satellite_radius=radius+500000.
        tangent_angle=np.arccos(radius/np.linalg.norm(ground))+np.arccos(radius/satellite_radius)
        margins=[]
        for angle in (tangent_angle-1e-4,tangent_angle+1e-4):
            position=satellite_radius*np.array([np.cos(angle),np.sin(angle),0.])
            margin=analysis.geometry(position,ground+149597870700.*up,facility)[0]
            margins.append(float(margin))
            # At an elevated visible horizon the target elevation is negative;
            # a ground-normal hemisphere check alone would incorrectly reject it.
            if angle<tangent_angle:
                self.assertLess(float((position-ground)@up),0)
            segment=position-ground
            closest=np.clip(-ground@segment/(segment@segment),0,1)
            clearance=np.linalg.norm(ground+closest*segment)-radius
            self.assertEqual(float(margin)>0,float(clearance)>0)
        self.assertGreater(margins[0],0)
        self.assertLess(margins[1],0)

    def test_unsupported_cloud_and_event_steps_rejected(self):
        for parameter,value in (("cloud_fraction",-.1),("cloud_fraction",.1),("event_step_s",0.),
                                ("event_step_s",121.),("frame_interpolation_step_s",61.)):
            with self.subTest(parameter=parameter,value=value):
                request=request_for_test(1.)
                request["parameters"][parameter]=value
                with self.assertRaises(ValueError):
                    AccessAnalysis(request)


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.mission=request_for_test()["mission"]
        self.mission["facilities"]=self.mission["facilities"][:1]
        self.facility_id=self.mission["facilities"][0]["facility_id"]

    def window(self,start,end,sat="sat-A"):
        return {"facility_id":self.facility_id,"satellite_id":sat,"start_s":start,"end_s":end}

    def test_overlapping_and_touching_union(self):
        self.assertEqual(union_intervals([(5,10),(0,6),(10,12),(20,22)]),[[0.,12.],[20.,22.]])
        result=facility_metrics([self.window(0,60),self.window(40,100,"sat-B")],self.mission)[0]
        self.assertEqual(result["satellite_opportunities"],2)
        self.assertEqual(result["union_opportunities"],1)
        self.assertEqual(result["single_satellite_stare_opportunities"],0)
        self.assertEqual(result["union_stare_opportunities"],1)
        self.assertEqual(result["satellite_counts"],{"sat-A":1,"sat-B":1,"sat-C":0})

    def test_no_access_gap_and_undefined_internal_gap(self):
        result=facility_metrics([],self.mission)[0]
        self.assertEqual(result["satellite_opportunities"],0)
        self.assertIsNone(result["mean_internal_gap_s"])
        self.assertIsNone(result["max_internal_gap_s"])
        self.assertEqual(result["max_gap_with_censored_edges_s"],86400)
        self.assertIsNone(result["rolling_7day_access_fraction"])

    def test_seven_day_access_fraction(self):
        day=86400.
        self.mission["duration_s"]=14*day
        result=facility_metrics([self.window(8*day,8*day+80)],self.mission)[0]
        self.assertAlmostEqual(result["rolling_7day_access_fraction"],6/7)
        self.mission["duration_s"]=7*day
        self.assertEqual(facility_metrics([],self.mission)[0]["rolling_7day_access_fraction"],0)
        self.assertEqual(facility_metrics([self.window(100,180)],self.mission)[0]["rolling_7day_access_fraction"],1)


class ModelCliTests(unittest.TestCase):
    def test_model_manifest_and_actual_hashes(self):
        base=(ROOT/"outputs"/"_tests").resolve()
        target=base/uuid4().hex
        request=request_for_test(6000)
        request["mission"]["satellites"]=request["mission"]["satellites"][:1]
        request_dir=target/"request"
        result_dir=target/"result"
        request_dir.mkdir(parents=True)
        path=request_dir/"request.json"
        path.write_text(json.dumps(request),encoding="utf-8")
        try:
            process=subprocess.run([sys.executable,"-X","utf8",str(ROOT/"run.py"),"--mode","model","--input",str(path),"--output",str(result_dir)],capture_output=True,text=True,encoding="utf-8",timeout=60)
            self.assertEqual(process.returncode,0,process.stderr)
            result=json.loads((result_dir/"result.json").read_text(encoding="utf-8"))
            self.assertEqual(result["implementation_status"],"implemented")
            self.assertEqual(result["validation"],{"interface":"passed","science":"not_assessed"})
            self.assertEqual(result["mission_sha256"],canonical_hash(request["mission"]))
            self.assertEqual(result["parameters_sha256"],canonical_hash(request["parameters"]))
            self.assertEqual(result["contract_sha256"],contract_hash())
            self.assertEqual(set(result["artifacts"]),{"ephemeris","observation_windows"})
            for kind,artifact in result["artifacts"].items():
                artifact_path=result_dir/artifact["path"]
                self.assertEqual(artifact["sha256"],file_hash(artifact_path))
                read_artifact(artifact_path,kind)
        finally:
            resolved=target.resolve()
            if not resolved.is_relative_to(base) or resolved==base:
                raise RuntimeError("Refusing cleanup outside orbit test outputs")
            if resolved.exists():
                shutil.rmtree(resolved)


class EphemerisExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request=request_for_test(617.3)
        cls.request["mission"]["satellites"]=cls.request["mission"]["satellites"][:1]
        cls.request["parameters"]["force_model"]="two_body"
        cls.request["parameters"].pop("ephemeris_step_s")
        cls.analysis=AccessAnalysis(cls.request)
        cls.default_rows=cls.analysis.ephemeris()

    def test_default_dense_export_covers_mission_and_matches_orbit(self):
        rows=self.default_rows
        times=np.array([r["time_s"] for r in rows])
        self.assertEqual(times[0],0.)
        self.assertEqual(times[-1],617.3)
        self.assertGreater(len(rows),3)
        self.assertTrue(np.all(np.diff(times)>0))
        self.assertLessEqual(float(np.max(np.diff(times))),5.)
        self.assertEqual(times[-2],615.)
        self.assertEqual({r["frame"] for r in rows},{"GCRS"})
        state_columns=("x_m","y_m","z_m","vx_m_s","vy_m_s","vz_m_s")
        states=np.array([[r[k] for k in state_columns] for r in rows])
        reference=analytic_circular_state(self.request["mission"]["satellites"][0],times)
        np.testing.assert_allclose(states[:,:3],reference[:,:3],rtol=0,atol=.002)
        np.testing.assert_allclose(states[:,3:],reference[:,3:],rtol=0,atol=.00001)
        validate_artifact(rows,"ephemeris")

    def test_explicit_research_export_is_preserved(self):
        request=deepcopy(self.request)
        request["parameters"]["ephemeris_step_s"]=300.
        rows=AccessAnalysis(request).ephemeris()
        self.assertEqual([r["time_s"] for r in rows],[0.,300.,600.,617.3])
        default_by_time={r["time_s"]:r for r in self.default_rows}
        # Export resolution changes serialization samples, not physical states.
        for row in rows:
            self.assertEqual(row,default_by_time[row["time_s"]])
        validate_artifact(rows,"ephemeris")


if __name__=="__main__":
    unittest.main()
