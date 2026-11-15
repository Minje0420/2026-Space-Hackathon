"""Real matched-filter methane backgrounds; scientific texture transfer, not sensor replication.

All crop roles are assigned by full flightline before any image content is read.
STARCOP mag1c is the author's clipped [0,10000] ppm*m product. Its zero floor
shares the TIFF nodata sentinel, so zero-valued pixels cannot prove missingness.
We retain this floor, reject nonfinite/near-empty crops, and document the limit.
"""
from __future__ import annotations
import hashlib,json,os,shutil
from pathlib import Path
import numpy as np
from scipy.ndimage import binary_dilation

SCHEMA="plume_wind_background_catalog_v1"
ADDENDUM_SHA="b229b5fb8af30bed266690bc77272e7547c92a87fbe4022654a9cad1d4d137e5"
ROLES=("train","cal","val","test")
CROP_SIZE=128
def file_sha(path):
 h=hashlib.sha256()
 with open(path,"rb") as f:
  for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
 return h.hexdigest()
def array_sha(a):
 a=np.ascontiguousarray(a)
 return hashlib.sha256(a.dtype.str.encode()+str(a.shape).encode()+a.tobytes()).hexdigest()
def json_sha(obj):return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
def immutable_json(p,obj):
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
 b=(json.dumps(obj,sort_keys=True,indent=2,allow_nan=False)+"\n").encode()
 if p.exists():raise FileExistsError("never overwrite frozen background evidence: "+str(p))
 with open(p,"xb") as f:f.write(b);f.flush();os.fsync(f.fileno())
def robust_sigma(a):
 """MAD, then IQR, then fixed 1%-99% winsorised SD for clipped sparse products."""
 a=np.asarray(a,dtype=np.float64).ravel()
 if not len(a) or not np.isfinite(a).all():raise ValueError("finite nonempty background required")
 median=np.median(a);mad=np.median(np.abs(a-median))/0.6744897501960817
 if mad>1e-8:return float(mad)
 q25,q75=np.percentile(a,[25,75]);iqr=(q75-q25)/1.3489795003921634
 if iqr>1e-8:return float(iqr)
 lo,hi=np.percentile(a,[1,99]);return float(np.std(np.clip(a,lo,hi)))
