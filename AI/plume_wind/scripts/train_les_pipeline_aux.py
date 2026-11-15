"""M2 oracle / M3 matched gated-ungated helper training; select only on full CAL_RB.

Original nets and old C completion schemas are unchanged. Cached observations and
original detector presence are shared between paired branches. RG features and
normalization use an actual frozen image-derived velocity chain, never truth wind.
"""
from __future__ import annotations
import argparse,copy,hashlib,json,math,os,random,shutil,signal,sys,tempfile,time
from pathlib import Path
for key in ("OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS"):os.environ[key]="1"
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/"src"),str(ROOT/"scripts")]
import numpy as np
import torch
from torch.utils.data import Dataset,DataLoader,Subset
from plume_wind import nets
from plume_wind.input_pipeline import clean_training_target,denoise_after_detection,emission_frames,imperfect_training_gate
from plume_wind.gating import apply_gate
from plume_wind.pipeline_nets import (ADDENDUM_SHA,SCHEMA,CHECKPOINT_SCHEMA,TASKS,BRANCHES,ARTIFACTS,CORE,
 ObservationCache,canonical_sha,inside,record,read_json,state_sha,source_binding,load_dependency,observed_velocity)
from verify_les_inputs import atomic_json,verify_inputs
from v3_velocity import safe_tag,file_lock
def parser():
 ap=argparse.ArgumentParser(description=__doc__)
 ap.add_argument("--name",required=True);ap.add_argument("--task",choices=TASKS,required=True);ap.add_argument("--branch",choices=BRANCHES,required=True)
 ap.add_argument("--recipe",choices=("finetune","scratch","mixed"),required=True);ap.add_argument("--init-checkpoint")
 ap.add_argument("--train-cache",action="append",required=True);ap.add_argument("--cal-cache",required=True)
 ap.add_argument("--input-denoiser");ap.add_argument("--input-velocity")
 ap.add_argument("--device",default="cuda");ap.add_argument("--steps",type=int,default=5000);ap.add_argument("--batch-size",type=int,default=32)
 ap.add_argument("--lr",type=float);ap.add_argument("--eval-every",type=int,default=500);ap.add_argument("--save-every",type=int,default=500)
 ap.add_argument("--patience-evals",type=int,default=6);ap.add_argument("--max-train-seconds",type=float,default=3600)
 ap.add_argument("--seed",type=int,default=7);ap.add_argument("--num-workers",type=int,default=4);ap.add_argument("--resume",action="store_true")
 return ap
def validate(a):
 safe_tag(a.name)
 if len(set(a.train_cache))!=len(a.train_cache):raise ValueError("explicit unique training caches required")
 if (a.recipe=="finetune")!=bool(a.init_checkpoint):raise ValueError("finetune alone uses the exact original completed model")
 if a.task=="denoise" and (a.input_denoiser or a.input_velocity) or a.task=="vel" and a.input_velocity:raise ValueError("wrong downstream dependency graph")
 if a.task=="regress" and not a.input_velocity:raise ValueError("RG requires completed observed velocity, never truth-wind features")
 if min(a.steps,a.batch_size,a.eval_every,a.save_every)<1 or a.batch_size%2 or min(a.seed,a.num_workers,a.patience_evals)<0:raise ValueError("positive budgets, even batches and nonnegative workers/seed/patience required")
 if a.lr is None:a.lr=1e-4 if a.recipe=="finetune" else 3e-4
 if a.lr<=0 or not math.isfinite(a.lr) or a.max_train_seconds<=0 or not math.isfinite(a.max_train_seconds):raise ValueError("invalid optimizer or wall budget")
def atomic_torch(path,value,exclusive=False):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);fd,tmp=tempfile.mkstemp(prefix="pipeline_",suffix=".pt",dir=path.parent)
 try:
  with os.fdopen(fd,"wb") as f:torch.save(value,f);f.flush();os.fsync(f.fileno())
  if exclusive:os.link(tmp,path)
  else:os.replace(tmp,path)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
def cpu_state(model):return {k:v.detach().cpu().clone() for k,v in model.state_dict().items()}
def view(raw,gate,branch,detected=True):
 enabled=branch in ("gated","oracle")
 return {"frames":apply_gate(raw,gate) if enabled and detected else np.asarray(raw,dtype=np.float32).copy() if detected else np.zeros_like(raw),
  "gate":np.asarray(gate,dtype=np.float32),"gate_enabled":enabled,"detected":bool(detected),"later_models_must_skip":not detected,
  "area":np.repeat((gate>0)[None],3,axis=0),"mode":branch}
