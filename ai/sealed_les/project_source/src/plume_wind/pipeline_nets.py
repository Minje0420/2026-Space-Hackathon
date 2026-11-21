"""New M2/M3 model and observation-cache proofs. Original C helpers are untouched."""
from __future__ import annotations
import hashlib,json,math,re,sys
from pathlib import Path
import numpy as np
import torch
from . import nets
from .detector import ADDENDUM_SHA,canonical_sha,inside,record,read_json
PROJECT=Path(__file__).resolve().parents[2]
SCHEMA="plume_wind_les_pipeline_aux_completion_v1"
CHECKPOINT_SCHEMA="plume_wind_les_pipeline_aux_checkpoint_v1"
CACHE_SCHEMA="plume_wind_les_pipeline_observations_v1"
TASKS=("denoise","vel","regress")
BRANCHES=("oracle","gated","ungated")
ARTIFACTS=("best.pt","last.pt","resume.pt","initial_state.pt","history.json","train.provenance.json","train.status.json","best_cal_report.json","effective_config.json")
CORE=("src/plume_wind/nets.py","src/plume_wind/v3.py","src/plume_wind/synth.py","src/plume_wind/input_pipeline.py","src/plume_wind/detector.py","src/plume_wind/gating.py")
def observed_velocity(model,frames,known,device="cpu"):
 """Predict two pair displacements; only observed images and known GSD/dt enter."""
 out=[]
 for pair in range(2):
  u,v=nets.apply_vel(model,frames[pair],frames[pair+1],device)
  dt=float(known["dt1_s"] if pair==0 else known["dt2_s"]);gsd=float(known["gsd_m"])
  if not dt>0 or not gsd>0:raise ValueError("positive known geometry required")
  out.append([u*gsd/dt,-v*gsd/dt])
 return np.asarray(out,dtype=np.float32)
def state_sha(state):
 h=hashlib.sha256()
 for key,value in sorted(state.items()):
  a=value.detach().cpu().contiguous().numpy();h.update(key.encode());h.update(str(a.dtype).encode());h.update(str(a.shape).encode());h.update(a.tobytes())
 return h.hexdigest()
def selected_history(history):
 if not history:raise ValueError("missing full-calibration model history")
 steps=[r.get("optimizer_steps") for r in history]
 if any(type(s)is not int or s<1 for s in steps) or steps!=sorted(set(steps)):raise ValueError("unordered/incomplete model history")
 if any(not r.get("selection_key") or not np.isfinite(r["selection_key"]).all() or r.get("samples")!=300 for r in history):raise ValueError("model selection must use the complete finite CAL_RB300 history")
 return min(history,key=lambda r:tuple(r["selection_key"]))
def source_binding(project,name,source="les"):
 """Admit only explicit registered TRAIN or the two fixed calibration cohorts."""
 project=Path(project)
 if source=="old":
  if not re.fullmatch(r"aux_train_00[01]",name):raise ValueError("old input must be AUX000/001 TRAIN")
  sys.path.insert(0,str(project/"scripts"));from verify_v3_inputs import verify_inputs
  v=verify_inputs(project);role="train";folder="data/v2";fingerprint=v["training_files"];group=v["training_files"]
 elif source=="les":
  if name not in ("les_cal_rb","les_cal_empty") and not re.fullmatch(r"aux_train_(?:rb_|empty_)?[0-9]{3,}",name):raise ValueError("VAL/TEST/external data is forbidden in training caches")
  sys.path.insert(0,str(project/"scripts"));from verify_les_inputs import verify_inputs
  role="cal" if name.startswith("les_cal") else "train";v=verify_inputs(project,required_splits=[name] if role=="cal" else [])
  if v.get("test_only"):raise ValueError("fixture cohorts cannot make production caches")
  folder="data/les";group=v["fixed_files"] if role=="cal" else v["training_files"]
  fingerprints=v["split_fingerprints"] if role=="cal" else v["training_fingerprints"]
  if name not in fingerprints:raise ValueError("cohort must be registered before cache generation")
  fingerprint=fingerprints[name]
 else:raise ValueError("unknown training source domain")
 stem=name+"_seq" if role=="cal" else name
 relatives=[folder+"/"+stem+".npz",folder+"/"+stem+".meta.jsonl"]
 if source=="les":relatives.append(folder+"/generation/"+name+".json")
 files={}
 for rel in relatives:
  value=record(inside(project,rel))
  if group.get(rel)!=value:raise ValueError("cache source is unregistered/wrong-role/changed: "+rel)
  files[rel]=value
 return {"name":name,"source":source,"role":role,"files":files,"fingerprint":canonical_sha(files) if source=="old" else fingerprint,"stem":stem,"folder":folder}
