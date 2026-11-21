"""SERVER-only artificial pipeline fixtures. No physical dataset/model is inferred."""
import copy,json,sys
from pathlib import Path
import numpy as np
import pytest
import torch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import train_les_pipeline_aux as train
from plume_wind import nets
from plume_wind.input_pipeline import PlumeInputPipeline,emission_frames
from plume_wind.pipeline_nets import load_pipeline_aux,source_binding,observed_velocity
class Cache:
 def __init__(self,root,*,detected=(True,True),source="les"):
  y,x=np.indices((32,32));c=(10*np.exp(-((y-16)**2+(x-12)**2)/35)).astype(np.float32)
  self.clean=np.stack([np.stack([c,c*.9,c*1.1]) for _ in range(2)])
  self.raw=self.clean+np.random.default_rng(12).normal(0,.5,self.clean.shape).astype(np.float32)
  self.gate=np.zeros((2,32,32),np.float32);self.gate[:,7:26,4:26]=.6
  self.detected=np.array(detected,bool);self.path=Path(root)
  self.meta=[{"index":i,"source_row":16.,"source_col":8.,"emission_mean_kgph":150.,"snr":5.,"noise_sigma_ppm_m":25.,"gsd_m":4.,"dt1_s":2.,"dt2_s":4.,"plume_velocity_east_north_mps":[[2.,1.],[2.,1.]]} for i in range(2)]
  self.manifest={"input":{"source":source,"role":"train","files":{},"name":"artificial_fixture"}}
  self._profile=PlumeInputPipeline(mode="oracle",project=train.ROOT).profile
  self.saved=(self.raw.tobytes(),self.gate.tobytes(),self.clean.tobytes())
 def __len__(self):return 2
 def profile(self,branch):return self._profile
 def reference(self):return {"path":"ineligible_fixture","samples":2}
 def verify(self):assert self.saved==(self.raw.tobytes(),self.gate.tobytes(),self.clean.tobytes())
def args(task="denoise",**changes):
 extra=["--input-velocity","artificial_vel"] if task=="regress" else []
 a=train.parser().parse_args(["--name","toy","--task",task,"--branch","oracle","--recipe","scratch","--train-cache","artificial_train","--cal-cache","artificial_cal","--device","cpu","--steps","2","--batch-size","2","--eval-every","1","--save-every","1","--patience-evals","0","--num-workers","0","--max-train-seconds","9999",*extra])
 for k,v in changes.items():setattr(a,k,v)
 return a
def fixture(path,task="denoise"):
 tr=Cache(path/"train");cal=Cache(path/"cal",detected=(True,False))
 models={"velocity":nets.build("vel","unet",32).eval()} if task=="regress" else {}
 return {"out":path,"pools":[{"cache":tr,"clean":tr.clean,"eligible":np.array([0,1]),"source":"les"}],"cal":cal,"clean":cal.clean,"models":models}
def batch():
 raw=torch.ones((2,3,32,32))*20;clean=torch.ones_like(raw)*10;gate=torch.zeros((2,32,32));gate[:,8:24,8:24]=.5
 return {"raw":raw,"clean":clean,"gate":gate,"source":torch.tensor([[16.,16.],[16.,16.]]),"en_target":torch.tensor([[[2.,1.],[2.,1.]],[[2.,1.],[2.,1.]]]),"q":torch.tensor([150.,150.]),"gsd":torch.tensor([4.,4.]),"dt":torch.tensor([[2.,4.],[2.,4.]]),"pair":torch.tensor([0,1])}
def test_common_soft_gate_and_DN_clean_target_are_applied_once():
 a=args();x,y,valid,support=train.prepare_batch(batch(),a,{})
 assert x[0,0,16,16]==1 and y[0,0,16,16]==.5
 assert x[0,0,0,0]==y[0,0,0,0]==0 and support[0,0,16,16] and valid.all()
def test_step5_ungated_RG_mass_is_area_restricted_without_feather_square():
 raw=np.ones((3,32,32),np.float32)*20;g=np.zeros((32,32),np.float32);g[8:24,8:24]=.5
 ungated=train.view(raw,g,"ungated");gated=train.view(raw,g,"gated")
 assert ungated["frames"][0,0,0]==20
 u=emission_frames(ungated["frames"],ungated);v=emission_frames(gated["frames"],gated)
 assert u[0,16,16]==20 and u[0,0,0]==0 and v[0,16,16]==10