def clean_array(cache,project):
 m=cache.manifest["input"];path=Path(project)/m["folder"]/(m["stem"]+".npz")
 with np.load(path,allow_pickle=False) as z:return np.asarray(z["clean"],dtype=np.float32)
def load_training(project,a):
 caches=[ObservationCache(x,project,required_role="train") for x in a.train_cache]
 cal=ObservationCache(a.cal_cache,project,required_role="cal")
 if cal.manifest["input"]["name"]!="les_cal_rb" or len(cal)!=300:raise ValueError("selection cache must be complete positive CAL_RB300")
 fp=canonical_sha(cal.profile(a.branch));pools=[];files={};counts={};old=False
 for cache in caches:
  if canonical_sha(cache.profile(a.branch))!=fp:raise ValueError("TRAIN and CAL gate/detector/branch differ")
  old|=cache.manifest["input"]["source"]=="old";files.update(cache.manifest["input"]["files"])
  positive=np.array([float(m["emission_mean_kgph"])>0 for m in cache.meta])
  eligible=np.flatnonzero(positive & np.asarray(cache.detected))
  counts[str(cache.path)]={"n":len(cache),"positive":int(positive.sum()),"eligible_detected_positive":len(eligible),"skipped_no_plume":int((~positive).sum()),"skipped_original_rejected_positive":int((positive & ~cache.detected).sum())}
  if not len(eligible):raise ValueError("frozen detector rejects every positive TRAIN case: "+str(cache.path))
  pools.append({"cache":cache,"clean":clean_array(cache,project),"eligible":eligible,"source":cache.manifest["input"]["source"]})
 if old!=(a.recipe=="mixed") or not any(p["source"]=="les" for p in pools):raise ValueError("mixed requires explicit old+LES TRAIN; other recipes are LES-only")
 return pools,cal,clean_array(cal,project),files,counts
