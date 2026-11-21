import copy,json,tempfile,unittest
from pathlib import Path
import numpy as np
from space_one.common import ROOT,IntegrationError,read,write,sha256
from space_one.observations import bind_observations,validate_triplet_file
from space_one.orchestrator import plan,analyze_observations

class ObservationJoinTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.path=self.root/'maps.npz';np.savez(self.path,maps=np.zeros((3,128,128),np.float32))
        self.schedule=[{'observation_id':'o1','satellite_id':'sat-A','facility_id':'f1','window_id':'w1','mode':'quantification','start_s':100,'end_s':140}]
        self.item={'observation_id':'o1','satellite_id':'sat-A','facility_id':'f1','window_id':'w1','mode':'quantification',
            'maps_path':'maps.npz','sha256':sha256(self.path),'frame_times_s':[100,116,132],'gsd_m':25,
            'source_rc':[64,64],'registered':True,'source_kind':'synthetic'}
        self.manifest={'schema':'space_one_observations_v1','units':'ppm*m','observations':[self.item]}
        self.manifest_path=self.root/'observations.json'
    def tearDown(self):self.tmp.cleanup()
    def bind(self):
        write(self.manifest_path,self.manifest);return bind_observations(self.schedule,self.manifest_path)
    def rejected(self,code):
        with self.assertRaises(IntegrationError) as c:self.bind()
        self.assertEqual(code,c.exception.code)
    def test_real_triplet_binds_ids_and_actual_times(self):
        value=self.bind()[0];self.assertEqual([100,116,132],value['frame_times_s']);self.assertEqual(str(self.path),value['maps_path'])
    def test_another_facility_cannot_reuse_an_observation_id(self):
        self.item['facility_id']='other';self.rejected('OBSERVATION_MISMATCH')
    def test_another_window_cannot_reuse_an_observation_id(self):
        self.item['window_id']='other';self.rejected('OBSERVATION_MISMATCH')
    def test_half_open_schedule_rejects_frame_at_end(self):
        self.item['frame_times_s']=[100,120,140];self.rejected('FRAME_TIMING')
    def test_time_reversal_rejected(self):
        self.item['frame_times_s']=[100,132,116];self.rejected('FRAME_TIMING')
    def test_single_frame_is_never_promoted_to_precision(self):
        self.item['frame_times_s']=[100];self.rejected('FRAME_COUNT')
    def test_registration_cannot_be_assumed(self):
        self.item['registered']=False;self.rejected('REGISTRATION_REQUIRED')
    def test_unit_metadata_is_not_silently_relabelled(self):
        self.manifest['units']='kg/m2';self.rejected('UNIT_MISMATCH')
    def test_changed_image_cannot_keep_old_lineage(self):
        self.path.write_bytes(b'changed');self.rejected('INPUT_HASH_MISMATCH')
    def test_duplicate_observation_is_rejected(self):
        self.manifest['observations'].append(copy.deepcopy(self.item));self.rejected('DUPLICATE_ID')
    def test_truth_arrays_cannot_enter_deployed_inference(self):
        np.savez(self.path,maps=np.zeros((3,128,128),np.float32),clean=np.ones((3,128,128)))
        with self.assertRaises(IntegrationError) as c:validate_triplet_file(self.path)
        self.assertEqual('MAP_FORMAT',c.exception.code)
    def test_signed_observed_concentrations_are_preserved(self):
        maps=np.full((3,128,128),-5,np.float32);np.savez(self.path,maps=maps);validate_triplet_file(self.path)
        with np.load(self.path) as d:np.testing.assert_array_equal(maps,d['maps'])
    def test_mission_mismatch_stops_before_image_processing(self):
        write(self.manifest_path,dict(self.manifest,mission_sha256='another',epoch_utc='2020-01-01T00:00:00Z'))
        result=self.root/'plan.json';write(result,{'schema':'space_one_plan_result_v1','power_verified':True,'mission_sha256':'actual','epoch_utc':'2025-01-01T00:00:00Z'})
        with self.assertRaises(IntegrationError) as c:analyze_observations(result,self.manifest_path,self.root/'out',purpose='general')
        self.assertEqual('MISSION_MISMATCH',c.exception.code);self.assertFalse((self.root/'out').exists())
    def test_empty_schedule_is_not_promoted_by_a_passed_power_check(self):
        result=self.root/'plan.json';write(result,{'schema':'space_one_plan_result_v1','power_verified':True,'planning_status':'no_observations_selected'})
        with self.assertRaises(IntegrationError) as c:analyze_observations(result,self.manifest_path,self.root/'out',purpose='general')
        self.assertEqual('NO_OBSERVATIONS_SELECTED',c.exception.code);self.assertFalse((self.root/'out').exists())

class UnresolvedConfigurationTests(unittest.TestCase):
    def tracking_request(self):
        mission=read(ROOT/'config/mission.json');mission['constraints']['stare_duration_target_s']=40
        return {'schema':'space_one_plan_v1','mission':mission,'parameters':{'orbit':{},'adcs':{},
            'power':read(ROOT/'power/config/model_parameters.json'),'scheduling':read(ROOT/'scheduling/config/model_parameters.json')}}
    def test_old_implicit_tracking_limit_is_not_silently_inherited(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'request.json';out=Path(tmp)/'out';request=self.tracking_request()
            del request['parameters']['scheduling']['tracking_rate_limit_deg_s'];write(path,request)
            with self.assertRaises(IntegrationError) as c:plan(path,out)
            self.assertEqual('PARAMETERS_REQUIRED',c.exception.code);self.assertFalse(out.exists())
    def test_conflicting_tracking_limits_require_a_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'request.json';out=Path(tmp)/'out';request=self.tracking_request()
            request['parameters']['scheduling']['tracking_rate_limit_deg_s']=0.8;write(path,request)
            with self.assertRaises(IntegrationError) as c:plan(path,out)
            self.assertEqual('DECISION_REQUIRED',c.exception.code);self.assertFalse(out.exists())
    def test_80_and_40_seconds_are_reported_before_any_model_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);path=root/'request.json';out=root/'out'
            write(path,{'schema':'space_one_plan_v1','mission':read(ROOT/'config/mission.json'),
                'parameters':{'orbit':{},'adcs':{},'power':read(ROOT/'power/config/model_parameters.json'),
                              'scheduling':read(ROOT/'scheduling/config/model_parameters.json')}})
            before=sha256(ROOT/'config/mission.json')
            with self.assertRaises(IntegrationError) as c:plan(path,out)
            self.assertEqual('DECISION_REQUIRED',c.exception.code);self.assertFalse(out.exists())
            self.assertEqual(before,sha256(ROOT/'config/mission.json'))

if __name__=='__main__':unittest.main()
