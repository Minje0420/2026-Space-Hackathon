"""M1: unchanged task-seg UNet, balanced immutable TRAIN, select on full RB CAL only.

Production CUDA is admitted solely by the root GPU runner. Artificial CPU fixtures
are a private Python API, never a CLI alternative to physical LES eligibility.
"""
from __future__ import annotations
import argparse,copy,hashlib,json,math,os,random,re,shutil,signal,sys,tempfile,time
from pathlib import Path
for key in ("OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS"):os.environ[key]="1"
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"scripts")]
import numpy as np
import torch
from scipy.ndimage import gaussian_filter
from torch.utils.data import Dataset,DataLoader,Subset
from plume_wind import detector,nets
from plume_wind.data import load_config
from plume_wind.v2 import noise_v2
from verify_les_inputs import atomic_json,verify_inputs
import les_runtime as runtime
from v3_velocity import file_lock,safe_tag

SCHEMA=detector.SCHEMA
ADDENDUM_SHA=detector.ADDENDUM_SHA
RUN_CONTEXT={}
def record(path):return detector.record(path)
def sha(value):return detector.canonical_sha(value)
def cpu_state(model):return {k:v.detach().cpu().clone() for k,v in model.state_dict().items()}
def state_sha(state):
 h=hashlib.sha256()
 for k,v in sorted(state.items()):
  a=v.detach().cpu().contiguous().numpy();h.update(k.encode());h.update(str(a.dtype).encode());h.update(str(a.shape).encode());h.update(a.tobytes())
 return h.hexdigest()
def atomic_torch(path,value,*,exclusive=False):
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
 fd,tmp=tempfile.mkstemp(prefix="detector_",suffix=".pt",dir=path.parent)
 try:
  with os.fdopen(fd,"wb") as f:torch.save(value,f);f.flush();os.fsync(f.fileno())
  if exclusive:os.link(tmp,path)
  else:os.replace(tmp,path)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)
def read_json(p):return json.loads(Path(p).read_text())
def names(text,kind):
 xs=text.split(",") if text else []
 pattern={"les":r"aux_train_[0-9]{3,}\.npz","rb":r"aux_train_rb_[0-9]{3,}\.npz","empty":r"aux_train_empty_[0-9]{3,}\.npz","old":r"aux_train_(000|001)\.npz"}[kind]
 if not xs or xs!=[x.strip() for x in xs] or len(set(xs))!=len(xs) or any(not re.fullmatch(pattern,x) for x in xs):raise ValueError("explicit unique TRAIN-only shard basenames required: "+kind)
 return sorted(xs)
def parser():
 ap=argparse.ArgumentParser(description=__doc__)
 ap.add_argument("--name",required=True);ap.add_argument("--recipe",choices=("finetune","scratch","mixed"),required=True)
 ap.add_argument("--domain",choices=("stat","real_stat"),required=True);ap.add_argument("--context",choices=("three","single"),default="three")
 ap.add_argument("--train-shards",required=True);ap.add_argument("--rb-train-shards");ap.add_argument("--empty-train-shards")
 ap.add_argument("--old-train-shards");ap.add_argument("--init-checkpoint")
 ap.add_argument("--config",default=str(ROOT/"configs/v2.json"));ap.add_argument("--device",default="cuda")
 ap.add_argument("--steps",type=int,default=5000);ap.add_argument("--batch-size",type=int,default=32)
 ap.add_argument("--lr",type=float);ap.add_argument("--eval-every",type=int,default=500);ap.add_argument("--save-every",type=int,default=500)
 ap.add_argument("--patience-evals",type=int,default=6);ap.add_argument("--max-train-seconds",type=float,required=True)
 ap.add_argument("--seed",type=int,default=7);ap.add_argument("--num-workers",type=int,default=4)
 ap.add_argument("--mask-fraction",type=float,default=.03);ap.add_argument("--resume",action="store_true")
 return ap