def proof_files(path,project):
 path=Path(path);project=Path(project);folder=path.parent;result={}
 for name in set(ARTIFACTS)|{"completion.json","best_val_report.json"}:
  p=folder/name
  if p.is_file():result[p.relative_to(project).as_posix()]=record(p)
 provenance=read_json(folder/"train.provenance.json")
 for rel in provenance.get("source_files",{}):
  p=folder/"source_snapshot"/rel
  if p.is_file():result[p.relative_to(project).as_posix()]=record(p)
 return result
def verify_profile(project,profile):
 from .input_pipeline import PlumeInputPipeline
 branch=profile["mode"]
 if branch not in BRANCHES:raise ValueError("unknown cache pipeline")
 seal=None if branch=="oracle" else inside(project,profile["detector"]["seal"]["path"])
 pipeline=PlumeInputPipeline(mode=branch,project=project,detector_seal=seal,device="cpu",gate_parameters=profile["gate_parameters"] if branch=="oracle" else None)
 if pipeline.profile!=profile:raise ValueError("current frozen detection/gate pipeline differs from cache")
 pipeline.verify()
 return pipeline
class ObservationCache:
 """Memory-mapped observations; original source/role/order and every array are bound."""
 def __init__(self,path,project=PROJECT,*,required_role=None,allow_fixture=False,verify_models=True):
  self.project=Path(project).resolve();self.path=Path(path).resolve()
  if not self.path.is_relative_to(self.project):raise ValueError("cache must be inside its project")
  manifest=self.path/"manifest.json";self.manifest=read_json(manifest);m=self.manifest
  if m.get("schema")!=CACHE_SCHEMA or m.get("status")!="complete" or m.get("addendum_sha256")!=ADDENDUM_SHA or m.get("test_only") and not allow_fixture:raise ValueError("partial/fixture/foreign pipeline cache")
  if required_role and m["input"]["role"]!=required_role:raise ValueError("calibration/evaluation cache cannot be a TRAIN input")
  n=m["samples"];shape=(n,3,m["size"],m["size"])
  if not n or m["size"]!=128 and not allow_fixture:raise ValueError("complete native128 cache required")
  self.held={str(manifest):record(manifest)}
  for rel,expected in m["files"].items():
   p=inside(self.path,rel)
   if record(p)!=expected:raise ValueError("cached observation artifact changed")
   self.held[str(p)]=expected
  self.base=None
  if m.get("base_cache"):
   reference=m["base_cache"];self.base=ObservationCache(inside(self.project,reference["path"]),self.project,required_role=required_role,allow_fixture=allow_fixture,verify_models=verify_models)
   if self.base.reference()!=reference or self.base.manifest["input"]!=m["input"]:raise ValueError("derived cache changed its exact parent observations")
   self.raw,self.probabilities,self.gate,self.detected,self.meta=[getattr(self.base,k) for k in ("raw","probabilities","gate","detected","meta")]
   self.held.update(self.base.held)
  else:
   self.raw=np.load(self.path/"raw.npy",mmap_mode="r",allow_pickle=False)
   self.probabilities=np.load(self.path/"probabilities.npy",mmap_mode="r",allow_pickle=False)
   self.gate=np.load(self.path/"gate.npy",mmap_mode="r",allow_pickle=False)
   self.detected=np.load(self.path/"detected.npy",mmap_mode="r",allow_pickle=False)
   self.meta=[json.loads(s) for s in (self.path/"meta.jsonl").read_text().splitlines()]
  if self.raw.shape!=shape or self.probabilities.shape!=shape or self.gate.shape!=(n,*shape[-2:]) or self.detected.shape!=(n,) or self.detected.dtype!=np.bool_:raise ValueError("cache population/array geometry differs")
  if any(a.dtype!=np.float32 or not np.isfinite(a).all() for a in (self.raw,self.probabilities,self.gate)) or (self.gate<0).any() or (self.gate>1).any() or (self.probabilities<0).any() or (self.probabilities>1).any():raise ValueError("invalid cached observations/probabilities/common gates")
  if len(self.meta)!=n or [x.get("index") for x in self.meta]!=list(range(n)) or canonical_sha(self.meta)!=m["sample_order_sha256"]:raise ValueError("cache sample order is incomplete")
  if not allow_fixture:
   if source_binding(self.project,m["input"]["name"],m["input"]["source"])!=m["input"]:raise ValueError("cache original cohort binding changed")
   self.held.update({str(self.project/rel):value for rel,value in m["input"]["files"].items()})
   for rel,expected in m["source_files"].items():
    if record(self.path/"source_snapshot"/rel)!=expected:raise ValueError("cache archived source changed")
    self.held[str(self.path/"source_snapshot"/rel)]=expected
   for rel in CORE:
    if m["source_files"].get(rel)!=record(self.project/rel):raise ValueError("cache numerical inference semantics changed")
   if verify_models:
    for branch,profile in m["pipeline_profiles"].items():verify_profile(self.project,profile)
    for key,dependency in m.get("dependencies",{}).items():
     model,ck,evidence=load_dependency(inside(self.project,dependency["path"]),self.project,"cpu",task=dependency["task"],branch=m["processing_branch"],profile_sha256=canonical_sha(self.profile(m["processing_branch"])))
     if evidence!=dependency["record"]:raise ValueError("derived model-chain weights/proofs changed")
     del model,ck
  for key,filename,expected_shape in (("denoised","denoised.npy",shape),("estimated_velocity","estimated_velocity.npy",(n,2,2))):
   value=np.load(self.path/filename,mmap_mode="r",allow_pickle=False) if filename in m["files"] else getattr(self.base,key,None) if self.base else None
   if value is not None and (value.shape!=expected_shape or value.dtype!=np.float32):raise ValueError("derived observation-chain shape/dtype differs")
   setattr(self,key,value)
  self.manifest_sha256=record(manifest)["sha256"]
 def __len__(self):return self.manifest["samples"]
 def verify(self):
  for name,h in self.held.items():
   if record(name)!=h:raise RuntimeError("held observation cache changed")
 def profile(self,branch):
  if branch not in self.manifest["pipeline_profiles"]:raise ValueError("cache is for a different oracle/detector family")
  return self.manifest["pipeline_profiles"][branch]
 def reference(self):
  return {"path":self.path.relative_to(self.project).as_posix(),"manifest_sha256":self.manifest_sha256,"input":self.manifest["input"],"samples":len(self),"sample_order_sha256":self.manifest["sample_order_sha256"]}
