"""Ineligible artificial CPU fixtures: no real LES, evaluation dataset or GPU used."""
import copy,json,sys
from pathlib import Path
import numpy as np
import pytest
import torch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import train_les_detector as train
from plume_wind import detector,nets

class Cal:
 def __init__(self,empty=False):
  y,x=np.indices((32,32));base=(10*np.exp(-((y-16)**2+(x-12)**2)/50)).astype(np.float32)
  self.clean=np.stack([np.stack([base,base*1.1,base*.9]) for _ in range(2)])
  if empty:self.clean[:]=0
  self.noisy=self.clean+np.random.default_rng(8 if empty else 7).normal(0,.2,self.clean.shape).astype(np.float32)
  self.meta=[{"index":i,"source_row":16.,"source_col":8.,"emission_mean_kgph":0. if empty else 150.,"snr":0. if empty else 5.,"noise_sigma_ppm_m":25.,"plume_velocity_east_north_mps":None if empty else [[2.,0.],[2.,0.]]} for i in range(2)]
  self.digest=(self.clean.tobytes(),self.noisy.tobytes())
 def __len__(self):return 2
 def noisy_frames(self,i):return self.noisy[i]
 def verify_held(self):assert self.digest==(self.clean.tobytes(),self.noisy.tobytes())
def args(**changes):
 a=train.parser().parse_args(["--name","toy","--recipe","scratch","--domain","real_stat","--train-shards","aux_train_000.npz","--rb-train-shards","aux_train_rb_000.npz","--empty-train-shards","aux_train_empty_000.npz","--steps","3","--batch-size","4","--eval-every","1","--save-every","1","--max-train-seconds","9999","--device","cpu","--num-workers","0","--patience-evals","0"])
 for key,value in changes.items():setattr(a,key,value)
 return a
def fixture(path):
 c,e=Cal(),Cal(True)
 pools={"les":{"clean":c.clean.copy(),"meta":copy.deepcopy(c.meta)},"rb":{"clean":c.clean.copy(),"noisy":c.noisy.copy(),"meta":copy.deepcopy(c.meta)},"empty":{"noisy":e.noisy.copy(),"meta":copy.deepcopy(e.meta)},"old":{"clean":c.clean.copy(),"meta":copy.deepcopy(c.meta)}}
 return {"out":path,"pools":pools,"cal":c,"empty":e}
def test_balanced_domains_labels_and_mixed_positive_source_exactly_per_batch():
 a=args();d=train.TrainSamples(fixture(Path("/unused"))["pools"],a,train.load_config(a.config))
 assert [d.kind(i) for i in range(4)]==["les_stat_pos","rb_pos","stat_neg","rb_neg"]
 a.recipe="mixed";assert [d.kind(i) for i in range(4)]==["old_stat_pos","rb_pos","stat_neg","rb_neg"]
 a.domain="stat";assert [d.kind(i) for i in range(4)]==["les_stat_pos","old_stat_pos","stat_neg","stat_neg"]
def test_single_frame_inputs_targets_do_not_contain_other_frames():
 a=args(context="single");d=train.TrainSamples(fixture(Path("/unused"))["pools"],a,train.load_config(a.config))
 for i in range(4):
  x,y=d[i]
  assert torch.equal(x[0],x[1]) and torch.equal(x[1],x[2])
  assert torch.equal(y[0],y[1]) and torch.equal(y[1],y[2])
def test_stat_only_comparator_never_reads_real_background_training_arrays():
 a=args(domain="stat",rb_train_shards=None,empty_train_shards=None)
 f=fixture(Path("/unused"));pools={"les":f["pools"]["les"]}
 d=train.TrainSamples(pools,a,train.load_config(a.config))
 for i in range(8):
  x,y=d[i]
  assert x.shape==y.shape==(3,32,32) and torch.isfinite(x).all()
def test_counter_based_samples_are_reproducible_and_dihedral_keeps_shape():
 a=args();d=train.TrainSamples(fixture(Path("/unused"))["pools"],a,train.load_config(a.config))
 for i in range(8):
  x,y=d[i];xx,yy=d[i]
  assert torch.equal(x,xx) and torch.equal(y,yy)
  assert x.shape==y.shape==(3,32,32) and torch.isfinite(x).all()
@pytest.mark.parametrize("bad,kind",[("les_val_rb_seq.npz","les"),("aux_train_empty_000.npz","les"),("aux_train_000.npz","rb"),("test_seq.npz","old")])
def test_held_out_or_wrong_kind_shards_cannot_enter_training(bad,kind):
 with pytest.raises(ValueError):train.names(bad,kind)
def test_cuda_admission_fails_before_allocation_without_runner_jobid(monkeypatch):
 monkeypatch.delenv("PLUME_WIND_LES_JOB_ID",raising=False)
 with pytest.raises(ValueError,match="root runner"):train.run_training(args(device="cuda"))
