"""Artificial observation-cache fixtures, explicitly ineligible for production."""
import copy,json,sys
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import prepare_les_pipeline_cache as prepare
from plume_wind.pipeline_nets import ObservationCache,canonical_sha,CACHE_SCHEMA,ADDENDUM_SHA,source_binding
from plume_wind.input_pipeline import PlumeInputPipeline
def fixture(project):
 y,x=np.indices((32,32));c=(10*np.exp(-((y-16)**2+(x-12)**2)/35)).astype(np.float32)
 clean=np.stack([np.stack([c,c*.9,c*1.1]) for _ in range(2)])
 raw=clean+np.random.default_rng(3).normal(0,.1,clean.shape).astype(np.float32)
 meta=[{"index":i,"source_row":16.,"source_col":8.,"emission_mean_kgph":150.,"gsd_m":4.,"dt1_s":2.,"dt2_s":4.} for i in range(2)]
 profiles={"oracle":PlumeInputPipeline(mode="oracle",project=prepare.ROOT).profile}
 return {"project":project,"clean":clean,"raw":raw,"meta":meta,"input":{"name":"aux_train_000","role":"train","source":"les","files":{},"fingerprint":"artificial","folder":"data/les","stem":"aux_train_000"},"profiles":profiles}
def args():
 return prepare.parser().parse_args(["--name","toy_cache","--cohort","aux_train_000","--mode","oracle","--device","cpu"])
def test_oracle_cache_preserves_observed_arrays_full_order_and_one_common_gate(tmp_path):
 project=tmp_path/"project";f=fixture(project);p=prepare.build(args(),project,fixture=f)
 cache=ObservationCache(p,project,required_role="train",allow_fixture=True,verify_models=False)
 np.testing.assert_array_equal(cache.raw,f["raw"])
 assert len(cache)==2 and cache.gate.shape==(2,32,32) and cache.detected.all()
 assert cache.manifest["diagnostic_only"] and cache.manifest["neural_detector_calls"]==0
 assert cache.meta==f["meta"] and cache.manifest["sample_order_sha256"]==canonical_sha(f["meta"])
 with pytest.raises(ValueError,match="fixture"):ObservationCache(p,project)
 with pytest.raises(FileExistsError):prepare.build(args(),project,fixture=f)
def test_calibration_role_cannot_be_loaded_as_training(tmp_path):
 project=tmp_path/"project";f=fixture(project);f["input"]["role"]="cal";f["input"]["name"]="les_cal_rb"
 p=prepare.build(args(),project,fixture=f)
 with pytest.raises(ValueError,match="TRAIN"):ObservationCache(p,project,required_role="train",allow_fixture=True,verify_models=False)
def test_changed_observation_bytes_fail_without_rebasing_manifest(tmp_path):
 project=tmp_path/"project";p=prepare.build(args(),project,fixture=fixture(project))
 raw=np.load(p/"raw.npy",mmap_mode="r+");raw[0,0,0,0]+=1;raw.flush();del raw
 with pytest.raises(ValueError,match="artifact changed"):ObservationCache(p,project,allow_fixture=True,verify_models=False)
def test_derived_cache_references_parent_arrays_without_duplicate_raw(tmp_path):
 project=tmp_path/"project";p=prepare.build(args(),project,fixture=fixture(project))
 base=ObservationCache(p,project,allow_fixture=True,verify_models=False)
 child=p.with_name("derived");child.mkdir();m=copy.deepcopy(base.manifest)
 m.update(base_cache=base.reference(),files={},processing_branch="oracle",dependencies={})
 (child/"manifest.json").write_text(json.dumps(m))
 cache=ObservationCache(child,project,allow_fixture=True,verify_models=False)
 np.testing.assert_array_equal(cache.raw,base.raw)
 assert not (child/"raw.npy").exists() and cache.base is not None
def test_probability_gate_or_order_tampering_rejected_even_if_json_rewritten(tmp_path):
 project=tmp_path/"project";p=prepare.build(args(),project,fixture=fixture(project))
 m=json.loads((p/"manifest.json").read_text());m["sample_order_sha256"]="f"*64;(p/"manifest.json").write_text(json.dumps(m))
 with pytest.raises(ValueError,match="order"):ObservationCache(p,project,allow_fixture=True,verify_models=False)
@pytest.mark.parametrize("name",["les_val_rb","les_tval_rb_native","les_test_rb","les_ttest_rb_n025","gf5"])
def test_forbidden_populations_fail_before_any_neural_prediction(name,tmp_path):
 with pytest.raises(ValueError,match="forbidden"):source_binding(tmp_path,name)
def test_GPU_cache_needs_explicit_root_evaluation_job(monkeypatch):
 monkeypatch.delenv("PLUME_WIND_LES_JOB_ID",raising=False);a=args();a.device="cuda"
 with pytest.raises(ValueError,match="root evaluation"):prepare.build(a)

