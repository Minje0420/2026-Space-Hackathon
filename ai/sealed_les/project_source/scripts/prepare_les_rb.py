"""Publish new real-background LES/empty cohorts once; never alter their paired plain data.

Use --catalog first to acquire a role-disjoint crop bank from already downloaded
official STARCOP assets. Every later construction requires an actual measured
noise-decomposition proof. These are simulated LES plumes with real backgrounds,
not observed satellite performance.
"""
from __future__ import annotations
import argparse,json,os,re,sys,time
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
from plume_wind.backgrounds import (ADDENDUM_SHA,BackgroundBank,build_catalog,compose_background,file_sha,immutable_json,json_sha,validate_noise_proof)
from verify_les_inputs import PROTOCOL_UID,atomic_json,verify_inputs

COUNTS={"les_cal_rb":300,"les_val_rb":600,"les_test_rb":250,
 "les_cal_rb_native":300,"les_val_rb_native":600,"les_test_rb_native":250,
 "les_cal_empty":300,"les_val_empty":300,"les_test_empty":300,
 **{f"les_{part}_rb_n{n:03d}":300 for part in ("tval","ttest") for n in (25,50,100,200)},
 "les_tval_rb_native":300,"les_ttest_rb_native":300}
def description(name,base_arg=None):
 train=re.fullmatch(r"aux_train_(rb|empty)_[0-9]{3,}",name)
 if train:
  empty=train[1]=="empty";return "train",empty,"scaled",None if empty else base_arg or "aux_train_000"
 if name not in COUNTS:raise ValueError("unknown real-background cohort")
 role="cal" if name.startswith("les_cal") else "val" if name.startswith(("les_val","les_tval")) else "test"
 if name.endswith("_empty"):return role,True,"scaled",None
 mode="native" if name.endswith("_native") else "scaled"
 if name.startswith(("les_tval","les_ttest")):
  part="tval" if name.startswith("les_tval") else "ttest"
  n=25 if mode=="native" else int(name.rsplit("n",1)[1])
  return role,False,mode,f"les_{part}_n{n:03d}"
 return role,False,mode,"les_"+role
def cohort_stream(name,role,empty):
 # Same target/plume/crop/noise draws across amplitude variants and target noise levels.
 family="empty" if empty else "target" if name.startswith(("les_tval","les_ttest")) else "general"
 if role=="train":family=name
 return [20261114,int(json_sha([role,family,"RB-v1"])[:8],16)]
def empty_metadata(index,role,rng):
 # Match the known-source coordinate prior of plain LES; source position alone
 # must not reveal the negative label. This bearing is no wind truth.
 bearing=float(rng.uniform(0,2*np.pi));offset=.3*128
 return {"index":index,"source_kind":"real_background_only","les_role":role,
  "emission_kgph":0.,"emission_mean_kgph":0.,"motion_truth":"absent_no_plume",
  "gsd_m":float(rng.choice((2.5,5.,10.,25.,32.5))),"size":128,
  "source_row":float(64+offset*np.sin(bearing)),"source_col":float(64-offset*np.cos(bearing)),
  "source_position_prior":"same0.3size_ring_as_plain_LES; arbitrary_known_facility_no_wind_truth",
  "dt1_s":float(rng.uniform(8,60)),"dt2_s":float(rng.uniform(8,60)),"no_plume":True}