def test_RG_features_and_target_ignore_true_wind_entirely(monkeypatch):
 monkeypatch.setattr(nets,"apply_vel",lambda *a,**k:(2.,1.))
 a=args("regress");b=batch()
 x,y,valid,_=train.prepare_batch(b,a,{"velocity":object()})
 b["en_target"][:]=1e9
 xx,yy,vv,_=train.prepare_batch(b,a,{"velocity":object()})
 assert torch.equal(x,xx) and torch.equal(y,yy) and torch.equal(valid,vv)
 # Pixel displacement2,1 at GSD4 dt2/4 yields meanEN3,-1.5.
 assert x[0,3,16,16].item()==pytest.approx(3/np.hypot(3,1.5),rel=1e-6)
def test_observed_velocity_uses_only_images_and_known_geometry(monkeypatch):
 monkeypatch.setattr(nets,"apply_vel",lambda *a,**k:(2.,1.))
 v=observed_velocity(object(),np.ones((3,32,32),np.float32),{"gsd_m":4,"dt1_s":2,"dt2_s":4,"true_wind":[1e99,1e99]})
 np.testing.assert_array_equal(v,np.array([[4,-2],[2,-1]],np.float32))
def test_DN_rejection_is_actual_zero_vs_full_C_error_not_constant():
 cache=Cache(Path("/unused"),detected=(False,False));a=args();report=train.evaluate(nets.build("denoise","unet",32),cache,cache.clean,a,{})
 expected=np.mean([np.abs(c).mean()/np.abs(r-c).mean() for r,c in zip(cache.raw,cache.clean)])
 assert report["selection_key"][0]==pytest.approx(expected,rel=1e-6) and report["no_output"]==2
 assert report["selection_key"][0]!=1
@pytest.mark.parametrize("task",["vel","regress"])
def test_no_output_stays_failure_in_full_velocity_or_Q_denominator(task):
 cache=Cache(Path("/unused"),detected=(False,False));a=args(task)
 report=train.evaluate(nets.build(task,"unet",32),cache,cache.clean,a,{})
 assert report["samples"]==2 and report["within20"]==0 and report["no_output"]==2
 assert report["selection_key"]==[0.,10.]
@pytest.mark.parametrize("task",["denoise","vel","regress"])
def test_original_task_models_make_finite_backward_updates_and_ineligible_proofs(tmp_path,task):
 a=args(task);f=fixture(tmp_path/task,task);done=train.run_training(a,fixture=f)
 assert done["test_only"] and done["completed_steps"]==2 and done["diagnostic_only"]
 initial=torch.load(f["out"]/"initial_state.pt",weights_only=False);last=torch.load(f["out"]/"last.pt",weights_only=False)
 assert train.state_sha(initial["model"])!=train.state_sha(last["model"])
 h=json.loads((f["out"]/"history.json").read_text())
 assert len(h)==2 and np.isfinite([r["train_loss"] for r in h]).all()
 with pytest.raises(ValueError,match="fixture"):load_pipeline_aux(f["out"]/"best.pt",project=tmp_path)
def test_pipeline_interruption_resume_is_bitwise_identical(tmp_path):
 full=fixture(tmp_path/"full");partial=fixture(tmp_path/"part")
 train.run_training(args(steps=3),fixture=full)
 with pytest.raises(train.FixtureInterrupt):train.run_training(args(steps=3),fixture=partial,interrupt_after=1)
 train.run_training(args(steps=3,resume=True),fixture=partial)
 for name in ("best.pt","last.pt"):
  a=torch.load(full["out"]/name,weights_only=False);b=torch.load(partial["out"]/name,weights_only=False)
  assert train.state_sha(a["model"])==train.state_sha(b["model"]) and a["selection_key"]==b["selection_key"]
def test_wall_stop_commits_terminal_full_calibration(tmp_path):
 done=train.run_training(args(steps=3,eval_every=500,max_train_seconds=1e-9),fixture=fixture(tmp_path/"wall"))
 assert done["completed_steps"]==1 and done["stop_reason"]=="declared_wall_full_calibration"
@pytest.mark.parametrize("name",["les_val_rb","les_tval_rb_n025","les_test_rb","gf5"])
def test_validation_test_external_cannot_be_training_cache(name,tmp_path):
 with pytest.raises(ValueError,match="forbidden"):source_binding(tmp_path,name)
def test_pipeline_cuda_requires_root_job_before_reading_cohorts(monkeypatch):
 monkeypatch.delenv("PLUME_WIND_LES_JOB_ID",raising=False)
 with pytest.raises(ValueError,match="root GPU"):train.run_training(args(device="cuda"))