def crop_candidates(enhancement,label,*,size=128,stride=64,buffer_px=12):
 a=np.asarray(enhancement);m=np.asarray(label)
 if a.ndim!=2 or m.shape!=a.shape or not np.isfinite(m).all():raise ValueError("matched 2D enhancement and label required")
 if not np.isin(m,[0,1,255]).all():raise ValueError("unknown plume label encoding")
 # Any positive label is excluded, then the buffer, before windows are enumerated.
 forbidden=binary_dilation(m!=0,iterations=buffer_px) if np.any(m) else np.zeros(a.shape,bool)
 for row in range(0,a.shape[0]-size+1,stride):
  for col in range(0,a.shape[1]-size+1,stride):
   c=a[row:row+size,col:col+size]
   if forbidden[row:row+size,col:col+size].any() or not np.isfinite(c).all():continue
   if np.count_nonzero(c)>=(size*size//64) and robust_sigma(c)>1e-6:
    x=np.array(c,dtype=np.float32,copy=True)
    top=max(1,x.size//100)
    score=float(np.mean(np.partition(x.ravel(),x.size-top)[-top:]))
    yield row,col,x,score
def _copy_no_replace(source,destination,expected):
 destination=Path(destination);destination.parent.mkdir(parents=True,exist_ok=True)
 if file_sha(source)!=expected:raise RuntimeError("downloaded asset changed")
 if destination.exists():raise FileExistsError("background output already exists: "+str(destination))
 shutil.copyfile(source,destination)
 if file_sha(destination)!=expected:raise RuntimeError("background bytecopy mismatch")
def build_catalog(source_dir,project):
 """Publish once from a completely downloaded official inventory; no model calls."""
 import rasterio
 source_dir,project=Path(source_dir),Path(project)
 out=project/"data/backgrounds";stage=project/"outputs/background_generation/catalog.pending"
 if out.exists() or stage.exists():raise FileExistsError("background catalog exists/partial; preserve evidence, do not regenerate")
 stage.mkdir(parents=True)
 split_path=source_dir.parents[1]/"control/BACKGROUND_SPLIT.json"
 # source_dir == RUN/background_sources/starcop_7863343.
 split=json.loads(split_path.read_text());assets=json.loads((source_dir/"ASSET_MANIFEST.json").read_text())
 if assets.get("status")!="complete" or assets["split_sha256"]!=file_sha(split_path):raise RuntimeError("unbound/incomplete source acquisition")
 flights=split["flightline_roles"]
 if set(flights.values())!=set(ROLES):raise RuntimeError("four disjoint background roles required")
 by_tile={}
 for asset in assets["assets"]:
  if asset["role"]!=flights[asset["flightline"]]:raise RuntimeError("flightline role mismatch")
  by_tile.setdefault(asset["tile"],{})[asset["product"]]=asset
 crop_rows=[];crops=[];seen={};stored_assets=[]
 for tile,products in sorted(by_tile.items()):
  if set(products)!={"mag1c","labelbinary"}:raise RuntimeError("actual matched enhancement/label pair required")
  aa,ll=products["mag1c"],products["labelbinary"]
  for asset in (aa,ll):
   rel="starcop_7863343/"+asset["path"]
   _copy_no_replace(source_dir/asset["path"],stage/rel,asset["sha256"])
   stored_assets.append({**asset,"project_path":"data/backgrounds/"+rel})
  with rasterio.open(source_dir/aa["path"]) as e,rasterio.open(source_dir/ll["path"]) as lab:
   if e.count!=1 or lab.count!=1 or e.shape!=lab.shape or e.transform!=lab.transform or e.crs!=lab.crs:raise RuntimeError("raster pairing mismatch")
   a=e.read(1);m=lab.read(1)
   # Two official has_plume=False tiles actually contain small labelled plumes.
   # The spatial label, not the CSV flag, governs exclusion; retain only windows
   # outside every labelled pixel and the predeclared12px buffer.
   georef={"crs":str(e.crs),"transform":list(e.transform),"source_pixel_scale_m":float(np.hypot(e.transform.a,e.transform.d)),"nodata":e.nodata}
   for row,col,crop,score in crop_candidates(a,m):
    digest=array_sha(crop)
    if digest in seen:
     if seen[digest]!=aa["role"]:raise RuntimeError("identical crop content crosses roles")
     continue
    seen[digest]=aa["role"]
    crop_rows.append({"index":len(crops),"id":f"{tile}_r{row}_c{col}_128","tile":tile,"flightline":aa["flightline"],"role":aa["role"],"row":row,"col":col,"shape":[128,128],"sha256":digest,"source_tile_labelled_pixels":int(np.count_nonzero(m)),"robust_sigma_ppm_m":robust_sigma(crop),"artifact_score_top1pct_mean_ppm_m":score,"asset_sha256s":{"mag1c":aa["sha256"],"labelbinary":ll["sha256"]},"native_geometry":georef})
    crops.append(crop)
 counts={r:sum(c["role"]==r for c in crop_rows) for r in ROLES}
 if min(counts.values())<300:raise RuntimeError("at least300 distinct crops per role required")
 np.savez_compressed(stage/"crops.npz",backgrounds=np.stack(crops))
 _copy_no_replace(split_path,stage/"background_split.json",file_sha(split_path))
 # Keep official data licence/API, exact source CSV and acquisition proof.
 for name in ("zenodo_record.json","test.csv","official_commit.json","official_LICENSE","acquisition_metadata.json","selected_zip_inventory.json"):
  src=source_dir/"metadata"/name
  _copy_no_replace(src,stage/"starcop_7863343/metadata"/name,file_sha(src))
 _copy_no_replace(source_dir/"ASSET_MANIFEST.json",stage/"starcop_7863343/ASSET_MANIFEST.json",file_sha(source_dir/"ASSET_MANIFEST.json"))
 doc={"schema":SCHEMA,"status":"complete","addendum_sha256":ADDENDUM_SHA,"licence":"CC-BY-NC-4.0","source_doi":"10.5281/zenodo.7863343","units":"ppm*m","split_sha256":file_sha(stage/"background_split.json"),"crops_npz_sha256":file_sha(stage/"crops.npz"),"counts":counts,"flightlines":{r:sorted(f for f,v in flights.items() if v==r) for r in ROLES},"crop_policy":{"size":128,"stride":64,"label_buffer_px":12,"minimum_nonzero_fraction":1/64,"finite_required":True,"nodata_ambiguity":"official zero-clipped enhancement and nodata sentinel coincide; all-zero/near-empty crops rejected, retained zero values are native product floor","artifact_score":"mean largest1% pixels within crop","no_sensor_gsd_resampling":True},"assets":stored_assets,"crops":crop_rows}
 immutable_json(stage/"background_catalog.json",doc)
 out.parent.mkdir(exist_ok=True)
 os.rename(stage,out)
 return verify_catalog(project)
def verify_catalog(project):
 p=Path(project)/"data/backgrounds";doc=json.loads((p/"background_catalog.json").read_text())
 if doc.get("schema")!=SCHEMA or doc.get("status")!="complete" or doc.get("addendum_sha256")!=ADDENDUM_SHA:raise RuntimeError("invalid background catalog")
 for name,key in (("background_split.json","split_sha256"),("crops.npz","crops_npz_sha256")):
  if file_sha(p/name)!=doc[key]:raise RuntimeError("frozen background bytes changed")
 split=json.loads((p/"background_split.json").read_text())
 for asset in doc["assets"]:
  if split["flightline_roles"].get(asset["flightline"])!=asset["role"] or file_sha(Path(project)/asset["project_path"])!=asset["sha256"]:raise RuntimeError("background asset/scene binding failed")
 counts={r:sum(c["role"]==r for c in doc["crops"]) for r in ROLES}
 if counts!=doc["counts"] or [c["index"] for c in doc["crops"]]!=list(range(len(doc["crops"]))):raise RuntimeError("background population/order mismatch")
 return {**doc,"catalog_sha256":file_sha(p/"background_catalog.json")}
class BackgroundBank:
 def __init__(self,project,role):
  if role not in ROLES:raise ValueError("unknown background role")
  self.project=Path(project);self.role=role;self.catalog=verify_catalog(project)
  self.crops=np.load(self.project/"data/backgrounds/crops.npz",allow_pickle=False)["backgrounds"]
  if self.crops.shape!=(len(self.catalog["crops"]),128,128):raise RuntimeError("background crop array mismatch")
  self.rows=[r for r in self.catalog["crops"] if r["role"]==role]
 def get(self,local_index):
  row=self.rows[int(local_index)];a=self.crops[row["index"]]
  if array_sha(a)!=row["sha256"]:raise RuntimeError("background crop content changed")
  return a,row
 def choose(self,seed,*,count=None,half_strong=False):
  rng=np.random.default_rng(seed);n=len(self.rows)
  if count is None:return int(rng.integers(n))
  if count>n:raise ValueError("evaluation empty population needs distinct crops")
  if half_strong:
   if count%2:raise ValueError("equal random/strong empty cohorts need even N")
   ordered=sorted(range(n),key=lambda i:(-self.rows[i]["artifact_score_top1pct_mean_ppm_m"],self.rows[i]["id"]))
   strong=ordered[:count//2];rest=[i for i in range(n) if i not in set(strong)]
   random_part=rng.choice(rest,count//2,replace=False).tolist()
   return random_part+strong
  return rng.choice(n,count,replace=False).tolist()
def validate_noise_proof(proof):
 if not isinstance(proof,dict) or proof.get("schema")!="plume_wind_real_noise_decomposition_v1" or proof.get("status")!="measured":raise ValueError("actual real-event noise decomposition proof required; synthetic sensitivity is not a measurement")
 f=float(proof["fixed_variance_fraction"])
 if not 0<f<1 or not proof.get("source_files") or not proof.get("analysis_source_sha256"):raise ValueError("invalid measured fixed/per-frame variance proof")
 return f
def compose_background(clean,crop,rng,*,mode,noise_sigma,noise_proof):
 """Fixed crop for every frame plus independent per-frame Gaussian instrument noise.

Scaled mode uses one common scalar to make robust_sigma(all three noise frames)
exactly the requested sigma. Thus morphology, sign and shared temporal pattern
are preserved. Native mode leaves the measured crop untouched.
"""
 clean=np.asarray(clean,dtype=np.float32);b=np.asarray(crop,dtype=np.float64)
 if clean.shape!=(3,128,128) or b.shape!=(128,128) or not np.isfinite(clean).all():raise ValueError("three native128 frames required")
 fraction=validate_noise_proof(noise_proof);sb=robust_sigma(b)
 if sb<=0:raise ValueError("degenerate native background")
 independent=rng.normal(0,1,clean.shape)
 # f is a variance fraction, so use actual spatial SD here. Robust SD is
 # reserved for the explicitly requested absolute-amplitude normalization.
 independent_scale=float(np.std(b))*np.sqrt((1-fraction)/fraction)
 independent_component=independent*independent_scale
 noise=b[None]+independent_component
 factor=1.
 if mode=="scaled":
  if not float(noise_sigma)>0:raise ValueError("positive scaled noise sigma required")
  factor=float(noise_sigma)/robust_sigma(noise);noise*=factor
 elif mode!="native":raise ValueError("mode must be native or scaled")
 frames=(clean.astype(np.float64)+noise).astype(np.float32)
 vf=float(np.var(b*factor));vi=float(np.var(independent_component*factor))
 evidence={"amplitude":mode,"native_background_factor":factor,"requested_noise_sigma_ppm_m":float(noise_sigma),"realized_robust_sigma_ppm_m":robust_sigma(noise),"native_robust_sigma_ppm_m":sb,"fixed_variance_fraction":fraction,"realized_fixed_variance_fraction":vf/(vf+vi),"fixed_spatial_variance_ppm_m2":vf,"independent_spatial_variance_ppm_m2":vi,"independent_noise":"Gaussian iid across time and pixels","same_background_all_frames":True,"noise_proof_sha256":json_sha(noise_proof)}
 return frames,evidence

