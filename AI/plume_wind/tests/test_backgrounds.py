"""Artificial unit fixtures only. No real evaluation/model is read by these tests."""
import copy
import sys
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from plume_wind.backgrounds import compose_background,crop_candidates,robust_sigma,validate_noise_proof
from prepare_les_rb import description,cohort_stream,empty_metadata,training_noise_sigma,COUNTS
def proof():
 return {"schema":"plume_wind_real_noise_decomposition_v1","status":"measured","fixed_variance_fraction":.6,"source_files":{"artificial_fixture":"a"*64},"analysis_source_sha256":"b"*64,"test_only":True}
def texture():
 yy,xx=np.indices((128,128));return (100+20*np.sin(xx/5)+40*np.cos(yy/8)).astype(np.float32)
def test_native_keeps_static_crop_exactly_and_noise_is_independent():
 b=texture();clean=np.zeros((3,128,128),np.float32)
 frames,e=compose_background(clean,b,np.random.default_rng(4),mode="native",noise_sigma=100,noise_proof=proof())
 expected=np.random.default_rng(4).normal(0,1,clean.shape)*np.std(b.astype(np.float64))*np.sqrt(.4/.6)+b
 np.testing.assert_array_equal(frames,expected.astype(np.float32))
 assert e["native_background_factor"]==1
 assert not np.array_equal(frames[0],frames[1])
 assert e["realized_fixed_variance_fraction"]==pytest.approx(.6,abs=.01)
@pytest.mark.parametrize("sigma",[25,50,100,200])
def test_scaled_matches_absolute_robust_noise_and_preserves_clean(sigma):
 c=np.ones((3,128,128),np.float32)*170
 a,e=compose_background(c,texture(),np.random.default_rng(11),mode="scaled",noise_sigma=sigma,noise_proof=proof())
 assert e["realized_robust_sigma_ppm_m"]==pytest.approx(sigma,rel=1e-12)
 assert robust_sigma(a-c)==pytest.approx(sigma,rel=1e-6)
@pytest.mark.parametrize("bad",[{},{"schema":"synthetic_sensitivity","fixed_variance_fraction":.5},None])
def test_no_synthetic_assumption_mislabelled_as_measurement(bad):
 with pytest.raises(ValueError):validate_noise_proof(bad)
def test_known_positive_label_and_safety_buffer_never_in_crop():
 a=np.tile(texture(),(3,3));m=np.zeros(a.shape,np.uint8);m[128,128]=1
 rows=list(crop_candidates(a,m,size=128,stride=64,buffer_px=12))
 assert rows
 for y,x,_,_ in rows:
  yy,xx=np.indices((128,128))
  assert np.min(abs(yy+y-128)+abs(xx+x-128))>12
def test_zeros_and_nonfinite_crops_rejected():
 assert not list(crop_candidates(np.zeros((128,128)),np.zeros((128,128))))
 a=texture();a[1,1]=np.nan
 assert not list(crop_candidates(a,np.zeros((128,128))))
def test_catalog_csv_negative_does_not_override_spatial_plume_label():
 a=np.tile(texture(),(3,3));m=np.zeros(a.shape,np.uint8);m[20:30,20:30]=1
 rows=list(crop_candidates(a,m,size=128,stride=64,buffer_px=12))
 assert rows and all(not (row==0 and col==0) for row,col,_,_ in rows)
def test_robust_sigma_sparse_nonnegative_product_has_documented_fallback():
 a=np.zeros((128,128));a.ravel()[:1600]=np.linspace(1,1000,1600)
 assert robust_sigma(a)>0
def test_target_variants_and_native_share_background_seed_stream():
 assert cohort_stream("les_tval_rb_n025","val",False)==cohort_stream("les_tval_rb_n200","val",False)==cohort_stream("les_tval_rb_native","val",False)
 assert cohort_stream("les_tval_rb_n025","val",False)!=cohort_stream("les_ttest_rb_n025","test",False)
def test_dataset_names_roles_and_unmodified_base_names():
 assert description("les_cal_rb")==("cal",False,"scaled","les_cal")
 assert description("les_tval_rb_native")==("val",False,"native","les_tval_n025")
 assert description("aux_train_empty_000")==("train",True,"scaled",None)
 assert description("aux_train_rb_000")==("train",False,"scaled","aux_train_000")
 assert COUNTS["les_cal_empty"]==300 and COUNTS["les_test_rb"]==250
 with pytest.raises(ValueError):description("les_val_rb17")
def test_empty_known_source_has_matched_prior_and_no_fake_flow_truth():
 m=empty_metadata(0,"train",np.random.default_rng(4))
 assert np.hypot(m["source_row"]-64,m["source_col"]-64)==pytest.approx(.3*128)
 assert m["emission_mean_kgph"]==0 and m["motion_truth"]=="absent_no_plume"
 assert "wind_speed_mps" not in m and "plume_velocity_east_north_mps" not in m
def test_train_hybrid_covers_large_relative_sigma_and_counterbalanced_target_levels():
 c=np.full((3,128,128),40000,np.float32)
 values=[training_noise_sigma(c,i,np.random.SeedSequence([9,i])) for i in range(16)]
 assert [x[1]["kind"] for x in values].count("relative_peak_over_loguniform_snr")==8
 assert sorted(x[0] for x in values[1::2])==[25.,25.,50.,50.,100.,100.,200.,200.]
 assert min(x[0] for x in values[::2])>200
 assert all(1.5<=x[1]["snr_draw"]<=40 for x in values[::2])
def test_third_train_sigma_seed_preserves_previously_frozen_empty_and_eval_streams():
 a=np.random.SeedSequence([20261114,123,42]).spawn(2)
 b=np.random.SeedSequence([20261114,123,42]).spawn(3)
 for i in range(2):np.testing.assert_array_equal(np.random.default_rng(a[i]).normal(size=200),np.random.default_rng(b[i]).normal(size=200))