def training_noise_sigma(clean,index,seed):
 """TRAIN-only50/50 general-lowSNR and absolute target-sensor coverage."""
 if int(index)%2==0:
  peak=float(np.percentile(clean,99.9))
  if not peak>0:raise ValueError("positive TRAIN sigma policy requires a real plume")
  snr=float(np.exp(np.random.default_rng(seed).uniform(np.log(1.5),np.log(40.))))
  return peak/snr,{"kind":"relative_peak_over_loguniform_snr","snr_draw":snr,"snr_range":[1.5,40.]}
 sigma=float((25,50,100,200)[(int(index)//2)%4])
 return sigma,{"kind":"absolute_counterbalanced","absolute_levels_ppm_m":[25,50,100,200]}
def build_cohort(project,name,noise_path,*,base=None,count=None,register=True):
 project=Path(project);role,empty,mode,paired=description(name,base)
 if role=="train":
  if count is None or count<1:raise ValueError("explicit positive TRAIN count required")
 else:
  if count is not None and count!=COUNTS[name]:raise ValueError("no shortened evaluation cohort")
  count=COUNTS[name]
 if base is not None and (empty or role!="train"):raise ValueError("--base is only a positive TRAIN choice")
 noise_proof_sha=file_sha(noise_path)
 proof=json.loads(Path(noise_path).read_text());validate_noise_proof(proof)
 if proof.get("test_only") is True:raise ValueError("test-only noise proof cannot publish production cohorts")
 bank=BackgroundBank(project,role)
 before=verify_inputs(project,required_splits=() if empty or role=="train" else [paired])
 registry=json.loads((project/"data/les/les_fixed_manifest.json").read_text())
 stem=name if role=="train" else name+"_seq"
 out=project/"data/les";targets=[out/(stem+".npz"),out/(stem+".meta.jsonl"),out/"generation"/(name+".json")]
 if any(p.exists() or p.is_symlink() for p in targets):raise FileExistsError("cohort exists/partial; never overwrite or regenerate")
 control=project/"outputs/background_generation";control.mkdir(parents=True,exist_ok=True)
 claim=control/(name+".claim.json")
 immutable_json(claim,{"schema":"plume_wind_rb_claim_v1","name":name,"pid":os.getpid(),"samples":count,"addendum_sha256":ADDENDUM_SHA})
 stage=control/(name+".pending");stage.mkdir(exist_ok=False)
 status=control/(name+".status.json")
 sources={str(Path(__file__).relative_to(ROOT)):file_sha(__file__),"src/plume_wind/backgrounds.py":file_sha(ROOT/"src/plume_wind/backgrounds.py")}
 started=time.time()
 atomic_json(status,{"status":"running","name":name,"samples":count})
 paired_binding=None;runs={};config_sha=None
 try:
  if not empty:
   if paired not in registry["entries"]:raise ValueError("paired plain cohort is not registered")
   entry=registry["entries"][paired]
   if entry["role"]!=role or entry["samples"]!=count:raise ValueError("paired plain role/count differs")
   stem0=paired if role=="train" else paired+"_seq"
   npz=project/"data/les"/(stem0+".npz");mp=project/"data/les"/(stem0+".meta.jsonl")
   arr=np.load(npz,allow_pickle=False);payload={k:arr[k].copy() for k in arr.files}
   if role=="train" and set(payload)!={"clean","flow"}:raise ValueError("positive TRAIN base must be plain LES training shard")
   metadata=[json.loads(line) for line in mp.read_text().splitlines()]
   runs=entry["runs"];config_sha=entry["generation_config_sha256"]
   paired_binding={"name":paired,"fingerprint":entry["fingerprint"],"npz_sha256":file_sha(npz),"meta_sha256":file_sha(mp)}
  else:
   payload={"clean":np.zeros((count,3,128,128),np.float32),"flow":np.full((count,2,2,128,128),np.nan,np.float16)}
   if role!="train":payload["flow_bw"]=np.full_like(payload["flow"],np.nan)
   metadata=[empty_metadata(i,role,np.random.default_rng(np.random.SeedSequence(cohort_stream(name,role,True)+[i,1]))) for i in range(count)]
  stream=cohort_stream(name,role,empty)
  # Empty CAL/VAL/TEST: first150 random, second150 greatest fixed artifact score.
  selected=bank.choose(stream,count=count,half_strong=True) if empty and role!="train" else None
  noisy=np.empty_like(payload["clean"])
  for i,row in enumerate(metadata):
   if row["index"]!=i:raise RuntimeError("paired plain metadata order changed")
   # Appending a third child leaves the original first two seeds unchanged,
   # preserving all already frozen EMPTY/evaluation expectations exactly.
   seed=np.random.SeedSequence(stream+[i]);draw,noise_seed,sigma_seed=seed.spawn(3)
   idx=selected[i] if selected is not None else bank.choose(draw)
   crop,background=bank.get(idx)
   training_policy=None
   if empty:sigma=float((25,50,100,200)[i%4])
   elif role=="train":sigma,training_policy=training_noise_sigma(payload["clean"][i],i,sigma_seed)
   elif name.startswith(("les_tval","les_ttest")):sigma=25. if mode=="native" else float(name.rsplit("n",1)[1])
   else:
    sigma=float(row.get("noise_sigma_ppm_m",0))
    if sigma<=0:
     # TRAIN-only, fixed counterbalanced sensor-noise curriculum; does not access held-out labels.
     if role!="train":raise ValueError("plain evaluation lacks positive sensor noise scale")
     sigma=float((25,50,100,200)[i%4])
   noisy[i],mix=compose_background(payload["clean"][i],crop,np.random.default_rng(noise_seed),mode=mode,noise_sigma=sigma,noise_proof=proof)
   evidence={"crop_id":background["id"],"crop_index":background["index"],"crop_sha256":background["sha256"],"flightline":background["flightline"],"tile":background["tile"],"role":role,"asset_sha256s":background["asset_sha256s"],"seed_entropy":stream+[i],**mix}
   if training_policy is not None:evidence["training_noise_policy"]=training_policy
   if empty and role!="train":evidence["empty_selection"]="random" if i<count//2 else "strongest_artifact"
   row["background"]=evidence;row["noise_mode"]="real_background_"+mode
   row["noise_sigma_ppm_m"]=mix["realized_robust_sigma_ppm_m"];row["clutter_sigma_ppm_m"]=0.
   row["snr"]=0. if empty else float(np.percentile(payload["clean"][i],99.9))/mix["realized_robust_sigma_ppm_m"]
  payload["noisy"]=noisy
  np.savez_compressed(stage/targets[0].name,**payload)
  with open(stage/targets[1].name,"x",encoding="utf8") as f:
   for row in metadata:f.write(json.dumps(row,sort_keys=True,allow_nan=False)+"\n")
   f.flush();os.fsync(f.fileno())
  after=verify_inputs(project,required_splits=() if empty or role=="train" else [paired])
  for k,v in before["split_fingerprints"].items():
   if after["split_fingerprints"].get(k)!=v:raise RuntimeError("frozen plain evaluation changed")
  if paired_binding:
   current=json.loads((project/"data/les/les_fixed_manifest.json").read_text())["entries"][paired]
   if current["fingerprint"]!=paired_binding["fingerprint"]:raise RuntimeError("paired source cohort changed")
  if any(file_sha(ROOT/p)!=s for p,s in sources.items()):raise RuntimeError("RB generator source changed")
  if file_sha(noise_path)!=noise_proof_sha:raise RuntimeError("noise proof changed")
  receipt={"schema":"plume_wind_les_generation_v1","status":"complete","name":name,"protocol_uid":PROTOCOL_UID,"samples":count,"role":role,"test_only":False,"runs":runs,"source_files":sources,"config_sha256":config_sha,"addendum_sha256":ADDENDUM_SHA,"paired_plain":paired_binding,
   "background":{"split_sha256":bank.catalog["split_sha256"],"catalog_sha256":bank.catalog["catalog_sha256"],"role":role,"asset_sha256s":sorted({h for r in metadata for h in r["background"]["asset_sha256s"].values()}),"noise_decomposition":proof,"native_pixel_assumption":"native AVIRIS texture sampled on our pixel grid; original pixel scale is not our GSD","source_kind":"simulation_with_real_background" if not empty else "real_background_only","amplitude":mode},
   "files":{p.name:file_sha(stage/p.name) for p in targets[:2]}}
  immutable_json(stage/targets[2].name,receipt)
  # Stage is outside canonical data; published hardlink alias is immediately removed.
  for target in targets:
   target.parent.mkdir(parents=True,exist_ok=True)
   src=stage/target.name;os.link(src,target)
   if not os.path.samefile(src,target):raise RuntimeError("publication identity mismatch")
   src.unlink()
  result=verify_inputs(project,register=[name]) if register else None
  atomic_json(status,{"status":"complete","name":name,"samples":count,"elapsed_s":time.time()-started,"fingerprint":None if result is None else (result["training_fingerprints"] if role=="train" else result["split_fingerprints"])[name]})
  return receipt
 except BaseException as exc:
  atomic_json(status,{"status":"failed","name":name,"error":repr(exc),"policy":"preserve bytes; never overwrite or regenerate"});raise
def main():
 ap=argparse.ArgumentParser(description=__doc__)
 ap.add_argument("--project",default=str(ROOT));ap.add_argument("--catalog",help="complete official source directory; only constructs the role-disjoint background bank")
 ap.add_argument("--split");ap.add_argument("--noise-proof");ap.add_argument("--base");ap.add_argument("--count",type=int)
 args=ap.parse_args()
 if bool(args.catalog)==bool(args.split):ap.error("exactly one --catalog or --split required")
 if args.catalog:
  if args.noise_proof or args.base or args.count:ap.error("catalog construction takes no cohort options")
  result=build_catalog(args.catalog,args.project);print(json.dumps({"status":"complete","counts":result["counts"],"catalog_sha256":result["catalog_sha256"]}))
 else:
  if not args.noise_proof:ap.error("measured real-event --noise-proof required")
  result=build_cohort(args.project,args.split,args.noise_proof,base=args.base,count=args.count)
  print(json.dumps({"status":"complete","name":result["name"],"samples":result["samples"]}))
if __name__=="__main__":main()

