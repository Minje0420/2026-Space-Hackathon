"""Freeze observed TRAIN/CAL triplets, detector probabilities/common gates and optional learned-chain outputs.

Protected VAL/TEST/external populations are not training caches. Production CUDA
inference requires the root runner's evaluation job. Oracle caches are explicit
M2 diagnostics, never ordinary inference or final candidates.
"""
from __future__ import annotations
import argparse,copy,json,os,sys,tempfile
from pathlib import Path
for key in ("OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS"):os.environ[key]="1"
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/"src"),str(ROOT/"scripts")]
import numpy as np
from plume_wind import detector,nets
from plume_wind.input_pipeline import PlumeInputPipeline,transform_probabilities,denoise_after_detection
from plume_wind.pipeline_nets import CACHE_SCHEMA,CORE,ObservationCache,source_binding,load_dependency,observed_velocity
from plume_wind.detector import ADDENDUM_SHA,canonical_sha,record
from plume_wind.v2 import noise_v2
from plume_wind.data import load_config
from verify_les_inputs import atomic_json
from prepare_les_rb import training_noise_sigma
from v3_velocity import safe_tag,file_lock
def parser():
 ap=argparse.ArgumentParser(description=__doc__)
 ap.add_argument("--name",required=True);ap.add_argument("--cohort");ap.add_argument("--source",choices=("les","old"),default="les")
 ap.add_argument("--mode",choices=("oracle","detector"));ap.add_argument("--detector-seal")
 ap.add_argument("--parent-cache");ap.add_argument("--branch",choices=("oracle","gated","ungated"))
 ap.add_argument("--input-denoiser");ap.add_argument("--input-velocity")
 ap.add_argument("--config",default=str(ROOT/"configs/v2.json"));ap.add_argument("--seed",type=int,default=31807)
 ap.add_argument("--device",default="cpu")
 return ap
def snapshot(project,stage,config):
 paths=(*CORE,"src/plume_wind/pipeline_nets.py","src/plume_wind/v2.py","src/plume_wind/data.py","src/plume_wind/geometry.py","scripts/prepare_les_pipeline_cache.py","scripts/prepare_les_rb.py","scripts/verify_les_inputs.py","scripts/verify_v3_inputs.py",Path(config).resolve().relative_to(project).as_posix())
 result={}
 for rel in sorted(set(paths)):
  source=project/rel;value=record(source);target=stage/"source_snapshot"/rel
  target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(source.read_bytes())
  if record(source)!=value or record(target)!=value:raise RuntimeError("cache generation source changed")
  target.chmod(0o444);result[rel]=value
 return result
estimated_velocity=observed_velocity
def new_memmap(stage,name,shape,dtype=np.float32):
 return np.lib.format.open_memmap(stage/name,mode="w+",dtype=dtype,shape=shape)
def main():
 a=parser().parse_args();build(a)