def test_real_unet32_finite_backward_and_complete_artifacts(tmp_path):
 f=fixture(tmp_path/"forward");a=args(steps=2);done=train.run_training(a,fixture=f)
 assert done["test_only"] and done["completed_steps"]==2
 assert done["schema"]!="plume_wind_les_detector_completion_v1"
 assert all((f["out"]/n).is_file() for n in detector.ARTIFACTS)
 initial=torch.load(f["out"]/"initial_state.pt",weights_only=False)
 last=torch.load(f["out"]/"last.pt",weights_only=False)
 assert train.state_sha(initial["model"])!=train.state_sha(last["model"])
 history=json.loads((f["out"]/"history.json").read_text())
 assert len(history)==2 and np.isfinite([r["train_loss"] for r in history]).all()
 assert all(r["n_positive"]==2 and r["n_empty"]==2 for r in history)
 assert last["optimizer_steps"]==done["completed_steps"]
 with pytest.raises(ValueError,match="Artificial"):detector.load_detector(f["out"]/"best.pt",project=tmp_path)
def test_interrupted_resume_matches_uninterrupted_weights_and_selection_exactly(tmp_path):
 full=fixture(tmp_path/"full");partial=fixture(tmp_path/"partial");a=args()
 train.run_training(a,fixture=full)
 with pytest.raises(train.FixtureInterrupt):train.run_training(args(),fixture=partial,interrupt_after=1)
 assert not (partial["out"]/"completion.json").exists()
 train.run_training(args(resume=True),fixture=partial)
 for filename in ("best.pt","last.pt"):
  lhs=torch.load(full["out"]/filename,weights_only=False);rhs=torch.load(partial["out"]/filename,weights_only=False)
  assert train.state_sha(lhs["model"])==train.state_sha(rhs["model"])
  assert lhs["optimizer_steps"]==rhs["optimizer_steps"] and lhs["selection_key"]==rhs["selection_key"]
 assert (partial["out"]/"resume_recovery").is_dir()
def test_resume_cannot_change_optimizer_or_budget(tmp_path):
 f=fixture(tmp_path/"resume_guard")
 with pytest.raises(train.FixtureInterrupt):train.run_training(args(),fixture=f,interrupt_after=1)
 with pytest.raises(ValueError,match="resume cannot change"):train.run_training(args(resume=True,lr=.02),fixture=f)
def test_resume_rejects_altered_archived_source_instead_of_rebasing(tmp_path):
 f=fixture(tmp_path/"source_guard")
 with pytest.raises(train.FixtureInterrupt):train.run_training(args(),fixture=f,interrupt_after=1)
 p=f["out"]/"source_snapshot/scripts/train_les_detector.py";p.chmod(0o644);p.write_text(p.read_text()+"\n# changed\n")
 with pytest.raises(ValueError,match="snapshot changed"):train.run_training(args(resume=True),fixture=f)
def test_declared_wall_stop_commits_full_calibration_terminal_step(tmp_path):
 f=fixture(tmp_path/"wall");done=train.run_training(args(max_train_seconds=1e-9,eval_every=500),fixture=f)
 assert done["completed_steps"]==1 and done["stop_reason"]=="declared_wall_full_calibration"
 h=json.loads((f["out"]/"history.json").read_text())
 assert h[-1]["optimizer_steps"]==1 and h[-1]["n_positive"]==h[-1]["n_empty"]==2
def test_first_tie_and_early_stop_use_full_cal_history_only(tmp_path,monkeypatch):
 def constant(model,cal,empty,a):
  return {"selection_key":[1.,1.,-.1,.5],"n_positive":len(cal),"n_empty":len(empty),"fixture":True}
 monkeypatch.setattr(train,"evaluate",constant)
 done=train.run_training(args(patience_evals=1),fixture=fixture(tmp_path/"tie"))
 assert done["selected_step"]==1 and done["completed_steps"]==2 and done["stop_reason"]=="calibration_early_stop"
def test_nonfinite_update_never_writes_completed_model(tmp_path):
 f=fixture(tmp_path/"nan");f["pools"]["les"]["clean"][0]=np.nan;f["pools"]["les"]["clean"][1]=np.nan
 with pytest.raises((ValueError,RuntimeError)):train.run_training(args(),fixture=f)
 assert not (f["out"]/"completion.json").exists()
def test_exact_old_seg_initialization_and_wrong_task_rejection(tmp_path):
 old=nets.build("seg","unet",32);folder=tmp_path/"old";folder.mkdir();path=folder/"best.pt"
 torch.save({"model":old.state_dict()},path)
 for name in ("completion.json","train.provenance.json","train.status.json","history.json"):(folder/name).write_text("{}")
 ck={"_protocol_verified":True,"_checkpoint_sha256":train.record(path)["sha256"],"task":"seg","arch":"unet","width":32,"model":old.state_dict()}
 a=args(recipe="finetune",init_checkpoint=str(path))
 model,origin,files=train.initialize(a,tmp_path,old_loader=lambda *x:(old,ck))
 assert train.state_sha(model.state_dict())==train.state_sha(old.state_dict())==origin["state_sha256"]
 assert origin["kind"]=="verified_old_aux_checkpoint" and len(files)==5
 ck["task"]="denoise"
 with pytest.raises(ValueError,match="proven old"):train.initialize(a,tmp_path,old_loader=lambda *x:(old,ck))