def validate_args(a):
 safe_tag(a.name);names(a.train_shards,"les")
 if a.domain=="real_stat":names(a.rb_train_shards,"rb");names(a.empty_train_shards,"empty")
 elif a.rb_train_shards or a.empty_train_shards:raise ValueError("stat-only comparator must not receive real-background training inputs")
 if a.recipe=="mixed":names(a.old_train_shards,"old")
 elif a.old_train_shards:raise ValueError("old TRAIN is exclusive to mixed recipe")
 if (a.recipe=="finetune")!=bool(a.init_checkpoint):raise ValueError("finetune alone requires exact completed old SEG weights")
 if min(a.steps,a.batch_size,a.eval_every,a.save_every)<1 or a.batch_size%4 or min(a.seed,a.num_workers,a.patience_evals)<0:raise ValueError("positive budgets, batches divisible by4, nonnegative seed/workers/patience required")
 if a.lr is None:a.lr=1e-4 if a.recipe=="finetune" else 3e-4
 if not math.isfinite(a.lr) or a.lr<=0 or not math.isfinite(a.max_train_seconds) or a.max_train_seconds<=0 or not 0<a.mask_fraction<1:raise ValueError("invalid optimizer, declared wall allocation or area-label fraction")
def load_pools(project,a,verified):
 pools={};training={};old_files={}
 specifications=[("les","data/les",names(a.train_shards,"les"),verified["training_files"])]
 if a.domain=="real_stat":
  specifications.extend([("rb","data/les",names(a.rb_train_shards,"rb"),verified["training_files"]),("empty","data/les",names(a.empty_train_shards,"empty"),verified["training_files"])])
 if a.recipe=="mixed":
  from verify_v3_inputs import verify_inputs as old_verify
  specifications.append(("old","data/v2",names(a.old_train_shards,"old"),old_verify(project)["training_files"]))
 for kind,folder,shards,registered in specifications:
  clean=[];noisy=[];meta=[]
  for name in shards:
   paths=[folder+"/"+name,folder+"/"+name.replace(".npz",".meta.jsonl")]
   if kind!="old":paths.append(folder+"/generation/"+name[:-4]+".json")
   for rel in paths:
    actual=record(detector.inside(project,rel))
    if registered.get(rel)!=actual:raise ValueError("unregistered or non-TRAIN input: "+rel)
    (old_files if kind=="old" else training)[rel]=actual
   rows=[json.loads(s) for s in detector.inside(project,paths[1]).read_text().splitlines()]
   with np.load(detector.inside(project,paths[0]),allow_pickle=False) as z:
    if kind!="empty":clean.append(np.asarray(z["clean"],dtype=np.float32))
    if kind in ("rb","empty"):noisy.append(np.asarray(z["noisy"],dtype=np.float32))
   if [m.get("index") for m in rows]!=list(range(len(rows))):raise ValueError("TRAIN shard order differs")
   if kind!="old" and any(m.get("les_role")!="train" for m in rows):raise ValueError("held-out metadata in TRAIN")
   if kind=="empty" and any(m.get("emission_mean_kgph")!=0 or not m.get("no_plume") for m in rows):raise ValueError("negative TRAIN has a positive emission")
   meta.extend(rows)
  value={"meta":meta,"source":kind}
  if clean:value["clean"]=np.concatenate(clean)
  if noisy:value["noisy"]=np.concatenate(noisy)
  arr=value.get("clean",value.get("noisy"))
  if arr.shape!=(len(meta),3,128,128) or not np.isfinite(arr).all():raise ValueError("complete native128 TRAIN triplets required")
  pools[kind]=value
 if "rb" in pools:
  if len(pools["rb"]["clean"])!=len(pools["les"]["clean"]) or not np.array_equal(pools["rb"]["clean"],pools["les"]["clean"]):raise ValueError("RB and plain TRAIN positives must be exact paired scenes/order")
 return pools,training,old_files