def build(a,project=ROOT,*,fixture=None):
 project=Path(project).resolve();safe_tag(a.name);toy=fixture is not None
 if toy and (a.device!="cpu" or Path(fixture["project"]).resolve()!=project or project==ROOT or project.is_relative_to(ROOT)):raise ValueError("cache fixtures require isolated server CPU temporary projects")
 if not toy and a.device.startswith("cuda") and not os.environ.get("PLUME_WIND_LES_JOB_ID"):raise ValueError("CUDA cache inference requires a root evaluation job")
 if bool(a.parent_cache)==bool(a.cohort):raise ValueError("exactly one source cohort or immutable parent cache required")
 if a.parent_cache:
  if a.mode or a.cohort or a.detector_seal or a.branch is None or not (a.input_denoiser or a.input_velocity):raise ValueError("derived cache requires branch and completed chain weights only")
 else:
  if not a.mode or a.branch or a.input_denoiser or a.input_velocity:raise ValueError("base observation cache requires oracle/detector mode; learned chains are separate derived caches")
 cfg=load_config(a.config);base=None;models={};dependencies={};pipelines={}
 if toy:
  clean,raw0,meta=fixture["clean"],fixture["raw"],copy.deepcopy(fixture["meta"]);n=len(meta);size=clean.shape[-1]
  binding=fixture["input"];profiles=fixture["profiles"];uid="artificial_ineligible_fixture";source_files={}
 elif a.parent_cache:
  base=ObservationCache(a.parent_cache,project);meta=copy.deepcopy(base.meta);n=len(base);size=base.manifest["size"]
  binding=base.manifest["input"];profiles=base.manifest["pipeline_profiles"];uid=base.manifest["protocol_uid"];source_files={}
  if a.branch not in profiles:raise ValueError("derived branch incompatible with base detector/oracle family")
  fp=canonical_sha(profiles[a.branch])
  for key,path,task in (("denoiser",a.input_denoiser,"denoise"),("velocity",a.input_velocity,"vel")):
   if path:
    model,ck,evidence=load_dependency(path,project,a.device,task=task,branch=a.branch,profile_sha256=fp)
    models[key]=model;dependencies[key]={"path":Path(path).resolve().relative_to(project).as_posix(),"task":task,"record":evidence}
  if "velocity" in models and "denoiser" not in models:raise ValueError("derived observed-wind cache must declare its exact denoiser chain")
 else:
  binding=source_binding(project,a.cohort,a.source);folder=project/binding["folder"];stem=binding["stem"]
  meta=[json.loads(s) for s in (folder/(stem+".meta.jsonl")).read_text().splitlines()]
  with np.load(folder/(stem+".npz"),allow_pickle=False) as z:
   clean=np.asarray(z["clean"],dtype=np.float32);raw0=np.asarray(z["noisy"],dtype=np.float32) if "noisy" in z.files else None
  n=len(meta);size=128
  if clean.shape!=(n,3,size,size) or [m.get("index") for m in meta]!=list(range(n)):raise ValueError("complete source population/order differs")
  if binding["role"]=="cal" and a.cohort not in ("les_cal_rb","les_cal_empty"):raise ValueError("only fixed RB calibration can enter pipeline cache")
  if a.mode=="oracle":
   if a.detector_seal:raise ValueError("oracle diagnostic never uses a learned detector seal")
   pipelines["oracle"]=PlumeInputPipeline(mode="oracle",project=project,device="cpu")
  else:
   for branch in ("gated","ungated"):pipelines[branch]=PlumeInputPipeline(mode=branch,project=project,detector_seal=a.detector_seal,device=a.device if branch=="gated" else "cpu")
  profiles={b:p.profile for b,p in pipelines.items()}
  sys.path.insert(0,str(project/"scripts"));from verify_les_inputs import PROTOCOL_UID
  uid=PROTOCOL_UID
 out=project/"outputs/les/input_cache"/a.name;control=project/"outputs/les/cache_generation";control.mkdir(parents=True,exist_ok=True)
 claim=control/(a.name+".claim.json");stage=control/(a.name+".pending")
 if out.exists() or stage.exists() or claim.exists():raise FileExistsError("cache exists/partial; preserve evidence and never regenerate")
 with open(claim,"x") as f:json.dump({"name":a.name,"pid":os.getpid(),"source":binding,"test_only":toy},f)
 stage.mkdir();status=control/(a.name+".status.json")
 with file_lock(control/(a.name+".lock"),nonblocking=True):
  try:
   if not toy:source_files=snapshot(project,stage,a.config)
   atomic_json(status,{"status":"running","samples":n,"input":binding,"test_only":toy})
   if base:
    denoised=new_memmap(stage,"denoised.npy",(n,3,size,size)) if "denoiser" in models else None
    wind=new_memmap(stage,"estimated_velocity.npy",(n,2,2)) if "velocity" in models else None
    nn_calls=0
    for i,m in enumerate(meta):
     if not base.detected[i]:
      if denoised is not None:denoised[i]=0
      if wind is not None:wind[i]=np.nan
      continue
     transformed=transform_probabilities(base.raw[i],(m["source_row"],m["source_col"]),base.probabilities[i],mode=a.branch,gate_parameters=profiles[a.branch]["gate_parameters"])
     # Use frozen cached G, not a newly generated per-frame mask.
     if not np.array_equal(transformed["gate"],base.gate[i]):raise RuntimeError("cached common gate no longer reproduces")
     frames=denoise_after_detection(models["denoiser"],transformed,device=a.device) if "denoiser" in models else transformed["frames"]
     if denoised is not None:denoised[i]=frames
     if wind is not None:wind[i]=estimated_velocity(models["velocity"],frames,m,a.device)
     nn_calls+=1
    for arr in (denoised,wind):
     if arr is not None:arr.flush()
    del denoised,wind
    files={p.name:record(p) for p in stage.glob("*.npy")}
    manifest={"base_cache":base.reference(),"processing_branch":a.branch,"dependencies":dependencies,"neural_called_sequences":nn_calls,"rejected_no_call":n-nn_calls}
   else:
    raw=new_memmap(stage,"raw.npy",(n,3,size,size));prob=new_memmap(stage,"probabilities.npy",(n,3,size,size));gate=new_memmap(stage,"gate.npy",(n,size,size));detected=new_memmap(stage,"detected.npy",(n,),np.bool_)
    stream=int(canonical_sha({"source":binding["source"],"name":binding["name"],"policy":"pipeline_stat_hybrid_v1"})[:8],16)
    for i,m in enumerate(meta):
     if raw0 is not None:observed=raw0[i]
     else:
      sigma_seed,noise_seed=np.random.SeedSequence([a.seed,stream,i]).spawn(2)
      sigma,policy=training_noise_sigma(clean[i],i,sigma_seed)
      peak=float(np.percentile(clean[i],99.9))
      observed,_=noise_v2(clean[i],cfg,np.random.default_rng(noise_seed),snr=peak/sigma)
      m.update(noise_sigma_ppm_m=sigma,snr=peak/sigma,noise_mode="fixed_pipeline_stat_hybrid",cache_noise_policy=policy)
     raw[i]=observed
     if a.mode=="oracle":
      p=detector.true_area(clean[i]).astype(np.float32);transformed=transform_probabilities(observed,(m["source_row"],m["source_col"]),p,mode="oracle",gate_parameters=profiles["oracle"]["gate_parameters"])
     else:
      pipeline=pipelines["gated"]
      p=detector.probability_maps(pipeline.model,observed,context=pipeline.checkpoint["context"],device=a.device)
      transformed=transform_probabilities(observed,(m["source_row"],m["source_col"]),p,mode="gated",gate_parameters=pipeline.parameters)
     prob[i]=p;gate[i]=transformed["gate"];detected[i]=transformed["detected"]
    for arr in (raw,prob,gate,detected):arr.flush()
    del raw,prob,gate,detected
    with open(stage/"meta.jsonl","x") as f:
     for m in meta:f.write(json.dumps(m,sort_keys=True,allow_nan=False)+"\n")
    files={p.name:record(p) for p in stage.iterdir() if p.is_file()};manifest={"dependencies":{},"neural_detector_calls":0 if a.mode=="oracle" else n,"fixed_statistical_noise":raw0 is None,"statistical_noise_seed":a.seed if raw0 is None else None}
   if not toy:
    if source_binding(project,binding["name"],binding["source"])!=binding:raise RuntimeError("source cohort changed during caching")
    for p in pipelines.values():p.verify()
    for rel,h in source_files.items():
     if record(project/rel)!=h:raise RuntimeError("cache source changed")
    for dependency in dependencies.values():
     for rel,h in dependency["record"]["held_files"].items():
      if record(project/rel)!=h:raise RuntimeError("derived model/initializer proof changed")
   manifest.update(schema=CACHE_SCHEMA,status="complete",test_only=toy,addendum_sha256=ADDENDUM_SHA,input=binding,samples=n,size=size,protocol_uid=uid,pipeline_profiles=profiles,
    sample_order_sha256=canonical_sha(meta),files=files,source_files=source_files,diagnostic_only=set(profiles)=={"oracle"},metadata_are_labels_not_neural_inputs=True)
   atomic_json(stage/"manifest.json",manifest);out.parent.mkdir(parents=True,exist_ok=True);os.rename(stage,out)
   atomic_json(status,{"status":"complete","cache":str(out),"samples":n,"manifest_sha256":record(out/"manifest.json")["sha256"],"test_only":toy})
   return out
  except BaseException as e:atomic_json(status,{"status":"failed","error":repr(e),"preserve_partial":True});raise
if __name__=="__main__":main()