def load_dependency(path,project=PROJECT,device="cpu",*,task=None,branch=None,profile_sha256=None):
 path=Path(path).resolve();project=Path(project).resolve()
 completion=read_json(path.parent/"completion.json")
 if completion.get("schema")==SCHEMA:
  model,ck,evidence=load_pipeline_aux(path,device=device,project=project)
  if branch and ck["branch"]!=branch or profile_sha256 and ck["pipeline_profile_sha256"]!=profile_sha256:raise ValueError("learned dependency belongs to a different gate/branch")
 else:
  from .nets import load_aux
  model,ck=load_aux(path,device)
  evidence={"path":path.relative_to(project).as_posix(),"sha256":ck["_checkpoint_sha256"],"completion_sha256":record(path.parent/"completion.json")["sha256"],"training_domain":"frozen_v3_transfer","diagnostic_only":False}
  evidence["held_files"]=proof_files(path,project)
 if task and ck.get("task")!=task:raise ValueError("learned dependency has wrong task")
 if not ck.get("_protocol_verified") or record(path)["sha256"]!=ck["_checkpoint_sha256"]:raise ValueError("dependency proof is incomplete")
 return model,ck,evidence
def load_pipeline_aux(path,device="cpu",project=PROJECT):
 project=Path(project).resolve();path=Path(path).resolve()
 if not path.is_relative_to(project) or path.name!="best.pt":raise ValueError("pipeline weights require their named completed best checkpoint")
 folder=path.parent;c=read_json(folder/"completion.json");p=read_json(folder/"train.provenance.json")
 if c.get("schema")!=SCHEMA or c.get("status")!="complete" or c.get("test_only")is not False or p.get("test_only")is not False:raise ValueError("fixture/partial pipeline model cannot enter inference")
 for name in ARTIFACTS:
  if record(folder/name)!=c["artifacts"].get(name):raise ValueError("pipeline completion artifact changed: "+name)
 effective=read_json(folder/"effective_config.json")
 if effective!=p["effective_protocol"] or canonical_sha(effective)!=c["protocol_fingerprint"] or p["protocol_fingerprint"]!=c["protocol_fingerprint"]:raise ValueError("pipeline training protocol differs")
 branch=p["branch"];task=p["task"]
 if branch not in BRANCHES or task not in TASKS or bool(c["diagnostic_only"])!=(branch=="oracle"):raise ValueError("pipeline model task/oracle eligibility invalid")
 if p["pipeline_profile_sha256"]!=canonical_sha(p["pipeline_profile"]) or p["pipeline_profile_sha256"]!=c["pipeline_profile_sha256"]:raise ValueError("input-pipeline numerical profile mismatch")
 verify_profile(project,p["pipeline_profile"])
 sys.path.insert(0,str(project/"scripts"));from verify_les_inputs import verify_inputs
 v=verify_inputs(project,required_splits=("les_cal_rb",))
 if v.get("test_only") or v["protocol_uid"]!=p["protocol_uid"] or v["split_fingerprints"]["les_cal_rb"]!=p["calibration_fingerprint"]:raise ValueError("model calibration protocol changed")
 for relative,h in p["training_files"].items():
  if relative.startswith("data/v2/"):
   from verify_v3_inputs import verify_inputs as old_verify
   known=old_verify(project)["training_files"]
  else:known=v["training_files"]
  if known.get(relative)!=h or record(inside(project,relative))!=h:raise ValueError("model TRAIN source is foreign/changed")
 for relative,h in p["calibration_files"].items():
  if relative not in ("data/les/les_cal_rb_seq.npz","data/les/les_cal_rb_seq.meta.jsonl","data/les/generation/les_cal_rb.json") or v["fixed_files"].get(relative)!=h or record(inside(project,relative))!=h:raise ValueError("pipeline selection used a foreign/changed calibration")
 bound_training={};has_old=False;held=proof_files(path,project)
 for ref in p["training_caches"]:
  cache=ObservationCache(inside(project,ref["path"]),project,required_role="train")
  if cache.reference()!=ref:raise ValueError("pipeline training cache changed")
  if canonical_sha(cache.profile(branch))!=p["pipeline_profile_sha256"]:raise ValueError("training cache uses a different gate/presence pipeline")
  bound_training.update(cache.manifest["input"]["files"]);has_old|=cache.manifest["input"]["source"]=="old"
  held.update({Path(name).relative_to(project).as_posix():value for name,value in cache.held.items()})
 if bound_training!=p["training_files"] or has_old!=(p["recipe"]=="mixed"):raise ValueError("explicit cache cohort/source mix differs from model proof")
 cal=ObservationCache(inside(project,p["calibration_cache"]["path"]),project,required_role="cal")
 if cal.reference()!=p["calibration_cache"]:raise ValueError("model calibration observation cache changed")
 held.update({Path(name).relative_to(project).as_posix():value for name,value in cal.held.items()})
 if cal.manifest["input"]["name"]!="les_cal_rb" or cal.manifest["input"]["fingerprint"]!=p["calibration_fingerprint"] or canonical_sha(cal.profile(branch))!=p["pipeline_profile_sha256"]:raise ValueError("model selection cache is not the exact positive CAL_RB/pipeline")
 for rel,h in p["source_files"].items():
  if record(folder/"source_snapshot"/rel)!=h:raise ValueError("archived model source changed")
 for rel in CORE:
  if p["source_files"].get(rel)!=record(project/rel):raise ValueError("neural/physical/input semantics changed")
 for dependency in p.get("dependencies",{}).values():
  model,ck,evidence=load_dependency(inside(project,dependency["path"]),project,"cpu",task=dependency["task"],branch=branch,profile_sha256=p["pipeline_profile_sha256"])
  if evidence!=dependency["record"]:raise ValueError("input denoiser/velocity dependency changed")
  held.update(evidence["held_files"])
  del model,ck
 origin=p["initialization"];initial=torch.load(folder/"initial_state.pt",map_location="cpu",weights_only=False)
 if state_sha(initial["model"])!=origin["state_sha256"]:raise ValueError("pipeline initial weights changed")
 if p["recipe"]=="finetune":
  original=inside(project,origin["path"]);old,ck,evidence=load_dependency(original,project,"cpu",task=task)
  if read_json(original.parent/"completion.json").get("schema")==SCHEMA:raise ValueError("declared FT initializer must be the exact frozen original model")
  if origin["checkpoint"]!=record(original) or state_sha(ck["model"])!=origin["state_sha256"]:raise ValueError("fine-tuning did not start from exact frozen weights")
  held.update(proof_files(original,project))
  del old,ck
 elif origin.get("kind")!="random_scratch":raise ValueError("scratch/mixed recipe used a hidden initializer")
 h=read_json(folder/"history.json");best=selected_history(h);total=h[-1]["optimizer_steps"]
 if c["selected_step"]!=best["optimizer_steps"] or c["completed_steps"]!=total:raise ValueError("best/terminal counters differ")
 status=read_json(folder/"train.status.json")
 if status["status"]!="complete" or status["optimizer_steps"]!=total:raise ValueError("pipeline training did not complete")
 ck=torch.load(path,map_location="cpu",weights_only=False);last=torch.load(folder/"last.pt",map_location="cpu",weights_only=False);resume=torch.load(folder/"resume.pt",map_location="cpu",weights_only=False)
 if any(item.get("schema")!=CHECKPOINT_SCHEMA or item.get("protocol_fingerprint")!=c["protocol_fingerprint"] or item.get("test_only")is not False for item in (ck,last)):raise ValueError("pipeline checkpoint provenance differs")
 if ck["optimizer_steps"]!=best["optimizer_steps"] or ck["selection_key"]!=best["selection_key"] or last["optimizer_steps"]!=total or resume["optimizer_steps"]!=total or state_sha(resume["model"])!=state_sha(last["model"]):raise ValueError("pipeline best/last/resume states differ")
 if task=="regress" and "velocity" not in p["dependencies"]:raise ValueError("RG requires an observed velocity chain, never truth wind")
 if branch=="gated" and effective.get("imperfect_training_gates")is not True:raise ValueError("ordinary gated models require imperfect TRAIN gates")
 model=nets.build(task,"unet",32);model.load_state_dict(ck["model"],strict=True)
 ck.update(task=task,arch="unet",width=32,branch=branch,pipeline_profile_sha256=p["pipeline_profile_sha256"],_protocol_verified=True,_checkpoint_sha256=record(path)["sha256"],_completion_sha256=record(folder/"completion.json")["sha256"],_completion=c)
 evidence={"path":path.relative_to(project).as_posix(),"sha256":ck["_checkpoint_sha256"],"completion_sha256":ck["_completion_sha256"],"training_domain":"les_pipeline_training","diagnostic_only":branch=="oracle","held_files":held}
 return model.to(device).eval(),ck,evidence