def hybrid_sigma(clean,index,rng):
 if int(index)%2==0:return float(np.percentile(clean,99.9))/float(np.exp(rng.uniform(np.log(1.5),np.log(40.))))
 return float((25,50,100,200)[(int(index)//2)%4])
def statistical_empty(shape,sigma,cfg,rng):
 """Original noise_v2 white/correlated/static law with exactly zero gas."""
 n=cfg["noise"];t,h,w=shape
 static_share=rng.uniform(0,n["static_share_max"])
 corr_share=rng.uniform(0,1-static_share)*rng.uniform(0,1);white_share=1-static_share-corr_share
 def correlated():
  f=gaussian_filter(rng.standard_normal((h,w)),rng.uniform(*n["correlation_px"]),mode="wrap")
  return f/max(float(f.std()),1e-9)
 fixed=correlated()*np.sqrt(static_share);out=np.empty(shape,np.float32)
 for i in range(t):
  rng.uniform(-n["gain_jitter"],n["gain_jitter"]) # same RNG draw; multiplying zero gas has no effect
  out[i]=sigma*(rng.standard_normal((h,w))*np.sqrt(white_share)+correlated()*np.sqrt(corr_share)+fixed)
 return out
class TrainSamples(Dataset):
 def __init__(self,pools,a,cfg):self.pools,self.a,self.cfg=pools,a,cfg
 def __len__(self):return self.a.steps*self.a.batch_size
 def kind(self,index):
  if self.a.domain=="real_stat":return (("old_stat_pos" if self.a.recipe=="mixed" else "les_stat_pos"),"rb_pos","stat_neg","rb_neg")[index%4]
  if self.a.recipe=="mixed":return ("les_stat_pos","old_stat_pos","stat_neg","stat_neg")[index%4]
  return ("les_stat_pos","stat_neg")[index%2]
 def __getitem__(self,index):
  a=self.a;rng=np.random.default_rng([a.seed,int(index)]);kind=self.kind(index)
  if kind.endswith("_pos"):
   pool=self.pools["old" if kind=="old_stat_pos" else "rb" if kind=="rb_pos" else "les"]
   # Counterbalanced relative/absolute curriculum among positive positions.
   parity=(index//4)%2;available=len(pool["clean"])
   k=int(rng.integers((available-parity+1)//2))*2+parity
   clean=np.asarray(pool["clean"][k],dtype=np.float32)
   if kind=="rb_pos":noisy=np.asarray(pool["noisy"][k],dtype=np.float32)
   else:
    sigma=hybrid_sigma(clean,k,rng);peak=float(np.percentile(clean,99.9))
    if not peak>0:raise ValueError("positive TRAIN clean scene has no gas")
    noisy,_=noise_v2(clean,self.cfg,rng,snr=peak/sigma)
   target=detector.true_area(clean,a.mask_fraction).astype(np.float32)
  elif kind=="rb_neg":
   pool=self.pools["empty"];k=int(rng.integers(len(pool["noisy"])))
   noisy=np.asarray(pool["noisy"][k],dtype=np.float32);target=np.zeros_like(noisy)
  else:
   shape=self.pools["les"]["clean"].shape[1:];sigma=float((25,50,100,200)[(index//4)%4])
   noisy=statistical_empty(shape,sigma,self.cfg,rng);target=np.zeros_like(noisy)
  if rng.random()<.5:noisy=noisy[:,:,::-1];target=target[:,:,::-1]
  if rng.random()<.5:noisy=noisy[:,::-1,:];target=target[:,::-1,:]
  turns=int(rng.integers(4));noisy=np.rot90(noisy,turns,axes=(-2,-1));target=np.rot90(target,turns,axes=(-2,-1))
  if a.context=="single":
   frame=int(rng.integers(3));noisy=np.repeat(noisy[frame:frame+1],3,axis=0);target=np.repeat(target[frame:frame+1],3,axis=0)
  noisy=np.ascontiguousarray(noisy,dtype=np.float32);target=np.ascontiguousarray(target,dtype=np.float32)
  return torch.from_numpy(noisy/nets.frame_scale(noisy)),torch.from_numpy(target)
def initialize(a,project,*,old_loader=None):
 torch.manual_seed(a.seed);model=nets.build("seg","unet",32);files={}
 origin={"kind":"random_scratch","seed":a.seed}
 if a.recipe=="finetune":
  path=Path(a.init_checkpoint).resolve();rel=path.relative_to(project).as_posix();before=record(path)
  old,ck=(old_loader or nets.load_aux)(path,"cpu")
  if not ck.get("_protocol_verified") or ck.get("_checkpoint_sha256")!=before["sha256"] or any(ck.get(k)!=v for k,v in {"task":"seg","arch":"unet","width":32}.items()):raise ValueError("finetune requires exact proven old UNet32 SEG")
  model.load_state_dict(old.state_dict(),strict=True)
  if state_sha(model.state_dict())!=state_sha(ck["model"]):raise ValueError("initializer weights differ")
  for q in (path,*[path.parent/n for n in ("completion.json","train.provenance.json","train.status.json","history.json")]):files[q.relative_to(project).as_posix()]=record(q)
  if record(path)!=before:raise ValueError("initializer changed")
  origin.update(kind="verified_old_aux_checkpoint",path=rel,checkpoint=before,completion=record(path.parent/"completion.json"))
 origin["state_sha256"]=state_sha(model.state_dict())
 return model,origin,files
def snapshot(project,out,config):
 paths=("scripts/train_les_detector.py","src/plume_wind/detector.py","src/plume_wind/gating.py","src/plume_wind/nets.py","src/plume_wind/v3.py","src/plume_wind/v2.py","src/plume_wind/data.py","src/plume_wind/synth.py","src/plume_wind/geometry.py","scripts/les_runtime.py","scripts/verify_les_inputs.py","scripts/verify_v3_inputs.py","scripts/v3_velocity.py")
 result={}
 for rel in sorted(set(paths+(Path(config).resolve().relative_to(project).as_posix(),))):
  source=detector.inside(project,rel);expected=record(source);target=out/"source_snapshot"/rel
  target.parent.mkdir(parents=True,exist_ok=True)
  with open(target,"xb") as f:f.write(source.read_bytes())
  if record(source)!=expected or record(target)!=expected:raise RuntimeError("source changed while snapshotting")
  target.chmod(0o444);result[rel]=expected
 return result
def evaluate(model,cal,empty,a):
 was_training=model.training
 ps=np.stack([detector.probability_maps(model,cal.noisy_frames(i),context=a.context,device=a.device) for i in range(len(cal))])
 es=np.stack([detector.probability_maps(model,empty.noisy_frames(i),context=a.context,device=a.device) for i in range(len(empty))])
 result=detector.gate_metrics(ps,cal.clean,cal.meta,es,empty.meta,mask_fraction=a.mask_fraction)
 model.train(was_training)
 if result["n_positive"]!=len(cal) or result["n_empty"]!=len(empty) or not np.isfinite(result["selection_key"]).all():raise RuntimeError("incomplete/nonfinite full calibration")
 return result
class FixtureInterrupt(RuntimeError):pass
def run_training(a,project=ROOT,*,fixture=None,interrupt_after=None):
 validate_args(a);project=Path(project).resolve();toy=fixture is not None
 if toy and (a.device!="cpu" or Path(fixture["out"]).resolve().is_relative_to(project)):raise ValueError("fixtures require isolated CPU-only temporary outputs")
 if not toy and a.device.startswith("cuda") and not os.environ.get("PLUME_WIND_LES_JOB_ID"):raise ValueError("CUDA detector training must be admitted by the root runner, experiment_family=plume_detector")
 cfg=load_config(a.config)
 if toy:
  pools,cal,empty,out=fixture["pools"],fixture["cal"],fixture["empty"],Path(fixture["out"])
  training,old_files,calfiles={},{},{};uid="artificial_ineligible_fixture";calfp={"les_cal_rb":"toy_positive","les_cal_empty":"toy_empty"}
 else:
  verified=verify_inputs(project,required_splits=("les_cal_rb","les_cal_empty"))
  if verified.get("test_only"):raise ValueError("artificial data cannot train production")
  pools,training,old_files=load_pools(project,a,verified)
  cal=runtime.FrozenSplit("les_cal_rb",project);empty=runtime.EmptySplit("les_cal_empty",project)
  uid=verified["protocol_uid"];calfp={n:verified["split_fingerprints"][n] for n in ("les_cal_rb","les_cal_empty")}
  calfiles={**cal.binding["files"],**empty.binding["files"]};out=project/"outputs/les/detectors"/a.name
 expected=2 if toy else 300
 if len(cal)!=expected or len(empty)!=expected:raise ValueError("checkpoint selection needs the complete declared positive/empty calibration populations")
 if a.resume:
  if not out.is_dir() or (out/"completion.json").exists():raise ValueError("resume requires an incomplete existing run")
 else:out.mkdir(parents=True,exist_ok=False)
 RUN_CONTEXT.update(out=out,step=0)
 with file_lock(out/".training.lock",nonblocking=True):
  argdict={k:v for k,v in vars(a).items() if k!="resume"}
  if a.resume:
   provenance=read_json(out/"train.provenance.json")
   if provenance["args"]!=argdict or provenance["calibration_fingerprints"]!=calfp or provenance["training_files"]!=training or provenance.get("old_training_files",{})!=old_files:raise ValueError("resume cannot change cohort/model/optimizer/context/budget")
   sources=provenance["source_files"];initialfiles=provenance["initialization_files"]
   for rel,value in {**sources,**initialfiles}.items():
    if record(project/rel)!=value:raise ValueError("resume scientific source/initializer changed")
   for rel,value in sources.items():
    if record(out/"source_snapshot"/rel)!=value:raise ValueError("resume source snapshot changed")
   model=nets.build("seg","unet",32);origin=provenance["initialization"]
   initial=torch.load(out/"initial_state.pt",map_location="cpu",weights_only=False)
   if state_sha(initial["model"])!=origin["state_sha256"]:raise ValueError("initial state artifact changed")
   effective=provenance["effective_protocol"]
  else:
   random.seed(a.seed);np.random.seed(a.seed);torch.manual_seed(a.seed)
   model,origin,initialfiles=initialize(a,project)
   sources=snapshot(project,out,a.config)
   effective={"schema":"plume_wind_les_detector_protocol_v1","test_only":toy,"model":{"task":"seg","arch":"unet","width":32,"context":a.context},"recipe":a.recipe,"domain":a.domain,
    "sampling":{"positive_fraction":.5,"negative_fraction":.5,"real_fraction":.5 if a.domain=="real_stat" else 0.,"old_fraction_among_positives":.5 if a.recipe=="mixed" else 0.,"schedule":"four-slot counterbalanced","sigma":"positive50%peak/loguniformSNR1.5-40+50%absolute25/50/100/200; statemptyabsolute4levels","dihedral":"coherent three-frame spatial only"},
    "optimizer":{"name":"AdamW","lr":a.lr,"weight_decay":1e-4,"gradient_clip_norm":1.,"amp":False,"scheduler":"constant","requested_steps":a.steps,"batch_size":a.batch_size,"eval_every":a.eval_every,"save_every":a.save_every,"patience_evals":a.patience_evals,"max_train_seconds":a.max_train_seconds},
    "selection":{"positive_split":"les_cal_rb","empty_split":"les_cal_empty","n_positive":len(cal),"n_empty":len(empty),"key":"lexicographic min root gate_metrics selection_key, first tie","gate_parameters":"root defaults","mask_fraction":a.mask_fraction},
    "protocol_uid":uid,"calibration_fingerprints":calfp,"training_files":training,"old_training_files":old_files,"initialization_files":initialfiles,"initialization":origin,"calibration_files":calfiles,"source_files":sources,"seed":a.seed,"addendum_sha256":ADDENDUM_SHA}
   provenance={"schema":"plume_wind_les_detector_provenance_v1","test_only":toy,"task":"seg","name":a.name,"addendum_sha256":ADDENDUM_SHA,"model":effective["model"],"args":argdict,
    "protocol_uid":uid,"calibration_fingerprints":calfp,"training_files":training,"old_training_files":old_files,"initialization_files":initialfiles,"initialization":origin,"calibration_files":calfiles,"source_files":sources,
    "effective_protocol":effective,"protocol_fingerprint":sha(effective),"job_id":None if toy else os.environ.get("PLUME_WIND_LES_JOB_ID"),"experiment_family":"plume_detector","environment":{"torch":torch.__version__,"numpy":np.__version__,"python":sys.version,"cuda_build":torch.version.cuda}}
   atomic_json(out/"train.provenance.json",provenance);atomic_json(out/"effective_config.json",effective)
   atomic_torch(out/"initial_state.pt",{"model":cpu_state(model),"initialization":origin,"test_only":toy},exclusive=True)
  psha=record(out/"train.provenance.json")["sha256"];model=model.to(a.device)
  opt=torch.optim.AdamW(model.parameters(),lr=a.lr,weight_decay=1e-4)
  step=0;history=[];best_payload=best_report=None;best_key=None;selected=0;waiting=0;running=0.;window=0;elapsed_before=0.
  if a.resume:
   state=torch.load(out/"resume.pt",map_location="cpu",weights_only=False)
   if state["protocol_fingerprint"]!=provenance["protocol_fingerprint"] or state["provenance_sha256"]!=psha:raise ValueError("resume provenance differs")
   model.load_state_dict(state["model"]);opt.load_state_dict(state["optimizer"])
   step,history,best_payload,best_report,best_key,selected,waiting,running,window,elapsed_before=[state[k] for k in ("optimizer_steps","history","best_payload","best_report","best_key","selected_step","waiting","running_loss","window_count","active_elapsed_seconds")]
   if state["next_sample_index"]!=step*a.batch_size or not 0<=step<=a.steps:raise ValueError("resume sample stream position differs")
   archive=out/"resume_recovery"/str(time.time_ns());archive.mkdir(parents=True)
   for name in ("best.pt","last.pt","history.json","best_cal_report.json","train.status.json"):
    if (out/name).exists():shutil.copyfile(out/name,archive/name)
   if best_payload is not None:atomic_torch(out/"best.pt",best_payload);atomic_json(out/"best_cal_report.json",best_report)
   atomic_json(out/"history.json",history)
   torch.set_rng_state(state["torch_rng"]);np.random.set_state(state["numpy_rng"]);random.setstate(state["python_rng"])
   if a.device.startswith("cuda"):torch.cuda.set_rng_state_all(state["cuda_rng"])
  started=time.monotonic();stop_requested=False;previous_signal=None
  def elapsed():return elapsed_before+time.monotonic()-started
  def handle_signal(*_):
   nonlocal stop_requested
   stop_requested=True
  if not toy:previous_signal=signal.signal(signal.SIGTERM,handle_signal)
  def status(value,reason=None):
   atomic_json(out/"train.status.json",{"schema":"plume_wind_les_detector_status_v1","status":value,"test_only":toy,"optimizer_steps":step,"requested_steps":a.steps,"selected_step":selected,"stop_reason":reason,"active_elapsed_seconds":elapsed(),"protocol_fingerprint":provenance["protocol_fingerprint"],"calibration_fingerprints":calfp})
  def payload(key):
   return {"schema":detector.CHECKPOINT_SCHEMA,"model":cpu_state(model),"optimizer_steps":step,"selection_key":key,"protocol_fingerprint":provenance["protocol_fingerprint"],"provenance_sha256":psha,"calibration_fingerprints":calfp,"test_only":toy}
  def save_resume():
   atomic_torch(out/"resume.pt",{"model":cpu_state(model),"optimizer":opt.state_dict(),"optimizer_steps":step,"next_sample_index":step*a.batch_size,"history":history,"best_payload":best_payload,"best_report":best_report,"best_key":best_key,"selected_step":selected,"waiting":waiting,"running_loss":running,"window_count":window,"active_elapsed_seconds":elapsed(),"torch_rng":torch.get_rng_state(),"numpy_rng":np.random.get_state(),"python_rng":random.getstate(),"cuda_rng":torch.cuda.get_rng_state_all() if a.device.startswith("cuda") else [],"protocol_fingerprint":provenance["protocol_fingerprint"],"provenance_sha256":psha,"test_only":toy})
  def calibrate():
   nonlocal history,best_key,selected,waiting,best_payload,best_report,running,window
   report=evaluate(model,cal,empty,a);key=report["selection_key"]
   if history and history[-1]["optimizer_steps"]>=step:raise RuntimeError("duplicate/out-of-order full calibration")
   history.append({"optimizer_steps":step,"selection_key":key,"train_loss":running/max(window,1),"n_positive":len(cal),"n_empty":len(empty),"active_elapsed_seconds":elapsed()})
   if best_key is None or tuple(key)<tuple(best_key):
    best_key=key;selected=step;waiting=0;best_payload=payload(key)
    best_report={"optimizer_steps":step,"calibration_fingerprints":calfp,"test_only":toy,"metrics":report}
    atomic_torch(out/"best.pt",best_payload);atomic_json(out/"best_cal_report.json",best_report)
   else:waiting+=1
   running=0.;window=0;atomic_json(out/"history.json",history);atomic_torch(out/"last.pt",payload(key))
   cal.verify_held();empty.verify_held();status("running");save_resume()
   print(json.dumps({"step":step,"selection_key":key,"best_step":selected,"positive":len(cal),"empty":len(empty)}),flush=True)
  status("running")
  if not a.resume:save_resume()
  dataset=TrainSamples(pools,a,cfg)
  loader=DataLoader(Subset(dataset,range(step*a.batch_size,len(dataset))),batch_size=a.batch_size,shuffle=False,drop_last=True,num_workers=a.num_workers,generator=torch.Generator().manual_seed(a.seed+875))
  reason="requested_steps"
  try:
   model.train()
   already_stopped=a.patience_evals>0 and waiting>=a.patience_evals
   for x,y in (() if already_stopped else loader):
    if step and (stop_requested or elapsed()>=a.max_train_seconds):reason="signal_full_calibration" if stop_requested else "declared_wall_full_calibration";break
    x,y=x.to(a.device),y.to(a.device);prediction=model(x)
    loss=torch.nn.functional.binary_cross_entropy_with_logits(prediction,y)
    if not bool(torch.isfinite(loss)):raise RuntimeError("nonfinite detector loss")
    opt.zero_grad(set_to_none=True);loss.backward();torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True);opt.step();step+=1;RUN_CONTEXT["step"]=step
    running+=float(loss.detach());window+=1
    if step%a.eval_every==0 or step==a.steps:calibrate()
    elif step%a.save_every==0:status("running");save_resume()
    if toy and interrupt_after is not None and step>=interrupt_after:
     save_resume();raise FixtureInterrupt("deliberate CPU-only ineligible interruption")
    if a.patience_evals and waiting>=a.patience_evals:reason="calibration_early_stop";break
   if already_stopped:reason="calibration_early_stop"
   if step<1:raise RuntimeError("no optimizer update; ineligible")
   if not history or history[-1]["optimizer_steps"]!=step:calibrate()
   chosen=detector.selected_history(history)
   if chosen["optimizer_steps"]!=selected:raise RuntimeError("selected detector differs from complete first-tie history")
   if not toy:
    final=verify_inputs(project,required_splits=("les_cal_rb","les_cal_empty"))
    if final["protocol_uid"]!=uid or any(final["split_fingerprints"][n]!=f for n,f in calfp.items()):raise RuntimeError("frozen calibration changed")
   for rel,value in {**training,**old_files,**calfiles,**sources,**initialfiles}.items():
    if record(project/rel)!=value:raise RuntimeError("held detector input/source changed: "+rel)
   cal.verify_held();empty.verify_held();status("complete",reason);save_resume()
   completion={"schema":SCHEMA if not toy else "plume_wind_les_detector_fixture_completion_v1","status":"complete","test_only":toy,"name":a.name,"task":"seg","addendum_sha256":ADDENDUM_SHA,"protocol_uid":uid,"protocol_fingerprint":provenance["protocol_fingerprint"],"provenance_sha256":psha,"selected_step":selected,"completed_steps":step,"requested_steps":a.steps,"stop_reason":reason,"calibration_fingerprints":calfp,"active_elapsed_seconds":elapsed(),"artifacts":{n:record(out/n) for n in detector.ARTIFACTS}}
   temp=out/".completion.pending.json";atomic_json(temp,completion);os.link(temp,out/"completion.json");temp.unlink()
   return completion
  except BaseException as exc:
   status("interrupted" if isinstance(exc,(FixtureInterrupt,KeyboardInterrupt)) else "failed");raise
  finally:
   if previous_signal is not None:signal.signal(signal.SIGTERM,previous_signal)
def main():run_training(parser().parse_args())
if __name__=="__main__":main()