class Samples(Dataset):
 def __init__(self,pools,a):self.pools,self.a=pools,a
 def __len__(self):return self.a.steps*self.a.batch_size
 def __getitem__(self,index):
  a=self.a;rng=np.random.default_rng([a.seed,int(index)])
  sources=[p for p in self.pools if p["source"]==("old" if index%2 else "les")] if a.recipe=="mixed" else self.pools
  pool=sources[(index//2 if a.recipe=="mixed" else index)%len(sources)]
  cache=pool["cache"];k=int(pool["eligible"][int(rng.integers(len(pool["eligible"])))])
  raw=np.array(cache.raw[k],dtype=np.float32,copy=True);clean=np.array(pool["clean"][k],dtype=np.float32,copy=True);gate=np.array(cache.gate[k],dtype=np.float32,copy=True);meta=copy.deepcopy(cache.meta[k])
  source=np.array([meta["source_row"],meta["source_col"]],np.float64);en=np.array(meta["plume_velocity_east_north_mps"],np.float64)
  if en.shape!=(2,2) or not np.isfinite(en).all():raise ValueError("two original actual global transport labels required")
  # Gate perturbation seed is independent of all sampling/spatial draws and is
  # identical for both branches. No clean or true wind enters this augmentation.
  if a.branch!="oracle":gate,_=imperfect_training_gate(gate,source,np.random.SeedSequence([a.seed,int(index),814]))
  if rng.random()<.5:
   raw=raw[:,:,::-1];clean=clean[:,:,::-1];gate=gate[:,::-1];source[1]=raw.shape[-1]-1-source[1];en[:,0]*=-1
  if rng.random()<.5:
   raw=raw[:,::-1,:];clean=clean[:,::-1,:];gate=gate[::-1,:];source[0]=raw.shape[-2]-1-source[0];en[:,1]*=-1
  turns=int(rng.integers(4))
  for _ in range(turns):
   raw=np.rot90(raw,1,axes=(-2,-1));clean=np.rot90(clean,1,axes=(-2,-1));gate=np.rot90(gate)
   source=np.array([raw.shape[-2]-1-source[1],source[0]]);en=np.stack([-en[:,1],en[:,0]],axis=1)
  return {"raw":np.ascontiguousarray(raw),"clean":np.ascontiguousarray(clean),"gate":np.ascontiguousarray(gate),"source":source.astype(np.float32),"en_target":en.astype(np.float32),
   "q":np.float32(meta["emission_mean_kgph"]),"gsd":np.float32(meta["gsd_m"]),"dt":np.array([meta["dt1_s"],meta["dt2_s"]],np.float32),"pair":int(rng.integers(2))}
def scalar_batch(batch,key,i):
 value=batch[key][i];return value.detach().cpu().numpy() if isinstance(value,torch.Tensor) else np.asarray(value)
def prepare_batch(batch,a,models):
 """Observable feature construction. en_target is read ONLY for VEL supervision."""
 xs=[];ys=[];support=[];valid=[]
 for i in range(len(batch["raw"])):
  raw=scalar_batch(batch,"raw",i);clean=scalar_batch(batch,"clean",i);gate=scalar_batch(batch,"gate",i);source=scalar_batch(batch,"source",i)
  transformed=view(raw,gate,a.branch);frames=transformed["frames"]
  if a.task=="denoise":
   scale=nets.frame_scale(frames);xs.append(frames/scale);ys.append(clean_training_target(clean,transformed)/scale);support.append((gate>0) if transformed["gate_enabled"] else np.ones(gate.shape,bool));valid.append(True);continue
  if "denoiser" in models:frames=denoise_after_detection(models["denoiser"],transformed,device=a.device)
  dt=scalar_batch(batch,"dt",i);gsd=float(scalar_batch(batch,"gsd",i))
  if a.task=="vel":
   pair=int(scalar_batch(batch,"pair",i));en=scalar_batch(batch,"en_target",i)[pair]
   imagepair=np.ascontiguousarray(frames[pair:pair+2]);xs.append(imagepair/nets.frame_scale(imagepair))
   ys.append(np.array([en[0]*dt[pair]/gsd,-en[1]*dt[pair]/gsd],np.float32)/nets.VEL_UNIT_PX);valid.append(True);continue
  known={"gsd_m":gsd,"dt1_s":float(dt[0]),"dt2_s":float(dt[1])}
  en=observed_velocity(models["velocity"],frames,known,a.device).mean(axis=0)
  speed=float(np.linalg.norm(en));massframes=emission_frames(transformed["frames"],transformed)
  good=np.isfinite(en).all() and speed>1e-8 and massframes is not None
  if not good:
   xs.append(np.zeros((6,*raw.shape[-2:]),np.float32));ys.append(np.float32(0));valid.append(False);continue
  xs.append(nets.regress_inputs(massframes,source,float(en[0]),float(en[1])))
  ys.append(np.float32(nets.regress_target(float(scalar_batch(batch,"q",i)),speed,gsd,nets.frame_scale(massframes))));valid.append(True)
 x=torch.from_numpy(np.stack(xs).astype(np.float32)).to(a.device);y=torch.from_numpy(np.stack(ys).astype(np.float32)).to(a.device)
 return x,y,torch.from_numpy(np.asarray(valid)).to(a.device),None if not support else torch.from_numpy(np.stack(support)[:,None]).to(a.device)
def evaluate(model,cal,clean,a,models):
 errors=[];success=0;reported=0;rejected=0
 model.eval()
 with torch.no_grad():
  for i,m in enumerate(cal.meta):
   raw=np.asarray(cal.raw[i]);c=clean[i];detected=bool(cal.detected[i])
   transformed=view(raw,cal.gate[i],a.branch,detected);prediction=None
   if not detected:rejected+=1
   elif a.task=="denoise":prediction=denoise_after_detection(model,transformed,device=a.device)
   else:
    frames=denoise_after_detection(models["denoiser"],transformed,device=a.device) if "denoiser" in models else transformed["frames"]
    if a.task=="vel":
     en=observed_velocity(model,frames,m,a.device).mean(axis=0)
     target=np.asarray(m["plume_velocity_east_north_mps"],np.float64).mean(axis=0)
     error=float(np.linalg.norm(en-target)/max(np.linalg.norm(target),1e-9)) if np.isfinite(en).all() else math.inf
     prediction=en if np.isfinite(en).all() else None
    else:
     en=observed_velocity(models["velocity"],frames,m,a.device).mean(axis=0)
     mass=emission_frames(transformed["frames"],transformed)
     if np.isfinite(en).all() and np.linalg.norm(en)>1e-8 and mass is not None:
      prediction=nets.apply_regress(model,mass,(m["source_row"],m["source_col"]),float(en[0]),float(en[1]),float(m["gsd_m"]),a.device)
     error=abs(prediction/float(m["emission_mean_kgph"])-1) if prediction is not None and math.isfinite(prediction) else math.inf
   if a.task=="denoise":
    restored=np.zeros_like(c) if prediction is None else prediction
    # Full original C and RAW-noise denominator for BOTH branches; actual
    # missed gas is counted. No arbitrary penalty or CG zero-target shortcut.
    error=float(np.mean(np.abs(restored-c))/max(float(np.mean(np.abs(raw-c))),1e-9))
    if not math.isfinite(error):raise RuntimeError("nonfinite denoiser calibration")
    errors.append(error)
   else:
    if prediction is None:error=math.inf
    success+=int(math.isfinite(error) and error<=.2);errors.append(min(error,10.) if math.isfinite(error) else 10.)
   reported+=int(prediction is not None)
 model.train()
 if len(errors)!=len(cal):raise RuntimeError("partial calibration is forbidden")
 key=[float(np.mean(errors))] if a.task=="denoise" else [-float(success),float(np.mean(errors))]
 return {"selection_key":key,"samples":len(cal),"reported":reported,"rejected_by_original_presence":rejected,"no_output":len(cal)-reported,"within20":None if a.task=="denoise" else success,"mean_selection_error":float(np.mean(errors)),"errors":errors,"full_population_denominator":True,"true_wind_feature_used":False,"diagnostic_only":a.branch=="oracle"}
def initialize(a,project):
 torch.manual_seed(a.seed);model=nets.build(a.task,"unet",32);origin={"kind":"random_scratch","seed":a.seed};held={}
 if a.recipe=="finetune":
  old,ck,evidence=load_dependency(a.init_checkpoint,project,"cpu",task=a.task)
  if evidence["training_domain"]!="frozen_v3_transfer" or ck["arch"]!="unet" or ck["width"]!=32:raise ValueError("FT requires exact original unet32 checkpoint")
  model.load_state_dict(old.state_dict());origin.update(kind="verified_old_aux_checkpoint",path=evidence["path"],checkpoint=record(Path(a.init_checkpoint)),completion=record(Path(a.init_checkpoint).parent/"completion.json"));held=evidence["held_files"]
 origin["state_sha256"]=state_sha(model.state_dict())
 return model,origin,held
def snapshot(project,out):
 paths=(*CORE,"src/plume_wind/pipeline_nets.py","scripts/train_les_pipeline_aux.py","scripts/prepare_les_pipeline_cache.py","scripts/verify_les_inputs.py","scripts/verify_v3_inputs.py","scripts/les_runtime.py","src/plume_wind/v2.py","src/plume_wind/data.py","src/plume_wind/geometry.py")
 result={}
 for rel in sorted(set(paths)):
  p=project/rel;h=record(p);q=out/"source_snapshot"/rel;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(p.read_bytes());q.chmod(0o444)
  if record(p)!=h or record(q)!=h:raise RuntimeError("source snapshot changed")
  result[rel]=h
 return result
class FixtureInterrupt(RuntimeError):pass
def run_training(a,project=ROOT,*,fixture=None,interrupt_after=None):
 validate(a);project=Path(project).resolve();toy=fixture is not None
 if toy and (a.device!="cpu" or Path(fixture["out"]).resolve().is_relative_to(project)):raise ValueError("private fixtures require isolated CPU-only temporary outputs")
 if not toy and a.device.startswith("cuda") and not os.environ.get("PLUME_WIND_LES_JOB_ID"):raise ValueError("root GPU training admission required")
 if toy:
  pools,cal,clean,out=fixture["pools"],fixture["cal"],fixture["clean"],Path(fixture["out"]);files={};counts=fixture.get("counts",{});uid="artificial_ineligible_fixture";calfp="artificial_cal";calfiles={}
 else:
  pools,cal,clean,files,counts=load_training(project,a);v=verify_inputs(project,required_splits=["les_cal_rb"]);uid=v["protocol_uid"];calfp=v["split_fingerprints"]["les_cal_rb"];calfiles=cal.manifest["input"]["files"];out=project/"outputs/les/pipeline_aux"/a.name
 if len(cal)!=(2 if toy else 300):raise ValueError("full CAL_RB selection required")
 profile=cal.profile(a.branch);profile_fp=canonical_sha(profile);models={};dependencies={};dependency_held={}
 if toy:models=fixture.get("models",{})
 else:
  for key,path,task in (("denoiser",a.input_denoiser,"denoise"),("velocity",a.input_velocity,"vel")):
   if path:
    m,ck,evidence=load_dependency(path,project,a.device,task=task,branch=a.branch,profile_sha256=profile_fp);models[key]=m
    dependencies[key]={"path":evidence["path"],"task":task,"record":evidence};dependency_held.update(evidence["held_files"])
    if key=="velocity" and ck.get("_completion",{}).get("schema")==SCHEMA:
     p=read_json(Path(path).parent/"train.provenance.json");expected=p.get("dependencies",{}).get("denoiser")
     actual=dependencies.get("denoiser")
     if bool(expected)!=bool(actual) or expected and expected["record"]["sha256"]!=actual["record"]["sha256"]:raise ValueError("RG must use the exact DN chain declared by its input VEL model")
 if a.resume:
  if not out.is_dir() or (out/"completion.json").exists():raise ValueError("resume needs an incomplete known model")
 else:out.mkdir(parents=True,exist_ok=False)
 with file_lock(out/".training.lock",nonblocking=True):
  args={k:v for k,v in vars(a).items() if k!="resume"}
  if a.resume:
   p=read_json(out/"train.provenance.json")
   if p["args"]!=args or p["training_files"]!=files or p["calibration_fingerprint"]!=calfp or p["dependencies"]!=dependencies:raise ValueError("resume cannot change inputs/branch/chain/optimizer/budget")
   sources=p["source_files"];origin=p["initialization"];initialheld=p["initialization_files"]
   for rel,h in {**sources,**initialheld,**dependency_held}.items():
    if record(project/rel)!=h:raise ValueError("resume original scientific dependency changed")
   for rel,h in sources.items():
    if record(out/"source_snapshot"/rel)!=h:raise ValueError("resume archived source changed")
   model=nets.build(a.task,"unet",32);effective=p["effective_protocol"]
  else:
   random.seed(a.seed);np.random.seed(a.seed);torch.manual_seed(a.seed);model,origin,initialheld=initialize(a,project);sources=snapshot(project,out)
   effective={"schema":"plume_wind_les_pipeline_training_protocol_v1","task":a.task,"branch":a.branch,"recipe":a.recipe,"model":{"arch":"unet","width":32},"seed":a.seed,"diagnostic_only":a.branch=="oracle",
    "imperfect_training_gates":a.branch!="oracle","sampling":{"les":.5,"old":.5} if a.recipe=="mixed" else {"les":1.,"old":0.},"skip_counts":counts,"presence_policy":"same originaldetected positive rows forpairedbranches; no-plume/rejected skipped explicitly","q_velocity_labels":"original unchanged; no GTwind in RGfeatures",
    "optimizer":{"name":"AdamW","lr":a.lr,"weight_decay":1e-4,"gradient_clip_norm":1.,"amp":False,"scheduler":"constant","requested_steps":a.steps,"batch_size":a.batch_size,"eval_every":a.eval_every,"save_every":a.save_every,"patience_evals":a.patience_evals,"max_train_seconds":a.max_train_seconds},
    "selection":{"split":"les_cal_rb","samples":len(cal),"DN":"fullN L1(predor0,C)/L1(raw,C)","VEL_RG":"fullN within20 primary; capped10relativeerror tie","first_tie":True},
    "pipeline_profile":profile,"pipeline_profile_sha256":profile_fp,"dependencies":dependencies,"training_files":files,"calibration_files":calfiles,"training_caches":[p["cache"].reference() for p in pools],"calibration_cache":cal.reference(),"protocol_uid":uid,"calibration_fingerprint":calfp,"source_files":sources,"addendum_sha256":ADDENDUM_SHA}
   p={**effective,"schema":"plume_wind_les_pipeline_aux_provenance_v1","test_only":toy,"args":args,"initialization":origin,"initialization_files":initialheld,"effective_protocol":effective,"protocol_fingerprint":canonical_sha(effective),"job_id":None if toy else os.environ.get("PLUME_WIND_LES_JOB_ID")}
   atomic_json(out/"train.provenance.json",p);atomic_json(out/"effective_config.json",effective);atomic_torch(out/"initial_state.pt",{"model":cpu_state(model),"initialization":origin,"test_only":toy},True)
  psha=record(out/"train.provenance.json")["sha256"];model=model.to(a.device);opt=torch.optim.AdamW(model.parameters(),lr=a.lr,weight_decay=1e-4)
  step=0;history=[];best_key=None;best_payload=best_report=None;selected=0;waiting=0;running=0.;window=0;elapsed_before=0.;invalid_wind=0
  if a.resume:
   state=torch.load(out/"resume.pt",map_location="cpu",weights_only=False)
   if state["protocol_fingerprint"]!=p["protocol_fingerprint"] or state["provenance_sha256"]!=psha:raise ValueError("resume protocol mismatch")
   model.load_state_dict(state["model"]);opt.load_state_dict(state["optimizer"])
   step,history,best_key,best_payload,best_report,selected,waiting,running,window,elapsed_before,invalid_wind=[state[k] for k in ("optimizer_steps","history","best_key","best_payload","best_report","selected_step","waiting","running_loss","window_count","active_elapsed_seconds","invalid_observed_wind_skips")]
   if state["next_sample_index"]!=step*a.batch_size:raise ValueError("resume exact sample position differs")
   recovery=out/"resume_recovery"/str(time.time_ns());recovery.mkdir(parents=True)
   for name in ("best.pt","last.pt","history.json","best_cal_report.json"):
    if (out/name).exists():shutil.copyfile(out/name,recovery/name)
   if best_payload is not None:atomic_torch(out/"best.pt",best_payload);atomic_json(out/"best_cal_report.json",best_report)
   atomic_json(out/"history.json",history)
   torch.set_rng_state(state["torch_rng"]);np.random.set_state(state["numpy_rng"]);random.setstate(state["python_rng"])
   if a.device.startswith("cuda"):torch.cuda.set_rng_state_all(state["cuda_rng"])
  start=time.monotonic();stop=False;previous=None
  def elapsed():return elapsed_before+time.monotonic()-start
  def handler(*_):
   nonlocal stop
   stop=True
  if not toy:previous=signal.signal(signal.SIGTERM,handler)
  def status(text,reason=None):atomic_json(out/"train.status.json",{"status":text,"optimizer_steps":step,"selected_step":selected,"test_only":toy,"stop_reason":reason,"active_elapsed_seconds":elapsed(),"invalid_observed_wind_skips":invalid_wind,"protocol_fingerprint":p["protocol_fingerprint"]})
  def payload(key):return {"schema":CHECKPOINT_SCHEMA,"model":cpu_state(model),"optimizer_steps":step,"selection_key":key,"test_only":toy,"task":a.task,"branch":a.branch,"pipeline_profile_sha256":profile_fp,"protocol_fingerprint":p["protocol_fingerprint"],"provenance_sha256":psha}
  def save_resume():atomic_torch(out/"resume.pt",{"model":cpu_state(model),"optimizer":opt.state_dict(),"optimizer_steps":step,"next_sample_index":step*a.batch_size,"history":history,"best_key":best_key,"best_payload":best_payload,"best_report":best_report,"selected_step":selected,"waiting":waiting,"running_loss":running,"window_count":window,"active_elapsed_seconds":elapsed(),"invalid_observed_wind_skips":invalid_wind,"torch_rng":torch.get_rng_state(),"numpy_rng":np.random.get_state(),"python_rng":random.getstate(),"cuda_rng":torch.cuda.get_rng_state_all() if a.device.startswith("cuda") else [],"protocol_fingerprint":p["protocol_fingerprint"],"provenance_sha256":psha,"test_only":toy})
  def calibrate():
   nonlocal history,best_key,best_payload,best_report,selected,waiting,running,window
   report=evaluate(model,cal,clean,a,models);key=report["selection_key"]
   history.append({"optimizer_steps":step,"selection_key":key,"samples":len(cal),"train_loss":running/max(window,1),"active_elapsed_seconds":elapsed(),"reported":report["reported"],"no_output":report["no_output"]})
   if best_key is None or tuple(key)<tuple(best_key):
    best_key=key;selected=step;waiting=0;best_payload=payload(key);best_report={"optimizer_steps":step,**report,"test_only":toy,"calibration_fingerprint":calfp};atomic_torch(out/"best.pt",best_payload);atomic_json(out/"best_cal_report.json",best_report)
   else:waiting+=1
   running=0.;window=0;atomic_json(out/"history.json",history);atomic_torch(out/"last.pt",payload(key));cal.verify();status("running");save_resume()
   print(json.dumps({"step":step,"task":a.task,"branch":a.branch,"cal_key":key,"selected_step":selected}),flush=True)
  status("running")
  if not a.resume:save_resume()
  ds=Samples(pools,a);loader=DataLoader(Subset(ds,range(step*a.batch_size,len(ds))),batch_size=a.batch_size,shuffle=False,drop_last=True,num_workers=a.num_workers,generator=torch.Generator().manual_seed(a.seed+1984))
  reason="requested_steps"
  try:
   model.train();already=a.patience_evals>0 and waiting>=a.patience_evals
   for batch in (() if already else loader):
    if step and (stop or elapsed()>=a.max_train_seconds):reason="signal_full_calibration" if stop else "declared_wall_full_calibration";break
    x,y,valid,support=prepare_batch(batch,a,models);invalid_wind+=int((~valid).sum())
    if not bool(valid.any()):raise RuntimeError("no valid observed velocity in an entire RG minibatch; do not substitute truth wind")
    prediction=model(x)
    if a.task=="denoise":loss=torch.nn.functional.l1_loss((x-prediction)*support,y)
    elif a.task=="vel":loss=torch.nn.functional.smooth_l1_loss(prediction[valid],y[valid])
    else:loss=torch.nn.functional.smooth_l1_loss(prediction[valid].reshape(-1),y[valid].reshape(-1))
    if not bool(torch.isfinite(loss)):raise RuntimeError("nonfinite pipeline loss")
    opt.zero_grad(set_to_none=True);loss.backward();torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True);opt.step();step+=1;running+=float(loss.detach());window+=1
    if step%a.eval_every==0 or step==a.steps:calibrate()
    elif step%a.save_every==0:status("running");save_resume()
    if toy and interrupt_after is not None and step>=interrupt_after:save_resume();raise FixtureInterrupt("artificial CPU interruption")
    if a.patience_evals and waiting>=a.patience_evals:reason="calibration_early_stop";break
   if already:reason="calibration_early_stop"
   if step<1:raise RuntimeError("no optimizer step")
   if not history or history[-1]["optimizer_steps"]!=step:calibrate()
   if not toy:
    v=verify_inputs(project,required_splits=["les_cal_rb"])
    if v["protocol_uid"]!=uid or v["split_fingerprints"]["les_cal_rb"]!=calfp:raise RuntimeError("calibration changed")
   for rel,h in {**files,**calfiles,**sources,**initialheld,**dependency_held}.items():
    if record(project/rel)!=h:raise RuntimeError("held model/cache/initializer source changed")
   for pool in pools:pool["cache"].verify()
   cal.verify();status("complete",reason);save_resume()
   chosen=min(history,key=lambda r:tuple(r["selection_key"]))
   if chosen["optimizer_steps"]!=selected:raise RuntimeError("first-tie history and selected model differ")
   c={"schema":SCHEMA if not toy else "plume_wind_les_pipeline_fixture_completion_v1","status":"complete","test_only":toy,"task":a.task,"branch":a.branch,"diagnostic_only":a.branch=="oracle","protocol_uid":uid,"pipeline_profile_sha256":profile_fp,"protocol_fingerprint":p["protocol_fingerprint"],"provenance_sha256":psha,"selected_step":selected,"completed_steps":step,"stop_reason":reason,"artifacts":{n:record(out/n) for n in ARTIFACTS}}
   temp=out/".completion.pending.json";atomic_json(temp,c);os.link(temp,out/"completion.json");temp.unlink();return c
  except BaseException as e:status("interrupted" if isinstance(e,(FixtureInterrupt,KeyboardInterrupt)) else "failed");raise
  finally:
   if previous is not None:signal.signal(signal.SIGTERM,previous)
def main():run_training(parser().parse_args())
if __name__=="__main__":main()

